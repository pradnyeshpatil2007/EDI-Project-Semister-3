"""
Comprehensive live end-to-end pipeline test runner.
Tests the entire course generation, node opening, lesson personalization,
fact-checking, quiz generation, grading, and rephrasing across multiple topics
with real Google Gemini API calls.
"""

import asyncio
import json
import logging
import sys
from pathlib import Path
from uuid import uuid4

# Ensure backend root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.api.routes_course import (
    StartCourseRequest,
    start_course,
    open_node,
    rephrase_node_section,
    RephraseRequest,
    _SESSION_STORE,
)
from app.api.routes_quiz import get_quiz, submit_quiz
from app.schemas.course_schemas import (
    UserProfile,
    QuizSubmission,
    NodeStatus,
)
from app.core.agent_trace_logger import set_current_topic_context

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("live_test")


async def run_topic_test(topic_name: str, grade_level: str, budget_minutes: int, analogies: list[str]):
    logger.info("=" * 80)
    logger.info("STARTING LIVE PIPELINE TEST FOR TOPIC: '%s'", topic_name)
    logger.info("=" * 80)

    set_current_topic_context(topic_name)

    # 1. Start Course (Agent 1: Syllabus Architect + Agent 2: Resource Hunter)
    logger.info("[Step 1] Requesting course generation (start_course)...")
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age=grade_level,
        familiar_analogies=analogies,
        learning_habits="visual and step-by-step practical examples",
    )
    start_req = StartCourseRequest(
        topic=topic_name,
        time_budget_minutes=budget_minutes,
        profile=profile,
    )

    start_resp = await start_course(start_req)
    course_graph = start_resp.course_graph
    course_id = course_graph.course_id

    logger.info("Successfully generated Course ID: %s", course_id)
    logger.info("Total nodes created: %d", len(course_graph.nodes))
    assert len(course_graph.nodes) > 0, "CourseGraph should have at least 1 node"

    unlocked_nodes = [n for n in course_graph.nodes if n.status == NodeStatus.UNLOCKED]
    logger.info("Unlocked entry nodes: %d", len(unlocked_nodes))
    assert len(unlocked_nodes) > 0, "CourseGraph must have at least one unlocked entry node"

    first_node = unlocked_nodes[0]
    logger.info("Selected first node to study: '%s' (ID: %s)", first_node.title, first_node.node_id)

    # 2. Open Node (Agent 3: Personalizer + Agent 5 Mode A: Fact Checker + Agent 4: Quiz Generator)
    logger.info("[Step 2] Opening node '%s' (open_node)...", first_node.title)
    node_content = await open_node(course_id=course_id, node_id=first_node.node_id)
    lesson = node_content.lesson
    audit = node_content.audit

    logger.info("Lesson generated for node '%s', Content Length: %d chars", first_node.title, len(lesson.markdown_body))
    logger.info("Visual specs attached: %d", len(lesson.visuals))
    logger.info("Audit result: verdict=%s, similarity_score=%.2f, corrections=%s",
                audit.verdict, audit.similarity_score, audit.corrections_made)
    assert lesson.markdown_body, "Lesson markdown body must not be empty"

    # 3. Retrieve Quiz (Agent 4 output served stripped of answer keys)
    logger.info("[Step 3] Fetching assessment quiz for node (get_quiz)...")
    public_quiz = await get_quiz(node_id=first_node.node_id)
    logger.info("Quiz retrieved! MCQs: %d, Subjective prompt: '%s'", len(public_quiz.mcqs), public_quiz.subjective_prompt[:80])
    assert len(public_quiz.mcqs) >= 1, "Quiz should contain MCQs"

    # 4. Submit Quiz (Agent 5 Mode B: Subjective Grader + State Manager)
    logger.info("[Step 4] Submitting student assessment answers (submit_quiz)...")
    # Build answers: pick option 0 for MCQs and provide a sensible answer
    answers = {mcq.question_id: 0 for mcq in public_quiz.mcqs}
    submission = QuizSubmission(
        quiz_id=public_quiz.quiz_id,
        mcq_answers=answers,
        subjective_answer_text=f"This concept is fundamental because in {topic_name}, understanding core building blocks allows writing correct and predictable logic.",
        hints_used=[],
    )

    quiz_result = await submit_quiz(node_id=first_node.node_id, submission=submission)
    logger.info("Quiz evaluated! Score: %.1f%%, Passed: %s, Resulting status: %s",
                quiz_result.score_percent, quiz_result.passed, quiz_result.resulting_node_status)
    logger.info("Incorrect topics: %s, Remediation: %s", quiz_result.incorrect_topics, quiz_result.remediation_notes)

    # 5. Test Rephrasing on Highlight (Agent 3: Rephrase Section)
    logger.info("[Step 5] Testing section rephrase on highlight (rephrase_node_section)...")
    highlight_sample = lesson.markdown_body[:100].strip()
    rephrase_req = RephraseRequest(
        node_id=first_node.node_id,
        highlighted_text=highlight_sample,
    )
    rephrased_lesson = await rephrase_node_section(
        course_id=course_id,
        node_id=first_node.node_id,
        payload=rephrase_req,
    )
    logger.info("Rephrase completed! New length: %d chars", len(rephrased_lesson.markdown_body))

    # Verify logs for this topic were recorded
    safe_topic = "".join(c if c.isalnum() or c in ("-", "_", " ") else "_" for c in topic_name).strip()
    topic_logs_dir = Path(__file__).resolve().parent / "logs" / safe_topic / "agents"
    logger.info("Checking stored trace logs in: %s", topic_logs_dir)
    assert topic_logs_dir.exists(), f"Logs directory {topic_logs_dir} must exist"

    logged_agents = [d.name for d in topic_logs_dir.iterdir() if d.is_dir()]
    logger.info("Logged agents for '%s': %s", topic_name, logged_agents)
    for agent_dir in topic_logs_dir.iterdir():
        if agent_dir.is_dir():
            files = list(agent_dir.glob("*.json"))
            logger.info(" - %s: %d trace file(s)", agent_dir.name, len(files))

    logger.info(">>> LIVE PIPELINE TEST FOR '%s' PASSED WITH 100%% SUCCESS <<<\n", topic_name)


async def main():
    test_cases = [
        {
            "topic": "C language",
            "grade_level": "Undergraduate First Year",
            "budget": 25,
            "analogies": ["traffic management", "recipe instructions"],
        },
        {
            "topic": "Probability",
            "grade_level": "High School Senior",
            "budget": 20,
            "analogies": ["coin tosses", "weather forecasting"],
        },
    ]

    for tc in test_cases:
        await run_topic_test(
            topic_name=tc["topic"],
            grade_level=tc["grade_level"],
            budget_minutes=tc["budget"],
            analogies=tc["analogies"],
        )


if __name__ == "__main__":
    asyncio.run(main())
