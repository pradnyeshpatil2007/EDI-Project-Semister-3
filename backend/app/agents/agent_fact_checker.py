"""
backend/app/agents/agent_fact_checker.py

Agent 5 — Fact Checker & Math Verifier, dual mode:
  Mode A: pre-delivery content audit (Step 4.5) — semantic truncation + contradiction check.
  Mode B: thin pass-through to tools/sympy_verifier.py (Step 4.7) — kept as a named
          agent entrypoint so workflow.py's graph diagram matches the blueprint's
          Section 3 diagram exactly (one agent, two graph nodes).
"""

from app.schemas.course_schemas import (
    AuditVerdict,
    ContentAuditResult,
    LessonContent,
    MathVerificationRequest,
    MathVerificationResult,
    ResourcePayload,
)
from app.tools.sympy_verifier import verify_math


async def audit_content(lesson: LessonContent, sources: list[ResourcePayload]) -> ContentAuditResult:
    """
    Mode A. Truncates `sources` via cosine similarity against lesson.markdown_body
    to stay within the Gemini RPM budget (settings.gemini_rpm_limit), then asks the
    LLM to flag/correct any contradiction between the synthesized lesson and the
    truncated source excerpts.

    Inputs:  lesson, sources (raw material Agent 3 was given).
    Outputs: ContentAuditResult — verdict is PASS / CORRECTED / FLAGGED.
    """
    truncated_sources = _truncate_by_similarity(lesson.markdown_body, sources)
    # TODO: prompt Gemini: "does this lesson contradict these sources?" -> corrections list
    similarity_score = _cosine_similarity(lesson.markdown_body, truncated_sources)

    raise NotImplementedError


def _truncate_by_similarity(lesson_text: str, sources: list[ResourcePayload]) -> list[str]:
    """Embeds lesson_text + each source, keeps only the highest-similarity excerpts
    so the audit prompt stays small (RPM budget control)."""
    raise NotImplementedError


def _cosine_similarity(lesson_text: str, truncated_sources: list[str]) -> float:
    raise NotImplementedError


async def audit_math(request: MathVerificationRequest) -> MathVerificationResult:
    """
    Mode B. Deliberately thin — the real sandboxing logic lives in
    tools/sympy_verifier.py so it can be unit-tested and subprocess-isolated
    independent of any agent framework concerns.
    """
    return await verify_math(request)  # NOTE: adjust to sync/async to match verify_math's real signature