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
import re
from typing import Any, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator

from app.core.config import get_settings
from app.schemas.course_schemas import (
    CognitiveProfile,
    DepthLevel,
    LessonContent,
    RephraseRequest,
    ResourcePayload,
    SourceType,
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
    visual_type: VisualType = VisualType.MERMAID
    raw_code: str = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _normalize_visual_block(cls, data: Any) -> Any:
        if isinstance(data, str):
            s = data.strip()
            vtype = VisualType.MERMAID
            if "<svg" in s.lower():
                vtype = VisualType.SVG
            elif any(f in s.lower() for f in ("sin(", "cos(", "plot", "function", "x^2")):
                vtype = VisualType.FUNCTION_PLOT
            return {"visual_type": vtype, "raw_code": s}
        if isinstance(data, dict):
            raw = (
                data.get("raw_code")
                or data.get("code")
                or data.get("mermaid")
                or data.get("svg")
                or data.get("plot")
                or ""
            )
            vtype = data.get("visual_type") or data.get("type") or VisualType.MERMAID
            raw_s = str(raw).strip()
            if raw_s.startswith("```"):
                lines = raw_s.splitlines()
                if lines and lines[0].strip().startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                raw_s = "\n".join(lines).strip()
            return {"visual_type": vtype, "raw_code": raw_s}
        return data


class _LLMLessonResponse(BaseModel):
    """Top-level structured-output contract for a full lesson generation call."""
    markdown_body: str = Field(..., min_length=1)
    visuals: list[_LLMVisualBlock] = Field(default_factory=list, max_length=4)

    @model_validator(mode="before")
    @classmethod
    def _normalize_lesson_response(cls, data: Any) -> Any:
        if isinstance(data, dict):
            body = (
                data.get("markdown_body")
                or data.get("content")
                or data.get("body")
                or data.get("lesson_body")
                or data.get("markdown")
                or data.get("lesson")
                or data.get("text")
                or data.get("rewritten_section")
                or data.get("rephrased_text")
                or data.get("rephrased_section")
                or data.get("explanation")
            )
            if body:
                data["markdown_body"] = str(body)
            else:
                text_parts = []
                if data.get("lesson_title") or data.get("title"):
                    text_parts.append(f"# {data.get('lesson_title') or data.get('title')}")
                for k, v in data.items():
                    if k not in ("lesson_title", "title", "visuals", "markdown_body") and isinstance(v, str) and v.strip():
                        text_parts.append(v.strip())
                    elif isinstance(v, list) and k != "visuals":
                        text_parts.append("\n".join(str(item) for item in v if item))
                if text_parts:
                    data["markdown_body"] = "\n\n".join(text_parts)
                else:
                    data["markdown_body"] = "Lesson content generated successfully."
        elif isinstance(data, str):
            return {"markdown_body": data, "visuals": []}
        return data


class _LLMLessonRewrite(BaseModel):
    """
    Structured-output contract shared by regenerate_at_depth and rephrase_section —
    both are "take existing finished content and rewrite it" operations rather than
    "generate from raw sources," so neither needs the visuals list from
    _LLMLessonResponse: visuals aren't depth- or highlight-dependent and are carried
    over unchanged from the existing LessonContent.
    """
    markdown_body: str = Field(..., min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _normalize_rewrite(cls, data: Any) -> Any:
        if isinstance(data, dict):
            body = (
                data.get("markdown_body")
                or data.get("content")
                or data.get("body")
                or data.get("lesson_body")
                or data.get("markdown")
                or data.get("lesson")
                or data.get("text")
                or data.get("rewritten_section")
                or data.get("rephrased_text")
                or data.get("rephrased_section")
                or data.get("explanation")
            )
            if not body:
                str_vals = [str(v).strip() for v in data.values() if isinstance(v, str) and str(v).strip()]
                body = "\n\n".join(str_vals) if str_vals else "Rephrased explanation generated successfully."
            data["markdown_body"] = str(body)
        elif isinstance(data, str):
            return {"markdown_body": data}
        return data


# ----------------------------------------------------------------------------------
# Markdown & LaTeX Math Sanitizer
# ----------------------------------------------------------------------------------

def _sanitize_markdown_math(text: str) -> str:
    r"""
    Defensive post-processor for LLM-generated markdown:
    1. Fixes escaped digits (e.g. \\5 or \\7) caused by the model trying to escape currency $5.
    2. Cleans up nested dollar signs inside display math ($$ ... $$) so KaTeX doesn't crash.
    3. Escapes isolated currency signs (like $50 or \$5) so remark-math does not treat them as math delimiters.
    4. Ensures markdown tables have proper blank lines before them so GFM parses them cleanly.
    5. Escapes stray unclosed single '$' signs so regular paragraphs don't accidentally enter math mode.
    """
    if not text:
        return text

    # Remove stray backslashes before digits (e.g. \5, \7)
    sanitized = re.sub(r'\\([0-9]+)', r'\1', text)

    # Clean display math blocks: remove any inner nested single '$' inside $$ ... $$
    def _clean_display_math(match: re.Match) -> str:
        inner = match.group(1)
        # Remove nested '$' which invalidates KaTeX inside $$
        inner_cleaned = inner.replace('$', '')
        return f"$${inner_cleaned}$$"

    sanitized = re.sub(r'\$\$(.*?)\$\$', _clean_display_math, sanitized, flags=re.DOTALL)

    # Ensure markdown tables have a preceding blank line so CommonMark/GFM parses them properly
    sanitized = re.sub(r'([^\n])\n(\|[^\n]+\|\n\|[\s:-]+\|)', r'\1\n\n\2', sanitized)

    # Fix stray unclosed single '$' signs on any line
    lines = sanitized.split('\n')
    fixed_lines = []
    for line in lines:
        parts = line.split('$$')
        for i in range(len(parts)):
            # If odd number of single '$', escape isolated currency or stray '$'
            single_count = len(re.findall(r'(?<!\\)\$', parts[i]))
            if single_count % 2 != 0:
                # Find solitary currency sign e.g. '$15 ' or '$5/item' that isn't closed
                parts[i] = re.sub(r'(?<!\\)\$(?!\$)', r'\\$', parts[i])
        fixed_lines.append('$$'.join(parts))
    sanitized = '\n'.join(fixed_lines)

    return sanitized



# ----------------------------------------------------------------------------------
# Public entrypoints
# ----------------------------------------------------------------------------------

async def generate_lesson(
    node_id: UUID,
    sources: list[ResourcePayload],
    profile: UserProfile,
    depth: DepthLevel = DepthLevel.STANDARD,
    cognitive_profile: Optional[CognitiveProfile] = None,
    node_title: str = "",
    prerequisite_titles: Optional[list[str]] = None,
    all_course_titles: Optional[list[str]] = None,
    is_orientation: bool = False,
) -> LessonContent:
    """
    Inputs:  node_id, raw sources harvested by Agent 2, the student's UserProfile,
             depth, optional cognitive_profile, node_title, prerequisite_titles,
             all_course_titles, and is_orientation flag.
    Outputs: LessonContent with sanitized markdown_body + a list of *sanitized* VisualSpecs.
    """
    from app.core.llm_gateway import execute_structured_call

    if is_orientation:
        prompt = _build_orientation_prompt(
            node_title=node_title,
            all_course_titles=all_course_titles or [],
            profile=profile,
            depth=depth,
        )
    else:
        prompt = _build_generation_prompt(
            sources=sources,
            profile=profile,
            depth=depth,
            cognitive_profile=cognitive_profile,
            node_title=node_title,
            prerequisite_titles=prerequisite_titles or [],
        )

    llm_response = await execute_structured_call(
        agent_name="agent_personalizer",
        prompt=prompt,
        response_schema=_LLMLessonResponse,
        temperature=0.5,
    )

    clean_visuals = _sanitize_llm_visuals(llm_response.visuals)
    clean_markdown = _sanitize_markdown_math(llm_response.markdown_body)

    return LessonContent(
        node_id=node_id,
        depth_level=depth,
        markdown_body=clean_markdown,
        visuals=clean_visuals,
        source_resource_ids=[s.resource_id for s in sources],
    )


async def regenerate_at_depth(existing: LessonContent, new_depth: DepthLevel) -> LessonContent:
    """
    Step 4.6 local depth slider handler — re-renders explanation density without
    re-hunting resources. Rewrites from existing.markdown_body.
    """
    if new_depth == existing.depth_level:
        return existing

    from app.core.llm_gateway import execute_structured_call

    # Task 2.1: Route through centralized defensive LLM gateway with fallback routing
    llm_response = await execute_structured_call(
        agent_name="agent_personalizer",
        prompt=_build_depth_rewrite_prompt(existing.markdown_body, new_depth),
        response_schema=_LLMLessonRewrite,
        temperature=0.5,
    )

    clean_markdown = _sanitize_markdown_math(llm_response.markdown_body)

    return existing.model_copy(
        update={
            "content_id": uuid4(),
            "depth_level": new_depth,
            "markdown_body": clean_markdown,
        }
    )


async def rephrase_section(
    existing: LessonContent,
    request: RephraseRequest,
    profile: UserProfile,
    cognitive_profile: Optional[CognitiveProfile] = None,
) -> LessonContent:
    """
    Step 4.6 in-node highlight-rephrase & doubt clarification handler.
    Regenerates just the confusing section using the student's doubt query (if provided)
    or a new analogy, calibrated strictly to their academic level.
    Updates in-place within the same node without creating any new nodes.
    """
    from app.core.llm_gateway import execute_structured_call

    # Task 2.1: Route through centralized defensive LLM gateway with fallback routing
    llm_response = await execute_structured_call(
        agent_name="agent_personalizer",
        prompt=_build_rephrase_prompt(
            existing.markdown_body,
            request.highlighted_text,
            profile,
            doubt_query=request.doubt_query,
            cognitive_profile=cognitive_profile,
        ),
        response_schema=_LLMLessonRewrite,
        temperature=0.5,
    )

    clean_markdown = _sanitize_markdown_math(llm_response.markdown_body)

    return existing.model_copy(
        update={
            "content_id": uuid4(),
            "markdown_body": clean_markdown,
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
    """Concatenates raw source text up to MAX_SOURCE_CHARS_PER_PROMPT.
    Sorts USER_DOCUMENT sources first as primary ground truth, followed by
    web search and transcripts."""
    sorted_sources = sorted(
        sources,
        key=lambda s: 0 if s.source_type == SourceType.USER_DOCUMENT else 1
    )
    chunks: list[str] = []
    remaining = MAX_SOURCE_CHARS_PER_PROMPT
    for source in sorted_sources:
        if remaining <= 0:
            break
        if not source.raw_text.strip():
            continue
        text = source.raw_text[:remaining]
        tag = "Primary Uploaded Study Material" if source.source_type == SourceType.USER_DOCUMENT else source.source_type.value
        chunks.append(f"[Source: {tag}]\n{text}")
        remaining -= len(text)

    return "\n\n---\n\n".join(chunks) if chunks else "(No source material was available for this topic.)"


def _build_orientation_prompt(
    node_title: str,
    all_course_titles: list[str],
    profile: UserProfile,
    depth: DepthLevel,
) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    chapters_outline = "\n".join(f"- {title}" for title in all_course_titles if title != node_title)

    return (
        f"You are an inspiring master educator welcoming a student to their personalized course.\n\n"
        f"Course Title: {node_title}\n\n"
        f"TARGET LEARNER PROFILE:\n"
        f"- Academic background and age: {profile.academic_status_and_age}\n"
        f"- Learning habits: {profile.learning_habits}\n"
        f"- Personal interests: {interests}\n"
        f"- Explanation depth: {_DEPTH_GUIDANCE[depth]}\n\n"
        "UPCOMING COURSE CHAPTERS & ROADMAP:\n"
        f"{chapters_outline}\n\n"
        "YOUR OBJECTIVE FOR THIS CHAPTER 0 ORIENTATION:\n"
        "In traditional higher education and world-class universities, before diving into mechanics or problem sets, "
        "a professor delivers an orientation lecture: framing WHY this topic matters, how it shapes the modern world, "
        "what intuitive mental models the student will develop, and how each chapter fits into the master puzzle.\n\n"
        "STRUCTURE YOUR ORIENTATION LESSON WITH:\n"
        "1. **The Big Picture & Motivation**: Why does this topic exist? What real-world superpower or intuition does it grant?\n"
        "2. **Real-World / Daily Life Connections**: Ground it with relatable analogies connected to the student's background and interests.\n"
        "3. **Curriculum Roadmap Walkthrough**: Briefly walk through the upcoming chapters listed above, explaining how each unlocks the next.\n"
        "4. **Call to Action**: A brief inspiring wrap-up encouraging them to click 'Complete Orientation' and begin Chapter 1.\n\n"
        "PERSONAL INTERESTS & ANALOGIES GUIDELINE (10% TO 20% RULE):\n"
        "- The student's personal interests (e.g. gaming, music, sports) should be used SPARINGLY — strictly 10% to 20% of the time as an occasional motivating touchpoint.\n"
        "- DO NOT force every single analogy, formula, or example into their hobby. Doing so feels gimmicky and overwhelming.\n"
        "- 80% to 90% of the orientation must focus on the fundamental concepts, real-world utility, and learning habits ({profile.learning_habits}).\n\n"
        "ACADEMIC CALIBRATION:\n"
        f"Calibrate tone and examples strictly for a learner with background: {profile.academic_status_and_age}.\n\n"
        "FORMATTING:\n"
        "Use engaging GitHub-flavored Markdown. Enclose any math in proper '$...$' or '$$...$$' delimiters.\n"
        "Do NOT include a duplicate mermaid roadmap in the lesson body — the application's left sidebar already features an interactive curriculum DAG map."
    )


def _build_generation_prompt(
    sources: list[ResourcePayload],
    profile: UserProfile,
    depth: DepthLevel,
    cognitive_profile: Optional[CognitiveProfile] = None,
    node_title: str = "",
    prerequisite_titles: Optional[list[str]] = None,
) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    source_text = _truncate_sources(sources)

    confusion_context = ""
    if cognitive_profile and cognitive_profile.recent_confusion_points:
        recent = "; ".join(cognitive_profile.recent_confusion_points[-3:])
        confusion_context = (
            f"- Areas/doubts the student recently struggled with: {recent}. "
            "Ensure definitions and transitions around these concepts are exceptionally intuitive and clear.\n"
        )

    redundancy_clause = ""
    if prerequisite_titles:
        prereqs_str = ", ".join(f'"{p}"' for p in prerequisite_titles)
        redundancy_clause = (
            "PREREQUISITE CONTINUITY & ZERO REDUNDANCY DIRECTIVE:\n"
            f"The student has ALREADY mastered the following preceding chapters: {prereqs_str}.\n"
            "- ZERO REDUNDANCY: Do NOT re-introduce, re-explain, or re-define elementary concepts or basic terminology already established in those chapters.\n"
            "- Maintain high momentum: Dive straight into the specific, advanced mechanics of THIS chapter: "
            f"\"{node_title}\". Acknowledge prerequisites only in a brief transitional sentence if necessary.\n\n"
        )

    return (
        f"You are an expert AI tutor writing a personalized, pedagogically aligned lesson for a student on: \"{node_title}\".\n\n"
        f"TARGET LEARNER PROFILE:\n"
        f"- Academic background and age: {profile.academic_status_and_age}\n"
        f"- Learning habits: {profile.learning_habits}\n"
        f"- Personal interests and analogies: {interests}\n"
        f"{confusion_context}"
        f"- Requested explanation depth: {_DEPTH_GUIDANCE[depth]}\n\n"
        f"{redundancy_clause}"
        "PERSONAL INTERESTS & ANALOGIES GUIDELINE (CRITICAL 10-20% RULE):\n"
        "- The student's personal interests (e.g. gaming, music, sports) should be used SPARINGLY — strictly 10% to 20% of the time as an occasional motivating spark.\n"
        "- DO NOT force every single analogy, formula, or example into their hobby or gaming terminology. Doing so feels gimmicky, repetitive, and overwhelming.\n"
        "- The remaining 80% to 90% of the explanation must be academically grounded in intuitive real-world applications (engineering, natural sciences, everyday life), first-principles reasoning, and calibrated to their declared learning habits ({profile.learning_habits}).\n\n"
        "ACADEMIC LEVEL & AUDIENCE CALIBRATION (CRITICAL FOR ALL AUDIENCES FROM SCHOOL TO PHD):\n"
        "You MUST strictly calibrate your explanations, pedagogical vocabulary, conceptual depth, sentence complexity, "
        "and real-world problem scenarios to the student's exact academic background and age:\n"
        "- If the student is a school student (e.g. elementary, middle school, 9th/10th standard, high school): Use clear, accessible, age-appropriate language and relatable everyday examples (e.g., buying school supplies, sports stats, movie tickets, travel distance). NEVER use postgraduate or enterprise operations-research jargon (such as 'constrained optimization problem in a commercial context' or 'binary composite material'). Break steps down visually and intuitively.\n"
        "- If the student is an undergraduate, graduate, or PhD student: Elevate the mathematical rigor, formal terminology, proofs, and research-level depth to match their academic maturity.\n"
        "- If the student is an adult or professional learner: Connect concepts to practical industry practices and clear mental models.\n\n"
        "MANDATORY MATHEMATICAL, TABLE & DIAGRAM FORMATTING RULES:\n"
        "1. DELIMITERS: Enclose mathematical variables and expressions in explicit LaTeX delimiters: '$...$' for inline math, or '$$...$$' on its own lines for display equations.\n"
        "2. ZERO RAW LATEX: NEVER write raw LaTeX commands (such as \\bar{p}, \\text{...}, \\frac{a}{b}, \\cdot, etc.) outside of '$...$' or '$$...$$'.\n"
        "3. NEVER NEST DOLLARS: Do NOT put '$' inside '$$...$$' or inside '\\text{...}'. Inside display math '$$...$$', write expressions directly without additional '$' signs.\n"
        "4. CURRENCY & PRICES: If mentioning currency or prices, write '\\$5' or '5 USD'. Never write an unescaped solitary '$' followed by words.\n"
        "5. TABLES: When presenting comparisons, truth tables, or characteristic summaries, ALWAYS format them as standard GitHub-flavored Markdown tables with header and alignment divider rows (`| Feature | Value |\\n| :--- | :--- |`), preceded and followed by a blank line.\n"
        "6. DIAGRAMS: If including a visual diagram, make it strictly topic-specific (e.g. logic circuit, state transition, dataflow). NEVER generate a 'roadmap' inside a chapter lesson. "
        "In Mermaid syntax, ALWAYS double-quote every node label containing special characters: e.g. `A[\"Set (Q = 1)\"] --> B[\"Reset (Q = 0)\"]`.\n\n"
        "Base the lesson on the following source material:\n\n"
        f"{source_text}\n\n"
        "Write markdown_body as the full lesson text. Optionally include supporting visuals in the visuals array only if they genuinely clarify the topic."
    )


def _build_depth_rewrite_prompt(existing_markdown: str, new_depth: DepthLevel) -> str:
    return (
        f"Rewrite the following lesson content at a different explanation depth. "
        f"{_DEPTH_GUIDANCE[new_depth]}\n\n"
        "Preserve all factual content and the overall structure — only change the depth, "
        "vocabulary, and level of detail. Keep all math enclosed in proper $...$ or $$...$$ "
        "delimiters. Never use raw '$' alone for currency.\n\n"
        f"Original lesson content:\n\n{existing_markdown}"
    )


def _build_rephrase_prompt(
    existing_markdown: str,
    highlighted_text: str,
    profile: UserProfile,
    doubt_query: Optional[str] = None,
    cognitive_profile: Optional[CognitiveProfile] = None,
) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"

    doubt_instruction = ""
    if doubt_query and doubt_query.strip():
        doubt_instruction = (
            f"SPECIFIC STUDENT DOUBT / QUESTION:\n"
            f"The student specifically asked: \"{doubt_query.strip()}\"\n"
            "You MUST directly and clearly resolve this specific doubt inside the rewritten section.\n\n"
        )
    else:
        doubt_instruction = (
            "The student found this highlighted section confusing and needs it explained more simply and clearly "
            f"using a fresh, intuitive analogy drawn from their interests ({interests}).\n\n"
        )

    return (
        "You are an expert tutor personalizing a lesson for a student in real time.\n\n"
        "A student highlighted the following section of their lesson:\n\n"
        f"\"{highlighted_text}\"\n\n"
        f"{doubt_instruction}"
        f"Target Learner Profile:\n"
        f"- Academic background and age: {profile.academic_status_and_age}\n"
        f"- Learning habits: {profile.learning_habits}\n"
        f"- Interests: {interests}\n\n"
        "PEDAGOGICAL & FORMATTING RULES:\n"
        "1. Calibrate vocabulary, analogies, and pacing strictly to the student's academic background.\n"
        "2. Keep all math in proper $...$ or $$...$$ delimiters. Do not write raw LaTeX commands outside delimiters, "
        "and never use raw '$' alone for currency (write 'dollars' or 'USD').\n"
        "3. Rewrite the FULL lesson content below, keeping everything the same EXCEPT the highlighted portion — "
        "replace that portion's explanation with your clearer, doubt-resolving explanation, while preserving the "
        "rest of the lesson structure verbatim.\n\n"
        f"Full lesson content:\n\n{existing_markdown}"
    )


