"""
backend/app/agents/agent_syllabus.py

Agent 1 — Syllabus Architect. Owns DAG generation and CPM (Critical Path Method)
pruning. Also the agent responsible for authoring remediation sub-nodes when
state_manager.inject_remediation_node() needs new content, not just a graph slot.
"""

from app.core.pce_calculator import compute_pce_for_graph, inject_bridge_nodes
from app.schemas.course_schemas import CourseGraph, CourseNode, UserProfile


async def generate_syllabus(topic: str, profile: UserProfile, time_budget_minutes: int) -> CourseGraph:
    """
    Full Step 4.2 pipeline: LLM decomposition -> CPM pruning -> PCE bridging.

    Inputs:  topic, profile (for grade-level/pacing calibration), time_budget_minutes.
    Outputs: a CourseGraph ready to be handed to agent_hunter.py (Agent 2).
    """
    # TODO: prompt Gemini for atomic prerequisite nodes given topic + profile
    # TODO: raw_graph = CourseGraph(topic=topic, grade_level=profile.academic_status_and_age, ...)
    raw_graph = await _decompose_topic(topic, profile)

    pruned_graph = _apply_cpm_pruning(raw_graph, time_budget_minutes)

    scores = compute_pce_for_graph(pruned_graph)
    final_graph = inject_bridge_nodes(pruned_graph, scores)
    return final_graph


async def _decompose_topic(topic: str, profile: UserProfile) -> CourseGraph:
    """LLM call: topic string -> raw list[CourseNode] with prerequisite_ids wired."""
    raise NotImplementedError


def _apply_cpm_pruning(graph: CourseGraph, time_budget_minutes: int) -> CourseGraph:
    """
    Critical Path Method pruning: computes the longest path (by estimated_minutes)
    through the DAG, and if it exceeds time_budget_minutes, removes optional
    enrichment nodes (leaf nodes with is_bridge_node=False and no downstream
    dependents) until the graph fits the Minimal Viable Learning Path.
    """
    raise NotImplementedError


async def author_remediation_node(failed_node: CourseNode) -> CourseNode:
    """
    Called from state_manager.inject_remediation_node() on the Step 4.8 double-
    failure branch. Generates a single new prerequisite CourseNode that directly
    addresses the failed_node's likely conceptual gap.
    """
    raise NotImplementedError