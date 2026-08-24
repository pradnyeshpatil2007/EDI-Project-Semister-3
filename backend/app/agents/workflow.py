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

from langgraph.graph import END, StateGraph

from app.agents.agent_fact_checker import audit_content
from app.agents.agent_hunter import hunt_all_resources
from app.agents.agent_personalizer import generate_lesson
from app.agents.agent_quiz import generate_quiz
from app.agents.agent_syllabus import generate_syllabus
from app.core.state_manager import apply_quiz_result
from app.schemas.course_schemas import CourseGraphState, DepthLevel, ResourcePayload


async def _syllabus_node(state: CourseGraphState) -> dict:
    """
    Adapter for Agent 1 — see agent_syllabus.generate_syllabus.

    Reads topic/time_budget_minutes off state.course_graph itself rather than
    from separate state fields (CourseGraphState carries no standalone topic/
    time_budget fields). This means the caller that first constructs
    CourseGraphState (routes_course.py's /start endpoint, Phase 3) must seed
    state.course_graph as a placeholder — CourseGraph(topic=..., grade_level=...,
    time_budget_minutes=..., nodes=[]) — since course_graph is a required
    (non-Optional) field on CourseGraphState and generate_syllabus needs both
    values before it can produce the real node list.
    """
    graph = await generate_syllabus(
        topic=state.course_graph.topic,
        profile=state.user_profile,
        time_budget_minutes=state.course_graph.time_budget_minutes,
    )
    return {"course_graph": graph}


async def _hunter_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 2 — see agent_hunter.hunt_all_resources."""
    resources = await hunt_all_resources(state.course_graph)
    return {"resources": resources}  # merged via merge_resources reducer


async def _personalizer_node(state: CourseGraphState) -> dict:
    """
    Adapter for Agent 3 — only meaningful once active_node_id is set (lazy
    trigger, Step 4.4). Only calls generate_lesson — the initial-load path — not
    regenerate_at_depth or rephrase_section, both of which are Step 4.6 follow-up
    operations invoked directly from routes_course.py once a lesson already
    exists, not part of this graph's linear Section 3 flow.

    Depth defaults to DepthLevel.STANDARD: CourseGraphState carries no
    "requested depth" field for an initial load, so the first-ever lesson for a
    node is always generated at STANDARD; changing depth afterward is Agent 3's
    separate regenerate_at_depth path (Step 4.6), outside this graph.
    """
    if state.active_node_id is None:
        return {}

    sources: list[ResourcePayload] = [
        r for r in state.resources.values() if r.node_id == state.active_node_id
    ]
    lesson = await generate_lesson(
        node_id=state.active_node_id,
        sources=sources,
        profile=state.user_profile,
        depth=DepthLevel.STANDARD,
    )
    return {"active_lesson": lesson}


async def _fact_checker_mode_a_node(state: CourseGraphState) -> dict:
    """
    Adapter for Agent 5 Mode A — gates lesson delivery (Step 4.5).

    Does NOT return "active_lesson" in its partial-state dict even on a
    CORRECTED verdict: audit_content mutates state.active_lesson in place, so
    state already reflects the correction by the time this function returns.
    Only active_audit needs to be threaded through as a genuine new value.
    """
    if state.active_lesson is None:
        return {}

    sources: list[ResourcePayload] = [
        r for r in state.resources.values() if r.node_id == state.active_lesson.node_id
    ]
    audit = await audit_content(state.active_lesson, sources)
    return {"active_audit": audit}


async def _quiz_generator_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 4 (generation half) — Step 4.7."""
    if state.active_lesson is None:
        return {}
    quiz = await generate_quiz(state.active_lesson)
    return {"active_quiz": quiz}


async def _gatekeeper_node(state: CourseGraphState) -> dict:
    """
    State Machine Gatekeeper — the final box in the Section 3 diagram. Applies
    depth cap + concurrency reducers; delegates the actual branch logic to
    core/state_manager.apply_quiz_result, which is async (it may call Agent 1's
    author_remediation_node on a bounded double-failure) and so is awaited here.
    """
    if state.last_quiz_result is None:
        return {}
    updated = await apply_quiz_result(state, state.last_quiz_result)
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