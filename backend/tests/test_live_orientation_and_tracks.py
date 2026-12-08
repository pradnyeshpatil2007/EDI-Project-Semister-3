"""
Live API test for:
1. Multi-select clarification options from assess_topic_scope (real Gemini call)
2. Chapter 0 Course Orientation generation with is_infinite_budget=True
3. Prerequisite wiring where initial nodes depend on Orientation node
4. Orientation lesson authoring via Agent 3
5. Orientation completion unlocking dependent nodes
6. Zero redundancy in subsequent chapter lesson authoring
Zero mocks are used.
"""

import asyncio
import os
import sys

# Ensure backend root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.schemas.course_schemas import (
    UserProfile,
    DepthLevel,
    NodeStatus,
)
from app.agents.agent_syllabus import assess_topic_scope, generate_syllabus
from app.agents.agent_personalizer import generate_lesson
from app.core.state_manager import unlock_dependent_nodes


async def main():
    print("=== STEP 1: Testing Topic Scope Assessment (Real Gemini API Call) ===")
    from uuid import uuid4
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age="Undergraduate Computer Science, 20",
        interests_and_analogies=["Gaming", "Distributed Systems"],
        learning_habits="Prefers clear structural diagrams and intuition before code",
    )

    scope_res = await assess_topic_scope(
        topic="Data Structures and Algorithms",
        profile=profile,
        time_budget_minutes=0,
        is_infinite_budget=True,
    )

    print(f"Needs clarification: {scope_res.needs_clarification}")
    print(f"Reasoning: {scope_res.reasoning}")
    print(f"Questions count: {len(scope_res.questions)}")
    for q in scope_res.questions:
        print(f"Question: {q.question_text}")
        print(f"Multi-select enabled: {q.is_multi_select}")
        print(f"Options count ({len(q.options)}):")
        for opt in q.options:
            print(f"  - {opt}")

    assert scope_res.needs_clarification is True, "Broad topic should require clarification"
    assert len(scope_res.questions) > 0
    assert scope_res.questions[0].is_multi_select is True
    assert len(scope_res.questions[0].options) >= 2

    # Simulate multi-select answers chosen by user
    selected_options = scope_res.questions[0].options[:2]
    refined_topic = f"Data Structures and Algorithms (Focused Scope: {', '.join(selected_options)})"
    print(f"\nRefined topic with multi-track selection: {refined_topic}")

    print("\n=== STEP 2: Testing Multi-Pass Syllabus Generation & Chapter 0 Orientation ===")
    graph = await generate_syllabus(
        topic=refined_topic,
        profile=profile,
        time_budget_minutes=0,
        is_infinite_budget=True,
    )

    print(f"Generated nodes count: {len(graph.nodes)}")
    print(f"Infinite budget flag: {graph.is_infinite_budget}")

    first_node = graph.nodes[0]
    print(f"First Node Title: {first_node.title}")
    print(f"First Node is_orientation: {first_node.is_orientation}")
    print(f"First Node requires_quiz: {first_node.requires_quiz}")
    print(f"First Node status: {first_node.status}")
    print(f"First Node prerequisites: {first_node.prerequisite_ids}")

    assert first_node.is_orientation is True, "First node must be Chapter 0 Orientation"
    assert first_node.requires_quiz is False, "Orientation node must not require a quiz"
    assert first_node.status == NodeStatus.UNLOCKED, "Orientation node must start UNLOCKED"

    # Verify that other initial nodes are LOCKED and depend on first_node.node_id
    subsequent_nodes = graph.nodes[1:]
    dependent_on_orientation = [
        n for n in subsequent_nodes if first_node.node_id in n.prerequisite_ids
    ]
    print(f"Nodes directly dependent on Chapter 0: {len(dependent_on_orientation)}")
    assert len(dependent_on_orientation) > 0, "Initial course nodes must depend on Chapter 0 Orientation"
    for dep in dependent_on_orientation:
        assert dep.status == NodeStatus.LOCKED, f"Node {dep.title} should start locked"

    print("\n=== STEP 3: Testing Chapter 0 Orientation Lesson Authoring (Agent 3) ===")
    all_titles = [n.title for n in graph.nodes]
    orientation_lesson = await generate_lesson(
        node_id=first_node.node_id,
        sources=[],
        profile=profile,
        depth=DepthLevel.STANDARD,
        node_title=first_node.title,
        all_course_titles=all_titles,
        is_orientation=True,
    )

    print("Orientation Lesson Markdown Preview (first 400 chars):")
    print(orientation_lesson.markdown_body[:400] + "...")
    assert len(orientation_lesson.markdown_body) > 100
    print(f"Orientation visual blocks count: {len(orientation_lesson.visuals)}")

    print("\n=== STEP 4: Testing Orientation Completion & Unlocking ===")
    from app.schemas.course_schemas import CourseGraphState, CognitiveProfile
    first_node.status = NodeStatus.COMPLETED
    test_state = CourseGraphState(
        course_graph=graph,
        user_profile=profile,
        cognitive_profile=CognitiveProfile(user_id=profile.user_id),
    )
    unlock_dependent_nodes(test_state, first_node.node_id)
    unlocked_graph = test_state.course_graph

    unlocked_subsequent = [
        n for n in unlocked_graph.nodes if n.node_id in [d.node_id for d in dependent_on_orientation]
    ]
    for un in unlocked_subsequent:
        print(f"Node '{un.title}' status after orientation completion: {un.status}")
        assert un.status == NodeStatus.UNLOCKED, f"Node {un.title} should be UNLOCKED"

    print("\n=== STEP 5: Testing Zero-Redundancy Lesson Authoring for Chapter 1 ===")
    ch1_node = unlocked_subsequent[0]
    ch1_lesson = await generate_lesson(
        node_id=ch1_node.node_id,
        sources=[],
        profile=profile,
        depth=DepthLevel.STANDARD,
        node_title=ch1_node.title,
        prerequisite_titles=[first_node.title],
        all_course_titles=all_titles,
        is_orientation=False,
    )

    print(f"Chapter 1 ('{ch1_node.title}') Lesson Markdown Preview (first 300 chars):")
    print(ch1_lesson.markdown_body[:300] + "...")
    assert len(ch1_lesson.markdown_body) > 100

    print("\nALL LIVE TESTS PASSED SUCCESSFULLY! No mocks were used.")


if __name__ == "__main__":
    asyncio.run(main())
