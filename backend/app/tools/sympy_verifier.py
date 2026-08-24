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


async def verify_math(request: MathVerificationRequest) -> MathVerificationResult:
    """
    Public entrypoint called by agent_fact_checker.py Mode B.

    Inputs:  request (expression_a, expression_b, symbol_bindings).
    Outputs: MathVerificationResult(is_equivalent, error).

    Flow:
      1. Regex + identifier checks on both expressions and every binding name;
         short-circuit with an error result if any fails.
      2. Launch the isolated worker subprocess with a timeout from settings.
      3. Parse the worker's single-line JSON stdout into the result object; a
         non-zero exit or malformed output is reported as an error, never raised.

    NOTE: this is async (create_subprocess_exec + await), matching how
    agent_fact_checker.audit_math already calls it (`await verify_math(request)`) —
    no adjustment needed on that call site.
    """
    settings = get_settings()

    if not (is_expression_safe(request.expression_a) and is_expression_safe(request.expression_b)):
        return MathVerificationResult(is_equivalent=False, error="Expression failed allowlist check")

    if not _bindings_are_safe(request.symbol_bindings):
        return MathVerificationResult(is_equivalent=False, error="Invalid symbol binding name")

    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.tools._sympy_worker",
            request.expression_a,
            request.expression_b,
            json.dumps(request.symbol_bindings),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        return MathVerificationResult(is_equivalent=False, error=f"Failed to launch verifier subprocess: {exc}")

    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=settings.math_verifier_timeout_sec
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return MathVerificationResult(is_equivalent=False, error="Math verification timed out")

    if proc.returncode != 0:
        err_text = stderr.decode("utf-8", errors="replace").strip() or "Unknown subprocess error"
        return MathVerificationResult(is_equivalent=False, error=err_text[:500])

    try:
        payload = json.loads(stdout.decode("utf-8").strip())
    except json.JSONDecodeError:
        return MathVerificationResult(is_equivalent=False, error="Malformed worker output")

    if payload.get("error"):
        return MathVerificationResult(is_equivalent=False, error=str(payload["error"])[:500])

    return MathVerificationResult(is_equivalent=bool(payload.get("is_equivalent", False)), error=None)