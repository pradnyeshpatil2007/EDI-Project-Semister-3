"""
backend/app/agents/workflow.py

Compiles the 5-agent LangGraph StateGraph exactly as diagrammed in blueprint
Section 3. Each function below is a thin adapter: unpack CourseGraphState,
call the real agent function, return a partial-state dict for LangGraph to merge.
"""

from langgraph.graph import END, StateGraph

from app.agents.agent_fact_checker import audit_content, audit_math
from app.agents.agent_hunter import hunt_all_resources
from app.agents.agent_personalizer import generate_lesson
from app.agents.agent_quiz import generate_quiz, grade_submission
from app.agents.agent_syllabus import generate_syllabus
from app.core.state_manager import apply_quiz_result
from app.schemas.course_schemas import CourseGraphState


async def _syllabus_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 1 — see agent_syllabus.generate_syllabus."""
    # TODO: graph = await generate_syllabus(topic, state.user_profile, time_budget)
    # TODO: return {"course_graph": graph}
    raise NotImplementedError


async def _hunter_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 2 — see agent_hunter.hunt_all_resources."""
    resources = await hunt_all_resources(state.course_graph)
    return {"resources": resources}  # merged via merge_resources reducer


async def _personalizer_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 3 — only meaningful once active_node_id is set (lazy trigger)."""
    if state.active_node_id is None:
        return {}
    # TODO: sources = [r for r in state.resources.values() if r.node_id == state.active_node_id]
    # TODO: lesson = await generate_lesson(state.active_node_id, sources, state.user_profile)
    # TODO: return {"active_lesson": lesson}
    raise NotImplementedError


async def _fact_checker_mode_a_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 5 Mode A — gates lesson delivery (Step 4.5)."""
    if state.active_lesson is None:
        return {}
    # TODO: sources = [...] (same filter as above)
    # TODO: audit = await audit_content(state.active_lesson, sources)
    # TODO: return {"active_audit": audit}
    raise NotImplementedError


async def _quiz_generator_node(state: CourseGraphState) -> dict:
    """Adapter for Agent 4 (generation half) — Step 4.7."""
    if state.active_lesson is None:
        return {}
    quiz = await generate_quiz(state.active_lesson)
    return {"active_quiz": quiz}


async def _gatekeeper_node(state: CourseGraphState) -> dict:
    """State Machine Gatekeeper — the final box in the Section 3 diagram. Applies
    depth cap + concurrency reducers; delegates the actual branch logic to
    core/state_manager.apply_quiz_result."""
    if state.last_quiz_result is None:
        return {}
    updated = apply_quiz_result(state, state.last_quiz_result)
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