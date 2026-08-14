"""
backend/tests/test_full_pipeline.py

End-to-end tests for the full 5-agent swarm. Structured in three tiers:
  1. Happy path — one node, straight through to COMPLETED.
  2. Branch coverage — REMEDIATION, bounded sub-graph injection, HUMAN_REVIEW.
  3. Safety-boundary tests — SSRF filter, math sandbox, sanitizer — asserted at the
     integration level, not just unit level, since these are the properties that
     actually matter for the system's real-world safety guarantees.

External calls (Gemini, Tavily, DuckDuckGo, YouTube) are mocked throughout — this
suite tests orchestration and state transitions, not third-party API behavior.
"""

import pytest
from uuid import uuid4

from app.agents.workflow import build_graph
from app.core.state_manager import apply_quiz_result
from app.schemas.course_schemas import (
    CourseGraph,
    CourseGraphState,
    CourseNode,
    NodeStatus,
    QuizResult,
    UserProfile,
)


# --------------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------------

@pytest.fixture
def sample_profile() -> UserProfile:
    return UserProfile(
        academic_status_and_age="10th-grade computer engineering enthusiast",
        interests_and_analogies=["gaming mechanics", "sports tactics"],
        learning_habits="Prefers step-by-step visual breakdowns over dense prose",
    )


@pytest.fixture
def single_node_graph() -> CourseGraph:
    """Minimal one-node DAG, no prerequisites — the simplest possible happy path."""
    node = CourseNode(title="Quadratic Formula Basics", estimated_minutes=15, status=NodeStatus.UNLOCKED)
    return CourseGraph(
        topic="Quadratic Equations",
        grade_level="10th-grade",
        time_budget_minutes=45,
        nodes=[node],
    )


@pytest.fixture
def initial_state(single_node_graph, sample_profile) -> CourseGraphState:
    # TODO: construct CourseGraphState(course_graph=single_node_graph,
    #       user_profile=sample_profile, cognitive_profile=CognitiveProfile(user_id=...))
    raise NotImplementedError


# --------------------------------------------------------------------------------
# Tier 1 — Happy path
# --------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_full_course_happy_path(initial_state, mocker):
    """
    Onboarding -> Agent1 -> Agent2 -> Agent3 -> Agent5(A) -> Agent4 -> Agent5(B) ->
    Gatekeeper, with a passing quiz score. Asserts the node ends COMPLETED and
    course_graph reflects that.

    Inputs:  initial_state fixture.
    Outputs: none (assertions only).
    """
    # TODO: mock Gemini calls in agent_syllabus / agent_personalizer / agent_quiz
    #       to return deterministic fixture content
    # TODO: mock agent_hunter's web_search_tool / youtube_tool to return canned ResourcePayloads
    # TODO: graph = build_graph(); result = await graph.ainvoke(initial_state)
    # TODO: assert result["course_graph"].nodes[0].status == NodeStatus.COMPLETED
    raise NotImplementedError


@pytest.mark.asyncio
async def test_node_unlocks_dependent_after_completion(initial_state, mocker):
    """
    Two-node DAG (B depends on A). Completing A should flip B from LOCKED to
    UNLOCKED via state_manager.unlock_dependent_nodes.
    """
    # TODO: extend initial_state's course_graph with a second node whose
    #       prerequisite_ids = [first_node.node_id]
    # TODO: drive node A through to a passing QuizResult, assert node B.status == UNLOCKED
    raise NotImplementedError


# --------------------------------------------------------------------------------
# Tier 2 — Branch coverage (Step 4.8)
# --------------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_single_failure_triggers_remediation_notes(initial_state):
    """Score < 80%, injection_depth still 0 -> REMEDIATION status + a fresh quiz,
    injection_depth NOT incremented."""
    node = initial_state.course_graph.nodes[0]
    result = QuizResult(
        quiz_id=uuid4(), node_id=node.node_id, score_percent=55.0, passed=False,
        resulting_node_status=NodeStatus.ASSESSMENT,
    )
    # TODO: updated = apply_quiz_result(initial_state, result)
    # TODO: assert updated node.status == NodeStatus.REMEDIATION
    # TODO: assert node.injection_depth == 0
    raise NotImplementedError


@pytest.mark.asyncio
async def test_double_failure_injects_bounded_subnode(initial_state):
    """Second consecutive failure -> bounded sub-graph injection, injection_depth
    increments to 1, a new prerequisite CourseNode appears in course_graph.nodes."""
    node = initial_state.course_graph.nodes[0]
    node.injection_depth = 0
    result = QuizResult(
        quiz_id=uuid4(), node_id=node.node_id, score_percent=40.0, passed=False,
        resulting_node_status=NodeStatus.ASSESSMENT,
    )
    # TODO: apply twice (simulating two consecutive failures) or directly assert
    #       inject_remediation_node's postconditions
    # TODO: assert len(updated.course_graph.nodes) == original_count + 1
    # TODO: assert node.injection_depth == 1
    raise NotImplementedError


@pytest.mark.asyncio
async def test_injection_depth_cap_triggers_human_review(initial_state):
    """injection_depth already at settings.max_injection_depth -> HUMAN_REVIEW,
    execution paused, no further sub-node injected."""
    node = initial_state.course_graph.nodes[0]
    node.injection_depth = 2  # at cap, per settings.max_injection_depth
    result = QuizResult(
        quiz_id=uuid4(), node_id=node.node_id, score_percent=30.0, passed=False,
        resulting_node_status=NodeStatus.ASSESSMENT,
    )
    # TODO: updated = apply_quiz_result(initial_state, result)
    # TODO: assert updated node.status == NodeStatus.HUMAN_REVIEW
    raise NotImplementedError


# --------------------------------------------------------------------------------
# Tier 3 — Safety boundary tests
# --------------------------------------------------------------------------------

def test_ssrf_guard_blocks_private_ips():
    """web_search_tool.check_ssrf_safe must reject 169.254.x.x and 127.x.x.x targets."""
    from app.tools.web_search_tool import check_ssrf_safe
    # TODO: result = check_ssrf_safe("http://169.254.169.254/latest/meta-data/")
    # TODO: assert result.is_safe is False
    raise NotImplementedError


def test_math_verifier_rejects_disallowed_tokens():
    """sympy_verifier.is_expression_safe must reject anything outside EXPR_ALLOWLIST
    (e.g. attempted dunder/attribute access)."""
    from app.tools.sympy_verifier import is_expression_safe
    assert is_expression_safe("x**2 + 2*x + 1") is True
    # TODO: assert is_expression_safe("__import__('os').system('rm -rf /')") is False
    raise NotImplementedError


def test_sanitizer_rejects_script_tags_in_svg():
    """tools/sanitizer._sanitize_svg must strip/reject <script> content."""
    from app.tools.sanitizer import sanitize_visual
    from app.schemas.course_schemas import VisualSpec, VisualType
    malicious = VisualSpec(
        visual_type=VisualType.SVG,
        raw_code="<svg><script>alert('xss')</script></svg>",
    )
    # TODO: cleaned = sanitize_visual(malicious)
    # TODO: assert "<script>" not in cleaned.raw_code
    raise NotImplementedError


def test_youtube_failure_degrades_not_raises():
    """youtube_tool.fetch_transcript must never raise on a bad video_id — it should
    return health=DEGRADED instead, per the blueprint's explicit non-fatal requirement."""
    # TODO: result = await fetch_transcript("invalid_id_xyz", node_id=uuid4())
    # TODO: assert result.health == ResourceHealth.DEGRADED
    raise NotImplementedError