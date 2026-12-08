"""
backend/app/agents/workflow.py

Compiles the 5-agent LangGraph StateGraph exactly as diagrammed in blueprint
Section 3. Each function below is a thin adapter: unpack CourseGraphState,
call the real agent function, return a partial-state dict for LangGraph to merge.

Two established interface facts baked into these adapters:

1. agent_fact_checker.audit_content MUTATES the LessonContent object passed to it
   in place (on a CORRECTED verdict) rather than returning corrected text through
   ContentAuditResult. Since CourseGraphState is a Pydantic BaseModel instance
   passed by reference through a single graph run (LangGraph does not deep-copy
   state between nodes in the same invocation), state.active_lesson already
   reflects any correction the moment audit_content returns — _fact_checker_mode_a_node
   does NOT re-assign "active_lesson" in its returned partial-state dict, precisely
   because doing so would be redundant with (not additive to) the in-place mutation.

2. agent_personalizer.rephrase_section requires a UserProfile as its third
   argument. This graph's own personalizer node (_personalizer_node) only ever
   calls generate_lesson — matching the original adapter's single responsibility
   of the lazy first-load path (Step 4.4) — so rephrase_section is never invoked
   from within this compiled graph at all; it's called directly from
   routes_course.py's rephrase endpoint (Phase 3), which has state.user_profile
   available and must pass it through there. Flagged here so the omission from
   this file doesn't read as an oversight.

Single-node lazy-trigger scope: only fields relevant to the CURRENTLY active node
(state.active_node_id) are threaded through personalizer / fact_checker_mode_a /
assessment_generator — this mirrors the original skeleton's early-return-on-None
guards exactly, so a single graph.ainvoke() run started fresh from syllabus
generation naturally no-ops through the lesson/quiz stages until a caller sets
active_node_id on a subsequent invocation (i.e. when the student opens a node).
"""

import logging

from langgraph.graph import END, StateGraph

from app.agents.agent_fact_checker import audit_content
from app.agents.agent_hunter import hunt_all_resources
from app.agents.agent_personalizer import generate_lesson
from app.agents.agent_quiz import generate_quiz
from app.agents.agent_syllabus import generate_syllabus
from app.core.state_manager import apply_quiz_result
from app.core.status_tracker import set_course_status
from app.schemas.course_schemas import CourseGraphState, DepthLevel, ResourcePayload

logger = logging.getLogger(__name__)



async def _syllabus_node(state: CourseGraphState) -> dict:
    """
    Adapter for Agent 1 — see agent_syllabus.generate_syllabus.
    """
    course_id = state.course_graph.course_id

    # Bug fix: Only run syllabus decomposition if nodes have not yet been generated.
    # Otherwise, opening a node would re-invoke the entire graph and wipe the course graph!
    if state.course_graph.nodes:
        return {}

    set_course_status(course_id, "Generating syllabus", step="syllabus_architect")
    graph = await generate_syllabus(
        topic=state.course_graph.topic,
        profile=state.user_profile,
        time_budget_minutes=state.course_graph.time_budget_minutes,
        course_id=course_id,
        is_infinite_budget=getattr(state.course_graph, "is_infinite_budget", False),
        document_manifest=getattr(state, "document_manifest", None),
    )
    graph.course_id = course_id
    return {"course_graph": graph}


async def _hunter_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 2 — see agent_hunter.hunt_all_resources."""
    course_id = state.course_graph.course_id

    # Bug fix: If resources were already harvested for this course session, do not re-run full hunt.
    if state.resources:
        return {}

    set_course_status(course_id, "Hunting resources", step="resource_hunter")
    resources = await hunt_all_resources(state.course_graph)
    return {"resources": resources}  # merged via merge_resources reducer


async def _personalizer_node(state: CourseGraphState) -> dict:
    """
    Adapter for Agent 3 — only meaningful once active_node_id is set (lazy
    trigger, Step 4.4).
    """
    if state.active_node_id is None:
        return {}

    course_id = state.course_graph.course_id
    set_course_status(course_id, "Personalizing lesson", step="personalizer", node_id=state.active_node_id)

    active_node = next((n for n in state.course_graph.nodes if n.node_id == state.active_node_id), None)
    active_title = active_node.title if active_node else ""
    is_orientation = getattr(active_node, "is_orientation", False) if active_node else False

    prereq_ids = set(active_node.prerequisite_ids) if active_node else set()
    prereq_titles = [n.title for n in state.course_graph.nodes if n.node_id in prereq_ids]
    all_titles = [n.title for n in state.course_graph.nodes]

    sources: list[ResourcePayload] = [
        r for r in state.resources.values() if r.node_id == state.active_node_id
    ]
    lesson = await generate_lesson(
        node_id=state.active_node_id,
        sources=sources,
        profile=state.user_profile,
        depth=DepthLevel.STANDARD,
        cognitive_profile=state.cognitive_profile,
        node_title=active_title,
        prerequisite_titles=prereq_titles,
        all_course_titles=all_titles,
        is_orientation=is_orientation,
    )
    return {"active_lesson": lesson}


async def _fact_checker_mode_a_node(state: CourseGraphState) -> dict:
    """
    Adapter for Agent 5 Mode A — gates lesson delivery (Step 4.5).
    """
    if state.active_lesson is None:
        return {}

    course_id = state.course_graph.course_id
    set_course_status(course_id, "Auditing content", step="fact_checker_mode_a", node_id=state.active_node_id)

    sources: list[ResourcePayload] = [
        r for r in state.resources.values() if r.node_id == state.active_lesson.node_id
    ]
    audit = await audit_content(state.active_lesson, sources)
    return {"active_audit": audit}


async def _quiz_generator_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 4 (generation half) — Step 4.7."""
    if state.active_lesson is None:
        return {}

    active_node = next((n for n in state.course_graph.nodes if n.node_id == state.active_node_id), None)
    if active_node and (not getattr(active_node, "requires_quiz", True) or getattr(active_node, "is_orientation", False)):
        logger.info("Node %r requires no quiz or is an orientation node — skipping quiz generation.", getattr(active_node, "title", ""))
        return {}

    course_id = state.course_graph.course_id
    set_course_status(course_id, "Generating quiz", step="assessment_generator", node_id=state.active_node_id)

    quiz = await generate_quiz(state.active_lesson)
    return {"active_quiz": quiz}


async def _gatekeeper_node(state: CourseGraphState) -> dict:
    """
    State Machine Gatekeeper — the final box in the Section 3 diagram.
    """
    course_id = state.course_graph.course_id
    if state.last_quiz_result is None:
        # Step completed successfully
        set_course_status(course_id, "Completed", step="completed", node_id=state.active_node_id)
        return {}

    set_course_status(course_id, "Evaluating assessment", step="gatekeeper", node_id=state.active_node_id)
    updated = await apply_quiz_result(state, state.last_quiz_result)
    set_course_status(course_id, "Completed", step="completed", node_id=state.active_node_id)
    return {"course_graph": updated.course_graph}


def build_graph() -> StateGraph:
    """
    Compiles the StateGraph. Call once at app startup (see main.py); the compiled
    graph is stateless/reusable across requests — per-request data lives entirely
    in the CourseGraphState passed to .invoke()/.astream().
    """
    workflow = StateGraph(CourseGraphState)

    workflow.add_node("syllabus_architect", _syllabus_node)
    workflow.add_node("resource_hunter", _hunter_node)
    workflow.add_node("personalizer", _personalizer_node)
    workflow.add_node("fact_checker_mode_a", _fact_checker_mode_a_node)
    workflow.add_node("assessment_generator", _quiz_generator_node)
    workflow.add_node("gatekeeper", _gatekeeper_node)

    workflow.set_entry_point("syllabus_architect")
    workflow.add_edge("syllabus_architect", "resource_hunter")
    workflow.add_edge("resource_hunter", "personalizer")
    workflow.add_edge("personalizer", "fact_checker_mode_a")
    workflow.add_edge("fact_checker_mode_a", "assessment_generator")
    workflow.add_edge("assessment_generator", "gatekeeper")
    workflow.add_edge("gatekeeper", END)

    return workflow.compile()


graph = build_graph()