"""
backend/app/tools/web_search_tool.py

Tiered, SSRF-filtered web search used by agent_hunter.py. Falls through
Tavily -> DuckDuckGo (semaphore capped at 1) -> local NCERT corpus, per Step 4.3.
"""

import asyncio
import ipaddress
import socket
from uuid import UUID

from app.core.config import get_settings
from app.schemas.course_schemas import ResourceHealth, ResourcePayload, SourceType, SSRFCheckResult

_duckduckgo_semaphore = asyncio.Semaphore(1)


def check_ssrf_safe(url: str) -> SSRFCheckResult:
    """
    Resolves the URL's host and checks it against settings.ssrf_blocked_cidrs
    (169.254.0.0/16 link-local, 127.0.0.0/8 loopback) before any fetch is attempted.
    """
    settings = get_settings()
    # TODO: hostname = urlparse(url).hostname; ip = socket.gethostbyname(hostname)
    # TODO: for cidr in settings.ssrf_blocked_cidrs: if ip in ipaddress.ip_network(cidr): blocked
    raise NotImplementedError


async def fetch_via_tavily(query: str, node_id: UUID) -> ResourcePayload | None:
    """Tier 1 of the cascade. Returns None (not an exception) on a clean miss,
    so the caller can fall through to the next tier."""
    # TODO: call Tavily API, run check_ssrf_safe on each result URL, wrap first hit
    raise NotImplementedError


async def fetch_via_duckduckgo(query: str, node_id: UUID) -> ResourcePayload | None:
    """Tier 2. Rate-limited via _duckduckgo_semaphore (max 1 concurrent per Step 4.3)."""
    async with _duckduckgo_semaphore:
        # TODO: duckduckgo_search call, SSRF check, wrap result
        raise NotImplementedError


def fetch_from_ncert_local(query: str, node_id: UUID) -> ResourcePayload:
    """Tier 3, guaranteed fallback — local pre-indexed NCERT textbook corpus.
    Never fails; this is the floor of the cascade."""
    # TODO: keyword/embedding search against the local corpus index
    raise NotImplementedError


async def hunt_resource(query: str, node_id: UUID) -> ResourcePayload:
    """
    Public entrypoint for agent_hunter.py. Runs the full Tavily -> DuckDuckGo ->
    NCERT cascade and returns the first successful hit, marking health appropriately.
    """
    for fetcher in (fetch_via_tavily, fetch_via_duckduckgo):
        # TODO: result = await fetcher(query, node_id); if result: return result
        pass
    return fetch_from_ncert_local(query, node_id)