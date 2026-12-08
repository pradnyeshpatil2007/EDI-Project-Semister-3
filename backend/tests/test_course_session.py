from uuid import UUID, uuid4
import pytest
from unittest.mock import AsyncMock, patch

from app.api.routes_course import _SESSION_STORE, _NODE_TO_COURSE, _get_state, _find_node, _register_nodes, start_course, get_course
from app.schemas.course_schemas import (
    CourseGraph,
    CourseGraphState,
    CourseNode,
    CognitiveProfile,
    NodeStatus,
    StartCourseRequest,
    UserProfile,
)


@pytest.mark.anyio
async def test_start_course_preserves_course_id():
    """Verify that start_course stores and returns the exact course_id passed by the client."""
    client_course_id = uuid4()
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age="10th grade student",
        interests_and_analogies=["space", "coding"],
        learning_habits="visual learner",
    )
    req = StartCourseRequest(
        course_id=client_course_id,
        topic="Linear Algebra",
        profile=profile,
        time_budget_minutes=30,
    )

    node_1 = CourseNode(node_id=uuid4(), title="Vector Spaces", estimated_minutes=15)
    generated_graph = CourseGraph(
        course_id=client_course_id,
        topic="Linear Algebra",
        grade_level="10th grade student",
        time_budget_minutes=30,
        nodes=[node_1],
    )
    mock_final_state = CourseGraphState(
        course_graph=generated_graph,
        user_profile=profile,
        cognitive_profile=CognitiveProfile(user_id=profile.user_id),
    )

    with patch("app.api.routes_course.graph.ainvoke", new=AsyncMock(return_value=mock_final_state)):
        response = await start_course(req)

    # 1. The response must match client_course_id
    assert response.course_graph.course_id == client_course_id

    # 2. _SESSION_STORE must contain client_course_id
    assert client_course_id in _SESSION_STORE

    # 3. get_course must find it without 404
    fetched = await get_course(client_course_id)
    assert fetched.course_id == client_course_id

    # 4. _get_state must also find it by UUID or str
    state = _get_state(client_course_id)
    assert state.course_graph.course_id == client_course_id
    state_str = _get_state(UUID(str(client_course_id)))
    assert state_str.course_graph.course_id == client_course_id

    # 5. Nodes must be registered in _NODE_TO_COURSE
    assert _NODE_TO_COURSE.get(node_1.node_id) == client_course_id


@pytest.mark.anyio
async def test_start_course_generates_id_if_none_and_preserves():
    """Verify that if course_id is None, a generated UUID is consistently preserved everywhere."""
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age="10th grade student",
        interests_and_analogies=["space"],
        learning_habits="reading",
    )
    req = StartCourseRequest(
        course_id=None,
        topic="Calculus",
        profile=profile,
        time_budget_minutes=30,
    )

    node_1 = CourseNode(node_id=uuid4(), title="Limits", estimated_minutes=15)

    async def mock_invoke(state):
        # Even if a subcomponent had a different course_id, it should be harmonized
        return state

    with patch("app.api.routes_course.graph.ainvoke", side_effect=mock_invoke):
        response = await start_course(req)

    cid = response.course_graph.course_id
    assert cid is not None
    assert cid in _SESSION_STORE
    fetched = await get_course(cid)
    assert fetched.course_id == cid


@pytest.mark.anyio
async def test_open_node_success():
    """Verify that open_node successfully looks up course and node without 404."""
    from app.api.routes_course import open_node
    from app.schemas.course_schemas import (
        AuditVerdict,
        ContentAuditResult,
        DepthLevel,
        LessonContent,
        NodeContentResponse,
        NodeStatus,
    )

    test_course_id = uuid4()
    node_id = uuid4()
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age="10th grade student",
        interests_and_analogies=["space"],
        learning_habits="reading",
    )
    node = CourseNode(node_id=node_id, title="Limits", estimated_minutes=15, status=NodeStatus.UNLOCKED)
    graph = CourseGraph(
        course_id=test_course_id,
        topic="Calculus",
        grade_level="10th grade student",
        time_budget_minutes=30,
        nodes=[node],
    )
    lesson = LessonContent(
        node_id=node_id,
        depth_level=DepthLevel.STANDARD,
        markdown_body="Understanding limits...",
    )
    audit = ContentAuditResult(
        content_id=lesson.content_id,
        verdict=AuditVerdict.PASS,
        similarity_score=1.0,
    )

    async def mock_invoke(state):
        state.active_lesson = lesson
        state.active_audit = audit
        return state

    state = CourseGraphState(
        course_graph=graph,
        user_profile=profile,
        cognitive_profile=CognitiveProfile(user_id=profile.user_id),
    )
    _register_nodes(test_course_id, graph)
    _SESSION_STORE[test_course_id] = state

    with patch("app.api.routes_course.graph.ainvoke", side_effect=mock_invoke):
        content = await open_node(test_course_id, node_id)

    assert isinstance(content, NodeContentResponse)
    assert content.lesson.node_id == node_id
    assert content.audit.verdict == AuditVerdict.PASS


@pytest.mark.anyio
async def test_verify_math_execution():
    """Verify that verify_math successfully runs via subprocess without Windows NotImplementedError."""
    from app.schemas.course_schemas import MathVerificationRequest
    from app.tools.sympy_verifier import verify_math

    # Equivalent expressions
    req_equiv = MathVerificationRequest(
        expression_a="4*(x + 2) - 3",
        expression_b="4*x + 5",
        symbol_bindings={},
    )
    res_equiv = await verify_math(req_equiv)
    assert res_equiv.is_equivalent is True
    assert res_equiv.error is None

    # Non-equivalent expressions
    req_diff = MathVerificationRequest(
        expression_a="2*x + 1",
        expression_b="2*x + 5",
        symbol_bindings={},
    )
    res_diff = await verify_math(req_diff)
    assert res_diff.is_equivalent is False
    assert res_diff.error is None


@pytest.mark.anyio
async def test_grade_submission_captures_incorrect_topics():
    """Verify that grade_submission populates incorrect_topics and remediation_notes on failure."""
    from app.agents.agent_quiz import grade_submission
    from app.core.state_manager import apply_quiz_result
    from app.schemas.course_schemas import (
        MCQQuestion,
        QuizPackage,
        QuizSubmission,
        SubjectiveQuestion,
    )

    node_id = uuid4()
    mcq1 = MCQQuestion(prompt="What is 2+2?", options=["3", "4", "5"], correct_option_index=1)
    mcq2 = MCQQuestion(prompt="What is 3+3?", options=["5", "6", "7"], correct_option_index=1)
    mcq3 = MCQQuestion(prompt="What is 4+4?", options=["7", "8", "9"], correct_option_index=1)
    subjective = SubjectiveQuestion(
        prompt="Solve x - 2 = 3",
        expected_expression="5",
    )
    package = QuizPackage(
        node_id=node_id,
        mcqs=[mcq1, mcq2, mcq3],
        subjective=subjective,
    )

    # Student answers mcq1 wrong, mcq2 right, mcq3 wrong, and subjective right ("x = 5")
    submission = QuizSubmission(
        quiz_id=package.quiz_id,
        mcq_answers={
            mcq1.question_id: 0,  # wrong ("3")
            mcq2.question_id: 1,  # right ("6")
            mcq3.question_id: 0,  # wrong ("7")
        },
        subjective_answer_text="x = 5",
    )

    result = await grade_submission(package, submission)
    assert result.passed is False
    assert len(result.incorrect_topics) == 2
    assert "What is 2+2?" in result.incorrect_topics[0]
    assert "Your answer: 3" in result.incorrect_topics[0]
    assert "Correct concept: 4" in result.incorrect_topics[0]

    # Test that apply_quiz_result incorporates incorrect_topics into remediation_notes
    node = CourseNode(node_id=node_id, title="Addition", estimated_minutes=10, status=NodeStatus.ASSESSMENT)
    course_graph = CourseGraph(
        course_id=uuid4(),
        topic="Math",
        grade_level="Elementary",
        time_budget_minutes=20,
        nodes=[node],
    )
    state = CourseGraphState(
        course_graph=course_graph,
        user_profile=UserProfile(
            user_id=uuid4(),
            academic_status_and_age="10",
            interests_and_analogies=[],
            learning_habits="",
        ),
        cognitive_profile=CognitiveProfile(user_id=uuid4()),
    )

    updated_state = await apply_quiz_result(state, result)
    assert result.resulting_node_status == NodeStatus.REMEDIATION
    assert result.remediation_notes is not None
    assert "What is 2+2?" in result.remediation_notes
    assert "Review the lesson above" in result.remediation_notes


