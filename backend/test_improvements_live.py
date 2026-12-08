"""
backend/test_improvements_live.py

Live end-to-end test validating:
1. General Scope Assessment for broad vs specific topics (Agent 1)
2. Commutative / format-invariant subjective question grading (Agent 4)
3. Multimodal image-based subjective answer grading (Agent 4 + Gemini Vision)
"""

import asyncio
import base64
import io
import logging
from uuid import uuid4
from PIL import Image, ImageDraw

from app.agents.agent_syllabus import assess_topic_scope
from app.agents.agent_quiz import grade_submission
from app.schemas.course_schemas import (
    MCQQuestion,
    PublicQuizPackage,
    QuizPackage,
    QuizSubmission,
    SubjectiveQuestion,
    UserProfile,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

def create_sample_math_image() -> str:
    """Creates a high-contrast legible image containing written math solution."""
    img = Image.new("RGB", (600, 200), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "Student Handwritten Solution:", fill=(0, 0, 0))
    draw.text((20, 50), "Equation: (x + 12)(x - 11) = 0", fill=(0, 0, 150))
    draw.text((20, 80), "By zero product property: x + 12 = 0 or x - 11 = 0", fill=(0, 0, 0))
    draw.text((20, 110), "Therefore, the roots are x = -12 and x = 11.", fill=(0, 120, 0))
    draw.text((20, 140), "Final Answer: x = 11, x = -12", fill=(150, 0, 0))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64}"


async def test_scope_assessment():
    logger.info("=== TEST 1: Topic Scope Assessment (General & Un-hardcoded) ===")
    profile = UserProfile(
        user_id=uuid4(),
        academic_status_and_age="Undergraduate First Year, 19",
        interests_and_analogies=["electronics", "chess"],
        learning_habits="Prefers step-by-step logic",
    )

    # 1. Broad topic: "C language"
    logger.info("Testing broad topic: 'C language'...")
    res_broad = await assess_topic_scope("C language", profile, time_budget_minutes=45)
    logger.info("Broad topic result: needs_clarification=%s, reasoning='%s'", res_broad.needs_clarification, res_broad.reasoning)
    assert res_broad.needs_clarification is True, "Broad topic should require scope clarification"
    assert len(res_broad.questions) >= 1, "Should provide clarification questions"
    for q in res_broad.questions:
        logger.info("Clarification Question: '%s'", q.question_text)
        logger.info("Options: %s", q.options)

    # 2. Specific topic
    logger.info("\nTesting specific topic: 'Basic variable declarations, arithmetic expressions, and printf in C'...")
    res_specific = await assess_topic_scope(
        "Basic variable declarations, arithmetic expressions, and printf in C",
        profile,
        time_budget_minutes=30,
    )
    logger.info("Specific topic result: needs_clarification=%s, reasoning='%s'", res_specific.needs_clarification, res_specific.reasoning)
    assert res_specific.needs_clarification is False, "Well-bounded topic should not require clarification"
    logger.info(">>> TEST 1 PASSED! <<<\n")


async def test_subjective_equivalence_and_image():
    logger.info("=== TEST 2: Commutative Equivalence & Multimodal Solution Grading ===")
    node_id = uuid4()
    quiz_id = uuid4()
    q1_id = uuid4()
    q2_id = uuid4()
    q3_id = uuid4()

    # Synthetic quiz package mirroring quadratic equations
    package = QuizPackage(
        quiz_id=quiz_id,
        node_id=node_id,
        mcqs=[
            MCQQuestion(
                question_id=q1_id,
                prompt="What is the standard form of a quadratic equation?",
                options=["ax^2 + bx + c = 0", "ax + b = 0", "y = mx + c"],
                correct_option_index=0,
            ),
            MCQQuestion(
                question_id=q2_id,
                prompt="What does the zero-product property state?",
                options=["If a*b = 0, then a = 0 or b = 0", "a + b = 0", "a*b = 1"],
                correct_option_index=0,
            ),
            MCQQuestion(
                question_id=q3_id,
                prompt="How many roots can a quadratic equation have at most?",
                options=["Two", "Three", "One"],
                correct_option_index=0,
            ),
        ],
        subjective=SubjectiveQuestion(
            prompt="Find the roots of the equation (x + 12)(x - 11) = 0 and explain your reasoning.",
            expected_expression="(x+12)*(x-11)=0",
            hints=[],
        ),
    )

    all_mcq_answers = {q1_id: 0, q2_id: 0, q3_id: 0}

    # Sub-case A: Student provides roots in REVERSED order with natural phrasing: "x = 11, x = -12"
    logger.info("Submitting text with reversed root order: 'x = 11, x = -12'...")
    submission_text = QuizSubmission(
        quiz_id=quiz_id,
        mcq_answers=all_mcq_answers,
        subjective_answer_text="By the zero-product property, either x + 12 = 0 or x - 11 = 0. Therefore, x = 11 and x = -12.",
    )
    res_text = await grade_submission(package, submission_text)
    logger.info("Grading result: Score=%.1f%%, Passed=%s, Feedback=%s", res_text.score_percent, res_text.passed, res_text.incorrect_topics)
    assert res_text.score_percent >= 80.0, f"Expected passing score for mathematically equivalent roots, got {res_text.score_percent}%"
    assert res_text.passed is True, "Student should have passed!"

    # Sub-case B: Student uploads IMAGE of solution
    logger.info("\nSubmitting image of handwritten/drawn solution...")
    img_data = create_sample_math_image()
    submission_image = QuizSubmission(
        quiz_id=quiz_id,
        mcq_answers=all_mcq_answers,
        subjective_answer_text="",  # No text, purely image
        subjective_image_base64=img_data,
    )
    res_img = await grade_submission(package, submission_image)
    logger.info("Image grading result: Score=%.1f%%, Passed=%s, Feedback=%s", res_img.score_percent, res_img.passed, res_img.incorrect_topics)
    assert res_img.score_percent >= 80.0, f"Expected passing score for valid image solution, got {res_img.score_percent}%"
    assert res_img.passed is True, "Student should have passed with image solution!"

    logger.info(">>> TEST 2 PASSED! <<<\n")


async def main():
    await test_scope_assessment()
    await test_subjective_equivalence_and_image()
    logger.info("ALL LIVE IMPROVEMENTS TESTS PASSED WITH 100% SUCCESS!")


if __name__ == "__main__":
    asyncio.run(main())
