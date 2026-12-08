"""
backend/app/core/llm_gateway.py

Defensive LLM Gateway & Fallback Routing (Task 2).
Single centralized gateway for all agent LLM calls across the swarm.
Enforces:
  - Guardrail G5: Free-tier Flash-class models ONLY (never any Pro model).
  - Exponential backoff per model retry via tenacity.
  - Transparent fallback across the 9-tier priority hierarchy.
  - Enforced sliding-window RPM rate-limiting throttle to prevent 429 errors.
  - Systematic asynchronous agent trace logging via agent_trace_logger.py.
  - Strict preservation of live API calls (Guardrail G2).
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
import time
from typing import Any, Optional, TypeVar

from pydantic import BaseModel
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.core.agent_trace_logger import log_agent_trace
from app.core.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# ======================================================================================
# LLM GUARDRAIL FALLBACK HIERARCHY (TASK 2.4 / 2.6)
# Free-tier Flash-class models only. Pro models are strictly prohibited (G5).
# ======================================================================================
FALLBACK_MODEL_HIERARCHY: list[dict[str, Any]] = [
    {
        "priority": 1,
        "model_name": "gemini-3.5-flash-lite",
        "rpm_limit": 15,
        "rpd_limit": 500,
        "notes": "High daily limit; primary fast model.",
    },
    {
        "priority": 2,
        "model_name": "gemini-3.1-flash-lite",
        "rpm_limit": 15,
        "rpd_limit": 500,
        "notes": "Strong backup with identical high limits.",
    },
    {
        "priority": 3,
        "model_name": "gemini-flash-lite-latest",
        "rpm_limit": 15,
        "rpd_limit": 500,
        "notes": "Always-available dynamic alias for latest lite model.",
    },
    {
        "priority": 4,
        "model_name": "gemini-3.8-flash",
        "rpm_limit": 5,
        "rpd_limit": 20,
        "notes": "Very capable tier-4 fallback.",
    },
    {
        "priority": 5,
        "model_name": "gemini-3.7-flash",
        "rpm_limit": 5,
        "rpd_limit": 20,
        "notes": "Very capable tier-5 fallback.",
    },
    {
        "priority": 6,
        "model_name": "gemini-3.6-flash",
        "rpm_limit": 5,
        "rpd_limit": 20,
        "notes": "Very capable tier-6 fallback.",
    },
    {
        "priority": 7,
        "model_name": "gemini-3.5-flash",
        "rpm_limit": 5,
        "rpd_limit": 20,
        "notes": "Very capable tier-7 fallback.",
    },
    {
        "priority": 8,
        "model_name": "gemini-3-flash-preview",
        "rpm_limit": 5,
        "rpd_limit": 20,
        "notes": "Valid v1beta preview endpoint for Gemini 3 Flash.",
    },
    {
        "priority": 9,
        "model_name": "gemini-flash-latest",
        "rpm_limit": 5,
        "rpd_limit": 20,
        "notes": "Always-available dynamic alias for latest Flash model.",
    },
]


class AllModelsExhaustedError(RuntimeError):
    """Raised when every model in FALLBACK_MODEL_HIERARCHY fails. Never swallowed."""
    pass


class RateLimiter:
    """
    Sliding-window RPM limiter (Task 2.5) to stagger concurrent agent calls.
    Ensures parallel-fanout calls never burst past Google AI Studio rate limits.
    """
    def __init__(self, rpm: int = 15):
        self.rpm = max(1, rpm)
        self.interval = 60.0 / self.rpm
        self.timestamps: deque[float] = deque()
        self._lock = asyncio.Lock()

    def update_rpm(self, rpm: int) -> None:
        self.rpm = max(1, rpm)
        self.interval = 60.0 / self.rpm

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            # Evict timestamps older than 60 seconds
            while self.timestamps and now - self.timestamps[0] > 60.0:
                self.timestamps.popleft()

            # If at capacity, wait for the oldest request to age out
            if len(self.timestamps) >= self.rpm:
                sleep_needed = 60.0 - (now - self.timestamps[0]) + 0.05
                if sleep_needed > 0:
                    logger.debug("RateLimiter throttling: sleeping for %.2fs", sleep_needed)
                    await asyncio.sleep(sleep_needed)
                now = time.monotonic()
                while self.timestamps and now - self.timestamps[0] > 60.0:
                    self.timestamps.popleft()

            self.timestamps.append(time.monotonic())


# Global singleton rate limiter initialized with settings
_rate_limiter = RateLimiter(rpm=get_settings().gemini_rpm_limit)


def _is_connection_or_dns_error(exc: Exception) -> bool:
    """Detects host-level DNS failures, socket resets, and connector errors."""
    import socket
    if isinstance(exc, (socket.gaierror, TimeoutError, ConnectionResetError, ConnectionRefusedError)):
        return True
    msg = str(exc).lower()
    indicators = [
        "cannot connect to host",
        "getaddrinfo failed",
        "name resolution",
        "clientconnectorerror",
        "network is unreachable",
        "connection refused",
        "connection reset",
        "remotedisconnected",
        "winerror 10054",
        "winerror 10060",
        "winerror 64",
    ]
    return any(ind in msg for ind in indicators)


def _is_transient_or_rate_limit_error(exc: Exception) -> bool:
    """
    Task 2.2: Catches HTTP 503, HTTP 429, timeouts, DNS/socket glitches, and ResourceExhausted errors.
    """
    if _is_connection_or_dns_error(exc):
        return True

    msg = str(exc).lower()
    transient_indicators = [
        "429",
        "resourceexhausted",
        "rate limit",
        "quota exceeded",
        "503",
        "unavailable",
        "service unavailable",
        "timeout",
        "timed out",
        "deadline exceeded",
        "connection error",
        "connection reset",
    ]
    return any(indicator in msg for indicator in transient_indicators)


def _is_model_not_found_error(exc: Exception) -> bool:
    """Task 2.4: Detects model not found / unsupported / deprecated errors."""
    msg = str(exc).lower()
    return "not found" in msg or "404" in msg or "no longer available" in msg or "unsupported" in msg


def _prepare_tool_schema(response_schema: type[T]) -> dict[str, Any] | type[T]:
    """
    Adapts a Pydantic v2 model class to a tool declaration dictionary
    compatible with langchain_google_genai's with_structured_output.
    Langchain-google-genai internally expects Pydantic v1 schemas or raw dicts;
    passing Pydantic v2 models directly causes schema generation failures on nested models.
    """
    if isinstance(response_schema, type) and issubclass(response_schema, BaseModel):
        from langchain_core.utils.json_schema import dereference_refs

        raw_schema = response_schema.model_json_schema()
        deref_schema = dereference_refs(raw_schema)
        # GenAI function declarations do not support top-level $defs
        deref_schema.pop("$defs", None)
        return {
            "name": response_schema.__name__.lstrip("_"),
            "description": response_schema.__doc__ or "Structured response schema",
            "parameters": deref_schema,
        }
    return response_schema


async def _invoke_model_with_retry(
    model_name: str,
    prompt: str,
    response_schema: type[T],
    temperature: float,
    api_key: str,
    image_base64: Optional[str] = None,
) -> T:
    """
    Invokes ChatGoogleGenerativeAI with exponential backoff on transient errors (tenacity).
    Supports multimodal text + base64 image input without mutating or simplifying the prompt.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_core.messages import HumanMessage

    llm = ChatGoogleGenerativeAI(
        model=model_name,
        google_api_key=api_key,
        temperature=temperature,
    )
    try:
        # Prefer direct Pydantic model passing which leverages native Gemini JSON Schema output
        structured_llm = llm.with_structured_output(response_schema)
    except Exception as schema_err:
        logger.debug("Direct Pydantic schema failed, falling back to tool schema: %s", schema_err)
        target_schema = _prepare_tool_schema(response_schema)
        structured_llm = llm.with_structured_output(target_schema)

    if image_base64:
        image_url = image_base64 if image_base64.startswith("data:") else f"data:image/jpeg;base64,{image_base64}"
        input_payload: Any = [
            HumanMessage(
                content=[
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ]
            )
        ]
    else:
        input_payload = prompt

    # 3 attempts with exponential backoff: 1s, 2s, 4s
    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1.0, min=1.0, max=6.0),
        retry=retry_if_exception(_is_transient_or_rate_limit_error),
        reraise=True,
    ):
        with attempt:
            # Enforce sliding-window rate limit before physical network call
            await _rate_limiter.acquire()
            raw_result = await structured_llm.ainvoke(input_payload)

            # Unpack tool call arguments if returned as a tool-call dict or list
            if isinstance(raw_result, list) and len(raw_result) > 0:
                first = raw_result[0]
                if isinstance(first, dict) and "args" in first:
                    raw_result = first["args"]
                elif hasattr(first, "args"):
                    raw_result = getattr(first, "args")
                # Do NOT discard the list if first has no "args". The result is already
                # a list of data models/payloads (e.g. nodes, modules, or questions).
            elif isinstance(raw_result, dict) and "args" in raw_result and isinstance(raw_result["args"], dict):
                raw_result = raw_result["args"]
            elif hasattr(raw_result, "tool_calls") and raw_result.tool_calls:
                first_call = raw_result.tool_calls[0]
                raw_result = first_call.get("args") if isinstance(first_call, dict) else getattr(first_call, "args", raw_result)

            if isinstance(raw_result, str):
                import json
                cleaned = raw_result.strip()
                if cleaned.startswith("```"):
                    lines = cleaned.splitlines()
                    cleaned = "\n".join(lines[1:-1] if lines[-1].startswith("```") else lines[1:])
                try:
                    raw_result = json.loads(cleaned)
                except Exception:
                    pass

            if not isinstance(raw_result, response_schema):
                try:
                    raw_result = response_schema.model_validate(raw_result)
                except Exception:
                    # Defensive fallback: if response_schema is expecting a single object but raw_result is a list of 1 object
                    if isinstance(raw_result, list) and len(raw_result) > 0:
                        raw_result = response_schema.model_validate(raw_result[0])
                    else:
                        raise
            return raw_result

    raise RuntimeError(f"Retry loop exhausted for model {model_name}")


async def execute_structured_call(
    agent_name: str,
    prompt: str,
    response_schema: type[T],
    temperature: float = 0.4,
    image_base64: Optional[str] = None,
) -> T:
    """
    Central gateway entrypoint for all agents (Task 2.1).
    Attempts models in FALLBACK_MODEL_HIERARCHY in strict priority order.
    On failure, logs trace and continues to the next model. Supports optional image_base64.
    """
    settings = get_settings()
    api_key = settings.gemini_api_key
    if not api_key:
        raise ValueError("GEMINI_API_KEY environment variable is not configured")

    start_time = time.perf_counter()
    fallback_attempts: list[dict[str, Any]] = []

    for entry in FALLBACK_MODEL_HIERARCHY:
        model_name = entry["model_name"]
        _rate_limiter.update_rpm(entry.get("rpm_limit", 15))

        try:
            result = await _invoke_model_with_retry(
                model_name=model_name,
                prompt=prompt,
                response_schema=response_schema,
                temperature=temperature,
                api_key=api_key,
                image_base64=image_base64,
            )

            execution_time_ms = (time.perf_counter() - start_time) * 1000.0

            # Log trace asynchronously (Task 3)
            await log_agent_trace(
                agent_name=agent_name,
                prompt=prompt,
                raw_output=result,
                model_used=model_name,
                execution_time_ms=execution_time_ms,
                fallback_attempts=fallback_attempts,
            )

            return result

        except Exception as exc:
            now_iso = datetime.now(timezone.utc).isoformat()
            err_msg = str(exc)

            if _is_model_not_found_error(exc):
                # Task 2.4: Surface not-found/deprecated models clearly without silently dropping
                logger.warning(
                    "Fallback model '%s' (Priority %d) is not available on this API key: %s",
                    model_name,
                    entry["priority"],
                    err_msg,
                )
            else:
                logger.warning(
                    "Call to model '%s' (Priority %d) failed for agent '%s': %s",
                    model_name,
                    entry["priority"],
                    agent_name,
                    err_msg,
                )

            fallback_attempts.append({
                "priority": entry["priority"],
                "model": model_name,
                "error": err_msg,
                "timestamp": now_iso,
            })

            # If the failure was a host-level network or DNS connection error,
            # briefly pause before trying the next model so we don't instantly
            # exhaust all fallback models in a single burst during a transient network blip.
            if _is_connection_or_dns_error(exc):
                logger.info("Host connection/DNS glitch detected; pausing 2.0s before fallback model...")
                await asyncio.sleep(2.0)

    # If all models in the fallback hierarchy failed, log the failure and raise
    total_time_ms = (time.perf_counter() - start_time) * 1000.0
    await log_agent_trace(
        agent_name=agent_name,
        prompt=prompt,
        raw_output={"error": "All fallback models exhausted"},
        model_used="none",
        execution_time_ms=total_time_ms,
        fallback_attempts=fallback_attempts,
    )

    error_summary = "\n".join(f"- P{a['priority']} {a['model']}: {a['error']}" for a in fallback_attempts)
    raise AllModelsExhaustedError(
        f"All {len(FALLBACK_MODEL_HIERARCHY)} free-tier Flash models in the fallback hierarchy failed:\n{error_summary}"
    )
