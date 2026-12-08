"""
backend/app/api/routes_quiz.py

FastAPI routes for the assessment gate. Always serves PublicQuizPackage /
PublicMCQQuestion (Section 10 schemas) — never the internal QuizPackage directly,
since that carries the answer key.

ROUTE COUPLING: these endpoints are keyed by node_id alone (no course_id in the
path), but session state lives in routes_course.py's _SESSION_STORE, which is
keyed by course_id. This module imports both _SESSION_STORE and _NODE_TO_COURSE
from routes_course.py directly (an established, deliberate coupling — see that
file's docstring) to resolve node_id -> course_id -> CourseGraphState.

QUIZ SOURCE OF TRUTH: the internal QuizPackage (with its answer key) is read from
state.active_quiz, which routes_course.py's open_node() populates and persists
whenever a node is opened (Step 4.4-4.5, immediately followed by Agent 4's
generation in this graph's fixed linear wiring). There is no per-node quiz
storage independent of "whichever node was most recently opened" — see the
flagged limitation at the end of this response.
"""

import logging
import random
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from starlette.status import HTTP_404_NOT_FOUND, HTTP_409_CONFLICT

from app.agents.agent_quiz import generate_custom_quiz, grade_submission
from app.api.routes_course import _NODE_TO_COURSE, _SESSION_STORE, _register_nodes
from app.core.course_cache import (
    delete_cached_assessment_card,
    get_cached_assessment_cards,
    get_cached_node,
    save_cached_assessment_card,
    update_cached_quiz,
)
from app.core.course_persistence import persist_course_to_disk
from app.core.state_manager import apply_quiz_result
from app.tools.sanitizer import normalize_latex_math
from app.schemas.course_schemas import (
    AssessmentCard,
    CourseGraphState,
    CustomQuizRequest,
    PublicCaseStudyQuestion,
    PublicMatchQuestion,
    PublicMCQQuestion,
    PublicQuizPackage,
    QuizPackage,
    QuizResult,
    QuizSubmission,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/quiz", tags=["quiz"])


def _get_state_for_node(node_id: UUID) -> CourseGraphState:
    """Resolves node_id -> course_id -> CourseGraphState via the imported
    routes_course.py session store or disk persistence, or 404s if not found."""
    target_str = str(node_id)
    # 1. Search in-memory session store
    for cid, s in _SESSION_STORE.items():
        for node in s.course_graph.nodes:
            if node.node_id == node_id or str(node.node_id) == target_str:
                _NODE_TO_COURSE[node_id] = cid
                return s

    # 2. Search persisted courses on disk
    from app.core.course_persistence import COURSES_DIR, load_course_from_disk
    if COURSES_DIR.exists():
        for folder in COURSES_DIR.iterdir():
            if folder.is_dir():
                disk_state = load_course_from_disk(folder.name)
                if disk_state:
                    _SESSION_STORE[disk_state.course_graph.course_id] = disk_state
                    _register_nodes(disk_state.course_graph.course_id, disk_state.course_graph)
                    for node in disk_state.course_graph.nodes:
                        if node.node_id == node_id or str(node.node_id) == target_str:
                            _NODE_TO_COURSE[node_id] = disk_state.course_graph.course_id
                            return disk_state

    raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"Node {node_id} not found in any course")



def _get_active_quiz_for_node(state: CourseGraphState, node_id: UUID) -> QuizPackage:
    """
    Retrieves the internal QuizPackage for node_id from state.active_quiz,
    falling back to disk cache if available.
    """
    node = next((n for n in state.course_graph.nodes if n.node_id == node_id or str(n.node_id) == str(node_id)), None)
    if node and (not getattr(node, "requires_quiz", True) or getattr(node, "is_orientation", False)):
        raise HTTPException(
            status_code=400,
            detail=f"Node {node_id} is an orientation chapter and requires no quiz. Use the Complete Orientation button to proceed.",
        )

    if state.active_quiz is not None and (state.active_quiz.node_id == node_id or str(state.active_quiz.node_id) == str(node_id)):
        return state.active_quiz

    # Fallback to cached quiz from logs/
    course_id = state.course_graph.course_id
    cached = get_cached_node(course_id, node_id)
    if cached and cached.quiz:
        state.active_quiz = cached.quiz
        return state.active_quiz

    raise HTTPException(
        status_code=HTTP_409_CONFLICT,
        detail=f"No active quiz for node {node_id} — open the node first to generate one",
    )


def to_public_quiz_package(package: QuizPackage) -> PublicQuizPackage:
    """Strips correct_option_index from every MCQ, shuffles match right items,
    drops expected_expression + hints details per answer-key-stripped contract,
    and normalizes LaTeX mathematical notation for frontend rendering."""
    match_questions: list[PublicMatchQuestion] = []
    for mq in package.match_questions:
        left_items = [normalize_latex_math(p.left) for p in mq.pairs]
        shuffled_rights = [normalize_latex_math(p.right) for p in mq.pairs]
        # Deterministic shuffle seeded by quiz_id and question_id
        rng = random.Random(str(package.quiz_id) + str(mq.question_id))
        rng.shuffle(shuffled_rights)
        match_questions.append(
            PublicMatchQuestion(
                question_id=mq.question_id,
                prompt=normalize_latex_math(mq.prompt),
                left_items=left_items,
                right_items=shuffled_rights,
            )
        )

    case_studies = [
        PublicCaseStudyQuestion(
            question_id=cs.question_id,
            scenario=normalize_latex_math(cs.scenario),
            prompt=normalize_latex_math(cs.prompt),
        )
        for cs in package.case_studies
    ]

    return PublicQuizPackage(
        quiz_id=package.quiz_id,
        node_id=package.node_id,
        mcqs=[
            PublicMCQQuestion(
                question_id=mcq.question_id,
                prompt=normalize_latex_math(mcq.prompt),
                options=[normalize_latex_math(opt) for opt in mcq.options],
            )
            for mcq in package.mcqs
        ],
        subjective_prompt=normalize_latex_math(package.subjective.prompt) if package.subjective else None,
        hint_texts=[normalize_latex_math(hint.text) for hint in package.subjective.hints] if package.subjective else [],
        match_questions=match_questions,
        case_studies=case_studies,
        difficulty=package.difficulty,
    )


_to_public_quiz_package = to_public_quiz_package


@router.get("/{node_id}", response_model=PublicQuizPackage)
async def get_quiz(node_id: UUID) -> PublicQuizPackage:
    """Step 4.7. Returns the answer-key-stripped quiz for an ASSESSMENT-status node."""
    state = _get_state_for_node(node_id)
    package = _get_active_quiz_for_node(state, node_id)
    return _to_public_quiz_package(package)


@router.post("/{node_id}/custom", response_model=PublicQuizPackage)
async def create_custom_quiz(node_id: UUID, config: CustomQuizRequest) -> PublicQuizPackage:
    """
    Generates a customized retake or practice assessment for a node with user-chosen
    difficulty, total questions, and question types (MCQ, Subjective, Match, Case Study).
    Allows unlimited fresh test generation.
    """
    state = _get_state_for_node(node_id)
    course_id = state.course_graph.course_id
    from app.core.agent_trace_logger import set_current_topic_context

    set_current_topic_context(state.course_graph.topic)

    cached_node = get_cached_node(course_id, node_id)
    lesson = (cached_node.lesson if cached_node and cached_node.lesson else None) or state.active_lesson

    if lesson is None or str(lesson.node_id) != str(node_id):
        raise HTTPException(
            status_code=400,
            detail=f"Lesson content for node {node_id} is not loaded. Please open the node first.",
        )

    package = await generate_custom_quiz(lesson, config)
    state.active_quiz = package
    _SESSION_STORE[course_id] = state

    # Persist in disk cache
    update_cached_quiz(course_id, node_id, package)

    return _to_public_quiz_package(package)


@router.post("/{node_id}/submit", response_model=QuizResult)
async def submit_quiz(node_id: UUID, submission: QuizSubmission) -> QuizResult:
    """
    Step 4.8. Grades via agent_quiz.grade_submission (multimodal LLM evaluation,
    rubric grading, and deep concept re-explanation), creates a persistent
    interactive AssessmentCard for the lesson reader, and routes the result
    through state_manager.apply_quiz_result.
    """
    course_id = _NODE_TO_COURSE.get(node_id)
    if course_id is None:
        raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"Node {node_id} not found")

    state = _get_state_for_node(node_id)
    package = _get_active_quiz_for_node(state, node_id)

    if submission.quiz_id != package.quiz_id:
        raise HTTPException(
            status_code=HTTP_409_CONFLICT,
            detail=f"Submission quiz_id {submission.quiz_id} does not match active quiz {package.quiz_id} for node {node_id}",
        )

    from app.core.agent_trace_logger import set_current_topic_context

    set_current_topic_context(state.course_graph.topic)

    cached_node = get_cached_node(course_id, node_id)
    lesson = (cached_node.lesson if cached_node and cached_node.lesson else None) or state.active_lesson

    result = await grade_submission(package, submission, lesson=lesson)
    state = await apply_quiz_result(state, result)

    # Persist AssessmentCard in node cache & in-memory lesson
    if result.assessment_card is not None:
        save_cached_assessment_card(course_id, node_id, result.assessment_card)
        if state.active_lesson and (
            state.active_lesson.node_id == node_id or str(state.active_lesson.node_id) == str(node_id)
        ):
            state.active_lesson.test_cards = [result.assessment_card] + [
                c for c in state.active_lesson.test_cards if c.card_id != result.assessment_card.card_id
            ]

    _register_nodes(course_id, state.course_graph)
    _SESSION_STORE[course_id] = state
    persist_course_to_disk(state.course_graph, state.user_profile)

    return result


@router.get("/{node_id}/cards", response_model=list[AssessmentCard])
async def get_node_assessment_cards(node_id: UUID) -> list[AssessmentCard]:
    """Returns all saved interactive assessment cards for this chapter."""
    state = _get_state_for_node(node_id)
    course_id = state.course_graph.course_id
    return get_cached_assessment_cards(course_id, node_id)


@router.delete("/{node_id}/cards/{card_id}")
async def delete_node_assessment_card(node_id: UUID, card_id: UUID) -> dict[str, Any]:
    """Deletes a saved assessment card from this chapter's lesson history."""
    state = _get_state_for_node(node_id)
    course_id = state.course_graph.course_id

    deleted = delete_cached_assessment_card(course_id, node_id, card_id)
    if not deleted:
        raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"Assessment card {card_id} not found")

    # Sync in-memory session lesson
    if state.active_lesson and (
        state.active_lesson.node_id == node_id or str(state.active_lesson.node_id) == str(node_id)
    ):
        state.active_lesson.test_cards = [
            c for c in state.active_lesson.test_cards if str(c.card_id) != str(card_id)
        ]

    return {"deleted": True, "card_id": str(card_id)}

