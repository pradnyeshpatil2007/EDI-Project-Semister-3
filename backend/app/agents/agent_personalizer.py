"""
backend/app/agents/agent_personalizer.py

Agent 3 — Personalizer. Only runs when a node transitions LOCKED -> user opens it
(lazy loading, per Step 4.4). Also handles the Step 4.6 highlight-rephrase loop and
regenerates content when the local depth slider changes.
"""

from uuid import UUID

from app.schemas.course_schemas import (
    DepthLevel,
    LessonContent,
    RephraseRequest,
    ResourcePayload,
    UserProfile,
    VisualSpec,
)
from app.tools.sanitizer import sanitize_visual


async def generate_lesson(
    node_id: UUID,
    sources: list[ResourcePayload],
    profile: UserProfile,
    depth: DepthLevel = DepthLevel.STANDARD,
) -> LessonContent:
    """
    Inputs:  node_id, raw sources harvested by Agent 2, the student's UserProfile
             (for analogy selection), and the requested DepthLevel.
    Outputs: LessonContent with markdown_body + a list of *sanitized* VisualSpecs
             (every visual passes through tools/sanitizer.py before being attached).
    """
    # TODO: prompt Gemini with sources + profile.interests_and_analogies + depth
    #       to produce markdown_body and raw visual blocks (mermaid/plotly/svg)
    raw_visuals: list[VisualSpec] = []  # TODO: parse LLM output into VisualSpec objects
    clean_visuals = [sanitize_visual(v) for v in raw_visuals]

    return LessonContent(
        node_id=node_id,
        depth_level=depth,
        markdown_body="",  # TODO
        visuals=clean_visuals,
        source_resource_ids=[s.resource_id for s in sources],
    )


async def regenerate_at_depth(existing: LessonContent, new_depth: DepthLevel) -> LessonContent:
    """Step 4.6 local depth slider handler — re-renders explanation density without
    re-hunting resources."""
    raise NotImplementedError


async def rephrase_section(existing: LessonContent, request: RephraseRequest) -> LessonContent:
    """Step 4.6 highlight-rephrase handler — regenerates just the highlighted
    section using an alternative analogy from profile.interests_and_analogies."""
    raise NotImplementedError