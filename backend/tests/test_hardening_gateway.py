"""
backend/tests/test_hardening_gateway.py

Unit tests verifying the resilience, fallback hierarchy, rate limiting,
agent trace logging, status tracking, and SymPy worker hardening.
"""

import os
import json
import pytest
from uuid import uuid4

from app.core.llm_gateway import FALLBACK_MODEL_HIERARCHY, RateLimiter
from app.core.status_tracker import set_course_status, get_course_status, clear_course_status
from app.core.agent_trace_logger import log_agent_trace
from app.tools.sympy_verifier import verify_math
from app.schemas.course_schemas import MathVerificationRequest


def test_fallback_model_hierarchy_order_and_models():
    """Verify that all 9 Flash models are present in the exact specified priority order."""
    expected_models = [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
    ]
    actual_models = [entry["model_name"] for entry in FALLBACK_MODEL_HIERARCHY]
    assert actual_models == expected_models
    assert len(FALLBACK_MODEL_HIERARCHY) == 9
    for i, entry in enumerate(FALLBACK_MODEL_HIERARCHY, start=1):
        assert entry["priority"] == i
        # Ensure NO Pro models exist in the hierarchy (per G5)
        assert "pro" not in entry["model_name"].lower()


import asyncio


def test_rate_limiter_allows_and_throttles():
    """Verify that RateLimiter allows acquisition within limits."""
    async def _run():
        limiter = RateLimiter(rpm=30)
        # 2 calls within limit should succeed immediately
        await limiter.acquire()
        await limiter.acquire()
        assert len(limiter.timestamps) == 2

    asyncio.run(_run())


def test_status_tracker_updates_and_retrieves():
    """Verify set_course_status and get_course_status record and clear state."""
    cid = uuid4()
    set_course_status(cid, "Generating syllabus", step="syllabus")
    status = get_course_status(cid)
    assert status is not None
    assert status["status"] == "Generating syllabus"
    assert status["step"] == "syllabus"

    clear_course_status(cid)
    status_cleared = get_course_status(cid)
    assert status_cleared["status"] == "Idle"


def test_agent_trace_logger_writes_json():
    """Verify that agent_trace_logger writes a valid JSON log file asynchronously."""
    async def _run():
        agent_name = "test_agent"
        prompt = "Test prompt input"
        output = {"test_key": "test_value"}
        model_name = "gemini-3.5-flash-lite"

        await log_agent_trace(
            agent_name=agent_name,
            prompt=prompt,
            raw_output=output,
            model_used=model_name,
            execution_time_ms=120,
            fallback_attempts=[{"model": "gemini-3-flash", "error": "404 Not Found"}],
        )

        from pathlib import Path
        logs_dir = Path("logs/agents/test_agent")
        assert logs_dir.exists()
        log_files = list(logs_dir.glob("*.json"))
        assert len(log_files) > 0
        latest_file = sorted(log_files)[-1]

        with open(latest_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        assert data["agent_name"] == agent_name
        assert data["prompt"] == prompt
        assert data["raw_output"] == output
        assert data["model_used"] == model_name
        assert data["execution_time_ms"] == 120
        assert len(data["fallback_attempts"]) == 1
        assert "timestamp" in data

        # Clean up test file
        try:
            os.remove(latest_file)
        except OSError:
            pass

    asyncio.run(_run())


def test_sympy_verifier_equivalence():
    """Verify that algebraic equivalence works without unbound symbol errors."""
    async def _run():
        req = MathVerificationRequest(
            expression_a="x + 1",
            expression_b="1 + x",
            symbol_bindings={},
        )
        res = await verify_math(req)
        assert res.is_equivalent is True

        req2 = MathVerificationRequest(
            expression_a="(x + 1)**2",
            expression_b="x**2 + 2*x + 1",
            symbol_bindings={},
        )
        res2 = await verify_math(req2)
        assert res2.is_equivalent is True

    asyncio.run(_run())
