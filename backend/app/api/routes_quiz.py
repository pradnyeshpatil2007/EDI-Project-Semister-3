"""
backend/app/api/routes_quiz.py

FastAPI routes for the assessment gate. Always serves PublicQuizPackage /
PublicMCQQuestion (Section 10 schemas) — never the internal QuizPackage directly,
since that carries the answer key.
"""

from fastapi import APIRouter
from uuid import UUID

from app.agents.agent_quiz import grade_submission
from app.core.state_manager import apply_quiz_result
from app.schemas.course_schemas import PublicQuizPackage, QuizResult, QuizSubmission

router = APIRouter(prefix="/api/quiz", tags=["quiz"])


@router.get("/{node_id}", response_model=PublicQuizPackage)
async def get_quiz(node_id: UUID) -> PublicQuizPackage:
    """Step 4.7. Returns the answer-key-stripped quiz for an ASSESSMENT-status node."""
    # TODO: load internal QuizPackage, map to PublicQuizPackage (drop correct_option_index etc)
    raise NotImplementedError


@router.post("/{node_id}/submit", response_model=QuizResult)
async def submit_quiz(node_id: UUID, submission: QuizSubmission) -> QuizResult:
    """Step 4.8. Grades via agent_quiz.grade_submission, then routes the result
    through state_manager.apply_quiz_result for the COMPLETED/REMEDIATION/
    injection/HUMAN_REVIEW branch."""
    # TODO: package = load internal QuizPackage for node_id
    # TODO: result = await grade_submission(package, submission)
    # TODO: apply_quiz_result(state, result)  # mutates + persists state
    raise NotImplementedError