"""
backend/app/tools/sympy_verifier.py

Sandboxed symbolic math verifier. Two layers of defense before anything reaches
sympy: (1) EXPR_ALLOWLIST regex rejects any token outside a safe whitelist, (2) the
actual parse+compare runs in a genuinely separate OS process
(app/tools/_sympy_worker.py, invoked via `python -m`) with a hard timeout, so a
pathological expression can't hang, leak memory into, or crash the main API process
— killing the subprocess on timeout leaves the parent event loop completely
unaffected.
"""

import asyncio
import json
import re
import subprocess
import sys

from app.core.config import get_settings
from app.schemas.course_schemas import MathVerificationRequest, MathVerificationResult

# Only digits, basic operators, parens, whitespace, and single/double-letter symbols.
# Reject anything else (no dunder access, no function calls beyond a fixed set).
EXPR_ALLOWLIST = re.compile(r"^[0-9a-zA-Z\s\+\-\*\/\^\(\)\.\,\_]+$")

# Belt-and-suspenders length cap — the character allowlist alone doesn't bound size,
# and an absurdly long expression is itself a resource-exhaustion vector even before
# it reaches the sandboxed subprocess.
MAX_EXPR_LENGTH = 500

_SYMBOL_NAME_RE = re.compile(r"^[a-zA-Z_]\w*$")


def is_expression_safe(expr: str) -> bool:
    """Regex + length gate — must pass before the expression ever reaches a subprocess."""
    stripped = expr.strip()
    if not stripped or len(stripped) > MAX_EXPR_LENGTH:
        return False
    return bool(EXPR_ALLOWLIST.fullmatch(stripped))


def _bindings_are_safe(symbol_bindings: dict[str, float]) -> bool:
    """
    Symbol binding keys get passed to the worker as JSON and used as sympy symbol
    names — they bypass EXPR_ALLOWLIST entirely, so they need their own identifier
    check (ordinary Python-style identifier: no operators, no whitespace, no
    dunders-via-punctuation).
    """
    return all(_SYMBOL_NAME_RE.fullmatch(key) is not None for key in symbol_bindings)


def _run_worker_sync(cmd: list[str], timeout: float) -> tuple[int, str, str]:
    """
    Synchronous OS subprocess runner executed in a background worker thread via
    asyncio.to_thread. This completely avoids asyncio's _make_subprocess_transport,
    which is not implemented on Windows under SelectorEventLoop (Python 3.13 / Uvicorn).
    """
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return res.returncode, res.stdout, res.stderr


async def verify_math(request: MathVerificationRequest) -> MathVerificationResult:
    """
    Public entrypoint called by agent_fact_checker.py Mode B and agent_quiz.py.

    Inputs:  request (expression_a, expression_b, symbol_bindings).
    Outputs: MathVerificationResult(is_equivalent, error).

    Flow:
      1. Regex + identifier checks on both expressions and every binding name;
         short-circuit with an error result if any fails.
      2. Launch the isolated worker subprocess in a thread with a timeout from settings.
      3. Parse the worker's single-line JSON stdout into the result object; a
         non-zero exit or malformed output is reported as an error, never raised.
    """
    settings = get_settings()

    if not (is_expression_safe(request.expression_a) and is_expression_safe(request.expression_b)):
        return MathVerificationResult(is_equivalent=False, error="Expression failed allowlist check")

    if not _bindings_are_safe(request.symbol_bindings):
        return MathVerificationResult(is_equivalent=False, error="Invalid symbol binding name")

    cmd = [
        sys.executable,
        "-m",
        "app.tools._sympy_worker",
        request.expression_a,
        request.expression_b,
        json.dumps(request.symbol_bindings),
    ]

    try:
        try:
            import anyio
            returncode, stdout, stderr = await anyio.to_thread.run_sync(
                _run_worker_sync, cmd, float(settings.math_verifier_timeout_sec)
            )
        except ImportError:
            returncode, stdout, stderr = await asyncio.to_thread(
                _run_worker_sync, cmd, float(settings.math_verifier_timeout_sec)
            )
    except subprocess.TimeoutExpired:
        return MathVerificationResult(is_equivalent=False, error="Math verification timed out")
    except OSError as exc:
        return MathVerificationResult(is_equivalent=False, error=f"Failed to launch verifier subprocess: {exc}")

    if returncode != 0:
        err_text = stderr.strip() or "Unknown subprocess error"
        return MathVerificationResult(is_equivalent=False, error=err_text[:500])

    try:
        payload = json.loads(stdout.strip())
    except json.JSONDecodeError:
        return MathVerificationResult(is_equivalent=False, error="Malformed worker output")

    if payload.get("error"):
        return MathVerificationResult(is_equivalent=False, error=str(payload["error"])[:500])

    return MathVerificationResult(is_equivalent=bool(payload.get("is_equivalent", False)), error=None)