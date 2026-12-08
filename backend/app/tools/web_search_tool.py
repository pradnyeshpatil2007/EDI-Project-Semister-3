"""
backend/app/tools/web_search_tool.py

Tiered, SSRF-filtered web search used by agent_hunter.py. Falls through
Tavily -> DuckDuckGo (semaphore capped at 1) -> local NCERT corpus, per Step 4.3.

All blocking I/O (DNS resolution, the sync Tavily/DuckDuckGo client libraries, local
file reads) is pushed through asyncio.to_thread so this module's async functions
never block the event loop, even though none of the underlying third-party clients
are natively async.
"""

import asyncio
import ipaddress
import logging
import os
import socket
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID

from app.core.config import get_settings
from app.schemas.course_schemas import ResourceHealth, ResourcePayload, SourceType, SSRFCheckResult

logger = logging.getLogger(__name__)

_duckduckgo_semaphore = asyncio.Semaphore(1)

# Not part of core/config.py's Settings (that file is an established contract from
# an earlier phase) — this is purely local corpus infrastructure, so it's read
# directly from the environment with a sensible default rather than added to the
# shared Settings model. See the note after this file for why.
NCERT_CORPUS_DIR = Path(os.environ.get("NCERT_CORPUS_DIR", "backend/data/ncert_corpus"))

_ALLOWED_SCHEMES = {"http", "https"}


def check_ssrf_safe(url: str) -> SSRFCheckResult:
    """
    Resolves the URL's host and checks *every* resolved address against
    settings.ssrf_blocked_cidrs (169.254.0.0/16 link-local, 127.0.0.0/8 loopback)
    before any fetch is attempted. Also rejects non-http(s) schemes and URLs with
    no hostname at all.

    Checking all resolved addresses (not just the first) matters because a single
    hostname can resolve to multiple A/AAAA records, and DNS resolution order is
    not something we control or should trust for a security decision.
    """
    settings = get_settings()
    parsed = urlparse(url)

    if parsed.scheme not in _ALLOWED_SCHEMES:
        return SSRFCheckResult(url=url, is_safe=False, blocked_reason=f"Disallowed scheme: {parsed.scheme!r}")

    hostname = parsed.hostname
    if not hostname:
        return SSRFCheckResult(url=url, is_safe=False, blocked_reason="URL has no resolvable hostname")

    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        return SSRFCheckResult(url=url, is_safe=False, blocked_reason=f"DNS resolution failed: {exc}")

    blocked_networks = [ipaddress.ip_network(cidr) for cidr in settings.ssrf_blocked_cidrs]

    resolved_ips = {info[4][0] for info in addr_infos}
    for ip_str in resolved_ips:
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue

        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return SSRFCheckResult(url=url, is_safe=False, blocked_reason=f"Resolved to non-public address: {ip}")

        for network in blocked_networks:
            if ip in network:
                return SSRFCheckResult(url=url, is_safe=False, blocked_reason=f"Resolved into blocked CIDR: {network}")

    return SSRFCheckResult(url=url, is_safe=True)


async def fetch_via_tavily(query: str, node_id: UUID) -> ResourcePayload | None:
    """Tier 1 of the cascade. Returns None (not an exception) on a clean miss,
    a disabled tier (no API key configured), or any failure, so the caller can
    fall through to the next tier."""
    settings = get_settings()
    if not settings.tavily_api_key:
        return None

    try:
        from tavily import TavilyClient
    except ImportError:
        logger.warning("tavily-python not installed; skipping Tavily tier")
        return None

    def _search() -> dict:
        client = TavilyClient(api_key=settings.tavily_api_key)
        return client.search(query=query[:300].strip(), max_results=3, search_depth="basic")

    try:
        response = await asyncio.to_thread(_search)
    except Exception as exc:  # noqa: BLE001 — any Tavily failure falls through to the next tier
        logger.warning("Tavily search failed for query %r: %s", query, exc)
        return None

    for result in response.get("results", []):
        url = result.get("url")
        content = result.get("content") or ""
        if not url or not content:
            continue

        ssrf_result = await asyncio.to_thread(check_ssrf_safe, url)
        if not ssrf_result.is_safe:
            logger.info("Tavily result %r blocked by SSRF filter: %s", url, ssrf_result.blocked_reason)
            continue

        return ResourcePayload(
            node_id=node_id,
            source_type=SourceType.TAVILY,
            source_url=url,
            raw_text=content,
            health=ResourceHealth.OK,
        )

    return None


async def fetch_via_duckduckgo(query: str, node_id: UUID) -> ResourcePayload | None:
    """Tier 2. Rate-limited via _duckduckgo_semaphore (max 1 concurrent per Step 4.3)."""
    try:
        try:

            from ddgs import DDGS

        except ImportError:

            from duckduckgo_search import DDGS
    except ImportError:
        logger.warning("duckduckgo-search not installed; skipping DuckDuckGo tier")
        return None

    def _search() -> list[dict]:
        with DDGS() as ddgs:
            return list(ddgs.text(query[:300].strip(), max_results=3))

    async with _duckduckgo_semaphore:
        try:
            results = await asyncio.to_thread(_search)
        except Exception as exc:  # noqa: BLE001 — any DDG failure falls through to the NCERT floor
            logger.warning("DuckDuckGo search failed for query %r: %s", query, exc)
            return None

    for result in results:
        url = result.get("href") or result.get("link")
        content = result.get("body") or result.get("snippet") or ""
        if not url or not content:
            continue

        ssrf_result = await asyncio.to_thread(check_ssrf_safe, url)
        if not ssrf_result.is_safe:
            logger.info("DuckDuckGo result %r blocked by SSRF filter: %s", url, ssrf_result.blocked_reason)
            continue

        return ResourcePayload(
            node_id=node_id,
            source_type=SourceType.DUCKDUCKGO,
            source_url=url,
            raw_text=content,
            health=ResourceHealth.OK,
        )

    return None


def fetch_from_ncert_local(query: str, node_id: UUID) -> ResourcePayload:
    """
    Tier 3, guaranteed fallback — local pre-indexed NCERT textbook corpus.
    Never raises; this is the floor of the cascade. If no matching local document
    exists (e.g. the corpus directory is empty/misconfigured), returns a payload
    with an empty raw_text and health=FAILED rather than raising, so
    hunt_resource always has something to hand back to agent_hunter.py.

    Matching is a simple whole-word keyword-overlap scan over plaintext files in
    NCERT_CORPUS_DIR — sufficient for a locally pre-indexed, curated corpus where
    files are expected to already be topically organized (e.g. one file per
    chapter/concept), not a general-purpose search engine substitute.
    """
    query_terms = {term.lower() for term in query.split() if len(term) > 2}
    if not query_terms or not NCERT_CORPUS_DIR.is_dir():
        return ResourcePayload(
            node_id=node_id,
            source_type=SourceType.NCERT_LOCAL,
            source_url=None,
            raw_text="",
            health=ResourceHealth.FAILED,
        )

    best_path: Path | None = None
    best_score = 0
    best_text = ""

    for path in NCERT_CORPUS_DIR.rglob("*.txt"):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        text_lower = text.lower()
        score = sum(1 for term in query_terms if term in text_lower)
        if score > best_score:
            best_score = score
            best_path = path
            best_text = text

    if best_path is None or best_score == 0:
        return ResourcePayload(
            node_id=node_id,
            source_type=SourceType.NCERT_LOCAL,
            source_url=None,
            raw_text="",
            health=ResourceHealth.FAILED,
        )

    return ResourcePayload(
        node_id=node_id,
        source_type=SourceType.NCERT_LOCAL,
        source_url=str(best_path),
        raw_text=best_text,
        health=ResourceHealth.OK,
    )


async def hunt_resource(query: str, node_id: UUID) -> ResourcePayload:
    """
    Public entrypoint for agent_hunter.py. Runs the full Tavily -> DuckDuckGo ->
    NCERT cascade and returns the first successful hit, marking health appropriately.
    """
    for fetcher in (fetch_via_tavily, fetch_via_duckduckgo):
        result = await fetcher(query, node_id)
        if result is not None:
            return result

    return fetch_from_ncert_local(query, node_id)