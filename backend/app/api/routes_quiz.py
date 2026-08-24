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
from uuid import UUID

from fastapi import APIRouter, HTTPException
from starlette.status import HTTP_404_NOT_FOUND, HTTP_409_CONFLICT

from app.agents.agent_quiz import grade_submission
from app.api.routes_course import _NODE_TO_COURSE, _SESSION_STORE, _register_nodes
from app.core.state_manager import apply_quiz_result
from app.schemas.course_schemas import (
    CourseGraphState,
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
    routes_course.py session store, or 404s if either lookup misses."""
    course_id = _NODE_TO_COURSE.get(node_id)
    if course_id is None:
        raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"Node {node_id} not found")

    state = _SESSION_STORE.get(course_id)
    if state is None:
        raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"No course session found for node {node_id}")

    return state


def _get_active_quiz_for_node(state: CourseGraphState, node_id: UUID) -> QuizPackage:
    """
    Retrieves the internal QuizPackage for node_id from state.active_quiz.
    Requires active_quiz.node_id == node_id — i.e. this node must be the one
    most recently opened via routes_course.open_node(), since that's the only
    place a QuizPackage gets generated and stored (see module docstring's
    flagged limitation).
    """
    if state.active_quiz is None or state.active_quiz.node_id != node_id:
        raise HTTPException(
            status_code=HTTP_409_CONFLICT,
            detail=f"No active quiz for node {node_id} — open the node first to generate one",
        )
    return state.active_quiz


def _to_public_quiz_package(package: QuizPackage) -> PublicQuizPackage:
    """Strips correct_option_index from every MCQ and drops the subjective
    question's expected_expression + hints entirely, per the answer-key-stripped
    contract PublicQuizPackage exists to guarantee."""
    return PublicQuizPackage(
        quiz_id=package.quiz_id,
        node_id=package.node_id,
        mcqs=[
            PublicMCQQuestion(question_id=mcq.question_id, prompt=mcq.prompt, options=mcq.options)
            for mcq in package.mcqs
        ],
        subjective_prompt=package.subjective.prompt,
        hint_texts=[hint.text for hint in package.subjective.hints] # Extract text only
    )


@router.get("/{node_id}", response_model=PublicQuizPackage)
async def get_quiz(node_id: UUID) -> PublicQuizPackage:
    """Step 4.7. Returns the answer-key-stripped quiz for an ASSESSMENT-status node."""
    state = _get_state_for_node(node_id)
    package = _get_active_quiz_for_node(state, node_id)
    return _to_public_quiz_package(package)


@router.post("/{node_id}/submit", response_model=QuizResult)
async def submit_quiz(node_id: UUID, submission: QuizSubmission) -> QuizResult:
    """
    Step 4.8. Grades via agent_quiz.grade_submission, then routes the result
    through state_manager.apply_quiz_result for the COMPLETED/REMEDIATION/
    injection/HUMAN_REVIEW branch. apply_quiz_result is async (it may call Agent
    1's author_remediation_node on a bounded double-failure), so it's awaited
    here — matching the async chain established when state_manager.py and
    agent_syllabus.py were built.

    After apply_quiz_result mutates state.course_graph in place (possibly adding
    a new remediation CourseNode), _register_nodes re-syncs _NODE_TO_COURSE so
    a freshly-injected remediation node is immediately resolvable by future
    routes_course.open_node() / routes_quiz.get_quiz() calls on its own node_id.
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

    result = await grade_submission(package, submission)
    state = await apply_quiz_result(state, result)

    _register_nodes(course_id, state.course_graph)
    _SESSION_STORE[course_id] = state

    return result
