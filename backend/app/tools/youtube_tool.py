"""
backend/app/tools/youtube_tool.py

YouTube transcript ingestion with a circuit breaker: max N concurrent requests
(settings.youtube_max_concurrent_requests), and any failure is captured as
ResourceHealth.DEGRADED rather than propagated as an exception — per the blueprint's
explicit instruction that missing transcripts must not be fatal.

youtube-transcript-api's client is synchronous, so the actual fetch call is pushed
through asyncio.to_thread — same pattern as web_search_tool.py — so this module's
async function never blocks the event loop while waiting on the transcript fetch.
"""

import asyncio
import logging
from uuid import UUID

from app.core.config import get_settings
from app.schemas.course_schemas import ResourceHealth, ResourcePayload, SourceType

logger = logging.getLogger(__name__)

_youtube_semaphore: asyncio.Semaphore | None = None

# Ceiling on how much raw transcript text a single ResourcePayload will carry.
# youtube-transcript-api returns the full video transcript with no length cap of
# its own, and a multi-hour video can produce transcript text large enough to blow
# past the Gemini RPM/token budget Agent 5 Mode A is trying to protect (Step 4.5) —
# truncating here, at the source, is cheaper than truncating downstream on every
# consumer of this payload.
MAX_TRANSCRIPT_CHARS = 20_000


def _get_semaphore() -> asyncio.Semaphore:
    """Lazily builds the semaphore using the configured concurrency cap. Lazy
    construction matters here because asyncio.Semaphore binds to the running event
    loop at creation time — building it eagerly at import time (before any event
    loop necessarily exists, e.g. under certain test runners) can bind it to the
    wrong loop."""
    global _youtube_semaphore
    if _youtube_semaphore is None:
        _youtube_semaphore = asyncio.Semaphore(get_settings().youtube_max_concurrent_requests)
    return _youtube_semaphore


def _fetch_transcript_sync(video_id: str) -> str:
    """
    Blocking call into youtube-transcript-api, run off the event loop via
    asyncio.to_thread by the caller. Raises on any failure (no captions, video
    unavailable, transcripts disabled, IP-based rate limiting, etc.) — the caller
    is responsible for converting that into a DEGRADED ResourcePayload rather than
    letting it propagate.
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    transcript_chunks = YouTubeTranscriptApi.get_transcript(video_id)
    raw_text = " ".join(chunk["text"] for chunk in transcript_chunks if chunk.get("text"))
    return raw_text[:MAX_TRANSCRIPT_CHARS]


async def fetch_transcript(video_id: str, node_id: UUID) -> ResourcePayload:
    """
    Public entrypoint for agent_hunter.py.

    Inputs:  video_id, node_id.
    Outputs: ResourcePayload — health=OK with raw_text populated on success,
             health=DEGRADED with an empty raw_text on any failure (blocked, no
             captions, rate-limited, etc). Never raises.
    """
    source_url = f"https://youtube.com/watch?v={video_id}"

    async with _get_semaphore():
        try:
            raw_text = await asyncio.to_thread(_fetch_transcript_sync, video_id)
        except Exception as exc:  # noqa: BLE001 — intentionally broad: never let this be fatal
            logger.info("YouTube transcript fetch degraded for video_id=%r: %s", video_id, exc)
            return ResourcePayload(
                node_id=node_id,
                source_type=SourceType.YOUTUBE_TRANSCRIPT,
                source_url=source_url,
                raw_text="",
                health=ResourceHealth.DEGRADED,
            )

    if not raw_text.strip():
        # get_transcript() succeeded but returned nothing usable (e.g. an
        # entirely music/no-speech video) — same non-fatal DEGRADED outcome.
        return ResourcePayload(
            node_id=node_id,
            source_type=SourceType.YOUTUBE_TRANSCRIPT,
            source_url=source_url,
            raw_text="",
            health=ResourceHealth.DEGRADED,
        )

    return ResourcePayload(
        node_id=node_id,
        source_type=SourceType.YOUTUBE_TRANSCRIPT,
        source_url=source_url,
        raw_text=raw_text,
        health=ResourceHealth.OK,
    )