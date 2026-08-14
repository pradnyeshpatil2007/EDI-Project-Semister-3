"""
backend/app/agents/agent_quiz.py

Agent 4 — Assessment Generator / Evaluator. Two responsibilities: (1) generate the
hybrid quiz gate with AHDP decoy hint probing, (2) grade submissions, deferring any
math-equivalence checks to Agent 5 Mode B via tools/sympy_verifier.py.
"""

import random
from uuid import UUID

from app.core.config import get_settings
from app.schemas.course_schemas import (
    HintKind,
    HintTier,
    LessonContent,
    MathVerificationRequest,
    NodeStatus,
    QuizPackage,
    QuizResult,
    QuizSubmission,
)
from app.tools.sympy_verifier import verify_math


async def generate_quiz(lesson: LessonContent) -> QuizPackage:
    """
    Inputs:  lesson (the just-audited LessonContent for this node).
    Outputs: QuizPackage with exactly 3 MCQs + 1 subjective question, hints built
             with a ~70/30 real/decoy split per settings.ahdp_decoy_ratio.
    """
    settings = get_settings()
    # TODO: prompt Gemini for 3 MCQs + 1 subjective question grounded in lesson.markdown_body
    hints = _build_ahdp_hints(decoy_ratio=settings.ahdp_decoy_ratio)
    raise NotImplementedError


def _build_ahdp_hints(decoy_ratio: float, count: int = 4) -> list[HintTier]:
    """Builds a progressive hint ladder where roughly `decoy_ratio` of tiers are
    HintKind.DECOY, randomly interleaved so position doesn't leak which is which."""
    # TODO: for i in range(count): kind = DECOY if random.random() < decoy_ratio else REAL
    raise NotImplementedError


async def grade_submission(package: QuizPackage, submission: QuizSubmission) -> QuizResult:
    """
    Inputs:  the original QuizPackage (for answer keys) + the student's QuizSubmission.
    Outputs: QuizResult with score_percent + passed, BEFORE state_manager branching
             (this function does not mutate NodeStatus itself — it only reports the
             score; state_manager.apply_quiz_result() owns the transition).
    """
    mcq_score = _grade_mcqs(package, submission)
    subjective_score = await _grade_subjective(package.subjective, submission.subjective_answer_text)

    score_percent = _weighted_total(mcq_score, subjective_score)
    settings = get_settings()
    return QuizResult(
        quiz_id=package.quiz_id,
        node_id=package.node_id,
        score_percent=score_percent,
        passed=score_percent >= settings.quiz_pass_threshold_percent,
        resulting_node_status=NodeStatus.ASSESSMENT,  # placeholder; state_manager overwrites
    )


def _grade_mcqs(package: QuizPackage, submission: QuizSubmission) -> float:
    """Straightforward index comparison against MCQQuestion.correct_option_index."""
    raise NotImplementedError


async def _grade_subjective(question, answer_text: str) -> float:
    """
    If question.expected_expression is set, extracts the student's final expression
    from answer_text and calls tools/sympy_verifier.verify_math(); otherwise falls
    back to an LLM rubric-based grading pass.
    """
    raise NotImplementedError


def _weighted_total(mcq_score: float, subjective_score: float) -> float:
    """TODO: decide the MCQ vs subjective weighting (e.g. 60/40) and combine."""
    raise NotImplementedError