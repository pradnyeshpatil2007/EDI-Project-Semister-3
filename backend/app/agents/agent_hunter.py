"""
backend/app/agents/agent_hunter.py

Agent 2 — Resource Hunter. Parallel-fans-out across every CourseNode to pull raw
source material via youtube_tool.py and web_search_tool.py, respecting each tool's
own concurrency/circuit-breaker limits internally.

Video-id resolution note: CourseNode carries no video_id field (there's nowhere in
the schema for Agent 1 to have proposed one), so this module first resolves a
YouTube video id per node via a site-restricted DuckDuckGo search before calling
youtube_tool.fetch_transcript. That lookup reuses web_search_tool's own DuckDuckGo
semaphore (imported directly, not duplicated) so both consumers of that rate-limited
service share the same concurrency ceiling rather than each getting their own,
which would silently double the real request rate against DuckDuckGo.
"""

import asyncio
import logging
from urllib.parse import parse_qs, urlparse
from uuid import UUID

from app.schemas.course_schemas import CourseGraph, ResourceHealth, ResourcePayload, SourceType
from app.tools.web_search_tool import _duckduckgo_semaphore, check_ssrf_safe, hunt_resource
from app.tools.youtube_tool import fetch_transcript

logger = logging.getLogger(__name__)


async def hunt_all_resources(graph: CourseGraph) -> dict[str, ResourcePayload]:
    """
    Fans out two hunt tasks per CourseNode (a web search + a YouTube lookup),
    gathers everything, and returns it keyed by resource_id for the merge_resources
    reducer.

    Inputs:  graph (post CPM pruning + PCE bridging).
    Outputs: dict[str(resource_id), ResourcePayload] — the exact shape
             CourseGraphState.resources expects.

    Deviates from the original sketch by using return_exceptions=True on
    asyncio.gather rather than False: both hunt_resource and fetch_transcript
    already guarantee they never raise (they degrade to a FAILED/DEGRADED
    ResourcePayload instead), but with potentially dozens of nodes fanning out to
    real network calls concurrently, one unexpected bug in a single task should
    not be allowed to abort resource hunting for the entire course. Any exception
    that does slip through is logged and that single task's result is dropped —
    the node simply ends up with fewer sources for Agent 3, not a hard failure.
    """
    tasks = []
    payloads: dict[str, ResourcePayload] = {}

    # Primary Harvest: Local uploaded study material chunks (ground truth)
    from app.tools.document_extractor import get_document_chunks_content
    for node in graph.nodes:
        if node.document_reference and node.document_reference.chunk_ids:
            doc_text = get_document_chunks_content(node.document_reference.chunk_ids)
            if doc_text.strip():
                doc_payload = ResourcePayload(
                    node_id=node.node_id,
                    source_type=SourceType.USER_DOCUMENT,
                    source_url=f"user-material://{node.document_reference.file_name}",
                    raw_text=doc_text,
                    health=ResourceHealth.OK,
                )
                payloads[str(doc_payload.resource_id)] = doc_payload

    for node in graph.nodes:
        tasks.append(hunt_resource(query=node.title, node_id=node.node_id))
        tasks.append(_hunt_youtube_resource(query=node.title, node_id=node.node_id))

    if not tasks:
        return payloads

    results = await asyncio.gather(*tasks, return_exceptions=True)

    for result in results:
        if isinstance(result, BaseException):
            logger.warning("Resource hunt task raised unexpectedly: %s", result)
            continue
        payloads[str(result.resource_id)] = result

    return payloads


async def _hunt_youtube_resource(query: str, node_id: UUID) -> ResourcePayload:
    """
    Resolves a YouTube video id for `query` via DuckDuckGo, then delegates to
    youtube_tool.fetch_transcript. If no video can be resolved at all, returns a
    DEGRADED payload directly rather than skipping the node entirely — this keeps
    the "every hunt task produces exactly one ResourcePayload" contract that
    hunt_all_resources' merge step relies on, and matches fetch_transcript's own
    non-fatal-failure philosophy (Step 4.3).
    """
    video_id = await _find_youtube_video_id(query)
    if video_id is None:
        return ResourcePayload(
            node_id=node_id,
            source_type=SourceType.YOUTUBE_TRANSCRIPT,
            source_url=None,
            raw_text="",
            health=ResourceHealth.DEGRADED,
        )

    return await fetch_transcript(video_id, node_id)


async def _find_youtube_video_id(query: str) -> str | None:
    """
    Site-restricted DuckDuckGo text search for a YouTube video matching `query`,
    returning the first result that both parses to a valid video id and passes
    the SSRF check (reused from web_search_tool — youtube.com should always be
    safe, but running every outbound URL through the same gate is cheap and keeps
    the guarantee uniform rather than carving out an exception for this one path).

    Shares web_search_tool's own _duckduckgo_semaphore rather than declaring a
    second one, so the configured DUCKDUCKGO_SEMAPHORE_LIMIT genuinely bounds
    total concurrent DuckDuckGo requests across both tools combined.
    """
    try:
        try:

            from ddgs import DDGS

        except ImportError:

            from duckduckgo_search import DDGS
    except ImportError:
        logger.warning("duckduckgo-search not installed; cannot resolve YouTube video ids")
        return None

    def _search() -> list[dict]:
        with DDGS() as ddgs:
            return list(ddgs.text(f"{query[:200].strip()} site:youtube.com/watch", max_results=3))

    async with _duckduckgo_semaphore:
        try:
            results = await asyncio.to_thread(_search)
        except Exception as exc:  # noqa: BLE001 — a failed lookup just means no video for this node
            logger.info("YouTube video lookup failed for query %r: %s", query, exc)
            return None

    for result in results:
        url = result.get("href") or result.get("link")
        if not url:
            continue

        video_id = _extract_video_id(url)
        if not video_id:
            continue

        ssrf_result = await asyncio.to_thread(check_ssrf_safe, url)
        if not ssrf_result.is_safe:
            logger.info("YouTube search result %r blocked by SSRF filter: %s", url, ssrf_result.blocked_reason)
            continue

        return video_id

    return None


def _extract_video_id(url: str) -> str | None:
    """Pulls the 'v' query param from a standard youtube.com/watch?v=... URL, or
    the path segment from a youtu.be/... short URL. Returns None for anything else."""
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower()

    if "youtube.com" in hostname:
        video_ids = parse_qs(parsed.query).get("v")
        return video_ids[0] if video_ids else None

    if hostname == "youtu.be":
        candidate = parsed.path.lstrip("/")
        return candidate or None

    return None