"""
backend/app/agents/agent_personalizer.py

Agent 3 — Personalizer. Only runs when a node transitions LOCKED -> user opens it
(lazy loading, per Step 4.4). Also handles the Step 4.6 highlight-rephrase loop and
regenerates content when the local depth slider changes.

LLM output uses a dedicated, minimal Pydantic schema (_LLMVisualBlock /
_LLMLessonResponse) — same reasoning as agent_syllabus.py: VisualSpec carries a
server-generated visual_id and an is_sanitized flag the model has no business
setting itself, so the LLM only ever produces visual_type + raw_code pairs, which
this module then wraps into real (unsanitized) VisualSpec objects before handing
them to tools/sanitizer.py.

Sanitizer-failure policy: a single malformed visual block (one that fails
tools.sanitizer.sanitize_visual) is dropped rather than failing the whole lesson —
a lesson with 2 working diagrams and 1 silently-omitted broken one is a better
outcome for the student than no lesson at all. Each drop is logged at WARNING so
it's visible in aggregate without being fatal per-request.

INTERFACE NOTE (rephrase_section): widened to accept `profile: UserProfile` as a
third parameter, so the Step 4.6 rephrase can genuinely draw on
profile.interests_and_analogies rather than a generic "different analogy"
instruction. This ripples forward to workflow.py's personalizer-node adapter and
routes_course.py's rephrase endpoint (both still unwritten) — both must pass
state.user_profile through to this call.
"""

import logging
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.schemas.course_schemas import (
    DepthLevel,
    LessonContent,
    RephraseRequest,
    ResourcePayload,
    UserProfile,
    VisualSpec,
    VisualType,
)
from app.tools.sanitizer import sanitize_visual

logger = logging.getLogger(__name__)

# Ceiling on how much raw source text gets concatenated into a single generation
# prompt. Mirrors youtube_tool.MAX_TRANSCRIPT_CHARS' reasoning: several
# ResourcePayloads for one node can otherwise add up to more context than is
# useful (or affordable) to hand the model in one call.
MAX_SOURCE_CHARS_PER_PROMPT = 12_000

_DEPTH_GUIDANCE = {
    DepthLevel.ELI5: "Explain this as simply as possible, like to a curious 10-year-old — short sentences, concrete everyday comparisons, no jargon.",
    DepthLevel.STANDARD: "Explain this at a standard textbook level appropriate for the student's grade level — clear, structured, some technical vocabulary defined as you go.",
    DepthLevel.ADVANCED: "Explain this with full technical rigor — precise terminology, edge cases, and deeper 'why it works' reasoning, appropriate for a motivated advanced student.",
}


# ----------------------------------------------------------------------------------
# LLM-facing schema (internal only — never exposed outside this module)
# ----------------------------------------------------------------------------------

class _LLMVisualBlock(BaseModel):
    """One declarative visual as proposed by the LLM, before VisualSpec wrapping."""
    visual_type: VisualType
    raw_code: str = Field(..., min_length=1)


class _LLMLessonResponse(BaseModel):
    """Top-level structured-output contract for a full lesson generation call."""
    markdown_body: str = Field(..., min_length=1)
    visuals: list[_LLMVisualBlock] = Field(default_factory=list, max_length=4)


class _LLMLessonRewrite(BaseModel):
    """
    Structured-output contract shared by regenerate_at_depth and rephrase_section —
    both are "take existing finished content and rewrite it" operations rather than
    "generate from raw sources," so neither needs the visuals list from
    _LLMLessonResponse: visuals aren't depth- or highlight-dependent and are carried
    over unchanged from the existing LessonContent.
    """
    markdown_body: str = Field(..., min_length=1)


# ----------------------------------------------------------------------------------
# Public entrypoints
# ----------------------------------------------------------------------------------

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
    llm_response = await _call_gemini_structured(
        prompt=_build_generation_prompt(sources, profile, depth),
        response_schema=_LLMLessonResponse,
    )

    clean_visuals = _sanitize_llm_visuals(llm_response.visuals)

    return LessonContent(
        node_id=node_id,
        depth_level=depth,
        markdown_body=llm_response.markdown_body,
        visuals=clean_visuals,
        source_resource_ids=[s.resource_id for s in sources],
    )


async def regenerate_at_depth(existing: LessonContent, new_depth: DepthLevel) -> LessonContent:
    """
    Step 4.6 local depth slider handler — re-renders explanation density without
    re-hunting resources. Rewrites from existing.markdown_body (not the original
    ResourcePayloads, which this function doesn't have access to by signature) —
    this keeps the operation cheap and matches the "local" framing of the depth
    slider: it's re-explaining what was already synthesized, not re-researching.
    Visuals are carried over unchanged; depth affects prose density, not diagrams.
    """
    if new_depth == existing.depth_level:
        return existing

    llm_response = await _call_gemini_structured(
        prompt=_build_depth_rewrite_prompt(existing.markdown_body, new_depth),
        response_schema=_LLMLessonRewrite,
    )

    return existing.model_copy(
        update={
            "content_id": uuid4(),
            "depth_level": new_depth,
            "markdown_body": llm_response.markdown_body,
        }
    )


async def rephrase_section(
    existing: LessonContent, request: RephraseRequest, profile: UserProfile
) -> LessonContent:
    """
    Step 4.6 highlight-rephrase handler — regenerates just the highlighted section
    using an alternative analogy drawn from profile.interests_and_analogies.

    Inputs:  existing (the current LessonContent), request (which text the student
             highlighted), profile (for personalized analogy selection).
    Outputs: a new LessonContent with the highlighted portion rewritten; everything
             else in markdown_body is preserved verbatim.
    """
    llm_response = await _call_gemini_structured(
        prompt=_build_rephrase_prompt(existing.markdown_body, request.highlighted_text, profile),
        response_schema=_LLMLessonRewrite,
    )

    return existing.model_copy(
        update={
            "content_id": uuid4(),
            "markdown_body": llm_response.markdown_body,
        }
    )


# ----------------------------------------------------------------------------------
# Visual sanitization helper
# ----------------------------------------------------------------------------------

def _sanitize_llm_visuals(llm_visuals: list[_LLMVisualBlock]) -> list[VisualSpec]:
    """Wraps each LLM-proposed visual block into a real VisualSpec and runs it
    through tools.sanitizer.sanitize_visual, dropping (and logging) any that fail."""
    clean_visuals: list[VisualSpec] = []
    for block in llm_visuals:
        raw_spec = VisualSpec(visual_type=block.visual_type, raw_code=block.raw_code, is_sanitized=False)
        try:
            clean_visuals.append(sanitize_visual(raw_spec))
        except ValueError as exc:
            logger.warning("Dropped unsanitizable %s visual: %s", block.visual_type.value, exc)
            continue

    return clean_visuals


# ----------------------------------------------------------------------------------
# Prompt construction
# ----------------------------------------------------------------------------------

def _truncate_sources(sources: list[ResourcePayload]) -> str:
    """Concatenates raw source text up to MAX_SOURCE_CHARS_PER_PROMPT, favoring
    earlier (typically higher-tier — Tavily/DuckDuckGo before NCERT fallback)
    sources first since hunt_resource's cascade already orders by preference."""
    chunks: list[str] = []
    remaining = MAX_SOURCE_CHARS_PER_PROMPT
    for source in sources:
        if remaining <= 0:
            break
        if not source.raw_text.strip():
            continue
        text = source.raw_text[:remaining]
        chunks.append(f"[Source: {source.source_type.value}]\n{text}")
        remaining -= len(text)

    return "\n\n---\n\n".join(chunks) if chunks else "(No source material was available for this topic.)"


def _build_generation_prompt(sources: list[ResourcePayload], profile: UserProfile, depth: DepthLevel) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    source_text = _truncate_sources(sources)

    return (
        f"You are writing a personalized lesson for a student described as: "
        f"{profile.academic_status_and_age}. Their learning habits: {profile.learning_habits}. "
        f"Draw analogies from their interests where natural: {interests}. "
        f"{_DEPTH_GUIDANCE[depth]}\n\n"
        "Base the lesson on the following source material (synthesize and rewrite in your own "
        "words — do not copy verbatim):\n\n"
        f"{source_text}\n\n"
        "Write markdown_body as the full lesson text, using $...$ for inline LaTeX math where "
        "relevant. Optionally include up to 4 supporting visuals: mermaid flowcharts/diagrams "
        "(as strict-mode-compatible Mermaid syntax), interactive-plot specs (as a JSON string "
        "with only 'data', 'layout', and 'config' keys, Plotly.js-compatible), or svg diagrams "
        "(as plain SVG markup with no <script> tags or event-handler attributes). Only include a "
        "visual if it genuinely clarifies the concept — prose alone is fine for simple topics."
    )


def _build_depth_rewrite_prompt(existing_markdown: str, new_depth: DepthLevel) -> str:
    return (
        f"Rewrite the following lesson content at a different explanation depth. "
        f"{_DEPTH_GUIDANCE[new_depth]}\n\n"
        "Preserve all factual content and the overall structure — only change the depth, "
        "vocabulary, and level of detail. Keep any $...$ inline LaTeX math notation intact.\n\n"
        f"Original lesson content:\n\n{existing_markdown}"
    )


def _build_rephrase_prompt(existing_markdown: str, highlighted_text: str, profile: UserProfile) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    return (
        "A student found the following highlighted portion of a lesson confusing:\n\n"
        f"\"{highlighted_text}\"\n\n"
        f"The student is described as: {profile.academic_status_and_age}. Their learning "
        f"habits: {profile.learning_habits}. Their interests, which you should draw a fresh "
        f"analogy from for this rewrite: {interests}.\n\n"
        "Rewrite the FULL lesson content below, keeping everything the same EXCEPT the "
        "highlighted portion — replace that portion's explanation with a NEW analogy or "
        "approach grounded in the student's interests above (different from whatever "
        "explanation was originally used there), to give the student a second way of "
        "understanding the same idea. Keep any $...$ inline LaTeX math intact and preserve "
        "the rest of the lesson verbatim.\n\n"
        f"Full lesson content:\n\n{existing_markdown}"
    )


# ----------------------------------------------------------------------------------
# Gemini call plumbing
# ----------------------------------------------------------------------------------

async def _call_gemini_structured(prompt: str, response_schema: type[BaseModel]) -> BaseModel:
    """
    Thin wrapper around langchain-google-genai's structured-output call. Duplicated
    from agent_syllabus.py's private helper of the same shape rather than imported
    — each agent module owns its own LLM call plumbing so a Phase-2 file never
    depends on another Phase-2 file's private (underscore-prefixed) internals. If
    this duplication becomes a maintenance burden across agents, it's a good
    candidate to promote to a shared app/core/llm_client.py later.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI

    settings = get_settings()
    model = ChatGoogleGenerativeAI(
        model=settings.gemini_model_name,
        google_api_key=settings.gemini_api_key,
        temperature=0.5,
    )
    structured_model = model.with_structured_output(response_schema)

    try:
        result = await structured_model.ainvoke(prompt)
    except Exception as exc:
        raise RuntimeError(f"Gemini structured-output call failed: {exc}") from exc

    if not isinstance(result, response_schema):
        result = response_schema.model_validate(result)

    return result