"""
backend/app/core/course_cache.py

Manages on-disk and in-memory caching of generated node content
(LessonContent, FactCheckAudit, QuizPackage) to prevent costly, slow, and redundant
re-generation of already-visited or completed course chapters.
Stores node data under: logs/courses/{course_id}/nodes/{node_id}.json
"""

import json
import logging
import os
from pathlib import Path
from typing import Optional
from uuid import UUID

from pydantic import BaseModel

from app.schemas.course_schemas import AssessmentCard, ContentAuditResult, LessonContent, QuizPackage

logger = logging.getLogger(__name__)

# Base directory for persisted course node cache
_LOGS_DIR = Path(__file__).resolve().parent.parent.parent / "logs" / "courses"


class NodeCacheEntry(BaseModel):
    course_id: UUID
    node_id: UUID
    lesson: LessonContent
    audit: ContentAuditResult
    quiz: Optional[QuizPackage] = None
    assessment_cards: list[AssessmentCard] = []


def _normalize_uuid(val: UUID | str) -> UUID:
    if isinstance(val, UUID):
        return val
    return UUID(str(val))


# Process-lifetime in-memory cache: (course_id, node_id) -> NodeCacheEntry
_MEMORY_CACHE: dict[tuple[UUID, UUID], NodeCacheEntry] = {}


def _get_node_cache_path(course_id: UUID | str, node_id: UUID | str) -> Path:
    c_id = str(course_id)
    n_id = str(node_id)
    course_dir = _LOGS_DIR / c_id / "nodes"
    course_dir.mkdir(parents=True, exist_ok=True)
    return course_dir / f"{n_id}.json"


def has_cached_node(course_id: UUID | str, node_id: UUID | str) -> bool:
    """Returns True if the node has already been generated and persisted to storage."""
    return get_cached_node(course_id, node_id) is not None


def get_cached_node(course_id: UUID | str, node_id: UUID | str) -> Optional[NodeCacheEntry]:
    """
    Retrieves cached node content (Lesson, Audit, Quiz) from memory or disk.
    Returns None if the node has not yet been generated.
    """
    try:
        norm_course_id = _normalize_uuid(course_id)
        norm_node_id = _normalize_uuid(node_id)
    except (ValueError, TypeError):
        return None

    cache_key = (norm_course_id, norm_node_id)
    if cache_key in _MEMORY_CACHE:
        return _MEMORY_CACHE[cache_key]

    file_path = _get_node_cache_path(norm_course_id, norm_node_id)
    if file_path.exists():
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            entry = NodeCacheEntry.model_validate(data)
            # Ensure lesson has test_cards synced
            if entry.assessment_cards and not entry.lesson.test_cards:
                entry.lesson.test_cards = list(entry.assessment_cards)
            _MEMORY_CACHE[cache_key] = entry
            logger.info("Loaded cached node content from disk for node %s in course %s", norm_node_id, norm_course_id)
            return entry
        except Exception as e:
            logger.warning("Failed to read node cache file %s: %s", file_path, e)

    return None


def save_cached_node(
    course_id: UUID | str,
    node_id: UUID | str,
    lesson: LessonContent,
    audit: ContentAuditResult,
    quiz: Optional[QuizPackage] = None,
    assessment_cards: Optional[list[AssessmentCard]] = None,
) -> NodeCacheEntry:
    """
    Saves generated or updated node content to both in-memory cache and on-disk JSON file,
    preserving persistent assessment cards history.
    """
    norm_course_id = _normalize_uuid(course_id)
    norm_node_id = _normalize_uuid(node_id)

    # Determine assessment cards to persist
    cards: list[AssessmentCard] = []
    if assessment_cards is not None:
        cards = list(assessment_cards)
    elif lesson.test_cards:
        cards = list(lesson.test_cards)
    else:
        existing = get_cached_node(norm_course_id, norm_node_id)
        if existing and existing.assessment_cards:
            cards = list(existing.assessment_cards)

    # Keep lesson in sync
    lesson.test_cards = cards

    entry = NodeCacheEntry(
        course_id=norm_course_id,
        node_id=norm_node_id,
        lesson=lesson,
        audit=audit,
        quiz=quiz,
        assessment_cards=cards,
    )
    cache_key = (norm_course_id, norm_node_id)
    _MEMORY_CACHE[cache_key] = entry

    file_path = _get_node_cache_path(norm_course_id, norm_node_id)
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(entry.model_dump_json(indent=2))
        logger.info("Persisted node content cache to %s (cards: %d)", file_path, len(cards))
    except Exception as e:
        logger.error("Failed to write node cache to %s: %s", file_path, e)

    return entry


def update_cached_lesson(course_id: UUID | str, node_id: UUID | str, lesson: LessonContent) -> None:
    """
    Updates the lesson portion of a cached node (e.g. after in-node rephrasing or depth changing).
    """
    entry = get_cached_node(course_id, node_id)
    if entry is not None:
        save_cached_node(
            course_id=course_id,
            node_id=node_id,
            lesson=lesson,
            audit=entry.audit,
            quiz=entry.quiz,
            assessment_cards=entry.assessment_cards,
        )


def update_cached_quiz(course_id: UUID | str, node_id: UUID | str, quiz: QuizPackage) -> None:
    """
    Updates the quiz portion of a cached node (e.g. after a custom quiz is generated).
    """
    entry = get_cached_node(course_id, node_id)
    if entry is not None:
        save_cached_node(
            course_id=course_id,
            node_id=node_id,
            lesson=entry.lesson,
            audit=entry.audit,
            quiz=quiz,
            assessment_cards=entry.assessment_cards,
        )


def save_cached_assessment_card(
    course_id: UUID | str,
    node_id: UUID | str,
    card: AssessmentCard,
) -> None:
    """
    Appends a new assessment card to the node's persistent history, storing it both
    in-memory and on-disk in the node JSON.
    """
    entry = get_cached_node(course_id, node_id)
    if entry is not None:
        # Prepend or append card (most recent first)
        updated_cards = [card] + [c for c in entry.assessment_cards if c.card_id != card.card_id]
        save_cached_node(
            course_id=course_id,
            node_id=node_id,
            lesson=entry.lesson,
            audit=entry.audit,
            quiz=entry.quiz,
            assessment_cards=updated_cards,
        )


def get_cached_assessment_cards(course_id: UUID | str, node_id: UUID | str) -> list[AssessmentCard]:
    """Retrieves all persisted assessment cards for a given node."""
    entry = get_cached_node(course_id, node_id)
    if entry is not None:
        return entry.assessment_cards
    return []


def delete_cached_assessment_card(
    course_id: UUID | str,
    node_id: UUID | str,
    card_id: UUID | str,
) -> bool:
    """
    Deletes an assessment card by card_id from the node's persistent history on disk and in memory.
    """
    entry = get_cached_node(course_id, node_id)
    if entry is not None:
        target_str = str(card_id)
        original_len = len(entry.assessment_cards)
        updated_cards = [c for c in entry.assessment_cards if str(c.card_id) != target_str]
        if len(updated_cards) < original_len:
            save_cached_node(
                course_id=course_id,
                node_id=node_id,
                lesson=entry.lesson,
                audit=entry.audit,
                quiz=entry.quiz,
                assessment_cards=updated_cards,
            )
            return True
    return False
