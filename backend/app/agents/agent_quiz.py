"""
backend/app/agents/agent_quiz.py

Agent 4 — Assessment Generator / Evaluator. Two responsibilities: (1) generate the
hybrid quiz gate with AHDP decoy hint probing, (2) grade submissions, deferring any
math-equivalence checks to Agent 5 Mode B via tools/sympy_verifier.py — the LLM is
never used to grade a math-bearing subjective answer, only to grade a non-math one
via rubric.

AHDP hint design: each of the 4 hint tiers is generated as a REAL/DECOY *pair* by
the LLM (_LLMHintPair), not as a single text that gets relabeled after the fact.
This matters for the probe's validity — a decoy has to be a plausible, genuinely
well-formed hint that just doesn't actually advance the student toward the answer,
not an obviously-fake placeholder. _build_ahdp_hints then independently rolls which
half of each pair (real or decoy) actually gets used for that tier, per
settings.ahdp_decoy_ratio, so tier position never correlates with kind.

LLM output uses dedicated, minimal Pydantic schemas (_LLMMCQQuestion /
_LLMSubjectiveQuestion / _LLMHintPair / _LLMQuizResponse / _LLMSubjectiveGrade) —
same reasoning as the other agents: server-generated fields (question_id, etc.)
and internal-only concerns (HintKind assignment) are never left to the model.
"""

import logging
import random
import re
from uuid import UUID as UUID

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.schemas.course_schemas import (
    HintKind,
    HintTier,
    LessonContent,
    MathVerificationRequest,
    MCQQuestion,
    NodeStatus,
    QuizPackage,
    QuizResult,
    QuizSubmission,
    SubjectiveQuestion,
)
from app.tools.sympy_verifier import is_expression_safe, verify_math

logger = logging.getLogger(__name__)

# Ceiling on how much of the lesson body gets included in the quiz-generation
# prompt — mirrors the same truncation reasoning used in agent_personalizer.py and
# youtube_tool.py; a lesson's full markdown (with embedded visual code blocks
# already stripped out, since only prose should ground quiz questions) shouldn't
# need more than this to generate 3 MCQs + 1 subjective question.
MAX_LESSON_CHARS_FOR_QUIZ_PROMPT = 8_000

# Weighting for the final score: 3 MCQs collectively check breadth of recall/
# understanding across the lesson, while the single subjective question checks
# depth on one specific reasoning chain. MCQ is weighted slightly higher since it
# samples more of the lesson's surface area (3 independent checks vs. 1).
MCQ_WEIGHT = 0.6
SUBJECTIVE_WEIGHT = 0.4

AHDP_HINT_COUNT = 4


# ----------------------------------------------------------------------------------
# LLM-facing schemas (internal only — never exposed outside this module)
# ----------------------------------------------------------------------------------

class _LLMMCQQuestion(BaseModel):
    """One MCQ as proposed by the LLM, before MCQQuestion wrapping."""
    prompt: str = Field(..., min_length=1)
    options: list[str] = Field(..., min_length=2, max_length=6)
    correct_option_index: int = Field(..., ge=0)


class _LLMSubjectiveQuestion(BaseModel):
    """
    The subjective question as proposed by the LLM. expected_expression is left
    unset (None) by the model unless the question has a single, symbolically
    verifiable final answer (e.g. "derive the quadratic formula") — for open-ended
    conceptual questions it stays None and grading falls back to LLM rubric scoring.
    """
    prompt: str = Field(..., min_length=1)
    expected_expression: str | None = Field(default=None)


class _LLMHintPair(BaseModel):
    """
    One tier's worth of hint content: a genuine scaffolding hint AND a plausible
    decoy, generated together so both are equally well-formed. Which one actually
    gets shown for this tier is decided afterward by _build_ahdp_hints, not by
    the model.
    """
    real_text: str = Field(..., min_length=1, description="A genuine hint that meaningfully advances the student toward the answer")
    decoy_text: str = Field(..., min_length=1, description="A plausible-sounding hint, same length/tone as real_text, that does NOT meaningfully advance the student")


class _LLMQuizResponse(BaseModel):
    """Top-level structured-output contract for a full quiz generation call."""
    mcqs: list[_LLMMCQQuestion] = Field(..., min_length=3, max_length=3)
    subjective: _LLMSubjectiveQuestion
    hint_pairs: list[_LLMHintPair] = Field(..., min_length=AHDP_HINT_COUNT, max_length=AHDP_HINT_COUNT)


class _LLMSubjectiveGrade(BaseModel):
    """Rubric-based grading output for a non-math subjective answer."""
    score_percent: float = Field(..., ge=0.0, le=100.0)
    rationale: str = Field(..., min_length=1)


# ----------------------------------------------------------------------------------
# Public entrypoints
# ----------------------------------------------------------------------------------

async def generate_quiz(lesson: LessonContent) -> QuizPackage:
    """
    Inputs:  lesson (the just-audited LessonContent for this node).
    Outputs: QuizPackage with exactly 3 MCQs + 1 subjective question, hints built
             with a ~70/30 real/decoy split per settings.ahdp_decoy_ratio.
    """
    settings = get_settings()

    llm_response = await _call_gemini_structured(
        prompt=_build_quiz_generation_prompt(lesson),
        response_schema=_LLMQuizResponse,
    )

    if len(llm_response.mcqs) != 3:
        raise ValueError(f"Gemini returned {len(llm_response.mcqs)} MCQs, expected exactly 3")

    mcqs = [
        MCQQuestion(prompt=m.prompt, options=m.options, correct_option_index=m.correct_option_index)
        for m in llm_response.mcqs
    ]

    hints = _build_ahdp_hints(llm_response.hint_pairs, decoy_ratio=settings.ahdp_decoy_ratio)

    subjective = SubjectiveQuestion(
        prompt=llm_response.subjective.prompt,
        expected_expression=llm_response.subjective.expected_expression or None,
        hints=hints,
    )

    return QuizPackage(node_id=lesson.node_id, mcqs=mcqs, subjective=subjective)


def _build_ahdp_hints(hint_pairs: list[_LLMHintPair], decoy_ratio: float, count: int = AHDP_HINT_COUNT) -> list[HintTier]:
    """
    Builds a progressive hint ladder where roughly `decoy_ratio` of tiers are
    HintKind.DECOY, randomly interleaved so position doesn't leak which is which.
    Each tier's kind is rolled independently — decoy_ratio governs the expected
    proportion, not a guaranteed exact count.
    """
    hints: list[HintTier] = []
    for tier_index, pair in enumerate(hint_pairs[:count]):
        kind = HintKind.DECOY if random.random() < decoy_ratio else HintKind.REAL
        text = pair.decoy_text if kind == HintKind.DECOY else pair.real_text
        hints.append(HintTier(tier_index=tier_index, text=text, kind=kind))

    return hints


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
    """Straightforward index comparison against MCQQuestion.correct_option_index.
    An MCQ the student didn't answer at all (missing from mcq_answers) counts as
    incorrect rather than raising, since a partial submission is still a valid
    (if lower-scoring) attempt."""
    if not package.mcqs:
        return 0.0

    correct_count = sum(
        1
        for mcq in package.mcqs
        if submission.mcq_answers.get(mcq.question_id) == mcq.correct_option_index
    )
    return (correct_count / len(package.mcqs)) * 100.0


async def _grade_subjective(question: SubjectiveQuestion, answer_text: str) -> float:
    """
    If question.expected_expression is set, extracts the student's final expression
    from answer_text and calls tools/sympy_verifier.verify_math(); otherwise falls
    back to an LLM rubric-based grading pass. The LLM is never used to judge
    mathematical correctness directly — only to grade non-math, open-ended answers.
    """
    if question.expected_expression:
        extracted = _extract_final_expression(answer_text)
        if extracted is None:
            logger.info("No verifiable expression found in subjective answer text")
            return 0.0

        result = await verify_math(
            MathVerificationRequest(
                expression_a=extracted,
                expression_b=question.expected_expression,
                symbol_bindings={},
            )
        )
        if result.error:
            logger.info("Math verification error grading subjective answer: %s", result.error)
        return 100.0 if result.is_equivalent else 0.0

    llm_grade = await _call_gemini_structured(
        prompt=_build_subjective_grading_prompt(question.prompt, answer_text),
        response_schema=_LLMSubjectiveGrade,
    )
    return max(0.0, min(100.0, llm_grade.score_percent))


def _weighted_total(mcq_score: float, subjective_score: float) -> float:
    """Combines the two component scores at a fixed 60/40 MCQ/subjective weighting
    (see module-level MCQ_WEIGHT / SUBJECTIVE_WEIGHT constants and their rationale)."""
    return (mcq_score * MCQ_WEIGHT) + (subjective_score * SUBJECTIVE_WEIGHT)


# ----------------------------------------------------------------------------------
# Math answer extraction
# ----------------------------------------------------------------------------------

# Matches "... = <candidate expression>" so the LAST such match in free-form
# reasoning text is treated as the student's final stated answer (students
# typically write out steps and state the answer last, often after a final "=").
_FINAL_EXPR_AFTER_EQUALS_RE = re.compile(r"=\s*([0-9a-zA-Z\s\+\-\*/\^\(\)\.\,_]+)")

# Anything NOT in sympy_verifier.EXPR_ALLOWLIST's character set — used to build a
# last-resort fallback candidate if no "= ..." pattern is found at all.
_NON_MATH_CHARS_RE = re.compile(r"[^0-9a-zA-Z\s\+\-\*/\^\(\)\.\,_]")


def _extract_final_expression(answer_text: str) -> str | None:
    """
    Pulls a sympy_verifier-safe expression out of a student's free-form written
    answer. Strategy, in order:
      1. Find every "= <expr>" occurrence and try the LAST one first (most likely
         to be the final stated answer, not an intermediate step) — falls back to
         earlier matches if the last one doesn't pass the allowlist.
      2. If no "=" pattern matches at all, strip every character outside the
         EXPR_ALLOWLIST set from the whole answer and try that as a last resort
         (covers a student who just wrote a bare expression with no "=").
    Returns None if nothing safe/non-empty can be recovered — the caller then
    scores the subjective answer as 0 rather than guessing.
    """
    candidates = _FINAL_EXPR_AFTER_EQUALS_RE.findall(answer_text)
    for candidate in reversed(candidates):
        cleaned = candidate.strip().rstrip(".")
        if cleaned and is_expression_safe(cleaned):
            return cleaned

    fallback = _NON_MATH_CHARS_RE.sub(" ", answer_text).strip()
    fallback = re.sub(r"\s+", " ", fallback)
    if fallback and is_expression_safe(fallback):
        return fallback

    return None


# ----------------------------------------------------------------------------------
# Prompt construction
# ----------------------------------------------------------------------------------

def _build_quiz_generation_prompt(lesson: LessonContent) -> str:
    truncated_body = lesson.markdown_body[:MAX_LESSON_CHARS_FOR_QUIZ_PROMPT]

    return (
        "You are writing an assessment for the following lesson. Base every question "
        "strictly on content actually covered in the lesson text below — do not test "
        "anything not taught here.\n\n"
        f"Lesson content:\n\n{truncated_body}\n\n"
        "Generate:\n"
        "1. Exactly 3 multiple-choice questions, each with 2-6 plausible options and a "
        "correct_option_index (0-based) pointing to the right one. Vary difficulty across "
        "the 3 questions.\n"
        "2. Exactly 1 subjective, open-ended reasoning question that requires the student "
        "to write out their reasoning or derivation, not just state a fact. If — and ONLY "
        "if — this question has a single, well-defined final mathematical expression as its "
        "answer (e.g. a derivation, a formula, a numeric result of an equation), set "
        "expected_expression to that ground-truth expression using only digits, basic "
        "operators (+ - * / ^), parentheses, and single-letter variable names — no words, no "
        "functions beyond basic arithmetic. Otherwise, leave expected_expression unset.\n"
        f"3. Exactly {AHDP_HINT_COUNT} progressive hint_pairs for the subjective question, "
        "ordered from vaguest (tier 0) to most revealing (final tier). For EACH tier, provide "
        "BOTH: real_text (a genuine hint that meaningfully helps the student get closer to "
        "the answer) AND decoy_text (a hint of the SAME length, tone, and apparent helpfulness "
        "as real_text, but which does NOT meaningfully help — a plausible-sounding red herring "
        "a student can't distinguish from a real hint just by reading it)."
    )


def _build_subjective_grading_prompt(question_prompt: str, answer_text: str) -> str:
    return (
        "Grade the following student answer to an open-ended reasoning question. This is "
        "NOT a question with a single symbolic/numeric answer — evaluate the quality, "
        "correctness, and completeness of the student's reasoning.\n\n"
        f"Question: {question_prompt}\n\n"
        f"Student's answer: {answer_text}\n\n"
        "Provide a score_percent from 0 to 100 reflecting how well the answer demonstrates "
        "correct understanding and reasoning (not just effort or length), and a brief "
        "rationale explaining the score."
    )


# ----------------------------------------------------------------------------------
# Gemini call plumbing
# ----------------------------------------------------------------------------------

async def _call_gemini_structured(prompt: str, response_schema: type[BaseModel]) -> BaseModel:
    """
    Thin wrapper around langchain-google-genai's structured-output call. Duplicated
    from the same helper in agent_syllabus.py / agent_personalizer.py rather than
    imported — consistent with the established pattern of each agent module owning
    its own LLM call plumbing rather than depending on another agent's private
    internals. Candidate for promotion to a shared app/core/llm_client.py if this
    duplication becomes a maintenance burden across all five agents.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI

    settings = get_settings()
    model = ChatGoogleGenerativeAI(
        model=settings.gemini_model_name,
        google_api_key=settings.gemini_api_key,
        temperature=0.4,
    )
    structured_model = model.with_structured_output(response_schema)

    try:
        result = await structured_model.ainvoke(prompt)
    except Exception as exc:
        raise RuntimeError(f"Gemini structured-output call failed: {exc}") from exc

    if not isinstance(result, response_schema):
        result = response_schema.model_validate(result)

    return result
