"""
backend/app/schemas/course_schemas.py

Central Pydantic v2 schema module for the Autonomous Micro-Curriculum Architect.
Defines every typed contract exchanged between the 5-agent LangGraph swarm,
the FastAPI routes, and the Next.js frontend (mirrored in types/index.ts).

Design rules followed throughout this file:
  - Every mutable/shared piece of state destined for LangGraph's StateGraph uses
    `Annotated[..., reducer_fn]` so concurrent node writes merge instead of overwrite.
  - Every model that crosses the backend/frontend boundary uses `model_config = ConfigDict(populate_by_name=True)`
    so camelCase (frontend) and snake_case (backend) both resolve cleanly via `alias`.
  - Enums are used everywhere a field has a fixed vocabulary (status, source type, etc.)
    instead of raw strings, so invalid states fail at the schema boundary, not deep in agent logic.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ======================================================================================
# SECTION 1 — ENUMS & SHARED CONSTANTS
#
# Produced by:   n/a (static vocabulary)
# Consumed by:   every agent + state_manager.py + routes_course.py + routes_quiz.py
# Role:          Defines the fixed vocabularies referenced throughout Sections 4.1–4.10
#                of the blueprint (node lock states, source tiers, question types, depth
#                levels for the UI slider, etc). Centralizing these prevents typo-based
#                state bugs across 5 independently-developed agents.
# ======================================================================================

class NodeStatus(str, Enum):
    """Lifecycle of a single DAG node, driven by state_manager.py (Step 4.8)."""
    LOCKED = "locked"                # Prerequisites not yet completed
    UNLOCKED = "unlocked"            # Prerequisites met, content not yet generated
    IN_PROGRESS = "in_progress"      # Agent 3 lazy-loading content for this node
    ASSESSMENT = "assessment"        # Lesson delivered, quiz gate active (Step 4.7)
    COMPLETED = "completed"          # Score >= 80%, children unlocked (Step 4.8)
    REMEDIATION = "remediation"      # Single failure — fresh quiz issued (Step 4.8)
    HUMAN_REVIEW = "human_review"    # injection_depth == 2, execution paused (Step 4.8)


class SourceType(str, Enum):
    """Which tier of Agent 2's fallback cascade produced a ResourcePayload (Step 4.3)."""
    USER_DOCUMENT = "user_document"
    TAVILY = "tavily"
    DUCKDUCKGO = "duckduckgo"
    NCERT_LOCAL = "ncert_local"
    YOUTUBE_TRANSCRIPT = "youtube_transcript"


class ResourceHealth(str, Enum):
    """Circuit-breaker outcome for a single resource fetch (Step 4.3)."""
    OK = "ok"
    DEGRADED = "degraded"    # Missing/blocked transcript — non-fatal, per blueprint
    FAILED = "failed"


class VisualType(str, Enum):
    """Which declarative renderer on the frontend a visual spec targets (Step 4.4)."""
    MERMAID = "mermaid"
    PLOTLY_INTERACTIVE = "interactive-plot"
    SVG = "svg"


class DepthLevel(str, Enum):
    """Local UI depth slider values (Step 4.6): ELI5 <-> Standard <-> Advanced."""
    ELI5 = "eli5"
    STANDARD = "standard"
    ADVANCED = "advanced"


class QuestionType(str, Enum):
    """Assessment item types produced by Agent 4 (Step 4.7)."""
    MCQ = "mcq"
    SUBJECTIVE = "subjective"
    MATCH = "match"
    CASE_STUDY = "case_study"


class QuizDifficulty(str, Enum):
    """Difficulty levels for custom/retake assessments."""
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class HintKind(str, Enum):
    """AHDP probing labels — real hints vs decoys, ~70/30 split (Step 4.7)."""
    REAL = "real"
    DECOY = "decoy"


class AuditVerdict(str, Enum):
    """Outcome of Agent 5 Mode A content audit (Step 4.5)."""
    PASS = "pass"
    CORRECTED = "corrected"     # Contradiction found and silently patched
    FLAGGED = "flagged"         # Contradiction found, needs human eyes


# ======================================================================================
# SECTION 2 — DAG / COURSE STRUCTURE SCHEMAS
#
# Produced by:   agent_syllabus.py (Agent 1)
# Consumed by:   state_manager.py, pce_calculator.py, DagCanvas.tsx (frontend),
#                routes_course.py
# Role:          Step 4.2. Agent 1 ingests {topic, profile, time_budget} and outputs a
#                CourseGraph: atomic prerequisite nodes pruned via Critical Path Method
#                (CPM) into a Minimal Viable Learning Path (MVLP). PCE bridge nodes get
#                injected into this same structure post-hoc by pce_calculator.py.
# ======================================================================================

class DocumentReference(BaseModel):
    """Pinpoints the specific document source sections backing a CourseNode."""
    file_id: str = Field(..., description="Unique ID of the uploaded document")
    file_name: str = Field(..., description="Original filename (e.g. 'Chapter4_LogicGates.pdf')")
    file_type: str = Field(..., description="File extension / MIME: pdf, pptx, docx, txt, md")
    page_start: Optional[int] = Field(None, description="Start page (1-indexed) if PDF/DOCX")
    page_end: Optional[int] = Field(None, description="End page (1-indexed) if PDF/DOCX")
    slide_numbers: Optional[list[int]] = Field(None, description="Slide indices (1-indexed) if PPTX")
    section_titles: list[str] = Field(default_factory=list, description="Extracted heading/topic titles relevant to this node")
    chunk_ids: list[str] = Field(default_factory=list, description="IDs of pre-stored text chunks on disk")


class DocumentSection(BaseModel):
    """An atomic structural slice of an uploaded document (page range, slide, or heading chunk)."""
    section_id: str
    file_id: str
    file_name: str
    title: str
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    slide_numbers: Optional[list[int]] = None
    snippet: str = ""
    char_count: int = 0


class DocumentManifest(BaseModel):
    """High-level structural outline of all uploaded materials provided to Agent 1 and Agent 2."""
    files: list[dict] = Field(default_factory=list)
    sections: list[DocumentSection] = Field(default_factory=list)
    detected_topic: Optional[str] = Field(None, description="Automatically inferred overarching topic if not provided by user")
    total_chunks: int = 0


class CourseNode(BaseModel):
    """
    A single atomic topic node in the prerequisite DAG.

    Inputs (set at creation by Agent 1): title, prerequisite_ids, estimated_minutes.
    Outputs (mutated downstream by other agents/state_manager): status, injection_depth,
    lesson_content_id (set once Agent 3 finishes), quiz_id (set once Agent 4 finishes).
    """
    model_config = ConfigDict(populate_by_name=True)

    node_id: UUID = Field(default_factory=uuid4)
    title: str = Field(..., description="Atomic concept title, e.g. 'Discriminant Formula'")
    prerequisite_ids: list[UUID] = Field(
        default_factory=list, description="Parent node IDs that must be COMPLETED to unlock this node"
    )
    status: NodeStatus = NodeStatus.LOCKED
    estimated_minutes: int = Field(..., gt=0, description="Used by CPM pruning against the global time budget")
    is_bridge_node: bool = Field(
        default=False, description="True if auto-injected by the PCE engine rather than authored by Agent 1"
    )
    injection_depth: int = Field(
        default=0, ge=0, le=2, description="Remediation sub-graph depth counter, capped per Step 4.8"
    )
    is_orientation: bool = Field(default=False, description="True if this is Chapter 0 Course Orientation")
    requires_quiz: bool = Field(default=True, description="False if node does not require assessment (e.g. orientation)")
    lesson_content_id: Optional[UUID] = Field(default=None, description="Set once Agent 3 generates LessonContent")
    quiz_id: Optional[UUID] = Field(default=None, description="Set once Agent 4 generates a QuizPackage")
    document_reference: Optional[DocumentReference] = Field(
        default=None, description="Underlying user study material reference backing this node"
    )


class PCEScore(BaseModel):
    """
    Prerequisite Coverage Entropy result for a single directed edge (u -> v).
    Produced by pce_calculator.py during Step 4.2; triggers bridge-node injection
    into CourseGraph when entropy exceeds the smooth-transition threshold.
    """
    from_node_id: UUID
    to_node_id: UUID
    entropy_score: float = Field(..., ge=0.0, description="Higher = larger conceptual gap between nodes")
    bridge_required: bool
    injected_bridge_node_id: Optional[UUID] = Field(default=None)


class CourseGraph(BaseModel):
    """
    The full DAG for one learning session. This is the top-level object returned by
    Agent 1 and persisted by state_manager.py for the lifetime of the course.

    Inputs: topic, grade_level, time_budget_minutes (from onboarding, Step 4.1).
    Outputs: nodes (mutated in place as the course progresses through Steps 4.2-4.10).
    """
    course_id: UUID = Field(default_factory=uuid4)
    title: Optional[str] = Field(default=None, description="Short user-defined course title for display")
    topic: str
    grade_level: str = Field(..., description="e.g. '10th-grade computer engineering enthusiast'")
    time_budget_minutes: int = Field(default=45, ge=0)
    is_infinite_budget: bool = Field(default=False, description="True if student chose unconstrained comprehensive time")
    nodes: list[CourseNode] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utc_now)

    @model_validator(mode="after")
    def _no_duplicate_titles(self) -> "CourseGraph":
        titles = [n.title for n in self.nodes]
        if len(titles) != len(set(titles)):
            raise ValueError("CourseGraph contains duplicate node titles")
        return self


# ======================================================================================
# SECTION 3 — USER PROFILE & COGNITIVE PERSONA SCHEMAS
#
# Produced by:   routes_course.py (initial onboarding form, Step 4.1) then continuously
#                updated by state_manager.py from TelemetryEvent data (Step 4.9)
# Consumed by:   agent_syllabus.py, agent_personalizer.py, agent_quiz.py
# Role:          Captures the "behavioral persona" the blueprint describes in Step 4.1
#                and evolves it into a permanent Step 4.10 cross-course profile.
# ======================================================================================

class UserProfile(BaseModel):
    """
    Static onboarding intake, collected once per user before the first course starts.
    Read by Agent 1 (to calibrate DAG depth/pacing) and Agent 3 (to pick analogies).
    """
    user_id: UUID = Field(default_factory=uuid4)
    full_name: Optional[str] = Field(default="Learner", description="User display name or alias")
    academic_status_and_age: str = Field(..., description="e.g. '10th-grade computer engineering enthusiast'")
    interests_and_analogies: list[str] = Field(
        default_factory=list, description="e.g. ['gaming mechanics', 'sports tactics', 'code snippets']"
    )
    learning_habits: str = Field(..., description="e.g. 'Prefers step-by-step visual breakdowns over dense prose'")


class TelemetryEvent(BaseModel):
    """
    One behavioral data point captured during a lesson (Step 4.9).
    Produced by the frontend on every meaningful interaction, consumed by
    state_manager.py to update CognitiveProfile below.
    """
    node_id: UUID
    event_type: Literal[
        "reading_duration", "depth_slider_change", "highlight_rephrase", "ahdp_hint_response"
    ]
    value: float | str = Field(..., description="Seconds for reading_duration, DepthLevel for slider, etc.")
    timestamp: datetime = Field(default_factory=_utc_now)


class CognitiveProfile(BaseModel):
    """
    The persistent, cross-course behavioral profile (Step 4.10). This is what
    "graduates" with the student — it never resets between courses.

    Inputs: an append-only stream of TelemetryEvent objects.
    Outputs: aggregate signals agent_syllabus.py and agent_personalizer.py read
    on every future course to pre-calibrate depth and pacing.
    """
    user_id: UUID
    avg_reading_duration_sec: float = Field(default=0.0)
    preferred_depth_level: DepthLevel = DepthLevel.STANDARD
    rephrase_request_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    hint_dependency_score: float = Field(
        default=0.0, ge=0.0, le=1.0, description="AHDP-derived score: real-hint reliance vs decoy immunity"
    )
    recent_confusion_points: list[str] = Field(
        default_factory=list,
        description="Recent doubts, questions, or highlighted confusion points asked by the student",
    )
    updated_at: datetime = Field(default_factory=_utc_now)


# ======================================================================================
# SECTION 4 — RESOURCE INGESTION SCHEMAS
#
# Produced by:   agent_hunter.py (Agent 2), via youtube_tool.py / web_search_tool.py
# Consumed by:   agent_personalizer.py (Agent 3), agent_fact_checker.py Mode A (Agent 5)
# Role:          Step 4.3. Wraps every raw source pulled through the tiered fallback
#                cascade (Tavily -> DuckDuckGo -> NCERT local corpus) plus YouTube
#                transcripts, before they get merged into shared LangGraph state.
# ======================================================================================

class ResourcePayload(BaseModel):
    """
    One harvested raw source document for a single CourseNode.
    This is the value type in the merge-reduced state dict:
        Annotated[dict[str, ResourcePayload], merge_resources]
    (see Section 9 below for the reducer itself).
    """
    resource_id: UUID = Field(default_factory=uuid4)
    node_id: UUID
    source_type: SourceType
    source_url: Optional[str] = Field(default=None, description="None for local NCERT corpus hits")
    raw_text: str = Field(..., description="Unprocessed transcript/article text before Agent 3 rewrites it")
    health: ResourceHealth = ResourceHealth.OK
    fetched_at: datetime = Field(default_factory=_utc_now)


class SSRFCheckResult(BaseModel):
    """
    Result of passing an outbound URL through the private-IP blocklist
    (169.254.0.0/16, 127.0.0.0/8) before Agent 2 is allowed to fetch it.
    """
    url: str
    is_safe: bool
    blocked_reason: Optional[str] = Field(default=None)


# ======================================================================================
# SECTION 5 — PERSONALIZED CONTENT & VISUAL SCHEMAS
#
# Produced by:   agent_personalizer.py (Agent 3)
# Consumed by:   agent_fact_checker.py Mode A (Agent 5), LessonViewer.tsx,
#                MermaidRenderer.tsx, InteractivePlot.tsx (frontend)
# Role:          Step 4.4. Lazy-triggered only when a user opens an UNLOCKED node.
#                Bundles the rewritten Markdown/LaTeX lesson with declarative,
#                sanitized visual specs (Mermaid strict mode, Plotly schema-validated
#                JSON, DOMPurify-sanitized SVG).
# ======================================================================================

class VisualSpec(BaseModel):
    """
    One declarative, sanitized visual block embedded in a lesson.
    `raw_code` is Mermaid syntax, a Plotly JSON spec (as a string), or sanitized SVG
    markup depending on `visual_type` — the frontend dispatches on that field.
    """
    visual_id: UUID = Field(default_factory=uuid4)
    visual_type: VisualType
    raw_code: str
    is_sanitized: bool = Field(default=False, description="True only after passing DOMPurify/schema validation")


class TestQuestionReview(BaseModel):
    """Review detail for a single question within an assessment attempt."""
    question_id: UUID
    prompt: str
    question_type: str = "mcq"  # "mcq" | "subjective" | "match" | "case_study"
    user_answer: Optional[str] = None
    correct_answer: Optional[str] = None
    is_correct: bool = True
    explanation: Optional[str] = None


class AssessmentCard(BaseModel):
    """
    An interactive, persistent assessment card stored in the lesson reader.
    Captures the test parameters, student performance, question review,
    and LLM-generated concept re-explanation so the student can revisit anytime.
    """
    card_id: UUID = Field(default_factory=uuid4)
    quiz_id: UUID
    node_id: UUID
    difficulty: str = "intermediate"
    score_percent: float
    passed: bool
    created_at: datetime = Field(default_factory=_utc_now)
    total_questions: int = 0
    incorrect_count: int = 0
    concept_re_explanation: str = Field(..., description="Pedagogical LLM concept re-explanation and review")
    questions_review: list[TestQuestionReview] = Field(default_factory=list)


class VerifiedYouTubeVideo(BaseModel):
    """
    A content-verified, embeddable YouTube video matched strictly to a single CourseNode's concept.
    """
    video_id: str
    title: str
    channel_name: str
    duration_seconds: int = 0
    embed_url: str
    watch_url: str
    relevance_score: int = Field(default=0, ge=0, le=100)
    verification_summary: str
    key_concepts_covered: list[str] = Field(default_factory=list)
    recommended_start_seconds: int = Field(default=0, ge=0)
    verified_at: datetime = Field(default_factory=_utc_now)


class YouTubeSearchRequest(BaseModel):
    """Optional parameters when requesting a verified YouTube video for a node."""
    force_refresh: bool = False


class YouTubeSearchResponse(BaseModel):
    """Result returned by the concept-scoped YouTube verification agent."""
    found: bool
    video: Optional[VerifiedYouTubeVideo] = None
    message: str
    candidates_checked: int = 0
    queries_used: list[str] = Field(default_factory=list)


class LessonContent(BaseModel):
    """
    The full personalized lesson for one CourseNode at a given depth level.

    Inputs: ResourcePayload list (raw material) + UserProfile (personalization target).
    Outputs: consumed directly by Agent 5 Mode A for audit, then served to the frontend.
    """
    content_id: UUID = Field(default_factory=uuid4)
    node_id: UUID
    depth_level: DepthLevel
    markdown_body: str = Field(..., description="Body text with embedded LaTeX, e.g. $ax^2+bx+c=0$")
    visuals: list[VisualSpec] = Field(default_factory=list)
    source_resource_ids: list[UUID] = Field(
        default_factory=list, description="Traceability back to Section 4 ResourcePayloads used"
    )
    generated_at: datetime = Field(default_factory=_utc_now)
    test_cards: list[AssessmentCard] = Field(
        default_factory=list, description="Persistent interactive test history cards stored in this lesson"
    )
    youtube_video: Optional[VerifiedYouTubeVideo] = Field(
        default=None, description="Verified YouTube video matched to this node's concept"
    )


class RephraseRequest(BaseModel):
    """
    Fired when a user highlights confusing text or asks a doubt mid-lesson (Step 4.6).
    Triggers a targeted, personalized re-explanation from Agent 3 within the same node.
    """
    node_id: UUID
    highlighted_text: str
    doubt_query: Optional[str] = Field(
        default=None,
        description="Optional student doubt or specific clarification prompt"
    )
    requested_at: datetime = Field(default_factory=_utc_now)


# ======================================================================================
# SECTION 6 — CONTENT AUDIT SCHEMAS (AGENT 5 / MODE A)
#
# Produced by:   agent_fact_checker.py Mode A
# Consumed by:   state_manager.py (gates lesson delivery), routes_course.py
# Role:          Step 4.5. Runs before a lesson is shown to the student — cross-checks
#                Agent 3's synthesized Markdown against Agent 2's raw sources using
#                semantic similarity truncation, and corrects contradictions.
# ======================================================================================

class ContentAuditResult(BaseModel):
    """Outcome of auditing one LessonContent object against its source ResourcePayloads."""
    content_id: UUID
    verdict: AuditVerdict
    corrections_made: list[str] = Field(
        default_factory=list, description="Human-readable diff notes if verdict == CORRECTED"
    )
    similarity_score: float = Field(..., ge=0.0, le=1.0, description="Cosine similarity vs. truncated source text")


# ======================================================================================
# SECTION 7 — ASSESSMENT / QUIZ SCHEMAS (AGENT 4)
#
# Produced by:   agent_quiz.py (Agent 4)
# Consumed by:   QuizGate.tsx, HintAccordion.tsx (frontend), routes_quiz.py,
#                agent_fact_checker.py Mode B (for the math-bearing subjective answers)
# Role:          Step 4.7. Generates the hybrid quiz gate: 3 MCQs + 1 subjective
#                reasoning question + progressive AHDP hints (70/30 real/decoy split).
# ======================================================================================

class MCQQuestion(BaseModel):
    """One multiple-choice item. `correct_option_index` is never sent to the frontend
    as-is — routes_quiz.py strips it before the response leaves the server."""
    question_id: UUID = Field(default_factory=uuid4)
    prompt: str
    options: list[str] = Field(..., min_length=2, max_length=6)
    correct_option_index: int = Field(..., ge=0)


class HintTier(BaseModel):
    """One rung of the progressive hint ladder for a subjective question. `kind`
    encodes whether this is a REAL scaffold or an AHDP DECOY probe (Step 4.7)."""
    tier_index: int = Field(..., ge=0, description="0 = first hint shown, increments on request")
    text: str
    kind: HintKind


class SubjectiveQuestion(BaseModel):
    """
    Open-ended written reasoning item, typically the final step-by-step math proof.
    `expected_expression` is passed to Agent 5 Mode B for sandboxed SymPy verification
    rather than being string-matched against the student's free text.
    """
    question_id: UUID = Field(default_factory=uuid4)
    prompt: str
    expected_expression: Optional[str] = Field(
        default=None, description="SymPy-parseable ground-truth expression, if this is a math question"
    )
    hints: list[HintTier] = Field(default_factory=list)


class MatchPair(BaseModel):
    """A pair of items to match (left term to right definition/value)."""
    left: str
    right: str


class MatchQuestion(BaseModel):
    """Match the following items (Column A to Column B)."""
    question_id: UUID = Field(default_factory=uuid4)
    prompt: str
    pairs: list[MatchPair] = Field(..., min_length=2, max_length=6)


class CaseStudyQuestion(BaseModel):
    """Real-world scenario / case study requiring analytical critique and reasoning."""
    question_id: UUID = Field(default_factory=uuid4)
    scenario: str = Field(..., description="The real-world applied background/problem context")
    prompt: str = Field(..., description="The specific question/challenge to address")
    rubric_criteria: list[str] = Field(default_factory=list, description="Key grading rubrics for evaluating the answer")


class QuizPackage(BaseModel):
    """The complete assessment gate for one CourseNode, delivered as a single unit."""
    quiz_id: UUID = Field(default_factory=uuid4)
    node_id: UUID
    mcqs: list[MCQQuestion] = Field(default_factory=list)
    subjective: Optional[SubjectiveQuestion] = None
    match_questions: list[MatchQuestion] = Field(default_factory=list)
    case_studies: list[CaseStudyQuestion] = Field(default_factory=list)
    difficulty: QuizDifficulty = QuizDifficulty.INTERMEDIATE
    generated_at: datetime = Field(default_factory=_utc_now)


class QuizSubmission(BaseModel):
    """Payload the frontend POSTs to routes_quiz.py when the student submits answers."""
    quiz_id: UUID
    mcq_answers: dict[UUID, int] = Field(default_factory=dict, description="question_id -> selected option index")
    subjective_answer_text: str = ""
    subjective_image_base64: Optional[str] = Field(default=None, description="Optional base64-encoded image of student solution")
    hints_used: list[int] = Field(default_factory=list, description="tier ids the student revealed")
    match_answers: dict[UUID, dict[str, str]] = Field(
        default_factory=dict, description="question_id -> {left_item: selected_right_item}"
    )
    case_study_answers: dict[UUID, str] = Field(
        default_factory=dict, description="question_id -> student analysis text"
    )


class QuizResult(BaseModel):
    """
    Output of Agent 4's evaluation of a QuizSubmission (Step 4.8).
    Drives state_manager.py's branch: COMPLETED / REMEDIATION / bounded sub-graph
    injection / HUMAN_REVIEW.
    """
    quiz_id: UUID
    node_id: UUID
    score_percent: float = Field(..., ge=0.0, le=100.0)
    passed: bool = Field(..., description="True iff score_percent >= 80.0")
    remediation_notes: Optional[str] = Field(default=None, description="Set on single-failure branch")
    resulting_node_status: NodeStatus
    incorrect_topics: list[str] = Field(
        default_factory=list, description="Specific concepts or questions answered incorrectly with feedback"
    )
    concept_re_explanation: Optional[str] = Field(
        default=None, description="LLM-generated pedagogical re-explanation of the concepts tested and missed"
    )
    card_id: Optional[UUID] = Field(
        default=None, description="Unique ID of the persisted interactive test card in the lesson"
    )
    assessment_card: Optional[AssessmentCard] = Field(
        default=None, description="Full interactive test card representation"
    )


# ======================================================================================
# SECTION 8 — MATH VERIFICATION SCHEMAS (AGENT 5 / MODE B)
#
# Produced by:   agent_quiz.py (request side), agent_fact_checker.py Mode B (result side)
# Consumed by:   sympy_verifier.py (isolated subprocess), agent_quiz.py (to finalize QuizResult)
# Role:          Step 4.7. Any equation or math answer key is never trusted from the LLM
#                directly — it is filtered through EXPR_ALLOWLIST regex and evaluated via
#                parse_expr() with explicit symbol bindings in a sandboxed subprocess.
# ======================================================================================

class MathVerificationRequest(BaseModel):
    """Sent from agent_quiz.py to the sandboxed sympy_verifier.py subprocess."""
    expression_a: str = Field(..., description="Student-derived or generated expression, pre-regex-filtered")
    expression_b: str = Field(..., description="Ground-truth expression to check equivalence against")
    symbol_bindings: dict[str, float] = Field(
        default_factory=dict, description="Explicit local symbol values, never eval'd from free-form input"
    )


class MathVerificationResult(BaseModel):
    """Returned from the isolated subprocess back to agent_quiz.py / agent_fact_checker.py."""
    is_equivalent: bool
    error: Optional[str] = Field(default=None, description="Set if parse_expr() rejected either expression")


# ======================================================================================
# SECTION 9 — LANGGRAPH STATE & MERGE REDUCERS
#
# Produced by:   workflow.py (StateGraph compilation)
# Consumed by:   every agent node function (they receive/return partial CourseGraphState)
# Role:          The shared state object threaded through the entire LangGraph swarm
#                (Section 3 diagram in the blueprint). Fields that multiple agents can
#                write to concurrently use Annotated[..., reducer] so LangGraph merges
#                partial updates instead of one agent's write clobbering another's.
# ======================================================================================

def merge_resources(
    existing: dict[str, ResourcePayload], new: dict[str, ResourcePayload]
) -> dict[str, ResourcePayload]:
    """
    Reducer for concurrent Agent 2 workers writing ResourcePayloads for different nodes
    in parallel. Keyed by resource_id (str(UUID)) so no two workers can collide.
    """
    merged = dict(existing)
    merged.update(new)
    return merged


def merge_telemetry(
    existing: list[TelemetryEvent], new: list[TelemetryEvent]
) -> list[TelemetryEvent]:
    """Reducer that appends rather than overwrites — telemetry is append-only (Step 4.9)."""
    return [*existing, *new]


class CourseGraphState(BaseModel):
    """
    The single object LangGraph threads through Agents 1-5 (see the Section 3 swarm
    diagram). Every field that more than one node can write to is Annotated with a
    reducer function; single-writer fields are left as plain types.

    Inputs: seeded once from UserProfile + initial topic/time_budget (Step 4.1).
    Outputs: read by routes_course.py / routes_quiz.py to serve the frontend after
    every node execution.
    """
    model_config = ConfigDict(arbitrary_types_allowed=True)

    course_graph: CourseGraph
    user_profile: UserProfile
    cognitive_profile: CognitiveProfile

    resources: Annotated[dict[str, ResourcePayload], merge_resources] = Field(default_factory=dict)
    telemetry_log: Annotated[list[TelemetryEvent], merge_telemetry] = Field(default_factory=list)

    active_node_id: Optional[UUID] = Field(default=None)
    active_lesson: Optional[LessonContent] = Field(default=None)
    active_audit: Optional[ContentAuditResult] = Field(default=None)
    active_quiz: Optional[QuizPackage] = Field(default=None)
    last_quiz_result: Optional[QuizResult] = Field(default=None)

    # Document-grounded curriculum fields
    document_manifest: Optional[DocumentManifest] = Field(default=None)
    uploaded_file_ids: list[str] = Field(default_factory=list)


# ======================================================================================
# SECTION 10 — API REQUEST/RESPONSE WRAPPERS
#
# Produced by / Consumed by:  routes_course.py, routes_quiz.py  (FastAPI request bodies
#                              and response models — the only schemas that cross the
#                              HTTP boundary to api_client.ts on the frontend)
# Role:          Thin wrappers so route signatures stay typed and OpenAPI docs stay
#                accurate, without exposing internal-only fields (e.g. correct_option_index,
#                expected_expression) to the client.
# ======================================================================================

class MaterialUploadResponse(BaseModel):
    """Returned after successfully processing uploaded study materials."""
    session_id: str
    manifest: DocumentManifest
    total_files: int
    total_chunks: int


class StartCourseRequest(BaseModel):
    """POST body for the onboarding endpoint (Step 4.1)."""
    # Task 4: Optional client-generated course_id to allow real-time status polling during startCourse
    course_id: Optional[UUID] = Field(default=None)
    course_title: Optional[str] = Field(default=None, description="Short user-defined title for display")
    profile: UserProfile
    topic: str = Field(default="", description="Target topic; if empty and document_manifest provided, auto-inferred")
    time_budget_minutes: int = Field(default=45, ge=0)
    is_infinite_budget: bool = Field(default=False, description="True if student requested unconstrained comprehensive time")
    clarification_answers: Optional[dict[str, list[str] | str]] = Field(
        default=None,
        description="Optional map of question_id/text -> selected option or list of options from scope clarification flow"
    )
    uploaded_file_ids: list[str] = Field(default_factory=list)
    document_manifest: Optional[DocumentManifest] = Field(default=None)


class RenameCourseRequest(BaseModel):
    """Payload to rename an existing course."""
    title: str = Field(..., min_length=1, max_length=120)


class CourseSummary(BaseModel):
    """Summary of a saved course for sidebar and courses list."""
    course_id: UUID
    title: str
    topic: str
    created_at: datetime
    total_nodes: int
    completed_nodes: int
    grade_level: str


class StartCourseResponse(BaseModel):
    """Response for a freshly-generated course, post CPM pruning + PCE bridging (Step 4.2)."""
    course_graph: CourseGraph


class PublicMCQQuestion(BaseModel):
    """Frontend-safe view of MCQQuestion — correct_option_index deliberately omitted."""
    question_id: UUID
    prompt: str
    options: list[str]


class PublicMatchQuestion(BaseModel):
    """Frontend-safe view of MatchQuestion with right-column items presented in shuffled order."""
    question_id: UUID
    prompt: str
    left_items: list[str]
    right_items: list[str]


class PublicCaseStudyQuestion(BaseModel):
    """Frontend-safe view of CaseStudyQuestion — rubric criteria omitted."""
    question_id: UUID
    scenario: str
    prompt: str


class PublicQuizPackage(BaseModel):
    """Frontend-safe view of QuizPackage served by routes_quiz.py endpoints."""
    quiz_id: UUID
    node_id: UUID
    mcqs: list[PublicMCQQuestion] = Field(default_factory=list)
    subjective_prompt: Optional[str] = None
    hint_texts: list[str] = Field(default_factory=list)
    match_questions: list[PublicMatchQuestion] = Field(default_factory=list)
    case_studies: list[PublicCaseStudyQuestion] = Field(default_factory=list)
    difficulty: QuizDifficulty = QuizDifficulty.INTERMEDIATE


class NodeContentResponse(BaseModel):
    """
    Response when a user opens an UNLOCKED node (Step 4.4-4.5). `lesson` has already
    passed Agent 5 Mode A audit by the time it reaches this response.
    `quiz` provides the pre-generated assessment directly from storage if available.
    """
    lesson: LessonContent
    audit: ContentAuditResult
    quiz: Optional[PublicQuizPackage] = None


class CustomQuizRequest(BaseModel):
    """Payload to generate a tailored retake/practice quiz with selected difficulty, count, and types."""
    difficulty: QuizDifficulty = QuizDifficulty.INTERMEDIATE
    total_questions: int = Field(default=4, ge=2, le=10)
    question_types: list[QuestionType] = Field(
        default_factory=lambda: [QuestionType.MCQ, QuestionType.SUBJECTIVE]
    )


# ======================================================================================
# SECTION 10 — SCOPE ASSESSMENT SCHEMAS (AGENT 1 PRE-FLIGHT)
# ======================================================================================

class TopicMismatchResult(BaseModel):
    """Detailed diagnosis when uploaded study notes do not match the entered topic."""
    is_mismatch: bool = False
    user_topic: str = ""
    material_topic: str = ""
    explanation: str = ""
    suggested_options: list[str] = Field(
        default_factory=list,
        description="Options to present to the user (e.g. study material topic, study user topic without notes, or re-upload)"
    )


class ScopeAssessmentQuestion(BaseModel):
    """A targeted multiple-choice question to clarify an ambiguous topic."""
    question_id: str
    question_text: str
    options: list[str]
    is_multi_select: bool = Field(default=True, description="True if student can choose multiple focus areas")


class ScopeAssessmentRequest(BaseModel):
    """Request to assess whether a proposed topic is too broad or ambiguous."""
    topic: str = Field(default="", description="Topic entered by user, or blank if inferring from uploaded notes")
    profile: UserProfile
    time_budget_minutes: int = Field(default=45, ge=0)
    is_infinite_budget: bool = Field(default=False)
    uploaded_file_ids: list[str] = Field(default_factory=list)
    document_manifest: Optional[DocumentManifest] = Field(default=None)


class ScopeAssessmentResponse(BaseModel):
    """Response from Agent 1 indicating whether scope clarification or mismatch resolution is needed."""
    needs_clarification: bool
    reasoning: Optional[str] = None
    questions: list[ScopeAssessmentQuestion] = Field(default_factory=list)
    is_mismatch: bool = False
    mismatch_details: Optional[TopicMismatchResult] = None
    inferred_topic: Optional[str] = None
