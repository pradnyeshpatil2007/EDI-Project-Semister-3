"""
backend/app/agents/agent_youtube.py

Concept-Scoped, Content-Verified YouTube Video Agent.

Given a single CourseNode and its LessonContent:
1. Synthesizes 2-3 micro-concept search queries scoped strictly to what this node teaches
   (never the broad course syllabus).
2. Fetches multiple YouTube candidate videos.
3. Enriches each candidate with watch-page embeddability, description, and actual
   timestamped transcript content.
4. Runs an LLM Content Verifier over the real transcripts to select the single most
   accurate, embeddable video — or explicitly reports that no sufficiently accurate
   video was found.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.core.llm_gateway import execute_structured_call
from app.schemas.course_schemas import (
    CourseNode,
    LessonContent,
    UserProfile,
    VerifiedYouTubeVideo,
    YouTubeSearchResponse,
)
from app.tools.youtube_tool import (
    EnrichedYouTubeCandidate,
    enrich_candidate_content,
    search_youtube_candidates,
)

logger = logging.getLogger(__name__)

MIN_TOPIC_ALIGNMENT_SCORE = 75


class _LLMQueryList(BaseModel):
    queries: list[str] = Field(
        ...,
        min_length=1,
        max_length=3,
        description="2 to 3 targeted YouTube search queries for this exact micro-concept.",
    )


class _LLMCandidateEvaluation(BaseModel):
    video_id: str
    verdict: Literal["accurate_match", "too_broad", "off_topic", "insufficient_evidence"]
    topic_alignment_score: int = Field(..., ge=0, le=100)
    clarity_score: int = Field(..., ge=0, le=100)
    verification_summary: str = Field(
        ...,
        description="1-2 concise sentences explaining why this video does or does not teach the exact concept.",
    )
    key_concepts_covered: list[str] = Field(default_factory=list)
    recommended_start_seconds: int = Field(default=0, ge=0)


class _LLMYouTubeJudgeResult(BaseModel):
    evaluations: list[_LLMCandidateEvaluation]
    best_video_id: Optional[str] = Field(
        default=None,
        description="video_id of the single best accurate_match candidate, or null if none qualify.",
    )
    overall_no_match_reason: Optional[str] = Field(
        default=None,
        description="Clear explanation for the student if no candidate accurately teaches the node concept.",
    )


def _extract_lesson_concept_brief(lesson: LessonContent) -> str:
    """Extracts headings and a concise concept excerpt from lesson markdown."""
    body = lesson.markdown_body or ""
    # Strip fenced blocks so diagrams/code noise doesn't crowd the prompt
    body_no_code = re.sub(r"```[\s\S]*?```", "", body)
    headings = re.findall(r"^#{1,3}\s+(.+)$", body_no_code, flags=re.MULTILINE)
    heading_str = "; ".join(headings[:8])
    excerpt = re.sub(r"\s+", " ", body_no_code).strip()[:1600]
    if heading_str:
        return f"Lesson Sections: {heading_str}\nLesson Excerpt: {excerpt}"
    return f"Lesson Excerpt: {excerpt}"


async def _generate_concept_queries(
    node: CourseNode,
    lesson: LessonContent,
    user_profile: Optional[UserProfile] = None,
) -> list[str]:
    """Synthesizes 2-3 YouTube search queries strictly scoped to the node's micro-concept."""
    concept_brief = _extract_lesson_concept_brief(lesson)
    persona = user_profile.academic_status_and_age if user_profile else "student"

    prompt = (
        "You are an expert educational search strategist.\n"
        "Your task is to generate 2 to 3 YouTube search queries to find a focused, high-quality "
        "explanatory video for ONE specific lesson chapter (micro-concept) — NOT the full course syllabus.\n\n"
        f"Chapter Title: {node.title}\n"
        f"Learner Persona: {persona}\n"
        f"Depth Level: {lesson.depth_level.value}\n"
        f"{concept_brief}\n\n"
        "RULES:\n"
        "1. Queries MUST target the exact core concept(s) taught in this chapter, regardless of academic field.\n"
        "2. Do NOT generate broad full-course queries (e.g., avoid 'Complete Machine Learning Course').\n"
        "3. Include helpful educational framing words when appropriate (e.g., 'explained', 'intuition', 'tutorial', 'derivation', 'visual').\n"
        "4. Keep each query concise (4 to 9 words)."
    )

    try:
        res = await execute_structured_call(
            agent_name="youtube_query_agent",
            prompt=prompt,
            response_schema=_LLMQueryList,
            temperature=0.3,
        )
        queries = [q.strip() for q in res.queries if q.strip()]
        if queries:
            return queries[:3]
    except Exception as exc:
        logger.warning("YouTube query synthesis failed for node %s: %s", node.node_id, exc)

    # Clean deterministic fallback scoped to node title
    return [f"{node.title} explained", f"{node.title} tutorial"]


async def _verify_and_select_best_video(
    node: CourseNode,
    lesson: LessonContent,
    candidates: list[EnrichedYouTubeCandidate],
) -> _LLMYouTubeJudgeResult:
    """
    Uses an LLM judge to inspect each candidate video's real transcript + metadata
    and determine whether it accurately teaches the node's specific concept.
    """
    concept_brief = _extract_lesson_concept_brief(lesson)

    candidate_blocks: list[str] = []
    for idx, c in enumerate(candidates, start=1):
        mins, secs = divmod(c.duration_seconds, 60)
        dur_str = f"{mins}m {secs:02d}s" if c.duration_seconds else "Unknown"
        kw_str = ", ".join(c.keywords[:12]) if c.keywords else "None"
        transcript_section = (
            c.transcript_text[:6000]
            if c.has_transcript
            else "[TRANSCRIPT UNAVAILABLE DUE TO RATE-LIMIT/NO CAPTIONS — evaluate using title, keywords, channel, and full description/chapters]"
        )
        candidate_blocks.append(
            f"--- CANDIDATE {idx} ---\n"
            f"video_id: {c.video_id}\n"
            f"title: {c.title}\n"
            f"channel: {c.channel_name}\n"
            f"duration: {dur_str}\n"
            f"keywords: {kw_str}\n"
            f"has_transcript: {c.has_transcript}\n"
            f"description:\n{c.description[:1400]}\n"
            f"transcript_excerpt:\n{transcript_section}\n"
        )

    prompt = (
        "You are a strict Academic Video Content Verifier.\n"
        "A student is studying ONE specific chapter/concept and clicked 'Search YouTube'. "
        "Your job is to inspect the candidate videos below (transcripts when available, plus titles, "
        "descriptions, chapter timestamps, and keywords) and decide which single video (if any) "
        "accurately and clearly teaches the CORE ACADEMIC CONCEPT of this chapter.\n\n"
        f"TARGET CHAPTER TITLE: {node.title}\n"
        f"{concept_brief}\n\n"
        "CANDIDATE VIDEOS:\n"
        + "\n".join(candidate_blocks)
        + "\nSTRICT VERIFICATION RULES:\n"
        "1. Focus on the CORE TECHNICAL/ACADEMIC CONCEPT of the chapter — ignore playful lesson metaphors/analogies "
        "(e.g. 'LEGO spaceship', 'battleship game') when matching against real YouTube lectures.\n"
        "2. A video does NOT need to cover 100% of every sub-section if it clearly and accurately teaches the primary "
        "concept of the chapter title.\n"
        "3. When has_transcript=true, verify from the spoken transcript. When has_transcript=false, verify carefully "
        "from the description, chapter timestamps, keywords, and title — only accept if those clearly confirm "
        "it teaches this specific concept.\n"
        "4. Set verdict='accurate_match' ONLY if topic_alignment_score >= 75 and the video genuinely teaches this concept.\n"
        "5. If a video is off-topic, fictional/non-existent, clickbait, or a giant unrelated course overview, mark "
        "verdict='too_broad', 'off_topic', or 'insufficient_evidence' with score < 70.\n"
        "6. Set best_video_id to the single highest-scoring 'accurate_match' candidate, or NULL if NONE meet the standard.\n"
        "7. If best_video_id is NULL, write a clear, helpful overall_no_match_reason for the student."
    )

    return await execute_structured_call(
        agent_name="youtube_content_verifier",
        prompt=prompt,
        response_schema=_LLMYouTubeJudgeResult,
        temperature=0.1,
    )


async def find_verified_youtube_video(
    node: CourseNode,
    lesson: LessonContent,
    user_profile: Optional[UserProfile] = None,
) -> YouTubeSearchResponse:
    """
    End-to-end concept-scoped YouTube search & content verification pipeline.
    Returns at most ONE verified embeddable video, or found=False with an honest reason.
    """
    queries = await _generate_concept_queries(node, lesson, user_profile)
    raw_candidates = await search_youtube_candidates(queries, max_candidates=7)

    if not raw_candidates:
        return YouTubeSearchResponse(
            found=False,
            video=None,
            message=(
                f"No suitable YouTube videos were found for \"{node.title}\". "
                "Try rephrasing a specific section using the Box Select Doubt tool."
            ),
            candidates_checked=0,
            queries_used=queries,
        )

    enriched_results = await asyncio.gather(
        *(enrich_candidate_content(c) for c in raw_candidates[:6]),
        return_exceptions=True,
    )

    embeddable_candidates = [
        r
        for r in enriched_results
        if isinstance(r, EnrichedYouTubeCandidate) and r.playable_in_embed
    ]

    if not embeddable_candidates:
        return YouTubeSearchResponse(
            found=False,
            video=None,
            message=(
                f"Found {len(raw_candidates)} candidate videos for \"{node.title}\", "
                "but none allow embedded playback inside the workspace."
            ),
            candidates_checked=len(raw_candidates),
            queries_used=queries,
        )

    try:
        judge = await _verify_and_select_best_video(node, lesson, embeddable_candidates)
    except Exception as exc:
        logger.warning("YouTube LLM verification failed for node %s: %s", node.node_id, exc)
        return YouTubeSearchResponse(
            found=False,
            video=None,
            message="Video content verification encountered a temporary issue. Please try again.",
            candidates_checked=len(embeddable_candidates),
            queries_used=queries,
        )

    cand_map = {c.video_id: c for c in embeddable_candidates}
    eval_map = {e.video_id: e for e in judge.evaluations}

    # Pick either judge.best_video_id (if it passes strict gate) or highest qualifying evaluation
    selected_eval: Optional[_LLMCandidateEvaluation] = None
    if judge.best_video_id and judge.best_video_id in eval_map and judge.best_video_id in cand_map:
        cand_eval = eval_map[judge.best_video_id]
        if cand_eval.verdict == "accurate_match" and cand_eval.topic_alignment_score >= MIN_TOPIC_ALIGNMENT_SCORE:
            selected_eval = cand_eval

    if selected_eval is None:
        qualifying = [
            e
            for e in judge.evaluations
            if e.video_id in cand_map
            and e.verdict == "accurate_match"
            and e.topic_alignment_score >= MIN_TOPIC_ALIGNMENT_SCORE
        ]
        if qualifying:
            qualifying.sort(
                key=lambda e: (cand_map[e.video_id].has_transcript, e.topic_alignment_score, e.clarity_score),
                reverse=True,
            )
            selected_eval = qualifying[0]

    if selected_eval is None:
        reason = judge.overall_no_match_reason or (
            f"Inspected {len(embeddable_candidates)} candidate YouTube videos for \"{node.title}\", "
            "but none matched this specific chapter concept accurately enough."
        )
        return YouTubeSearchResponse(
            found=False,
            video=None,
            message=reason,
            candidates_checked=len(embeddable_candidates),
            queries_used=queries,
        )

    chosen = cand_map[selected_eval.video_id]
    start_sec = selected_eval.recommended_start_seconds
    if chosen.duration_seconds and start_sec >= chosen.duration_seconds:
        start_sec = 0

    verified_video = VerifiedYouTubeVideo(
        video_id=chosen.video_id,
        title=chosen.title,
        channel_name=chosen.channel_name,
        duration_seconds=chosen.duration_seconds,
        embed_url=f"https://www.youtube-nocookie.com/embed/{chosen.video_id}",
        watch_url=f"https://www.youtube.com/watch?v={chosen.video_id}",
        relevance_score=selected_eval.topic_alignment_score,
        verification_summary=selected_eval.verification_summary,
        key_concepts_covered=selected_eval.key_concepts_covered[:5],
        recommended_start_seconds=start_sec,
    )

    return YouTubeSearchResponse(
        found=True,
        video=verified_video,
        message=f"Verified best match out of {len(embeddable_candidates)} videos checked.",
        candidates_checked=len(embeddable_candidates),
        queries_used=queries,
    )
