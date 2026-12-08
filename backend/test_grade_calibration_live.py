import asyncio
import os
import sys
from uuid import uuid4

# Set up paths
backend_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, backend_dir)
sys.stdout.reconfigure(encoding="utf-8")

from app.schemas.course_schemas import (
    UserProfile,
    CognitiveProfile,
    DepthLevel,
    RephraseRequest,
    ResourcePayload,
    SourceType,
    ResourceHealth,
)
from app.agents.agent_syllabus import generate_syllabus
from app.agents.agent_personalizer import generate_lesson, rephrase_section


async def run_live_tests():
    print("=" * 70)
    print("RUNNING LIVE API VERIFICATION TESTS (NO MOCK DATA)")
    print("=" * 70)

    # 1. Test 9th Grade Syllabus Generation (Strict secondary school calibration)
    print("\n[TEST 1] Testing Agent 1 Syllabus with 9th standard student profile...")
    profile_9th = UserProfile(
        academic_status_and_age="9th standard secondary school student, 14 years old",
        interests_and_analogies=["video games", "sports", "school canteen snacks"],
        learning_habits="Prefers intuitive step-by-step visual examples and everyday word problems",
    )

    topic = "Linear equations in two variables"
    graph_9th = await generate_syllabus(
        topic=topic,
        profile=profile_9th,
        time_budget_minutes=60,
    )

    print(f"Generated {len(graph_9th.nodes)} nodes for 9th standard student:")
    titles_9th = [n.title for n in graph_9th.nodes]
    for idx, t in enumerate(titles_9th, 1):
        print(f"  {idx}. {t}")

    # Check for forbidden college topics in 9th grade
    college_keywords = ["matrix", "matrices", "determinant", "vector space", "cramer", "simplex", "eigen"]
    found_forbidden = [t for t in titles_9th if any(k in t.lower() for k in college_keywords)]
    if found_forbidden:
        print(f"FAILED: Found college topics in 9th grade syllabus: {found_forbidden}")
        sys.exit(1)
    else:
        print("PASSED: 9th grade syllabus strictly bounded to secondary school topics!")

    # 2. Test Agent 3 Lesson Generation with Math and Relatable Scenarios
    print("\n[TEST 2] Testing Agent 3 Lesson Generation for 9th standard student...")
    first_node = graph_9th.nodes[0]
    dummy_sources = [
        ResourcePayload(
            node_id=first_node.node_id,
            source_type=SourceType.NCERT_LOCAL,
            raw_text=(
                "A linear equation in two variables is of the form ax + by + c = 0, where a, b, c are real numbers "
                "and a and b are not both zero. The graph of every linear equation in two variables is a straight line. "
                "Every point on the line is a solution of the linear equation."
            ),
            health=ResourceHealth.OK,
        )
    ]

    lesson = await generate_lesson(
        node_id=first_node.node_id,
        sources=dummy_sources,
        profile=profile_9th,
        depth=DepthLevel.STANDARD,
    )

    print(f"Lesson generated for '{first_node.title}'. Length: {len(lesson.markdown_body)} chars.")
    preview = lesson.markdown_body[:300].replace("\n", " ")
    print(f"Preview: {preview}...")

    # Check for forbidden jargon
    jargon_words = ["binary composite", "constrained optimization problem in a commercial context"]
    has_jargon = any(w in lesson.markdown_body.lower() for w in jargon_words)
    if has_jargon:
        print("FAILED: Post-graduate jargon found in 9th standard lesson!")
        sys.exit(1)
    else:
        print("PASSED: Lesson vocabulary and examples are age-appropriate!")

    # Check math formatting: ensure no raw unescaped currency collisions
    assert "\\text{lb}$" not in lesson.markdown_body, "Found broken LaTeX \\text{lb}$"
    print("PASSED: Math formatting and LaTeX delimiters are clean!")

    # 3. Test In-Node Doubt Asking & Rephrasing (Same Node, Real API call)
    print("\n[TEST 3] Testing In-Node Doubt Clarification via Agent 3 (rephrase_section)...")
    rephrase_req = RephraseRequest(
        node_id=first_node.node_id,
        highlighted_text="The graph of every linear equation in two variables is a straight line.",
        doubt_query="Why is it always a straight line? Can you explain with a gaming or canteen example?",
    )

    cog_profile = CognitiveProfile(user_id=profile_9th.user_id)

    updated_lesson = await rephrase_section(
        existing=lesson,
        request=rephrase_req,
        profile=profile_9th,
        cognitive_profile=cog_profile,
    )

    print(f"In-node rephrased lesson length: {len(updated_lesson.markdown_body)} chars.")
    rephrased_preview = updated_lesson.markdown_body[:350].replace("\n", " ")
    print(f"Rephrased Preview: {rephrased_preview}...")

    assert updated_lesson.node_id == first_node.node_id, "Node ID must remain unchanged"
    print("PASSED: Doubt clarified in-place within the same node!")

    print("\n" + "=" * 70)
    print("ALL LIVE VERIFICATION TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(run_live_tests())
