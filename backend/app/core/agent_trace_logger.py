"""
backend/app/core/agent_trace_logger.py

Systematic asynchronous trace logger for all agent LLM calls (Task 3).
Hooks directly into llm_gateway.py to automatically record every LLM invocation,
its exact full input/output, execution latency, serving model, and any failed
fallback attempts before success.

Writes JSON files to:
    backend/logs/agents/{agent_name}/{timestamp}.json
using a sortable ISO 8601 timestamp with colons replaced by hyphens.
Runs non-blocking via asyncio.to_thread so logging never delays request handling.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any
from pydantic import BaseModel

logger = logging.getLogger(__name__)

# Root logs directory at backend/logs/agents
LOGS_BASE_DIR = Path(__file__).resolve().parent.parent.parent / "logs" / "agents"

import contextvars

_current_topic_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("_current_topic_var", default=None)


def set_current_topic_context(topic: str | None) -> None:
    """Sets the active topic name for LLM agent trace logging."""
    _current_topic_var.set(topic)


def get_current_topic_context() -> str | None:
    """Gets the active topic name for LLM agent trace logging."""
    return _current_topic_var.get()


def _clean_credentials(text: str) -> str:
    """Safely masks any accidental API key or secret token occurrences."""
    # Defensively ensure keys like AIza... or tvly-... don't leak into agent traces
    import re
    cleaned = re.sub(r"(AIza[0-9A-Za-z-_]{35})", "[REDACTED_API_KEY]", text)
    cleaned = re.sub(r"(AQ\.[0-9A-Za-z-_]{40,})", "[REDACTED_API_KEY]", cleaned)
    cleaned = re.sub(r"(tvly-[0-9A-Za-z-_]+)", "[REDACTED_TAVILY_KEY]", cleaned)
    return cleaned


def _serialize_output(output: Any) -> Any:
    """Converts structured models, Pydantic objects, or raw responses into JSON-serializable structures."""
    if isinstance(output, BaseModel):
        return output.model_dump(mode="json")
    if hasattr(output, "content"):
        return str(output.content)
    if isinstance(output, (dict, list, str, int, float, bool)) or output is None:
        return output
    return str(output)


def _write_trace_log_sync(
    agent_name: str,
    prompt: str,
    raw_output: Any,
    model_used: str,
    execution_time_ms: float,
    fallback_attempts: list[dict[str, Any]],
    timestamp: str,
    filename_ts: str,
) -> None:
    """Synchronous file-writer invoked inside a thread pool."""
    try:
        # Sanitize agent name for safe pathing
        safe_agent_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in agent_name)

        log_payload = {
            "agent_name": agent_name,
            "timestamp": timestamp,
            "model_used": model_used,
            "execution_time_ms": round(execution_time_ms, 2),
            "fallback_attempts": fallback_attempts,
            "prompt": _clean_credentials(prompt),
            "raw_output": _serialize_output(raw_output),
        }
        json_content = json.dumps(log_payload, indent=2, default=str)

        # 1. Always write to default backend/logs/agents/{safe_agent_name}/
        default_dir = LOGS_BASE_DIR / safe_agent_name
        default_dir.mkdir(parents=True, exist_ok=True)
        (default_dir / f"{filename_ts}.json").write_text(json_content, encoding="utf-8")

        # 2. If a topic context is active, ALSO write to backend/logs/{safe_topic}/agents/{safe_agent_name}/
        topic = get_current_topic_context()
        if topic:
            safe_topic = "".join(c if c.isalnum() or c in ("-", "_", " ") else "_" for c in topic).strip()[:50].strip()
            topic_dir = Path(__file__).resolve().parent.parent.parent / "logs" / safe_topic / "agents" / safe_agent_name
            topic_dir.mkdir(parents=True, exist_ok=True)
            (topic_dir / f"{filename_ts}.json").write_text(json_content, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to write agent trace log for %s: %s", agent_name, exc)


async def log_agent_trace(
    agent_name: str,
    prompt: str,
    raw_output: Any,
    model_used: str,
    execution_time_ms: float,
    fallback_attempts: list[dict[str, Any]],
) -> None:
    """
    Public asynchronous entry point for logging agent LLM traces.
    Dispatches file I/O to a background thread to prevent blocking the async event loop.
    """
    now = datetime.now(timezone.utc)
    timestamp_iso = now.isoformat()
    # Sortable filename: 2026-10-01T07-45-00-123456Z
    filename_ts = now.strftime("%Y-%m-%dT%H-%M-%S-%fZ")

    try:
        await asyncio.to_thread(
            _write_trace_log_sync,
            agent_name,
            prompt,
            raw_output,
            model_used,
            execution_time_ms,
            fallback_attempts,
            timestamp_iso,
            filename_ts,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Trace logging task failed asynchronously: %s", exc)
