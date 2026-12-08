import json
import logging
import os
import shutil
from pathlib import Path
from typing import Optional
from uuid import UUID

from app.schemas.course_schemas import (
    CognitiveProfile,
    CourseGraph,
    CourseGraphState,
    CourseSummary,
    RenameCourseRequest,
    UserProfile,
)

logger = logging.getLogger(__name__)

# Base directory for logs/courses (d:\EDI Project Sem 3\micro-curriculum-architect\backend\logs\courses)
COURSES_DIR = Path(__file__).resolve().parent.parent.parent / "logs" / "courses"
COURSES_DIR.mkdir(parents=True, exist_ok=True)


def persist_course_to_disk(course_graph: CourseGraph, profile: Optional[UserProfile] = None) -> None:
    try:
        course_dir = COURSES_DIR / str(course_graph.course_id)
        course_dir.mkdir(parents=True, exist_ok=True)
        course_file = course_dir / "course.json"
        data = {
            "course_graph": course_graph.model_dump(mode="json"),
            "user_profile": profile.model_dump(mode="json") if profile else None,
        }
        with open(course_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)
    except Exception as e:
        logger.error(f"Failed to persist course {course_graph.course_id} to disk: {e}")


def load_course_from_disk(course_id: UUID | str) -> Optional[CourseGraphState]:
    try:
        cid_str = str(course_id)
        course_file = COURSES_DIR / cid_str / "course.json"
        if not course_file.exists():
            # Check if any subfolder matches
            for folder in COURSES_DIR.iterdir():
                if folder.is_dir() and folder.name == cid_str:
                    course_file = folder / "course.json"
                    break
        if not course_file.exists():
            return None

        with open(course_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        graph_data = data.get("course_graph")
        if not graph_data:
            return None

        cg = CourseGraph.model_validate(graph_data)
        prof_data = data.get("user_profile")
        if prof_data:
            prof = UserProfile.model_validate(prof_data)
        else:
            prof = UserProfile(
                academic_status_and_age=cg.grade_level,
                interests_and_analogies=[],
                learning_habits="Visual and practical",
            )

        state = CourseGraphState(
            course_graph=cg,
            user_profile=prof,
            cognitive_profile=CognitiveProfile(user_id=prof.user_id),
        )
        return state
    except Exception as e:
        logger.error(f"Failed to load course {course_id} from disk: {e}")
        return None


def list_courses_from_disk() -> list[CourseSummary]:
    summaries = []
    if not COURSES_DIR.exists():
        return summaries

    for folder in COURSES_DIR.iterdir():
        if not folder.is_dir():
            continue
        course_file = folder / "course.json"
        if not course_file.exists():
            continue
        try:
            with open(course_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            cg_data = data.get("course_graph")
            if not cg_data:
                continue
            cg = CourseGraph.model_validate(cg_data)
            completed_count = sum(1 for n in cg.nodes if n.status == "completed")
            display_title = cg.title or (cg.topic[:40] if cg.topic else "Untitled Course")
            summaries.append(
                CourseSummary(
                    course_id=cg.course_id,
                    title=display_title,
                    topic=cg.topic,
                    created_at=cg.created_at,
                    total_nodes=len(cg.nodes),
                    completed_nodes=completed_count,
                    grade_level=cg.grade_level,
                )
            )
        except Exception as e:
            logger.warning(f"Error reading course from {course_file}: {e}")

    summaries.sort(key=lambda s: s.created_at, reverse=True)
    return summaries


def delete_course_from_disk(course_id: UUID | str) -> bool:
    cid_str = str(course_id)
    course_dir = COURSES_DIR / cid_str
    if course_dir.exists():
        shutil.rmtree(course_dir, ignore_errors=True)
        return True
    return False
