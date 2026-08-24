"""
backend/app/agents/agent_fact_checker.py

Agent 5 — Fact Checker & Math Verifier, dual mode:
  Mode A: pre-delivery content audit (Step 4.5) — semantic truncation + contradiction
          check, via audit_content().
  Mode B: thin pass-through to tools/sympy_verifier.py (Step 4.7), via audit_math().
          Kept as a named agent entrypoint so workflow.py's graph diagram matches
          the blueprint's Section 3 diagram exactly (one agent, two graph nodes).

Mode A similarity note: consistent with pce_calculator.py's choice to avoid an
embedding-model dependency for a metric computation, "cosine similarity" here is
computed over term-frequency vectors of tokenized text (bag-of-words cosine, not a
neural embedding). This keeps truncation itself synchronous and network-free —
only the actual contradiction-check call goes to Gemini. The blueprint's "RPM
budget" framing is honored in spirit (a smaller, similarity-filtered prompt is
cheaper and faster per call, which matters more under a request-rate cap than
literal token accounting) — see MAX_AUDIT_SOURCE_CHARS below for where that's
made concrete.

Mode A correction-application note: ContentAuditResult carries corrections_made
(human-readable notes) but has no field for a corrected lesson body — there's
nowhere in the schema to hand a rewritten markdown_body back to a caller. Rather
than invent a new schema field unasked, audit_content() mutates the passed-in
`lesson: LessonContent` object IN PLACE when verdict == CORRECTED (Pydantic
BaseModels are mutable, and this mirrors state_manager.py's own in-place-mutation
pattern for CourseNode/CourseGraphState). This means workflow.py's eventual
fact-checker-mode-a-node adapter does NOT need to write a new "active_lesson" back
into state after calling audit_content — the object it already holds is corrected
as a side effect. Flagged explicitly at the end of this response since it's a load-
bearing interpretation of an otherwise-ambiguous contract, not a trivial choice.
"""

import logging
import re
from collections import Counter
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.schemas.course_schemas import (
    AuditVerdict,
    ContentAuditResult,
    LessonContent,
    MathVerificationRequest,
    MathVerificationResult,
    ResourcePayload,
)
from app.tools.sympy_verifier import verify_math

logger = logging.getLogger(__name__)

# Ceiling on how much truncated source text gets included in the audit prompt.
# Sized to keep Mode A's contradiction-check call small/cheap/fast per request —
# see the module docstring's note on how this relates to the blueprint's "RPM
# budget" language.
MAX_AUDIT_SOURCE_CHARS = 6_000

# Individual chunk size when splitting a source's raw_text for similarity ranking.
# Smaller than a whole-source concatenation so the highest-relevance excerpt of a
# long source can be selected without pulling in that source's irrelevant sections.
CHUNK_SIZE_CHARS = 600

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "of", "to", "in", "on", "for", "and", "or", "with",
        "is", "are", "was", "were", "be", "been", "being", "by", "from", "at",
        "as", "its", "it", "this", "that", "these", "those", "these", "using",
        "use", "used", "which", "what", "when", "where", "how", "why", "not",
        "can", "will", "would", "should", "could", "than", "then", "so", "but",
        "also", "if", "into", "such", "we", "you", "your", "our", "their",
    }
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")


# ----------------------------------------------------------------------------------
# LLM-facing schema (internal only — never exposed outside this module)
# ----------------------------------------------------------------------------------

class _LLMAuditResponse(BaseModel):
    """
    Structured-output contract for the contradiction-check call. corrected_markdown_body
    is left unset by the model unless has_contradiction is true AND it's confident
    enough to produce a full, safe rewrite — for a flagged-but-uncertain case it
    stays None and the human-review (FLAGGED) path is taken instead of a silent
    auto-correction.
    """
    has_contradiction: bool
    corrections_made: list[str] = Field(
        default_factory=list,
        description="Human-readable notes on what was found, whether or not auto-corrected",
    )
    corrected_markdown_body: str | None = Field(
        default=None,
        description="Full corrected lesson markdown, ONLY set if has_contradiction and confident enough to auto-fix",
    )


# ----------------------------------------------------------------------------------
# Mode A — Content audit
# ----------------------------------------------------------------------------------

async def audit_content(lesson: LessonContent, sources: list[ResourcePayload]) -> ContentAuditResult:
    """
    Mode A. Truncates `sources` via cosine similarity against lesson.markdown_body
    to keep the audit prompt small, then asks the LLM to flag/correct any
    contradiction between the synthesized lesson and the truncated source excerpts.

    Inputs:  lesson (mutated in place if a correction is applied — see module
             docstring), sources (raw material Agent 3 was given).
    Outputs: ContentAuditResult — verdict is PASS / CORRECTED / FLAGGED.
    """
    usable_sources = [s for s in sources if s.raw_text.strip()]
    if not usable_sources:
        logger.info("No usable source material to audit lesson %s against; passing by default", lesson.content_id)
        return ContentAuditResult(
            content_id=lesson.content_id,
            verdict=AuditVerdict.PASS,
            corrections_made=[],
            similarity_score=0.0,
        )

    truncated_chunks = _truncate_by_similarity(lesson.markdown_body, usable_sources)
    similarity_score = _cosine_similarity(lesson.markdown_body, truncated_chunks)

    llm_response = await _call_gemini_structured(
        prompt=_build_audit_prompt(lesson.markdown_body, truncated_chunks),
        response_schema=_LLMAuditResponse,
    )

    if not llm_response.has_contradiction:
        return ContentAuditResult(
            content_id=lesson.content_id,
            verdict=AuditVerdict.PASS,
            corrections_made=[],
            similarity_score=similarity_score,
        )

    if llm_response.corrected_markdown_body:
        lesson.markdown_body = llm_response.corrected_markdown_body
        return ContentAuditResult(
            content_id=lesson.content_id,
            verdict=AuditVerdict.CORRECTED,
            corrections_made=llm_response.corrections_made,
            similarity_score=similarity_score,
        )

    return ContentAuditResult(
        content_id=lesson.content_id,
        verdict=AuditVerdict.FLAGGED,
        corrections_made=llm_response.corrections_made,
        similarity_score=similarity_score,
    )


# ----------------------------------------------------------------------------------
# Bag-of-words cosine similarity helpers
# ----------------------------------------------------------------------------------

def _tokenize(text: str) -> Counter[str]:
    """Lowercases, strips punctuation, and drops stopwords. Returns a Counter so
    term frequency (not just membership) contributes to the cosine similarity."""
    tokens = [tok.lower() for tok in _TOKEN_RE.findall(text) if tok.lower() not in _STOPWORDS]
    return Counter(tokens)


def _cosine_similarity_vectors(a: Counter, b: Counter) -> float:
    """Standard cosine similarity over two term-frequency vectors. Returns 0.0 if
    either vector is empty (no signal, not a divide-by-zero error)."""
    if not a or not b:
        return 0.0

    shared_terms = set(a) & set(b)
    dot_product = sum(a[term] * b[term] for term in shared_terms)

    norm_a = sum(count ** 2 for count in a.values()) ** 0.5
    norm_b = sum(count ** 2 for count in b.values()) ** 0.5
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    return dot_product / (norm_a * norm_b)


def _chunk_text(text: str, chunk_size: int = CHUNK_SIZE_CHARS) -> list[str]:
    """Splits text into roughly chunk_size-character chunks on paragraph/sentence
    boundaries where possible, so a chunk doesn't get cut mid-thought and lose
    the coherence that makes it useful as a standalone audit excerpt."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text.strip()] if text.strip() else []

    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(current) + len(paragraph) + 1 <= chunk_size:
            current = f"{current}\n{paragraph}".strip()
        else:
            if current:
                chunks.append(current)
            if len(paragraph) <= chunk_size:
                current = paragraph
            else:
                # A single paragraph longer than chunk_size on its own — hard-split
                # it rather than producing one oversized chunk.
                for i in range(0, len(paragraph), chunk_size):
                    chunks.append(paragraph[i : i + chunk_size])
                current = ""

    if current:
        chunks.append(current)

    return chunks


def _truncate_by_similarity(lesson_text: str, sources: list[ResourcePayload]) -> list[str]:
    """
    Embeds lesson_text + each source chunk as term-frequency vectors, ranks all
    chunks across all sources by cosine similarity to lesson_text, and greedily
    keeps the highest-similarity chunks up to MAX_AUDIT_SOURCE_CHARS.
    """
    lesson_vector = _tokenize(lesson_text)

    scored_chunks: list[tuple[float, str, str]] = []  # (score, source_type_label, chunk_text)
    for source in sources:
        for chunk in _chunk_text(source.raw_text):
            score = _cosine_similarity_vectors(lesson_vector, _tokenize(chunk))
            scored_chunks.append((score, source.source_type.value, chunk))

    scored_chunks.sort(key=lambda item: item[0], reverse=True)

    selected: list[str] = []
    remaining = MAX_AUDIT_SOURCE_CHARS
    for _score, source_label, chunk in scored_chunks:
        if remaining <= 0:
            break
        labeled = f"[Source: {source_label}]\n{chunk[:remaining]}"
        selected.append(labeled)
        remaining -= len(labeled)

    return selected


def _cosine_similarity(lesson_text: str, truncated_sources: list[str]) -> float:
    """Overall similarity score between the full lesson text and the combined
    (already-truncated) source excerpts, for ContentAuditResult.similarity_score."""
    if not truncated_sources:
        return 0.0

    lesson_vector = _tokenize(lesson_text)
    combined_source_vector: Counter[str] = Counter()
    for chunk in truncated_sources:
        combined_source_vector.update(_tokenize(chunk))

    return _cosine_similarity_vectors(lesson_vector, combined_source_vector)


# ----------------------------------------------------------------------------------
# Prompt construction
# ----------------------------------------------------------------------------------

def _build_audit_prompt(lesson_markdown: str, truncated_sources: list[str]) -> str:
    sources_block = "\n\n---\n\n".join(truncated_sources) if truncated_sources else "(no source excerpts available)"

    return (
        "You are fact-checking a synthesized lesson against its source material before "
        "it is shown to a student. Compare the LESSON below against the SOURCE EXCERPTS "
        "and determine whether the lesson contains any factual contradiction of what the "
        "sources actually say (not just omissions or simplifications — those are fine; "
        "only flag genuine factual errors or misstatements).\n\n"
        f"LESSON:\n\n{lesson_markdown}\n\n"
        f"SOURCE EXCERPTS:\n\n{sources_block}\n\n"
        "If you find NO contradiction, set has_contradiction to false and leave "
        "corrections_made empty.\n\n"
        "If you find a contradiction:\n"
        "- Set has_contradiction to true.\n"
        "- Add a brief note to corrections_made describing exactly what was wrong.\n"
        "- If — and only if — you are confident you can correct it without introducing "
        "any new error, set corrected_markdown_body to the FULL lesson text with ONLY the "
        "contradiction fixed and everything else preserved verbatim (including any $...$ "
        "LaTeX math notation).\n"
        "- If you are NOT confident enough to safely auto-correct it (e.g. the fix isn't "
        "clear-cut, or fixing it would require restructuring more than a sentence or two), "
        "leave corrected_markdown_body unset so a human can review it instead."
    )


# ----------------------------------------------------------------------------------
# Mode B — Math verification pass-through
# ----------------------------------------------------------------------------------

async def audit_math(request: MathVerificationRequest) -> MathVerificationResult:
    """
    Mode B. Deliberately thin — the real sandboxing logic lives in
    tools/sympy_verifier.py so it can be unit-tested and subprocess-isolated
    independent of any agent framework concerns. verify_math is async (established
    when sympy_verifier.py was generated), so this is a direct await pass-through.
    """
    return await verify_math(request)


# ----------------------------------------------------------------------------------
# Gemini call plumbing
# ----------------------------------------------------------------------------------

async def _call_gemini_structured(prompt: str, response_schema: type[BaseModel]) -> BaseModel:
    """
    Thin wrapper around langchain-google-genai's structured-output call. Duplicated
    from the same helper in the other agent modules rather than imported —
    consistent with the established pattern of each agent module owning its own
    LLM call plumbing. Candidate for promotion to a shared app/core/llm_client.py
    if this duplication becomes a maintenance burden across all five agents.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI

    settings = get_settings()
    model = ChatGoogleGenerativeAI(
        model=settings.gemini_model_name,
        google_api_key=settings.gemini_api_key,
        temperature=0.2,  # Low temperature: this is a fact-checking task, not a creative one
    )
    structured_model = model.with_structured_output(response_schema)

    try:
        result = await structured_model.ainvoke(prompt)
    except Exception as exc:
        raise RuntimeError(f"Gemini structured-output call failed: {exc}") from exc

    if not isinstance(result, response_schema):
        result = response_schema.model_validate(result)

    return result