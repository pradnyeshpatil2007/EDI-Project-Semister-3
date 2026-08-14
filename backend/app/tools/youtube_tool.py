"""
backend/app/tools/youtube_tool.py

YouTube transcript ingestion with a circuit breaker: max N concurrent requests
(settings.youtube_max_concurrent_requests), and any failure is captured as
ResourceHealth.DEGRADED rather than propagated as an exception — per the blueprint's
explicit instruction that missing transcripts must not be fatal.
"""

import asyncio
from uuid import UUID

from app.core.config import get_settings
from app.schemas.course_schemas import ResourceHealth, ResourcePayload, SourceType

_youtube_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    """Lazily builds the semaphore using the configured concurrency cap."""
    global _youtube_semaphore
    if _youtube_semaphore is None:
        _youtube_semaphore = asyncio.Semaphore(get_settings().youtube_max_concurrent_requests)
    return _youtube_semaphore


async def fetch_transcript(video_id: str, node_id: UUID) -> ResourcePayload:
    """
    Public entrypoint for agent_hunter.py.

    Inputs:  video_id, node_id.
    Outputs: ResourcePayload — health=OK with raw_text populated on success,
             health=DEGRADED with an empty/partial raw_text on any failure
             (blocked, no captions, rate-limited, etc).
    """
    async with _get_semaphore():
        try:
            # TODO: transcript = YouTubeTranscriptApi.get_transcript(video_id)
            # TODO: raw_text = " ".join(chunk["text"] for chunk in transcript)
            raise NotImplementedError
        except Exception:  # noqa: BLE001 — intentionally broad: never let this be fatal
            return ResourcePayload(
                node_id=node_id,
                source_type=SourceType.YOUTUBE_TRANSCRIPT,
                source_url=f"https://youtube.com/watch?v={video_id}",
                raw_text="",
                health=ResourceHealth.DEGRADED,
            )