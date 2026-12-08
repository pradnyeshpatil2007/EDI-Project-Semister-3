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
import json
import logging
import re
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse
from uuid import UUID

import httpx
from pydantic import BaseModel, Field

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
MAX_VERIFIER_TRANSCRIPT_CHARS = 12_000

_YT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


class YouTubeCandidate(BaseModel):
    video_id: str
    title: str
    channel_name: str = "Unknown Channel"
    duration_seconds: int = 0
    view_count_text: str = ""


class EnrichedYouTubeCandidate(BaseModel):
    video_id: str
    title: str
    channel_name: str
    duration_seconds: int = 0
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    transcript_text: str = ""
    has_transcript: bool = False
    playable_in_embed: bool = True
    key_segments: list[str] = Field(default_factory=list)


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


def _parse_duration_text(duration_str: str) -> int:
    """Parses YouTube lengthText like '12:34' or '1:05:20' into total seconds."""
    if not duration_str:
        return 0
    parts = [p.strip() for p in duration_str.split(":") if p.strip().isdigit()]
    if not parts:
        return 0
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


def _walk_video_renderers(obj: Any, out: list[dict[str, Any]]) -> None:
    """Recursively extracts videoRenderer dicts from ytInitialData."""
    if isinstance(obj, dict):
        if "videoRenderer" in obj and isinstance(obj["videoRenderer"], dict):
            out.append(obj["videoRenderer"])
            return
        for val in obj.values():
            _walk_video_renderers(val, out)
    elif isinstance(obj, list):
        for item in obj:
            _walk_video_renderers(item, out)


def _extract_yt_initial_data(html: str) -> dict[str, Any] | None:
    """Extracts ytInitialData JSON from YouTube search HTML."""
    patterns = [
        r"var\s+ytInitialData\s*=\s*(\{.*?\});\s*</script>",
        r"window\[\"ytInitialData\"\]\s*=\s*(\{.*?\});\s*</script>",
    ]
    for pat in patterns:
        match = re.search(pat, html, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
    return None


def _extract_player_response(html: str) -> dict[str, Any] | None:
    """Extracts ytInitialPlayerResponse JSON from YouTube watch HTML."""
    patterns = [
        r"var\s+ytInitialPlayerResponse\s*=\s*(\{.*?\});\s*(?:var\s|</script>)",
        r"ytInitialPlayerResponse\s*=\s*(\{.*?\});",
    ]
    for pat in patterns:
        match = re.search(pat, html, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
    return None


async def _search_youtube_html(client: httpx.AsyncClient, query: str) -> list[YouTubeCandidate]:
    """Searches YouTube results page directly and parses videoRenderer entries."""
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&hl=en&gl=US"
    try:
        resp = await client.get(url, headers=_YT_HEADERS, timeout=10.0)
        if resp.status_code != 200:
            return []
    except Exception as exc:
        logger.warning("YouTube HTML search failed for %r: %s", query, exc)
        return []

    data = _extract_yt_initial_data(resp.text)
    if not data:
        return []

    renderers: list[dict[str, Any]] = []
    _walk_video_renderers(data, renderers)

    candidates: list[YouTubeCandidate] = []
    for vr in renderers:
        video_id = vr.get("videoId")
        if not video_id or not isinstance(video_id, str):
            continue

        title_runs = vr.get("title", {}).get("runs", [])
        title = "".join(r.get("text", "") for r in title_runs).strip()
        if not title:
            continue

        channel_runs = vr.get("ownerText", {}).get("runs", [])
        channel_name = "".join(r.get("text", "") for r in channel_runs).strip() or "YouTube Creator"

        length_text = vr.get("lengthText", {}).get("simpleText", "")
        duration_seconds = _parse_duration_text(length_text)

        # Skip live streams (no lengthText) and Shorts/ultra-long full-course marathons
        if duration_seconds == 0 or duration_seconds < 75 or duration_seconds > 3600:
            continue

        view_count_text = vr.get("shortViewCountText", {}).get("simpleText", "")
        candidates.append(
            YouTubeCandidate(
                video_id=video_id,
                title=title,
                channel_name=channel_name,
                duration_seconds=duration_seconds,
                view_count_text=view_count_text,
            )
        )
    return candidates


async def _search_youtube_ddg_fallback(query: str) -> list[YouTubeCandidate]:
    """Fallback YouTube candidate discovery via DuckDuckGo + YouTube oEmbed."""
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        return []

    def _ddg_sync() -> list[dict[str, Any]]:
        with DDGS() as ddgs:
            return list(ddgs.text(f"{query[:180].strip()} site:youtube.com/watch", max_results=5))

    try:
        results = await asyncio.to_thread(_ddg_sync)
    except Exception as exc:
        logger.info("DDG YouTube fallback failed for %r: %s", query, exc)
        return []

    candidates: list[YouTubeCandidate] = []
    for item in results:
        href = item.get("href") or item.get("link") or ""
        parsed = urlparse(href)
        v_ids = parse_qs(parsed.query).get("v")
        if not v_ids:
            continue
        vid = v_ids[0]
        title = (item.get("title") or "").replace(" - YouTube", "").strip()
        if vid and title:
            candidates.append(YouTubeCandidate(video_id=vid, title=title, channel_name="YouTube"))
    return candidates


async def search_youtube_candidates(queries: list[str], max_candidates: int = 8) -> list[YouTubeCandidate]:
    """
    Searches YouTube across multiple concept-focused queries and returns deduplicated
    candidate videos suitable for concept-level explanation (75s - 60m).
    """
    seen_ids: set[str] = set()
    collected: list[YouTubeCandidate] = []

    async with httpx.AsyncClient(follow_redirects=True) as client:
        tasks = [_search_youtube_html(client, q) for q in queries if q.strip()]
        results_per_query = await asyncio.gather(*tasks, return_exceptions=True)

    for res in results_per_query:
        if isinstance(res, list):
            for cand in res:
                if cand.video_id not in seen_ids:
                    seen_ids.add(cand.video_id)
                    collected.append(cand)
                    if len(collected) >= max_candidates:
                        return collected

    if not collected and queries:
        fallback_cands = await _search_youtube_ddg_fallback(queries[0])
        for cand in fallback_cands:
            if cand.video_id not in seen_ids:
                seen_ids.add(cand.video_id)
                collected.append(cand)
                if len(collected) >= max_candidates:
                    break

    return collected


def _fetch_timestamped_transcript_sync(video_id: str) -> str:
    """
    Fetches timestamped transcript using youtube-transcript-api, preferring manual
    English captions, falling back to auto-generated English, then any language.
    Samples beginning, middle, and later sections if very long so the verifier sees
    the full conceptual arc of the video.
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
    transcript_obj = None

    try:
        transcript_obj = transcript_list.find_manually_created_transcript(["en", "en-US", "en-GB"])
    except Exception:
        try:
            transcript_obj = transcript_list.find_generated_transcript(["en", "en-US", "en-GB"])
        except Exception:
            try:
                transcript_obj = next(iter(transcript_list))
            except StopIteration:
                return ""

    chunks = transcript_obj.fetch()
    if not chunks:
        return ""

    lines: list[str] = []
    last_marker_sec = -30
    for chunk in chunks:
        text = (chunk.get("text") or "").replace("\n", " ").strip()
        if not text:
            continue
        start_sec = int(chunk.get("start", 0))
        if start_sec - last_marker_sec >= 30:
            mm, ss = divmod(start_sec, 60)
            lines.append(f"[{mm:02d}:{ss:02d}] {text}")
            last_marker_sec = start_sec
        else:
            lines.append(text)

    full_text = " ".join(lines)
    if len(full_text) <= MAX_VERIFIER_TRANSCRIPT_CHARS:
        return full_text

    # Sample beginning (50%), middle (30%), and end (20%) for long videos
    head_len = int(MAX_VERIFIER_TRANSCRIPT_CHARS * 0.50)
    mid_len = int(MAX_VERIFIER_TRANSCRIPT_CHARS * 0.30)
    tail_len = MAX_VERIFIER_TRANSCRIPT_CHARS - head_len - mid_len
    mid_start = max(head_len, (len(full_text) - mid_len) // 2)
    return (
        f"{full_text[:head_len]}\n...[middle excerpt]...\n"
        f"{full_text[mid_start:mid_start + mid_len]}\n...[later excerpt]...\n"
        f"{full_text[-tail_len:]}"
    )


async def enrich_candidate_content(candidate: YouTubeCandidate) -> EnrichedYouTubeCandidate:
    """
    Fetches watch-page embeddability + description + real transcript for one candidate.
    Bounded by _get_semaphore(). Never raises.
    """
    playable_in_embed = True
    description = ""
    keywords: list[str] = []
    duration_seconds = candidate.duration_seconds
    title = candidate.title
    channel_name = candidate.channel_name
    caption_base_url: str | None = None

    async with _get_semaphore():
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                watch_url = f"https://www.youtube.com/watch?v={candidate.video_id}&hl=en"
                resp = await client.get(watch_url, headers=_YT_HEADERS, timeout=10.0)
                if resp.status_code == 200:
                    pr = _extract_player_response(resp.text)
                    if pr:
                        playability = pr.get("playabilityStatus", {})
                        status = playability.get("status", "OK")
                        if status != "OK" or playability.get("playableInEmbed") is False:
                            playable_in_embed = False
                        details = pr.get("videoDetails", {})
                        description = (details.get("shortDescription") or "")[:2000]
                        raw_kw = details.get("keywords") or []
                        if isinstance(raw_kw, list):
                            keywords = [str(k).strip() for k in raw_kw[:15] if str(k).strip()]
                        if not duration_seconds and details.get("lengthSeconds"):
                            duration_seconds = int(details["lengthSeconds"])
                        if details.get("title"):
                            title = details["title"]
                        if details.get("author"):
                            channel_name = details["author"]
                        tracks = (
                            pr.get("captions", {})
                            .get("playerCaptionsTracklistRenderer", {})
                            .get("captionTracks", [])
                        )
                        if isinstance(tracks, list) and tracks:
                            caption_base_url = tracks[0].get("baseUrl")
        except Exception as exc:
            logger.info("Watch metadata fetch failed for %s: %s", candidate.video_id, exc)

        transcript_text = ""
        if playable_in_embed:
            try:
                transcript_text = await asyncio.to_thread(_fetch_timestamped_transcript_sync, candidate.video_id)
            except Exception as exc:
                logger.info("Transcript unavailable via youtube-transcript-api for %s: %s", candidate.video_id, exc)

            # Fast httpx json3 fallback using watch-page captionTrack URL
            if not transcript_text and caption_base_url:
                try:
                    async with httpx.AsyncClient(follow_redirects=True) as client:
                        tr_resp = await client.get(f"{caption_base_url}&fmt=json3", headers=_YT_HEADERS, timeout=8.0)
                        if tr_resp.status_code == 200:
                            jdata = tr_resp.json()
                            segs: list[str] = []
                            for ev in jdata.get("events", []):
                                for seg in ev.get("segs", []):
                                    txt = (seg.get("utf8") or "").replace("\n", " ").strip()
                                    if txt:
                                        segs.append(txt)
                            transcript_text = " ".join(segs)[:MAX_VERIFIER_TRANSCRIPT_CHARS]
                except Exception:
                    pass

    return EnrichedYouTubeCandidate(
        video_id=candidate.video_id,
        title=title,
        channel_name=channel_name,
        duration_seconds=duration_seconds,
        description=description,
        keywords=keywords,
        transcript_text=transcript_text,
        has_transcript=bool(transcript_text.strip()),
        playable_in_embed=playable_in_embed,
    )