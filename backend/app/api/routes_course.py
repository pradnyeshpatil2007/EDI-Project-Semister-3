"""
backend/app/api/routes_course.py

FastAPI routes for course lifecycle: start a course, open a node, request a
rephrase. Delegates all real logic to agents/workflow.py, core/state_manager.py,
and agent_personalizer.py — this file should stay thin except for the session
store and state-merging plumbing needed to bridge FastAPI's per-request model
with LangGraph's per-invocation state model.

SESSION STORE: as directed, this is a simple global in-memory dict keyed by
course_id. It is NOT persistent (a process restart loses every in-flight course)
and NOT safe across multiple worker processes/machines — acceptable for now per
explicit instruction, but flagged clearly at the end of this response since it's
the kind of thing that's easy to forget is a placeholder once it's working.

CROSS-FILE DEPENDENCY (flagged for the next file): routes_quiz.py's endpoints are
keyed by node_id alone (GET /api/quiz/{node_id}, POST /api/quiz/{node_id}/submit)
with no course_id in the path — but _SESSION_STORE is keyed by course_id. This
module therefore also maintains _NODE_TO_COURSE, a node_id -> course_id lookup
populated whenever a course's nodes become known (initial generation AND any
later remediation-node injection), and exports both module-level dicts so
routes_quiz.py can `from app.api.routes_course import _SESSION_STORE,
_NODE_TO_COURSE` next turn. This is a real inter-route coupling worth knowing
about before that file is written.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, HTTPException
from starlette.status import HTTP_404_NOT_FOUND, HTTP_423_LOCKED

from app.agents.agent_personalizer import rephrase_section
from app.agents.workflow import graph
from app.schemas.course_schemas import (
    CognitiveProfile,
    CourseGraph,
    CourseGraphState,
    CourseNode,
    LessonContent,
    NodeContentResponse,
    NodeStatus,
    RephraseRequest,
    StartCourseRequest,
    StartCourseResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/course", tags=["course"])

# course_id -> CourseGraphState. Module-level, process-lifetime only. See module
# docstring for the persistence caveats and the routes_quiz.py coupling.
_SESSION_STORE: dict[UUID, CourseGraphState] = {}

# node_id -> course_id. Kept in sync with _SESSION_STORE every time a course's
# node set changes (initial generation, and later remediation-node injection via
# state_manager.inject_remediation_node during quiz submission).
_NODE_TO_COURSE: dict[UUID, UUID] = {}


def _register_nodes(course_id: UUID, course_graph: CourseGraph) -> None:
    """Keeps _NODE_TO_COURSE in sync with every node currently in course_graph."""
    for node in course_graph.nodes:
        _NODE_TO_COURSE[node.node_id] = course_id


async def _merge_graph_result(state: CourseGraphState, result) -> CourseGraphState:
    """
    Normalizes the return value of graph.ainvoke() back into a CourseGraphState.
    LangGraph's exact return shape for a Pydantic-schema StateGraph (a dict of
    merged fields vs. a reconstructed schema instance) varies by version — this
    handles either case defensively rather than assuming one. See the flagged
    note at the end of this response.
    """
    if isinstance(result, CourseGraphState):
        return result
    if isinstance(result, dict):
        return state.model_copy(update=result)
    raise TypeError(f"Unexpected graph.ainvoke() result type: {type(result)}")


def _get_state(course_id: UUID) -> CourseGraphState:
    state = _SESSION_STORE.get(course_id)
    if state is None:
        raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"No course session found for {course_id}")
    return state


def _find_node(course_graph: CourseGraph, node_id: UUID) -> CourseNode:
    for node in course_graph.nodes:
        if node.node_id == node_id:
            return node
    raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"Node {node_id} not found in course")


@router.post("/start", response_model=StartCourseResponse)
async def start_course(payload: StartCourseRequest) -> StartCourseResponse:
    """
    Step 4.1-4.2. Kicks off the LangGraph run through syllabus generation and
    resource hunting (the graph's first two nodes) — later nodes (personalizer
    onward) all early-return {} here since active_node_id is unset on a fresh
    course, so this invocation naturally stops short of lesson/quiz generation.

    Seeds CourseGraphState.course_graph with a placeholder (empty-nodes)
    CourseGraph carrying topic/grade_level/time_budget_minutes, since
    _syllabus_node reads those three values off state.course_graph rather than
    from separate top-level state fields (see agents/workflow.py's docstring for
    why this placeholder approach was chosen over widening the schema).
    """
    placeholder_graph = CourseGraph(
        topic=payload.topic,
        grade_level=payload.profile.academic_status_and_age,
        time_budget_minutes=payload.time_budget_minutes,
        nodes=[],
    )
    initial_state = CourseGraphState(
        course_graph=placeholder_graph,
        user_profile=payload.profile,
        cognitive_profile=CognitiveProfile(user_id=payload.profile.user_id),
    )

    result = await graph.ainvoke(initial_state)
    final_state = await _merge_graph_result(initial_state, result)

    course_id = final_state.course_graph.course_id
    _register_nodes(course_id, final_state.course_graph)
    _SESSION_STORE[course_id] = final_state

    return StartCourseResponse(course_graph=final_state.course_graph)


@router.get("/{course_id}/node/{node_id}", response_model=NodeContentResponse)
async def open_node(course_id: UUID, node_id: UUID) -> NodeContentResponse:
    """
    Step 4.4-4.5. Lazy-triggers Agent 3 + Agent 5 Mode A (and, per this graph's
    fixed linear wiring, Agent 4's quiz generation immediately after) for this
    node if not already generated; 423-locked if the node's prerequisites aren't
    COMPLETED.

    On success, also back-fills node.lesson_content_id / node.quiz_id and moves
    the node's status to ASSESSMENT (the quiz gate is now active for this node,
    per NodeStatus's own docstring) — this is the one place that status
    transition happens, since state_manager.py's apply_quiz_result only handles
    transitions OUT of ASSESSMENT, not the LOCKED/UNLOCKED -> ASSESSMENT move in.

    Re-opening an already-ASSESSMENT node re-runs generation rather than
    returning cached content — the graph is invoked fresh each call. This is a
    simplification (no "already generated, skip regeneration" cache check) worth
    revisiting if repeated Gemini calls on re-open become a cost/latency concern;
    flagged rather than silently addressed since caching introduces its own
    invalidation questions (e.g. should re-opening after a depth-slider change
    regenerate or not) that weren't specified.
    """
    state = _get_state(course_id)
    node = _find_node(state.course_graph, node_id)

    if node.status == NodeStatus.LOCKED:
        raise HTTPException(status_code=HTTP_423_LOCKED, detail=f"Node {node_id} is still locked")

    state.active_node_id = node_id
    result = await graph.ainvoke(state)
    state = await _merge_graph_result(state, result)

    if state.active_lesson is None or state.active_audit is None:
        # Should be unreachable given the LOCKED check above (personalizer/
        # fact_checker_mode_a both key off active_node_id, which is now set),
        # but surfaced as a clear 500 rather than a confusing downstream
        # AttributeError if the graph's behavior ever changes.
        raise HTTPException(status_code=500, detail="Node content generation did not complete")

    node = _find_node(state.course_graph, node_id)  # re-fetch: state may be a new object after merge
    node.lesson_content_id = state.active_lesson.content_id
    if state.active_quiz is not None:
        node.quiz_id = state.active_quiz.quiz_id
    node.status = NodeStatus.ASSESSMENT

    _register_nodes(course_id, state.course_graph)
    _SESSION_STORE[course_id] = state

    return NodeContentResponse(lesson=state.active_lesson, audit=state.active_audit)


@router.post("/{course_id}/node/{node_id}/rephrase", response_model=LessonContent)
async def rephrase_node_section(course_id: UUID, node_id: UUID, payload: RephraseRequest) -> LessonContent:
    """
    Step 4.6 highlight-rephrase handler. Calls agent_personalizer.rephrase_section
    directly (NOT through the compiled graph — this is a targeted, single-agent
    operation outside the linear Section 3 flow, same as the workflow.py docstring
    already flagged), passing state.user_profile as the required third argument.
    """
    state = _get_state(course_id)
    _find_node(state.course_graph, node_id)  # 404s if the node doesn't exist at all

    if state.active_lesson is None or state.active_lesson.node_id != node_id:
        raise HTTPException(
            status_code=409,
            detail=f"Node {node_id} has no active lesson loaded — open the node before requesting a rephrase",
        )

    updated_lesson = await rephrase_section(state.active_lesson, payload, state.user_profile)
    state.active_lesson = updated_lesson
    _SESSION_STORE[course_id] = state

    return updated_lesson