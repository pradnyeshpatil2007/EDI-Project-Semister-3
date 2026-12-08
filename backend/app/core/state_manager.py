"""
backend/app/core/state_manager.py

Single source of truth for DAG node lock/unlock transitions (Step 4.8) and the
bounded remediation sub-graph injection logic. Every agent calls into this module
rather than mutating CourseNode.status directly, so the transition rules stay in
exactly one place.

Failure-counting design note: the schema has no dedicated "consecutive failures"
counter on CourseNode, so this module uses NodeStatus itself as that signal —
node.status == REMEDIATION means "this node has already failed once and is on a
retry." That's what distinguishes a Single Failure (first time landing here) from
a Double Failure (already in REMEDIATION, failing again): the FIRST failure moves
ASSESSMENT -> REMEDIATION without touching injection_depth; only a SECOND
consecutive failure (status already REMEDIATION) triggers the injection_depth-gated
branch (bounded sub-graph injection, or HUMAN_REVIEW once the cap is hit).

ASYNC NOTE: apply_quiz_result and inject_remediation_node are both async because
inject_remediation_node calls agent_syllabus.author_remediation_node, which makes a
real Gemini call. Callers (routes_quiz.py in Phase 3) must `await` apply_quiz_result.
"""

from uuid import UUID

from app.agents.agent_syllabus import author_remediation_node
from app.core.config import get_settings
from app.schemas.course_schemas import (
    CourseGraphState,
    CourseNode,
    NodeStatus,
    QuizResult,
)

# Fallback pacing for a remediation node if agent_syllabus can't be reached
# synchronously from this call site (see inject_remediation_node for details).
_REMEDIATION_ESTIMATED_MINUTES = 10


def unlock_dependent_nodes(state: CourseGraphState, completed_node_id: UUID) -> list[UUID]:
    """
    Scans course_graph.nodes for any LOCKED node whose prerequisite_ids are now
    all COMPLETED, and flips them to UNLOCKED.

    Inputs:  state (read/write), completed_node_id (the node that just passed —
             expected to already be marked COMPLETED on state.course_graph by the
             time this is called; see apply_quiz_result).
    Outputs: list of node_ids that were newly unlocked (for SSE/websocket push
             to DagCanvas.tsx so the frontend can animate the unlock).

    Purely synchronous — no LLM/IO calls are involved in a lock/unlock scan, so
    this stays a plain function even though its caller (apply_quiz_result) is async.
    """
    completed_ids = {
        node.node_id for node in state.course_graph.nodes if node.status == NodeStatus.COMPLETED
    }

    newly_unlocked: list[UUID] = []
    for node in state.course_graph.nodes:
        if node.status != NodeStatus.LOCKED:
            continue
        if set(node.prerequisite_ids).issubset(completed_ids):
            node.status = NodeStatus.UNLOCKED
            newly_unlocked.append(node.node_id)

    return newly_unlocked


async def apply_quiz_result(state: CourseGraphState, result: QuizResult) -> CourseGraphState:
    """
    The Step 4.8 decision tree. Mutates and returns state. Also back-fills
    result.resulting_node_status (and result.remediation_notes where applicable) so
    callers — notably routes_quiz.py, which returns this same QuizResult object to
    the frontend — reflect the real outcome rather than agent_quiz.py's ASSESSMENT
    placeholder.

    Branches:
      - result.passed                                  -> COMPLETED, unlock_dependent_nodes()
      - not passed, node.status != REMEDIATION          -> single failure: REMEDIATION,
                                                             remediation notes appended
      - not passed, node.status == REMEDIATION already, and
        node.injection_depth < settings.max_injection_depth
                                                          -> double failure, under cap:
                                                             bounded sub-graph injection
      - not passed, node.status == REMEDIATION already, and
        node.injection_depth >= settings.max_injection_depth
                                                          -> double failure, at cap:
                                                             HUMAN_REVIEW, execution paused

    ASYNC: awaits inject_remediation_node on the double-failure-under-cap branch,
    since that path makes a real Gemini call via agent_syllabus.author_remediation_node.
    Callers must `await apply_quiz_result(...)`.
    """
    settings = get_settings()
    node = _find_node(state, result.node_id)

    if result.passed:
        node.status = NodeStatus.COMPLETED
        unlock_dependent_nodes(state, node.node_id)
        result.resulting_node_status = NodeStatus.COMPLETED
        result.remediation_notes = None
        return state

    # If the node was ALREADY completed previously (e.g. user is taking a practice / custom retake quiz),
    # preserve COMPLETED status rather than demoting or locking the node.
    if node.status == NodeStatus.COMPLETED:
        result.resulting_node_status = NodeStatus.COMPLETED
        result.remediation_notes = _build_remediation_notes(node, result)
        return state

    is_first_failure = node.status != NodeStatus.REMEDIATION

    if is_first_failure:
        node.status = NodeStatus.REMEDIATION
        result.remediation_notes = _build_remediation_notes(node, result)
        result.resulting_node_status = NodeStatus.REMEDIATION
        return state

    # Second (or later) consecutive failure on this node.
    if node.injection_depth < settings.max_injection_depth:
        await inject_remediation_node(state, node)
        result.remediation_notes = _build_remediation_notes(node, result)
        result.resulting_node_status = node.status  # LOCKED — set inside inject_remediation_node
    else:
        node.status = NodeStatus.HUMAN_REVIEW
        result.remediation_notes = _build_remediation_notes(node, result)
        result.resulting_node_status = NodeStatus.HUMAN_REVIEW

    return state


async def inject_remediation_node(state: CourseGraphState, failed_node: CourseNode) -> CourseNode:
    """
    Bounded Sub-Graph Injection (Step 4.8). Creates a new prerequisite CourseNode,
    inserts it directly before `failed_node` in the DAG, and increments
    failed_node.injection_depth.

    Inputs:  state, failed_node (the node the student double-failed).
    Outputs: the newly created remediation CourseNode.

    ASYNC: awaits agent_syllabus.author_remediation_node, which makes a real Gemini
    call to author a title/pacing grounded in the failed node, rather than a
    generic placeholder. Content (LessonContent, QuizPackage) is populated later,
    on-demand, the same lazy way as any other node (Step 4.4) once the student
    opens it. The new node starts UNLOCKED rather than LOCKED: by construction,
    failed_node's own original prerequisites must already be COMPLETED (that's how
    the student reached failed_node in the first place), so the remediation node
    has nothing further blocking it.
    """
    new_node = await author_remediation_node(failed_node)
    new_node.status = NodeStatus.UNLOCKED
    new_node.prerequisite_ids = []
    new_node.is_bridge_node = False
    if new_node.estimated_minutes <= 0:
        new_node.estimated_minutes = _REMEDIATION_ESTIMATED_MINUTES

    failed_node.prerequisite_ids.append(new_node.node_id)
    failed_node.injection_depth += 1
    failed_node.status = NodeStatus.LOCKED

    state.course_graph.nodes.append(new_node)
    return new_node


def _build_remediation_notes(node: CourseNode, result: QuizResult) -> str:
    """
    Human-readable remediation note attached to a failing QuizResult. Kept as a
    plain templated string rather than an LLM call — this needs to be synchronous
    and always available even if the AI engine is degraded, since it's part of the
    core state-transition path rather than content generation.
    """
    settings = get_settings()
    base = (
        f"Scored {result.score_percent:.0f}% on \"{node.title}\" "
        f"(needs {settings.quiz_pass_threshold_percent:.0f}% to pass)."
    )
    if result.incorrect_topics:
        topics_str = "\n\n".join(result.incorrect_topics)
        return (
            f"{base}\n\n"
            f"Topics and concepts requiring review:\n\n{topics_str}\n\n"
            "Review the lesson above or use the Depth Slider / Rephrase tool for simpler re-explanations before retrying."
        )
    return f"{base} Review the flagged concepts before retrying."


def _find_node(state: CourseGraphState, node_id: UUID) -> CourseNode:
    """Internal helper — raises if node_id isn't present in the current graph."""
    for node in state.course_graph.nodes:
        if node.node_id == node_id:
            return node
    raise KeyError(f"Node {node_id} not found in course graph")


# Re-exported for discoverability — actual reducer implementations live alongside the
# schemas they merge, in app/schemas/course_schemas.py (Section 9).
from app.schemas.course_schemas import merge_resources, merge_telemetry  # noqa: E402,F401