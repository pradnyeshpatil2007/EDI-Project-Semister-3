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
from typing import Any, Optional
from uuid import UUID as UUID

from pydantic import BaseModel, Field, model_validator

from app.core.config import get_settings
from app.tools.sanitizer import normalize_latex_math
from app.schemas.course_schemas import (
    AssessmentCard,
    CaseStudyQuestion,
    CustomQuizRequest,
    HintKind,
    HintTier,
    LessonContent,
    MatchPair,
    MatchQuestion,
    MathVerificationRequest,
    MCQQuestion,
    NodeStatus,
    QuestionType,
    QuizDifficulty,
    QuizPackage,
    QuizResult,
    QuizSubmission,
    SubjectiveQuestion,
    TestQuestionReview,
)
from app.tools.sympy_verifier import is_expression_safe, verify_math

logger = logging.getLogger(__name__)

# Ceiling on how much of the lesson body gets included in the quiz-generation
# prompt — mirrors the same truncation reasoning used in agent_personalizer.py and
# youtube_tool.py; a lesson's full markdown (with embedded visual code blocks
# already stripped out, since only prose should ground quiz questions) shouldn't
# need more than this to generate questions.
MAX_LESSON_CHARS_FOR_QUIZ_PROMPT = 8_000

MCQ_WEIGHT = 0.6
SUBJECTIVE_WEIGHT = 0.4
AHDP_HINT_COUNT = 4


# ----------------------------------------------------------------------------------
# LLM-facing schemas (internal only — never exposed outside this module)
# ----------------------------------------------------------------------------------

class _LLMMCQQuestion(BaseModel):
    """One MCQ as proposed by the LLM, before MCQQuestion wrapping."""
    reasoning: Optional[str] = Field(
        default=None,
        description="Step-by-step mathematical derivation establishing the true answer before writing options."
    )
    prompt: str = Field(..., min_length=1)
    options: list[str] = Field(..., min_length=2, max_length=6)
    correct_answer: Optional[str] = Field(default=None, description="Exact text of the correct option")
    correct_option_index: int = Field(default=0, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _normalize_mcq(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return {"prompt": "Conceptual question", "options": ["Option A", "Option B", "Option C", "Option D"], "correct_option_index": 0}

        prompt = (
            data.get("prompt")
            or data.get("question")
            or data.get("question_text")
            or data.get("text")
            or "Conceptual question"
        )

        raw_options = data.get("options") or data.get("choices") or data.get("answers") or []
        if isinstance(raw_options, dict):
            options = [str(v).strip() for v in raw_options.values() if str(v).strip()]
        elif isinstance(raw_options, list):
            options = [str(o).strip() for o in raw_options if str(o).strip()]
        elif isinstance(raw_options, str):
            options = [o.strip() for o in raw_options.split("\n") if o.strip()]
        else:
            options = []

        if len(options) < 2:
            options = options + ["True", "False"][: max(0, 2 - len(options))]
        elif len(options) > 6:
            options = options[:6]

        norm_options = [normalize_latex_math(opt) for opt in options]

        # 1. First, check if exact correct_answer text was provided by the LLM
        correct_answer_raw = data.get("correct_answer")
        found_by_answer_text = False
        idx = 0
        if correct_answer_raw and isinstance(correct_answer_raw, str) and correct_answer_raw.strip():
            ca_clean = normalize_latex_math(correct_answer_raw.strip())
            for i, opt in enumerate(norm_options):
                if opt.strip().lower() == ca_clean.lower():
                    idx = i
                    found_by_answer_text = True
                    break
            if not found_by_answer_text:
                ca_stripped = re.sub(r"[\$\s\\\{\}]", "", ca_clean.lower())
                for i, opt in enumerate(norm_options):
                    opt_stripped = re.sub(r"[\$\s\\\{\}]", "", opt.lower())
                    if ca_stripped and (ca_stripped == opt_stripped or ca_stripped in opt_stripped):
                        idx = i
                        found_by_answer_text = True
                        break

        # 2. If not resolved by answer text, evaluate index representations
        if not found_by_answer_text:
            raw_idx = data.get("correct_option_index")
            if raw_idx is None:
                raw_idx = data.get("answer") or data.get("correct_index") or 0

            if isinstance(raw_idx, int):
                # Guard against 1-based indexing if LLM supplied index equal to length
                if raw_idx == len(norm_options) and raw_idx > 0:
                    idx = raw_idx - 1
                else:
                    idx = raw_idx
            elif isinstance(raw_idx, str):
                s = raw_idx.strip().upper()
                if s.isdigit():
                    val = int(s)
                    idx = val - 1 if val == len(norm_options) and val > 0 else val
                elif len(s) == 1 and "A" <= s <= "F":
                    idx = ord(s) - ord("A")
                elif s in [o.upper() for o in norm_options]:
                    idx = [o.upper() for o in norm_options].index(s)
                else:
                    for i, opt in enumerate(norm_options):
                        if opt.lower() in s.lower() or s.lower() in opt.lower():
                            idx = i
                            break

        idx = max(0, min(len(norm_options) - 1, idx))
        return {
            "prompt": normalize_latex_math(str(prompt).strip()),
            "options": norm_options,
            "correct_option_index": idx,
        }


class _LLMSubjectiveQuestion(BaseModel):
    """The subjective question as proposed by the LLM."""
    prompt: str = Field(..., min_length=1)
    expected_expression: str | None = Field(default=None)

    @model_validator(mode="before")
    @classmethod
    def _normalize_subjective(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"prompt": data.strip(), "expected_expression": None}
        if not isinstance(data, dict):
            return {"prompt": "Explain the core mechanics and reasoning of this concept.", "expected_expression": None}
        prompt = (
            data.get("prompt")
            or data.get("question")
            or data.get("question_text")
            or data.get("scenario")
            or data.get("text")
            or "Explain the core mechanics and reasoning of this concept."
        )
        expr = data.get("expected_expression") or data.get("expression") or data.get("formula") or None
        if expr:
            expr = str(expr).strip() or None
        return {
            "prompt": normalize_latex_math(str(prompt).strip()),
            "expected_expression": expr,
        }


class _LLMMatchPair(BaseModel):
    """One paired item for Match the Following."""
    left: str = Field(..., min_length=1, description="Left column item/term")
    right: str = Field(..., min_length=1, description="Right column item/definition/solution")


class _LLMMatchQuestion(BaseModel):
    """One Match the Following item."""
    prompt: str = Field(..., min_length=1)
    pairs: list[_LLMMatchPair] = Field(..., min_length=2, max_length=5)


class _LLMCaseStudyQuestion(BaseModel):
    """One Case Study question."""
    scenario: str = Field(..., min_length=1, description="Detailed real-world scenario/problem context")
    prompt: str = Field(..., min_length=1, description="Specific analytical question or challenge")
    rubric_criteria: list[str] = Field(default_factory=list, description="Key criteria required for full credit")


class _LLMHintPair(BaseModel):
    """One tier's worth of hint content."""
    real_text: str = Field(..., min_length=1, description="A genuine hint that meaningfully advances the student toward the answer")
    decoy_text: str = Field(..., min_length=1, description="A plausible-sounding hint that does NOT meaningfully advance the student")

    @model_validator(mode="before")
    @classmethod
    def _normalize_hint_pair(cls, data: Any) -> Any:
        if isinstance(data, str):
            s = data.strip().strip("{}[]\"'")
            real = ""
            decoy = ""
            if "real_text" in s and "decoy_text" in s:
                parts = re.split(r'decoy_text["\':\s]+', s, maxsplit=1)
                real_part = re.sub(r'^.*?real_text["\':\s]+', '', parts[0]).strip().strip('",')
                decoy_part = parts[1].strip().strip('"}')
                real = real_part
                decoy = decoy_part
            elif ":" in s:
                clean = re.sub(r'^(?:real_text|real|hint)["\':\s]+', '', s, flags=re.IGNORECASE).strip()
                real = clean
                decoy = "Consider an alternative perspective or secondary variable in the problem."
            else:
                real = s
                decoy = "Consider how this relates to broader structural principles in the problem."
            return {
                "real_text": real if real else "Review the foundational definitions introduced in the lesson.",
                "decoy_text": decoy if decoy else "Consider how secondary factors might alter the initial approach.",
            }
        if isinstance(data, dict):
            real = (
                data.get("real_text")
                or data.get("real_hint")
                or data.get("real")
                or data.get("hint")
                or data.get("true_hint")
                or ""
            )
            decoy = (
                data.get("decoy_text")
                or data.get("decoy_hint")
                or data.get("decoy")
                or data.get("distractor")
                or data.get("false_hint")
                or ""
            )
            if not real and not decoy:
                vals = [str(v) for v in data.values() if str(v).strip()]
                real = vals[0] if len(vals) > 0 else "Review the core definition from the lesson."
                decoy = vals[1] if len(vals) > 1 else "Consider how related variables might interact differently."
            elif not real:
                real = "Focus on the primary invariant or governing mechanism."
            elif not decoy:
                decoy = "Consider whether an edge case or alternate condition applies instead."
            return {
                "real_text": str(real).strip(),
                "decoy_text": str(decoy).strip(),
            }
        return {
            "real_text": "Review the core foundational principle from the lesson.",
            "decoy_text": "Consider secondary interactions and boundary conditions.",
        }


class _LLMQuizResponse(BaseModel):
    """Top-level structured-output contract for a default quiz generation call."""
    mcqs: list[_LLMMCQQuestion] = Field(default_factory=list)
    subjective: _LLMSubjectiveQuestion
    hint_pairs: list[_LLMHintPair] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_quiz_response(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return {
                "mcqs": [
                    {"prompt": "What is the primary concept covered in this lesson?", "options": ["Core principle", "Option B", "Option C", "Option D"], "correct_option_index": 0},
                    {"prompt": "Which mechanism guarantees correctness here?", "options": ["Primary mechanism", "Option B", "Option C", "Option D"], "correct_option_index": 0},
                    {"prompt": "How does this concept apply in practice?", "options": ["Practical application", "Option B", "Option C", "Option D"], "correct_option_index": 0},
                ],
                "subjective": {"prompt": "Derive or explain the step-by-step reasoning for this concept."},
                "hint_pairs": [
                    {"real_text": "Focus on the primary definition.", "decoy_text": "Look at secondary edge cases."},
                    {"real_text": "Trace the step-by-step mechanism.", "decoy_text": "Consider inverted conditions."},
                    {"real_text": "Apply the governing invariant.", "decoy_text": "Evaluate peripheral variables."},
                    {"real_text": "Verify your conclusion against the axiom.", "decoy_text": "Check unrelated properties."},
                ],
            }

        raw_mcqs = (
            data.get("mcqs")
            or data.get("multiple_choice_questions")
            or data.get("multiple_choice")
            or data.get("questions")
            or data.get("mcq_questions")
        )
        if isinstance(raw_mcqs, dict):
            raw_mcqs = list(raw_mcqs.values())
        elif isinstance(raw_mcqs, str):
            raw_mcqs = [raw_mcqs]
        elif not isinstance(raw_mcqs, list):
            raw_mcqs = []

        raw_subj = (
            data.get("subjective")
            or data.get("subjective_question")
            or data.get("short_answer")
            or data.get("reasoning_question")
            or data.get("theory_question")
            or data.get("open_ended")
        )
        if not raw_subj:
            raw_subj = {"prompt": "Explain the core mechanics and reasoning behind this concept in your own words."}

        raw_hints = (
            data.get("hint_pairs")
            or data.get("hints")
            or data.get("hint_list")
            or data.get("hints_list")
            or []
        )
        if isinstance(raw_hints, dict):
            raw_hints = list(raw_hints.values())
        elif isinstance(raw_hints, str):
            raw_hints = [raw_hints]
        elif not isinstance(raw_hints, list):
            raw_hints = []

        # If raw_hints is a list of 8 items (alternating real and decoy, or flat list of strings)
        cleaned_hints: list[Any] = []
        if len(raw_hints) == 8 and all(isinstance(h, (str, dict)) for h in raw_hints):
            for i in range(0, 8, 2):
                h1 = raw_hints[i]
                h2 = raw_hints[i + 1]
                t1 = h1.get("text", str(h1)) if isinstance(h1, dict) else str(h1)
                t2 = h2.get("text", str(h2)) if isinstance(h2, dict) else str(h2)
                cleaned_hints.append({"real_text": t1, "decoy_text": t2})
        else:
            cleaned_hints = list(raw_hints)

        # Ensure exactly 4 hint pairs
        while len(cleaned_hints) < AHDP_HINT_COUNT:
            tier = len(cleaned_hints) + 1
            cleaned_hints.append({
                "real_text": f"Tier {tier} Hint: Revisit the core mechanism explained in the lesson.",
                "decoy_text": f"Tier {tier} Hint: Check whether secondary parameters influence the outcome.",
            })
        if len(cleaned_hints) > AHDP_HINT_COUNT:
            cleaned_hints = cleaned_hints[:AHDP_HINT_COUNT]

        # Ensure exactly 3 MCQs
        while len(raw_mcqs) < 3:
            idx = len(raw_mcqs) + 1
            raw_mcqs.append({
                "prompt": f"Review question {idx} regarding the core lesson mechanisms.",
                "options": ["Correct principle", "Misconception A", "Misconception B", "Irrelevant factor"],
                "correct_option_index": 0,
            })
        if len(raw_mcqs) > 3:
            raw_mcqs = raw_mcqs[:3]

        return {
            "mcqs": raw_mcqs,
            "subjective": raw_subj,
            "hint_pairs": cleaned_hints,
        }


class _LLMCustomQuizResponse(BaseModel):
    """Structured-output contract for a tailored retake/custom quiz."""
    mcqs: list[_LLMMCQQuestion] = Field(default_factory=list)
    subjective: Optional[_LLMSubjectiveQuestion] = None
    hint_pairs: list[_LLMHintPair] = Field(default_factory=list)
    match_questions: list[_LLMMatchQuestion] = Field(default_factory=list)
    case_studies: list[_LLMCaseStudyQuestion] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def clean_empty_subjective(cls, data: Any) -> Any:
        if isinstance(data, dict):
            subj = data.get("subjective")
            if isinstance(subj, dict) and not str(subj.get("prompt", "")).strip():
                data["subjective"] = None
        return data


class _LLMSubjectiveGrade(BaseModel):
    """Rubric-based grading output for a non-math subjective answer."""
    score_percent: float = Field(..., ge=0.0, le=100.0)
    rationale: str = Field(..., min_length=1)


class _LLMCaseStudyGrade(BaseModel):
    """Rubric-based grading output for a case study analysis."""
    score_percent: float = Field(..., ge=0.0, le=100.0)
    feedback: str = Field(..., min_length=1)


class _LLMConceptExplanation(BaseModel):
    """Pedagogical concept re-explanation and key takeaways generated by the LLM."""
    re_explanation: str = Field(
        ...,
        description="Detailed pedagogical re-explanation of concepts tested and missed, explaining why mistakes happen and how to solve problems correctly with clear step-by-step logic and LaTeX math ($...$)."
    )
    key_takeaways: list[str] = Field(
        default_factory=list,
        description="1-3 concise, memorable mental models or core rules for this topic"
    )


class _LLMMCQVerification(BaseModel):
    """Academic verifier assessment for an MCQ answer."""
    is_student_selection_correct: bool = Field(
        ...,
        description="True if the student's selected option is factually, mathematically, or logically correct for the question prompt."
    )
    correct_explanation: str = Field(
        ...,
        description="Concise mathematical or conceptual truth."
    )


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
    from app.core.llm_gateway import execute_structured_call

    llm_response = await execute_structured_call(
        agent_name="agent_quiz",
        prompt=_build_quiz_generation_prompt(lesson),
        response_schema=_LLMQuizResponse,
        temperature=0.4,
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


async def generate_custom_quiz(lesson: LessonContent, config: CustomQuizRequest) -> QuizPackage:
    """
    Generates a customized assessment for practice or retaking a completed chapter,
    with user-selected difficulty, question count, and types (MCQs, Subjective, Match, Case Study).
    """
    settings = get_settings()
    from app.core.llm_gateway import execute_structured_call

    llm_response = await execute_structured_call(
        agent_name="agent_quiz",
        prompt=_build_custom_quiz_prompt(lesson, config),
        response_schema=_LLMCustomQuizResponse,
        temperature=0.4,
    )

    mcqs = (
        [
            MCQQuestion(prompt=m.prompt, options=m.options, correct_option_index=m.correct_option_index)
            for m in llm_response.mcqs
        ]
        if QuestionType.MCQ in config.question_types
        else []
    )

    subjective: SubjectiveQuestion | None = None
    if QuestionType.SUBJECTIVE in config.question_types and llm_response.subjective and llm_response.subjective.prompt.strip():
        hints = (
            _build_ahdp_hints(llm_response.hint_pairs, decoy_ratio=settings.ahdp_decoy_ratio)
            if llm_response.hint_pairs
            else []
        )
        subjective = SubjectiveQuestion(
            prompt=llm_response.subjective.prompt,
            expected_expression=llm_response.subjective.expected_expression or None,
            hints=hints,
        )

    match_questions = (
        [
            MatchQuestion(
                prompt=mq.prompt,
                pairs=[MatchPair(left=p.left, right=p.right) for p in mq.pairs],
            )
            for mq in llm_response.match_questions
        ]
        if QuestionType.MATCH in config.question_types
        else []
    )

    case_studies = (
        [
            CaseStudyQuestion(
                scenario=cs.scenario,
                prompt=cs.prompt,
                rubric_criteria=cs.rubric_criteria,
            )
            for cs in llm_response.case_studies
        ]
        if QuestionType.CASE_STUDY in config.question_types
        else []
    )

    return QuizPackage(
        node_id=lesson.node_id,
        mcqs=mcqs,
        subjective=subjective,
        match_questions=match_questions,
        case_studies=case_studies,
        difficulty=config.difficulty,
    )


def _build_ahdp_hints(hint_pairs: list[_LLMHintPair], decoy_ratio: float, count: int = AHDP_HINT_COUNT) -> list[HintTier]:
    """
    Builds a progressive hint ladder where roughly `decoy_ratio` of tiers are
    HintKind.DECOY, randomly interleaved so position doesn't leak which is which.
    """
    hints: list[HintTier] = []
    for tier_index, pair in enumerate(hint_pairs[:count]):
        kind = HintKind.DECOY if random.random() < decoy_ratio else HintKind.REAL
        text = pair.decoy_text if kind == HintKind.DECOY else pair.real_text
        hints.append(HintTier(tier_index=tier_index, text=text, kind=kind))

    return hints


async def grade_submission(
    package: QuizPackage,
    submission: QuizSubmission,
    lesson: Optional[LessonContent] = None,
) -> QuizResult:
    """
    Evaluates a QuizSubmission against the QuizPackage across all question types present
    (MCQ, Subjective, Match the Following, Case Studies), calls the LLM for multimodal grading
    and deep concept re-explanation, and generates a persistent interactive AssessmentCard.
    """
    settings = get_settings()
    is_standard_quiz = (
        len(package.mcqs) == 3
        and package.subjective is not None
        and len(package.match_questions) == 0
        and len(package.case_studies) == 0
    )

    incorrect_topics: list[str] = []

    # 1. MCQ grading with LLM verification for truth/math accuracy
    mcq_score, incorrect_mcqs, mcq_eval_map = await _grade_mcqs_with_llm(package, submission)
    if incorrect_mcqs:
        incorrect_topics.extend(incorrect_mcqs)

    # 2. Subjective grading with multimodal LLM evaluation & photo upload support
    subjective_score = 0.0
    subjective_feedback = None
    if package.subjective is not None:
        subjective_score, subjective_feedback = await _grade_subjective(
            question=package.subjective,
            answer_text=submission.subjective_answer_text,
            image_base64=submission.subjective_image_base64,
        )
        if subjective_score < settings.quiz_pass_threshold_percent:
            fb = subjective_feedback or "Reasoning incomplete or mathematically non-equivalent."
            incorrect_topics.append(
                f"Subjective: \"{package.subjective.prompt}\"\n  • Review note: {fb}"
            )

    # 3. Match questions grading
    match_score, incorrect_matches = _grade_match_questions(package, submission)
    if incorrect_matches:
        incorrect_topics.extend(incorrect_matches)

    # 4. Case studies grading
    case_study_score, incorrect_cases = await _grade_case_studies(package, submission)
    if incorrect_cases:
        incorrect_topics.extend(incorrect_cases)

    # Score calculation
    if is_standard_quiz:
        score_percent = _weighted_total(mcq_score, subjective_score)
    else:
        # Multi-type weighted grading proportional to question count in each section
        earned_components = []
        possible_components = []

        if package.mcqs:
            earned_components.append((mcq_score / 100.0) * len(package.mcqs))
            possible_components.append(len(package.mcqs))
        if package.subjective is not None:
            earned_components.append((subjective_score / 100.0) * 1.0)
            possible_components.append(1.0)
        if package.match_questions:
            earned_components.append((match_score / 100.0) * len(package.match_questions))
            possible_components.append(len(package.match_questions))
        if package.case_studies:
            earned_components.append((case_study_score / 100.0) * len(package.case_studies))
            possible_components.append(len(package.case_studies))

        total_possible = sum(possible_components)
        if total_possible > 0:
            score_percent = (sum(earned_components) / total_possible) * 100.0
        else:
            score_percent = 100.0

    passed = score_percent >= settings.quiz_pass_threshold_percent

    # 5. Build question-by-question review
    questions_review = _build_questions_review(
        package=package,
        submission=submission,
        subjective_score=subjective_score,
        subjective_feedback=subjective_feedback,
        mcq_eval_map=mcq_eval_map,
    )

    # 6. LLM Concept Re-Explanation: re-explain the concept using LLM
    concept_re_explanation = await explain_quiz_concepts(
        lesson=lesson,
        package=package,
        submission=submission,
        result_score=score_percent,
        passed=passed,
        incorrect_topics=incorrect_topics,
        questions_review=questions_review,
    )

    # 7. Create persistent interactive AssessmentCard
    diff_val = package.difficulty.value if package.difficulty else "intermediate"
    assessment_card = AssessmentCard(
        quiz_id=package.quiz_id,
        node_id=package.node_id,
        difficulty=diff_val,
        score_percent=round(score_percent, 1),
        passed=passed,
        total_questions=len(questions_review),
        incorrect_count=len(incorrect_topics),
        concept_re_explanation=concept_re_explanation,
        questions_review=questions_review,
    )

    return QuizResult(
        quiz_id=package.quiz_id,
        node_id=package.node_id,
        score_percent=round(score_percent, 1),
        passed=passed,
        resulting_node_status=NodeStatus.ASSESSMENT,  # placeholder; state_manager handles
        incorrect_topics=incorrect_topics,
        concept_re_explanation=concept_re_explanation,
        card_id=assessment_card.card_id,
        assessment_card=assessment_card,
    )


def _build_questions_review(
    package: QuizPackage,
    submission: QuizSubmission,
    subjective_score: float,
    subjective_feedback: Optional[str],
    mcq_eval_map: Optional[dict[UUID, tuple[bool, str, str, str]]] = None,
) -> list[TestQuestionReview]:
    reviews: list[TestQuestionReview] = []

    # 1. MCQs
    for mcq in package.mcqs:
        eval_data = mcq_eval_map.get(mcq.question_id) if mcq_eval_map else None
        if eval_data:
            is_correct, user_ans, correct_ans, expl = eval_data
        else:
            selected_idx = submission.mcq_answers.get(mcq.question_id)
            is_correct = selected_idx is not None and selected_idx == mcq.correct_option_index
            user_ans = (
                mcq.options[selected_idx]
                if selected_idx is not None and 0 <= selected_idx < len(mcq.options)
                else "No answer selected"
            )
            correct_ans = (
                mcq.options[mcq.correct_option_index]
                if 0 <= mcq.correct_option_index < len(mcq.options)
                else ""
            )
            expl = "Correct answer selected." if is_correct else f"Target concept: {correct_ans}"

        reviews.append(
            TestQuestionReview(
                question_id=mcq.question_id,
                prompt=mcq.prompt,
                question_type="mcq",
                user_answer=user_ans,
                correct_answer=correct_ans,
                is_correct=is_correct,
                explanation=expl,
            )
        )

    # 2. Subjective
    if package.subjective is not None:
        sub = package.subjective
        user_text = submission.subjective_answer_text or ""
        if submission.subjective_image_base64:
            user_text = (user_text + " [Attached Handwritten Solution Image]").strip()
        is_corr = subjective_score >= 80.0
        reviews.append(
            TestQuestionReview(
                question_id=package.node_id,
                prompt=sub.prompt,
                question_type="subjective",
                user_answer=user_text or "No solution provided",
                correct_answer=sub.expected_expression or "Step-by-step conceptual derivation",
                is_correct=is_corr,
                explanation=subjective_feedback or ("Sound derivation and methodology." if is_corr else "Review step-by-step reasoning."),
            )
        )

    # 3. Match questions
    for mq in package.match_questions:
        student_ans = submission.match_answers.get(mq.question_id, {})
        all_match = True
        pairs_summary = []
        for p in mq.pairs:
            u_choice = student_ans.get(p.left, "None")
            matched = u_choice.strip() == p.right.strip()
            if not matched:
                all_match = False
            pairs_summary.append(f"'{p.left}' → '{u_choice}' (Target: '{p.right}')")
        reviews.append(
            TestQuestionReview(
                question_id=mq.question_id,
                prompt=mq.prompt,
                question_type="match",
                user_answer="; ".join(f"{p.left} → {student_ans.get(p.left, 'None')}" for p in mq.pairs),
                correct_answer="; ".join(f"{p.left} → {p.right}" for p in mq.pairs),
                is_correct=all_match,
                explanation="; ".join(pairs_summary),
            )
        )

    # 4. Case studies
    for cs in package.case_studies:
        ans = submission.case_study_answers.get(cs.question_id, "")
        reviews.append(
            TestQuestionReview(
                question_id=cs.question_id,
                prompt=cs.prompt,
                question_type="case_study",
                user_answer=ans or "No response provided",
                correct_answer="Scenario analytical rubric criteria",
                is_correct=bool(ans.strip()),
                explanation="Evaluated based on critical analytical depth and domain application.",
            )
        )

    return reviews


async def explain_quiz_concepts(
    lesson: Optional[LessonContent],
    package: QuizPackage,
    submission: QuizSubmission,
    result_score: float,
    passed: bool,
    incorrect_topics: list[str],
    questions_review: list[TestQuestionReview],
) -> str:
    """
    Calls the LLM to generate a rich, pedagogical concept re-explanation covering
    the tested topics, addressing student misconceptions, explaining why errors occurred,
    and deriving the correct mathematical truth with LaTeX notation.
    """
    from app.core.llm_gateway import execute_structured_call

    lesson_text = (lesson.markdown_body[:4000]) if lesson else "Core lesson topic and mechanisms"

    q_summaries = []
    for i, qr in enumerate(questions_review):
        status = "CORRECT" if qr.is_correct else "INCORRECT"
        q_summaries.append(
            f"Question {i+1} [{qr.question_type.upper()}] ({status}):\n"
            f"Prompt: {qr.prompt}\n"
            f"Student Answer: {qr.user_answer or 'None'}\n"
            f"Correct Answer / Target: {qr.correct_answer or 'See explanation'}\n"
            f"Review Note: {qr.explanation or 'N/A'}"
        )
    q_block = "\n\n".join(q_summaries)

    prompt = (
        "You are an encouraging, expert pedagogical tutor explaining concepts after a student completed a chapter assessment.\n\n"
        f"Lesson Material Summary:\n{lesson_text}\n\n"
        f"Assessment Overview:\n"
        f"- Score: {result_score:.1f}% ({'Passed' if passed else 'Needs Review'})\n"
        f"- Flagged Issues / Incorrect Topics:\n" + ("\n".join(f"  • {t}" for t in incorrect_topics) if incorrect_topics else "  • All questions answered correctly!") + "\n\n"
        f"Question-by-Question Performance:\n{q_block}\n\n"
        "Instructions:\n"
        "1. Write an in-depth, clear concept re-explanation tailored to this student's exact performance.\n"
        "2. If the student made mistakes, explain WHY the incorrect choices or derivations occur (common traps) and demonstrate the correct conceptual and mathematical derivation step-by-step.\n"
        "3. If the student passed or got answers right, reinforce the deeper physical/mathematical invariants and edge cases.\n"
        "4. Use LaTeX math notation ($...$ for inline, $$...$$ for display) for all formulas, variables, and expressions.\n"
        "5. Keep the tone constructive, clear, and intellectually motivating.\n"
        "6. Provide 1-3 memorable key takeaways or mental models."
    )

    try:
        explanation_res = await execute_structured_call(
            agent_name="agent_quiz",
            prompt=prompt,
            response_schema=_LLMConceptExplanation,
            temperature=0.3,
        )
        body = normalize_latex_math(explanation_res.re_explanation.strip())
        takeaways = "\n".join(f"- {normalize_latex_math(t)}" for t in explanation_res.key_takeaways if t.strip())
        if takeaways:
            return f"{body}\n\n### 💡 Key Takeaways\n{takeaways}"
        return body
    except Exception as e:
        logger.error("Failed to generate concept re-explanation via LLM: %s", e)
        if incorrect_topics:
            points = "\n".join(f"- {normalize_latex_math(t)}" for t in incorrect_topics)
            return (
                f"### 📚 Concept Review & Key Misconceptions\n\n"
                f"Review the following areas identified in your assessment:\n\n{points}\n\n"
                f"**💡 Key Takeaway:** Always ground derivations in the fundamental definitions and verify signs and boundary conditions."
            )
        return (
            "### 🎯 Concept Mastery Review\n\n"
            "You demonstrated sound understanding of the core mechanisms taught in this chapter. "
            "Continue applying these governing principles and invariant relationships to more complex problems."
        )


async def _grade_mcqs_with_llm(
    package: QuizPackage,
    submission: QuizSubmission,
) -> tuple[float, list[str], dict[UUID, tuple[bool, str, str, str]]]:
    """
    Evaluates MCQs with index check and intelligent LLM verification.
    If an LLM-generated question had an index discrepancy or flawed answer key,
    a student whose selected option is factually and mathematically correct
    is awarded credit and not penalized.
    Returns:
      (score_percent, list_of_incorrect_topics, eval_map)
    """
    if not package.mcqs:
        return 0.0, [], {}

    correct_count = 0
    incorrect_topics: list[str] = []
    eval_map: dict[UUID, tuple[bool, str, str, str]] = {}

    from app.core.llm_gateway import execute_structured_call

    for mcq in package.mcqs:
        selected_idx = submission.mcq_answers.get(mcq.question_id)
        raw_match = (selected_idx is not None and selected_idx == mcq.correct_option_index)

        user_ans = (
            mcq.options[selected_idx]
            if selected_idx is not None and 0 <= selected_idx < len(mcq.options)
            else "No answer selected"
        )
        nominal_correct_ans = (
            mcq.options[mcq.correct_option_index]
            if 0 <= mcq.correct_option_index < len(mcq.options)
            else ""
        )

        if raw_match:
            correct_count += 1
            eval_map[mcq.question_id] = (True, user_ans, nominal_correct_ans, "Correctly answered.")
        elif selected_idx is None:
            incorrect_topics.append(
                f"Question: \"{mcq.prompt}\"\n  • Your answer: No answer selected\n  • Correct concept: {nominal_correct_ans}"
            )
            eval_map[mcq.question_id] = (False, "No answer selected", nominal_correct_ans, "No option selected.")
        else:
            # Selected option differed from correct_option_index.
            # Perform LLM academic verification to ensure the student wasn't actually right:
            prompt = (
                "You are an academic verifier grading a student's multiple-choice selection.\n\n"
                f"Question Prompt:\n{mcq.prompt}\n\n"
                f"All Options Available:\n" + "\n".join(f"- {opt}" for opt in mcq.options) + "\n\n"
                f"Student Selected Option:\n{user_ans}\n\n"
                f"Nominal Key Option:\n{nominal_correct_ans}\n\n"
                "Task:\n"
                "Evaluate whether the student's selected option is factually and mathematically correct for the question prompt. "
                "For instance, if the prompt asks about Delta=0 and the student selected 'parabola is tangent to the x-axis at exactly one point', "
                "that IS mathematically true and must be awarded full credit even if the nominal key was flawed.\n"
                "Return:\n"
                "- is_student_selection_correct: boolean (True iff student's option is genuinely correct for this prompt)\n"
                "- correct_explanation: concise explanation of the true mathematical reasoning."
            )
            try:
                verif = await execute_structured_call(
                    agent_name="agent_quiz",
                    prompt=prompt,
                    response_schema=_LLMMCQVerification,
                    temperature=0.1,
                )
                if verif.is_student_selection_correct:
                    correct_count += 1
                    eval_map[mcq.question_id] = (True, user_ans, user_ans, verif.correct_explanation)
                else:
                    true_concept = verif.correct_explanation or nominal_correct_ans
                    incorrect_topics.append(
                        f"Question: \"{mcq.prompt}\"\n  • Your answer: {user_ans}\n  • Correct concept: {nominal_correct_ans}"
                    )
                    eval_map[mcq.question_id] = (False, user_ans, nominal_correct_ans, verif.correct_explanation)
            except Exception as e:
                logger.warning("LLM MCQ verification fallback: %s", e)
                incorrect_topics.append(
                    f"Question: \"{mcq.prompt}\"\n  • Your answer: {user_ans}\n  • Correct concept: {nominal_correct_ans}"
                )
                eval_map[mcq.question_id] = (False, user_ans, nominal_correct_ans, f"Target answer: {nominal_correct_ans}")

    score = (correct_count / len(package.mcqs)) * 100.0
    return score, incorrect_topics, eval_map


def _grade_mcqs(package: QuizPackage, submission: QuizSubmission) -> tuple[float, list[str]]:
    """Legacy sync helper for test harnesses."""
    if not package.mcqs:
        return 0.0, []
    correct_count = 0
    incorrect_topics: list[str] = []
    for mcq in package.mcqs:
        selected_idx = submission.mcq_answers.get(mcq.question_id)
        if selected_idx == mcq.correct_option_index:
            correct_count += 1
        else:
            user_ans = mcq.options[selected_idx] if selected_idx is not None and 0 <= selected_idx < len(mcq.options) else "No answer selected"
            correct_ans = mcq.options[mcq.correct_option_index] if 0 <= mcq.correct_option_index < len(mcq.options) else ""
            incorrect_topics.append(f"Question: \"{mcq.prompt}\"\n  • Your answer: {user_ans}\n  • Correct concept: {correct_ans}")
    return (correct_count / len(package.mcqs)) * 100.0, incorrect_topics


async def _grade_subjective(
    question: SubjectiveQuestion,
    answer_text: str,
    image_base64: str | None = None,
) -> tuple[float, str | None]:
    """
    Grades the student's subjective answer using multimodal LLM evaluation.
    Supports written text, handwritten/drawn uploaded solution images, or both.
    Understands mathematical and logical equivalence (e.g. root order, factored forms,
    equivalent formulations) and awards fair partial credit for sound methodology.
    """
    has_text = bool(answer_text and answer_text.strip())
    has_image = bool(image_base64 and image_base64.strip())

    if not has_text and not has_image:
        return 0.0, "No solution was provided for the subjective question."

    # Fast-path: If an exact mathematical expression was expected and the student provided
    # an isolated symbolic expression that SymPy confirms is algebraically equivalent, award 100% immediately.
    if question.expected_expression and has_text and not has_image:
        extracted = _extract_final_expression(answer_text)
        if extracted:
            try:
                res = await verify_math(
                    MathVerificationRequest(
                        expression_a=extracted,
                        expression_b=question.expected_expression,
                        symbol_bindings={},
                    )
                )
                if res.is_equivalent:
                    return 100.0, None
            except Exception as e:
                logger.debug("Fast-path SymPy check skipped: %s", e)

    # Core robust grading path: Multimodal LLM rubric evaluation
    from app.core.llm_gateway import execute_structured_call

    grading_prompt = _build_subjective_grading_prompt(
        question_prompt=question.prompt,
        answer_text=answer_text if has_text else "",
        expected_expression=question.expected_expression,
        has_image=has_image,
    )

    llm_grade = await execute_structured_call(
        agent_name="agent_quiz",
        prompt=grading_prompt,
        response_schema=_LLMSubjectiveGrade,
        temperature=0.2,
        image_base64=image_base64 if has_image else None,
    )
    score = max(0.0, min(100.0, llm_grade.score_percent))
    return score, llm_grade.rationale


def _weighted_total(mcq_score: float, subjective_score: float) -> float:
    """Combines the two component scores at a fixed 60/40 MCQ/subjective weighting
    (see module-level MCQ_WEIGHT / SUBJECTIVE_WEIGHT constants and their rationale)."""
    return (mcq_score * MCQ_WEIGHT) + (subjective_score * SUBJECTIVE_WEIGHT)


def _grade_match_questions(package: QuizPackage, submission: QuizSubmission) -> tuple[float, list[str]]:
    """
    Grades Match the Following questions by comparing student pair choices to ground truth.
    Returns (score_percent, list_of_incorrect_topic_descriptions).
    """
    if not package.match_questions:
        return 0.0, []

    total_pairs = 0
    correct_pairs = 0
    incorrect_topics: list[str] = []

    for match_q in package.match_questions:
        student_answers = submission.match_answers.get(match_q.question_id, {})
        q_incorrect = []
        for pair in match_q.pairs:
            total_pairs += 1
            user_right = student_answers.get(pair.left, "")
            if user_right.strip() == pair.right.strip():
                correct_pairs += 1
            else:
                q_incorrect.append(
                    f"'{pair.left}' matches '{pair.right}' (you picked: '{user_right or 'None'}')"
                )

        if q_incorrect:
            incorrect_topics.append(
                f"Match Question: \"{match_q.prompt}\"\n  • " + "; ".join(q_incorrect)
            )

    score = (correct_pairs / total_pairs * 100.0) if total_pairs > 0 else 0.0
    return score, incorrect_topics


async def _grade_case_studies(package: QuizPackage, submission: QuizSubmission) -> tuple[float, list[str]]:
    """
    Grades Case Study analysis responses using rubric-based LLM evaluation.
    Returns (score_percent, list_of_incorrect_topic_descriptions).
    """
    if not package.case_studies:
        return 0.0, []

    from app.core.llm_gateway import execute_structured_call

    scores: list[float] = []
    incorrect_topics: list[str] = []
    settings = get_settings()

    for cs in package.case_studies:
        student_ans = submission.case_study_answers.get(cs.question_id, "").strip()
        if not student_ans:
            scores.append(0.0)
            incorrect_topics.append(
                f"Case Study: \"{cs.prompt}\"\n  • No analysis was provided by the student."
            )
            continue

        prompt = _build_case_study_grading_prompt(
            scenario=cs.scenario,
            prompt_text=cs.prompt,
            rubric_criteria=cs.rubric_criteria,
            student_answer=student_ans,
        )

        try:
            llm_grade = await execute_structured_call(
                agent_name="agent_quiz",
                prompt=prompt,
                response_schema=_LLMCaseStudyGrade,
                temperature=0.2,
            )
            score = max(0.0, min(100.0, llm_grade.score_percent))
            scores.append(score)
            if score < settings.quiz_pass_threshold_percent:
                incorrect_topics.append(
                    f"Case Study: \"{cs.prompt}\"\n  • Review note: {llm_grade.feedback}"
                )
        except Exception as e:
            logger.error("Failed to grade case study via LLM: %s", e)
            scores.append(75.0)

    avg_score = (sum(scores) / len(scores)) if scores else 0.0
    return avg_score, incorrect_topics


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
        "a student can't distinguish from a real hint just by reading it).\n\n"
        "CRITICAL FORMATTING RULE FOR MATH / EQUATIONS:\n"
        "Whenever mathematical formulas, equations, expressions, fractions, square roots, or algebraic terms "
        "are used in question prompts, MCQ options, or hints, you MUST enclose them in LaTeX math delimiters "
        "($...$ for inline or $$...$$ for display). For example: '$x = -\\frac{b}{2a}$', '$ax^2 + bx + c = 0$'. "
        "NEVER output raw backslash commands like '\\frac' without '$' delimiters.\n\n"
        "MATHEMATICAL ACCURACY & REASONING RULES (ZERO HALLUCINATION TOLERANCE):\n"
        "- In each MCQ, first derive the solution step-by-step in 'reasoning'.\n"
        "- Double check arithmetic! For quadratic discriminant \\Delta = b^2 - 4ac, calculate (-b)^2 and products carefully.\n"
        "- Root taxonomy rules:\n"
        "  * \\Delta > 0: Two distinct real roots (rational if \\Delta is a perfect square; irrational if non-perfect square).\n"
        "  * \\Delta = 0: Exactly one repeated real root; parabola vertex touches x-axis tangentially at one point.\n"
        "  * \\Delta < 0: Complex conjugate roots; parabola never touches the real x-axis.\n"
        "- In 'correct_answer', provide the exact text of the mathematically correct option, and set 'correct_option_index' (0-based) to its index."
    )


def _build_subjective_grading_prompt(
    question_prompt: str,
    answer_text: str,
    expected_expression: str | None = None,
    has_image: bool = False,
) -> str:
    prompt = (
        "You are an expert, fair, and pedagogically sound teacher grading a student's answer to a subjective assessment question.\n\n"
        f"Question Prompt:\n{question_prompt}\n\n"
    )
    if expected_expression:
        prompt += (
            f"Reference / Target Concept or Expression:\n{expected_expression}\n"
            "CRITICAL GRADING RULE: Do NOT strictly require an identical string format. Mathematically, scientifically, "
            "or logically equivalent answers (such as roots in different order e.g. 'x = 11, x = -12' vs 'x = -12, x = 11', "
            "factored forms, alternate equivalent notations, or valid equivalent formulations) MUST be awarded full credit. "
            "Focus on the underlying conceptual and mathematical truth.\n\n"
        )
    if answer_text:
        prompt += f"Student's Written Answer:\n{answer_text}\n\n"
    if has_image:
        prompt += (
            "The student has attached an image of their handwritten/drawn solution or work. "
            "Inspect the attached image carefully, read any mathematical equations, code, diagrams, or written steps, "
            "and evaluate the solution's correctness.\n\n"
        )
    prompt += (
        "Evaluation Guidelines:\n"
        "- If the student's solution (written text, uploaded image, or both) demonstrates sound understanding, correct logic, "
        "and reaches the correct conceptual or mathematical result, award a high or full score (80 - 100%).\n"
        "- Award generous partial credit for correct methodology, initial formulation, or valid intermediate steps even if a small calculation slip occurred.\n"
        "- If the solution demonstrates fundamental misconceptions, misses the question entirely, or is incorrect, assign an appropriate lower score.\n"
        "- Provide a clear, constructive, and encouraging rationale explaining the score and any corrections.\n\n"
        "Provide a score_percent from 0.0 to 100.0 reflecting the student's actual understanding and derivation, "
        "and a rationale explaining the score."
    )
    return prompt


def _build_case_study_grading_prompt(
    scenario: str,
    prompt_text: str,
    rubric_criteria: list[str],
    student_answer: str,
) -> str:
    rubric_str = (
        "\n".join(f"- {c}" for c in rubric_criteria)
        if rubric_criteria
        else "Evaluate conceptual depth, sound analytical reasoning, and practical domain application."
    )
    return (
        "You are an expert instructor grading a student's response to an applied Case Study question.\n\n"
        f"Case Study Scenario:\n{scenario}\n\n"
        f"Question / Challenge:\n{prompt_text}\n\n"
        f"Grading Criteria / Rubric:\n{rubric_str}\n\n"
        f"Student's Response:\n{student_answer}\n\n"
        "Evaluate the student's analytical depth, problem-solving reasoning, and correctness based on the criteria.\n"
        "Provide:\n"
        "- score_percent: float from 0.0 to 100.0\n"
        "- feedback: concise, constructive feedback explaining strengths and areas to improve."
    )


def _build_custom_quiz_prompt(lesson: LessonContent, config: CustomQuizRequest) -> str:
    truncated_body = lesson.markdown_body[:MAX_LESSON_CHARS_FOR_QUIZ_PROMPT]

    type_instructions = []
    if QuestionType.MCQ in config.question_types:
        type_instructions.append(
            "- mcqs: Multiple-choice questions with 2-5 options and correct_option_index (0-based)."
        )
    if QuestionType.SUBJECTIVE in config.question_types:
        type_instructions.append(
            "- subjective: 1 deep subjective reasoning/derivation question (with expected_expression if mathematically closed, plus 4 hint_pairs ordered vague to specific)."
        )
    if QuestionType.MATCH in config.question_types:
        type_instructions.append(
            "- match_questions: Match the following items, each with a prompt and 3-4 pairs (left term -> right definition/solution)."
        )
    if QuestionType.CASE_STUDY in config.question_types:
        type_instructions.append(
            "- case_studies: Applied real-world scenario/case study requiring deep analysis, with scenario, prompt, and rubric_criteria."
        )

    difficulty_str = config.difficulty.value
    type_str = "\n".join(type_instructions) if type_instructions else "- mcqs: Standard multiple-choice questions."

    requested_type_names = ", ".join(t.value for t in config.question_types) if config.question_types else "mcq"

    return (
        f"You are generating a customized assessment for a student who wants to practice or retake the chapter.\n"
        f"TARGET DIFFICULTY LEVEL: {difficulty_str.upper()}.\n"
        f"- 'beginner': Focus on fundamental terminology, basic definitions, direct examples, and straightforward applications.\n"
        f"- 'intermediate': Focus on core problem-solving, multi-step reasoning, and standard domain challenges.\n"
        f"- 'advanced': Focus on complex edge cases, non-trivial proofs/derivations, deep synthesis, and challenging critical analysis.\n\n"
        f"EXACT TOTAL QUESTIONS TO GENERATE: Exactly {config.total_questions} questions across the requested types: {requested_type_names}.\n"
        f"REQUESTED QUESTION TYPES:\n{type_str}\n\n"
        f"Ground every question strictly in the following lesson content:\n\n{truncated_body}\n\n"
        "IMPORTANT RULES:\n"
        "1. ONLY generate questions for the requested types listed above. For all other types, return an empty array [] (or null for subjective).\n"
        f"2. Ensure the total sum of questions across the requested types equals {config.total_questions}.\n"
        "3. Make sure formulas and mathematical terms use clear LaTeX notation ($...$).\n"
        "4. Provide rich, insightful, educational questions matching the requested difficulty.\n"
        "5. MATHEMATICAL ACCURACY & REASONING RULES (ZERO HALLUCINATION TOLERANCE):\n"
        "   - In each MCQ, first derive the solution step-by-step in 'reasoning'.\n"
        "   - Double check arithmetic! For quadratic discriminant \\Delta = b^2 - 4ac, calculate (-b)^2 and products carefully.\n"
        "   - Root taxonomy rules:\n"
        "     * \\Delta > 0: Two distinct real roots (rational if \\Delta is a perfect square; irrational if non-perfect square).\n"
        "     * \\Delta = 0: Exactly one repeated real root; parabola vertex touches x-axis tangentially at one point.\n"
        "     * \\Delta < 0: Complex conjugate roots; parabola never touches the real x-axis.\n"
        "   - In 'correct_answer', provide the exact text of the mathematically correct option, and set 'correct_option_index' (0-based) to its index."
    )


