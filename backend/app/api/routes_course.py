"""
backend/app/api/routes_course.py

FastAPI routes for course lifecycle: start a course, open a node, request a
rephrase, change the depth slider. Delegates all real logic to agents/workflow.py
and core/state_manager.py — this file should stay thin.
"""

from fastapi import APIRouter, Depends, HTTPException
from uuid import UUID

from app.agents.workflow import graph
from app.schemas.course_schemas import (
    NodeContentResponse,
    RephraseRequest,
    StartCourseRequest,
    StartCourseResponse,
)

router = APIRouter(prefix="/api/course", tags=["course"])


@router.post("/start", response_model=StartCourseResponse)
async def start_course(payload: StartCourseRequest) -> StartCourseResponse:
    """Step 4.1-4.2. Kicks off the LangGraph run through syllabus generation only
    (resource hunting can run eagerly or be deferred — TODO: decide invoke scope)."""
    # TODO: initial_state = CourseGraphState(user_profile=payload.profile, ...)
    # TODO: result_state = await graph.ainvoke(initial_state)
    # TODO: return StartCourseResponse(course_graph=result_state.course_graph)
    raise NotImplementedError


@router.get("/{course_id}/node/{node_id}", response_model=NodeContentResponse)
async def open_node(course_id: UUID, node_id: UUID) -> NodeContentResponse:
    """Step 4.4-4.5. Lazy-triggers Agent 3 + Agent 5 Mode A for this node if not
    already generated; 423-locked if the node's prerequisites aren't COMPLETED."""
    # TODO: load state for course_id, check node.status != LOCKED else raise HTTPException(423)
    raise NotImplementedError


@router.post("/{course_id}/node/{node_id}/rephrase")
async def rephrase_node_section(course_id: UUID, node_id: UUID, payload: RephraseRequest):
    """Step 4.6 highlight-rephrase handler."""
    raise NotImplementedError