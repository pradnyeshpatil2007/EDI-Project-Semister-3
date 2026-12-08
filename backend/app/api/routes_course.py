# ====================================================================================
# backend/app/api/routes_course.py  (FULL FILE — reissued with two new endpoints)
# ====================================================================================

"""
backend/app/api/routes_course.py

FastAPI routes for course lifecycle: start a course, fetch its current graph,
open a node, request a rephrase, and change a node's local explanation depth.
Delegates all real logic to agents/workflow.py, core/state_manager.py, and
agent_personalizer.py — this file should stay thin except for the session store
and state-merging plumbing needed to bridge FastAPI's per-request model with
LangGraph's per-invocation state model.

SESSION STORE: a simple global in-memory dict keyed by course_id, per explicit
instruction. NOT persistent (a process restart loses every in-flight course) and
NOT safe across multiple worker processes/machines — acceptable for now, flagged
clearly since it's the kind of thing that's easy to forget is a placeholder once
it's working.

CROSS-FILE DEPENDENCY: routes_quiz.py's endpoints are keyed by node_id alone
with no course_id in the path, but _SESSION_STORE is keyed by course_id. This
module maintains _NODE_TO_COURSE, a node_id -> course_id lookup populated
whenever a course's nodes become known (initial generation AND any later
remediation-node injection via state_manager during quiz submission), and
exports both module-level dicts plus _register_nodes so routes_quiz.py can
import all three directly.

PHASE 5 ADDITIONS:
  - GET /{course_id}          — returns the CURRENT CourseGraph from
                                 _SESSION_STORE, so the frontend can refetch
                                 authoritative state (newly unlocked nodes,
                                 server-authored remediation nodes) instead of
                                 relying solely on the sessionStorage handoff
                                 from the onboarding page or on client-side
                                 inference after a quiz submission.
  - PATCH /{course_id}/node/{node_id}/depth
                               — Step 4.6 local depth slider handler. Calls
                                 agent_personalizer.regenerate_at_depth and
                                 persists the updated LessonContent onto
                                 state.active_lesson, mirroring how
                                 open_node already treats active_lesson as the
                                 single-slot "currently loaded lesson" for the
                                 session (same single-slot caveat as
                                 active_quiz in routes_quiz.py applies here).
"""

import logging
from pathlib import Path
from typing import Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from starlette.status import HTTP_404_NOT_FOUND, HTTP_409_CONFLICT, HTTP_423_LOCKED

from app.agents.agent_personalizer import regenerate_at_depth, rephrase_section
from app.agents.agent_syllabus import assess_topic_scope
from app.agents.agent_youtube import find_verified_youtube_video
from app.agents.workflow import graph
from app.core.course_cache import get_cached_node, save_cached_node, update_cached_lesson
from app.core.course_persistence import (
    delete_course_from_disk,
    list_courses_from_disk,
    load_course_from_disk,
    persist_course_to_disk,
)
from app.schemas.course_schemas import (
    CognitiveProfile,
    CourseGraph,
    CourseGraphState,
    CourseNode,
    CourseSummary,
    DepthLevel,
    DocumentManifest,
    LessonContent,
    MaterialUploadResponse,
    NodeContentResponse,
    NodeStatus,
    RenameCourseRequest,
    RephraseRequest,
    ScopeAssessmentRequest,
    ScopeAssessmentResponse,
    StartCourseRequest,
    StartCourseResponse,
    YouTubeSearchRequest,
    YouTubeSearchResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/course", tags=["course"])

# course_id -> CourseGraphState. Module-level, process-lifetime only. See module
# docstring for the persistence caveats and the routes_quiz.py coupling.
_SESSION_STORE: dict[UUID, CourseGraphState] = {}

# node_id -> course_id. Kept in sync with _SESSION_STORE every time a course's
# node set changes (initial generation, and later remediation-node injection).
_NODE_TO_COURSE: dict[UUID, UUID] = {}


def _register_nodes(course_id: UUID, course_graph: CourseGraph) -> None:
    """Keeps _NODE_TO_COURSE in sync with every node currently in course_graph."""
    for node in course_graph.nodes:
        _NODE_TO_COURSE[node.node_id] = course_id


async def _merge_graph_result(state: CourseGraphState, result) -> CourseGraphState:
    """
    Normalizes the return value of graph.ainvoke() back into a CourseGraphState.
    LangGraph's exact return shape for a Pydantic-schema StateGraph (a dict of
    merged fields vs. a reconstructed schema instance) varies by version — this
    handles either case defensively rather than assuming one.
    """
    if isinstance(result, CourseGraphState):
        return result
    if isinstance(result, dict):
        return state.model_copy(update=result)
    raise TypeError(f"Unexpected graph.ainvoke() result type: {type(result)}")


def _get_state(course_id: UUID) -> CourseGraphState:
    state = _SESSION_STORE.get(course_id)
    if state is None:
        target_str = str(course_id)
        for sid, s in _SESSION_STORE.items():
            if str(sid) == target_str or str(s.course_graph.course_id) == target_str:
                return s
        disk_state = load_course_from_disk(course_id)
        if disk_state:
            _SESSION_STORE[disk_state.course_graph.course_id] = disk_state
            _register_nodes(disk_state.course_graph.course_id, disk_state.course_graph)
            return disk_state
        raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"No course session found for {course_id}")
    return state


def _find_node(course_graph: CourseGraph, node_id: UUID) -> CourseNode:
    target_str = str(node_id)
    for node in course_graph.nodes:
        if node.node_id == node_id or str(node.node_id) == target_str:
            return node
    raise HTTPException(status_code=HTTP_404_NOT_FOUND, detail=f"Node {node_id} not found in course")


@router.post("/materials/upload", response_model=MaterialUploadResponse)
async def upload_materials(
    files: list[UploadFile] = File(...),
    session_id: Optional[str] = Form(None),
) -> MaterialUploadResponse:
    """
    Ingests and parses uploaded study material files (PDF, PPTX, DOCX, TXT, MD).
    Extracts high-level DocumentManifest and persists content chunks to disk.
    """
    from app.tools.document_extractor import BASE_MATERIALS_DIR, process_uploaded_files

    if not files:
        raise HTTPException(status_code=400, detail="No files provided for upload")

    if not session_id:
        session_id = uuid4().hex[:12]

    upload_dir = BASE_MATERIALS_DIR / session_id / "raw"
    upload_dir.mkdir(parents=True, exist_ok=True)

    saved_files: list[tuple[Path, str]] = []
    for file in files:
        safe_filename = Path(file.filename or f"upload_{uuid4().hex[:6]}").name
        dest_path = upload_dir / safe_filename
        content = await file.read()
        dest_path.write_bytes(content)
        saved_files.append((dest_path, safe_filename))

    sid, manifest = process_uploaded_files(saved_files, session_id=session_id)
    return MaterialUploadResponse(
        session_id=sid,
        manifest=manifest,
        total_files=len(manifest.files),
        total_chunks=manifest.total_chunks,
    )


@router.post("/assess-scope", response_model=ScopeAssessmentResponse)
async def assess_scope_endpoint(payload: ScopeAssessmentRequest) -> ScopeAssessmentResponse:
    """
    Pre-flight assessment to check if the proposed topic is overly broad or ambiguous,
    check for topic mismatch with uploaded materials, or infer the topic if left blank.
    """
    from app.core.agent_trace_logger import set_current_topic_context
    set_current_topic_context(payload.topic or "Uploaded Notes")
    return await assess_topic_scope(
        topic=payload.topic,
        profile=payload.profile,
        time_budget_minutes=payload.time_budget_minutes,
        is_infinite_budget=payload.is_infinite_budget,
        document_manifest=payload.document_manifest,
    )


@router.post("/start", response_model=StartCourseResponse)
async def start_course(payload: StartCourseRequest) -> StartCourseResponse:
    """
    Step 4.1-4.2. Kicks off the LangGraph run through syllabus generation and
    resource hunting. Seeds CourseGraphState.course_graph with a placeholder
    (empty-nodes) CourseGraph carrying topic/grade_level/time_budget_minutes,
    since _syllabus_node reads those three values off state.course_graph rather
    than from separate top-level state fields.
    """
    refined_topic = payload.topic
    # Auto-infer topic from document manifest if user left topic blank
    if not refined_topic.strip() and payload.document_manifest and payload.document_manifest.detected_topic:
        refined_topic = payload.document_manifest.detected_topic
    elif not refined_topic.strip() and payload.document_manifest and payload.document_manifest.files:
        refined_topic = f"Study Material: {payload.document_manifest.files[0].get('file_name', 'Course Notes')}"

    if payload.clarification_answers:
        formatted_parts = []
        for k, v in payload.clarification_answers.items():
            if not v:
                continue
            if isinstance(v, list):
                formatted_parts.append(f"{k}: {', '.join(str(item) for item in v)}")
            else:
                formatted_parts.append(f"{k}: {v}")
        clarifications_str = "; ".join(formatted_parts)
        if clarifications_str:
            refined_topic = f"{refined_topic} (Focused Scope: {clarifications_str})"

    # Task 4: Use client-specified course_id if provided so client can poll status immediately
    course_id = payload.course_id or uuid4()
    user_title = (payload.course_title or "").strip()
    if not user_title:
        user_title = refined_topic[:40] if refined_topic else "Untitled Course"

    placeholder_graph = CourseGraph(
        course_id=course_id,
        title=user_title,
        topic=refined_topic,
        grade_level=payload.profile.academic_status_and_age,
        time_budget_minutes=payload.time_budget_minutes,
        is_infinite_budget=payload.is_infinite_budget,
        nodes=[],
    )
    from app.core.agent_trace_logger import set_current_topic_context

    set_current_topic_context(refined_topic)

    initial_state = CourseGraphState(
        course_graph=placeholder_graph,
        user_profile=payload.profile,
        cognitive_profile=CognitiveProfile(user_id=payload.profile.user_id),
        document_manifest=payload.document_manifest,
        uploaded_file_ids=payload.uploaded_file_ids,
    )

    result = await graph.ainvoke(initial_state)
    final_state = await _merge_graph_result(initial_state, result)

    # Ensure final_state.course_graph.course_id matches the established course_id and has short title
    final_state.course_graph.course_id = course_id
    final_state.course_graph.title = user_title

    _register_nodes(course_id, final_state.course_graph)
    _SESSION_STORE[course_id] = final_state
    persist_course_to_disk(final_state.course_graph, final_state.user_profile)

    return StartCourseResponse(course_graph=final_state.course_graph)


@router.get("/{course_id}/status")
async def get_generation_status(course_id: UUID) -> dict:
    """
    Task 4.2: Real-time execution status polling endpoint.
    A pollable REST endpoint is chosen as the simplest, most robust mechanism:
    it avoids WebSocket reconnection/proxy overhead while providing immediate visibility.
    """
    from app.core.status_tracker import get_course_status
    return get_course_status(course_id)


@router.get("/history", response_model=list[CourseSummary])
async def get_courses_history() -> list[CourseSummary]:
    """
    Returns the list of all saved courses from local logs/courses/ directory.
    """
    return list_courses_from_disk()


@router.get("/{course_id}", response_model=CourseGraph)
async def get_course(course_id: UUID) -> CourseGraph:
    """
    Phase 5 addition. Returns the CURRENT CourseGraph for course_id — i.e.
    whatever state.course_graph looks like right now in _SESSION_STORE,
    reflecting any node unlocks or remediation-node injections that have
    happened server-side since the course was started. This is the
    authoritative refetch endpoint the frontend was missing: a hard refresh on
    the workspace page, or a refetch after a quiz submission, should call this
    rather than relying on sessionStorage or client-side inference.
    """
    state = _get_state(course_id)
    return state.course_graph


@router.get("/{course_id}/node/{node_id}", response_model=NodeContentResponse)
async def open_node(course_id: UUID, node_id: UUID) -> NodeContentResponse:
    """
    Step 4.4-4.5. Lazy-triggers Agent 3 + Agent 5 Mode A (and Agent 4's quiz
    generation, per this graph's fixed linear wiring) for this node if not
    already generated; 423-locked if the node's prerequisites aren't COMPLETED.
    Uses on-disk/in-memory cache to avoid re-generating already visited/completed nodes.
    Preserves COMPLETED status when revisiting.
    """
    state = _get_state(course_id)
    node = _find_node(state.course_graph, node_id)

    from app.core.status_tracker import set_course_status
    from app.core.agent_trace_logger import set_current_topic_context
    from app.api.routes_quiz import to_public_quiz_package

    set_current_topic_context(state.course_graph.topic)

    # 1. Fast Cache Hit: if node already exists in persistent storage, serve it immediately!
    cached = get_cached_node(course_id, node_id)
    if cached is not None:
        logger.info("Serving node %s from persistent cache (zero LLM calls)", node_id)
        state.active_node_id = node_id
        state.active_lesson = cached.lesson
        state.active_audit = cached.audit
        if cached.quiz is not None:
            state.active_quiz = cached.quiz
            node.quiz_id = cached.quiz.quiz_id
        node.lesson_content_id = cached.lesson.content_id

        # Preserve status: do NOT reset COMPLETED status
        if node.status != NodeStatus.COMPLETED:
            if not getattr(node, "requires_quiz", True) or getattr(node, "is_orientation", False):
                node.status = NodeStatus.UNLOCKED
            else:
                node.status = NodeStatus.ASSESSMENT

        set_course_status(course_id, "Ready", step="ready", node_id=node_id)
        _register_nodes(course_id, state.course_graph)
        _SESSION_STORE[course_id] = state
        persist_course_to_disk(state.course_graph, state.user_profile)
        public_quiz = to_public_quiz_package(cached.quiz) if cached.quiz else None
        return NodeContentResponse(lesson=cached.lesson, audit=cached.audit, quiz=public_quiz)

    # 2. Cache Miss: check if node is still locked before generating
    if node.status == NodeStatus.LOCKED:
        raise HTTPException(status_code=HTTP_423_LOCKED, detail=f"Node {node_id} is still locked")

    set_course_status(course_id, "Loading topic...", step="open_node", node_id=node_id)
    state.active_node_id = node_id
    result = await graph.ainvoke(state)
    state = await _merge_graph_result(state, result)

    if state.active_lesson is None or state.active_audit is None:
        raise HTTPException(status_code=500, detail="Node content generation did not complete")

    node = _find_node(state.course_graph, node_id)  # re-fetch: state may be a new object after merge
    node.lesson_content_id = state.active_lesson.content_id
    if state.active_quiz is not None:
        node.quiz_id = state.active_quiz.quiz_id

    # Preserve status: do NOT reset COMPLETED status
    if node.status != NodeStatus.COMPLETED:
        if not getattr(node, "requires_quiz", True) or getattr(node, "is_orientation", False):
            node.status = NodeStatus.UNLOCKED
        else:
            node.status = NodeStatus.ASSESSMENT

    # Persist newly generated content
    save_cached_node(
        course_id=course_id,
        node_id=node_id,
        lesson=state.active_lesson,
        audit=state.active_audit,
        quiz=state.active_quiz,
    )

    set_course_status(course_id, "Ready", step="ready", node_id=node_id)
    _register_nodes(course_id, state.course_graph)
    _SESSION_STORE[course_id] = state
    persist_course_to_disk(state.course_graph, state.user_profile)

    public_quiz = to_public_quiz_package(state.active_quiz) if state.active_quiz else None
    return NodeContentResponse(lesson=state.active_lesson, audit=state.active_audit, quiz=public_quiz)


@router.post("/{course_id}/node/{node_id}/complete-orientation", response_model=CourseGraph)
async def complete_orientation_endpoint(course_id: UUID, node_id: UUID) -> CourseGraph:
    """
    Marks the Chapter 0 Course Orientation node as COMPLETED, and unlocks dependent nodes.
    Requires no quiz.
    """
    state = _get_state(course_id)
    node = _find_node(state.course_graph, node_id)
    node.status = NodeStatus.COMPLETED

    from app.core.state_manager import unlock_dependent_nodes
    unlock_dependent_nodes(state, node_id)
    _SESSION_STORE[course_id] = state
    persist_course_to_disk(state.course_graph, state.user_profile)
    return state.course_graph


@router.patch("/{course_id}/rename", response_model=CourseGraph)
async def rename_course_endpoint(course_id: UUID, payload: RenameCourseRequest) -> CourseGraph:
    """
    Renames a course title to a user-defined short title and updates disk storage.
    """
    state = _get_state(course_id)
    state.course_graph.title = payload.title.strip()
    _SESSION_STORE[course_id] = state
    persist_course_to_disk(state.course_graph, state.user_profile)
    return state.course_graph


@router.delete("/{course_id}")
async def delete_course_endpoint(course_id: UUID) -> dict:
    """
    Deletes a course from local logs/courses/ storage and in-memory session.
    """
    delete_course_from_disk(course_id)
    target_str = str(course_id)
    for sid in list(_SESSION_STORE.keys()):
        if str(sid) == target_str:
            del _SESSION_STORE[sid]
    return {"status": "success", "message": f"Course {course_id} deleted"}


@router.post("/{course_id}/node/{node_id}/rephrase", response_model=LessonContent)
async def rephrase_node_section(course_id: UUID, node_id: UUID, payload: RephraseRequest) -> LessonContent:
    """Step 4.6 highlight-rephrase handler."""
    state = _get_state(course_id)
    node = _find_node(state.course_graph, node_id)  # 404s if the node doesn't exist at all

    if state.active_lesson is None or state.active_lesson.node_id != node_id:
        raise HTTPException(
            status_code=HTTP_409_CONFLICT,
            detail=f"Node {node_id} has no active lesson loaded — open the node before requesting a rephrase",
        )

    # Track user interaction in telemetry and cognitive profile
    from app.schemas.course_schemas import TelemetryEvent
    interaction_note = payload.doubt_query or payload.highlighted_text[:100]
    state.telemetry_log.append(
        TelemetryEvent(
            node_id=node_id,
            event_type="highlight_rephrase",
            value=f"Doubt/Rephrase: {interaction_note}",
        )
    )

    # Keep track of confusion points to guide future personalization
    if payload.doubt_query and payload.doubt_query.strip():
        state.cognitive_profile.recent_confusion_points.append(
            f"Node '{node.title}': {payload.doubt_query.strip()}"
        )
    elif payload.highlighted_text and payload.highlighted_text.strip():
        snippet = payload.highlighted_text.strip().replace("\n", " ")[:80]
        state.cognitive_profile.recent_confusion_points.append(
            f"Node '{node.title}': confused by '{snippet}'"
        )
    if len(state.cognitive_profile.recent_confusion_points) > 10:
        state.cognitive_profile.recent_confusion_points = state.cognitive_profile.recent_confusion_points[-10:]

    updated_lesson = await rephrase_section(
        state.active_lesson, payload, state.user_profile, state.cognitive_profile
    )
    state.active_lesson = updated_lesson
    update_cached_lesson(course_id, node_id, updated_lesson)
    _SESSION_STORE[course_id] = state

    return updated_lesson


class ChangeDepthRequest(BaseModel):
    """
    Request body for the depth-change endpoint.
    """
    new_depth: DepthLevel


@router.patch("/{course_id}/node/{node_id}/depth", response_model=LessonContent)
async def change_node_depth(course_id: UUID, node_id: UUID, payload: ChangeDepthRequest) -> LessonContent:
    """
    Step 4.6 local depth slider handler. Calls agent_personalizer.regenerate_at_depth
    against the currently active lesson and persists the result onto
    state.active_lesson.
    """
    state = _get_state(course_id)
    _find_node(state.course_graph, node_id)  # 404s if the node doesn't exist at all

    if state.active_lesson is None or state.active_lesson.node_id != node_id:
        raise HTTPException(
            status_code=HTTP_409_CONFLICT,
            detail=f"Node {node_id} has no active lesson loaded — open the node before changing its depth",
        )

    updated_lesson = await regenerate_at_depth(state.active_lesson, payload.new_depth)
    if state.active_lesson.youtube_video and not updated_lesson.youtube_video:
        updated_lesson.youtube_video = state.active_lesson.youtube_video
    state.active_lesson = updated_lesson
    update_cached_lesson(course_id, node_id, updated_lesson)
    _SESSION_STORE[course_id] = state

    return updated_lesson


@router.post("/{course_id}/node/{node_id}/youtube", response_model=YouTubeSearchResponse)
async def search_node_youtube_video(
    course_id: UUID,
    node_id: UUID,
    payload: Optional[YouTubeSearchRequest] = None,
) -> YouTubeSearchResponse:
    """
    Concept-scoped YouTube search & content verification endpoint.
    Searches YouTube strictly for this node's concept, inspects candidate transcripts,
    and returns the single most accurate embeddable video (or found=False).
    """
    state = _get_state(course_id)
    node = _find_node(state.course_graph, node_id)
    force_refresh = bool(payload and payload.force_refresh)

    cached = get_cached_node(course_id, node_id)
    lesson = (
        state.active_lesson
        if state.active_lesson and state.active_lesson.node_id == node_id
        else (cached.lesson if cached else None)
    )

    if lesson is None:
        raise HTTPException(
            status_code=HTTP_409_CONFLICT,
            detail=f"Node {node_id} has no active lesson loaded — open the node before searching YouTube",
        )

    if not force_refresh and lesson.youtube_video is not None:
        return YouTubeSearchResponse(
            found=True,
            video=lesson.youtube_video,
            message="Loaded cached content-verified video for this concept.",
            candidates_checked=1,
            queries_used=[],
        )

    result = await find_verified_youtube_video(
        node=node,
        lesson=lesson,
        user_profile=state.user_profile,
    )

    if result.found and result.video is not None:
        lesson.youtube_video = result.video
        if state.active_lesson and state.active_lesson.node_id == node_id:
            state.active_lesson = lesson
        update_cached_lesson(course_id, node_id, lesson)
        _SESSION_STORE[course_id] = state

    return result