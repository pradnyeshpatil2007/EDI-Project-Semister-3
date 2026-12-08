"""
backend/app/core/status_tracker.py

Real-time generation status tracking (Task 4).
Tracks the active pipeline step per course_id across LangGraph nodes.
Exposed via a pollable REST endpoint (GET /api/course/{course_id}/status),
which provides a robust, lightweight mechanism without the overhead,
heartbeat, or proxy buffering complexities of WebSockets/SSE.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

# In-memory store: str(course_id) -> status details
_STATUS_STORE: dict[str, dict[str, Any]] = {}


def set_course_status(
    course_id: UUID | str,
    status: str,
    step: str = "",
    node_id: UUID | str | None = None,
) -> None:
    """Updates the current execution status for course_id."""
    key = str(course_id)
    _STATUS_STORE[key] = {
        "course_id": key,
        "status": status,
        "step": step,
        "node_id": str(node_id) if node_id else None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def get_course_status(course_id: UUID | str) -> dict[str, Any]:
    """Retrieves the current execution status for course_id."""
    key = str(course_id)
    return _STATUS_STORE.get(
        key,
        {
            "course_id": key,
            "status": "Idle",
            "step": "",
            "node_id": None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def clear_course_status(course_id: UUID | str) -> None:
    """Cleans up status entry when course lifecycle concludes."""
    _STATUS_STORE.pop(str(course_id), None)
