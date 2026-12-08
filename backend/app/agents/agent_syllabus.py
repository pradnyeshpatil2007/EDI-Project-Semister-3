"""
backend/app/agents/agent_syllabus.py

Agent 1 — Syllabus Architect. Owns DAG generation and CPM (Critical Path Method)
pruning. Also the agent responsible for authoring remediation sub-nodes when
state_manager.inject_remediation_node() needs new content, not just a graph slot.

LLM decomposition uses a dedicated, minimal Pydantic schema (_LLMSyllabusNode /
_LLMSyllabusResponse) rather than asking Gemini to emit CourseNode/CourseGraph
directly — the real schemas carry fields (node_id, status, injection_depth, ...)
that are either server-generated or meaningless to the model, and letting the LLM
free-form a UUID or a NodeStatus enum value is a needless source of malformed
output. The LLM only ever produces titles, durations, and prerequisite titles;
this module resolves titles to node_id UUIDs and constructs real CourseNode objects.
"""

import logging
import re
from typing import Any, Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator

from app.core.config import get_settings
from app.schemas.course_schemas import (
    CourseGraph,
    CourseNode,
    DocumentManifest,
    DocumentReference,
    NodeStatus,
    ScopeAssessmentQuestion,
    ScopeAssessmentResponse,
    TopicMismatchResult,
    UserProfile,
)

logger = logging.getLogger(__name__)

# Hard ceiling on how many atomic nodes Agent 1 will ever propose for one course,
# independent of CPM pruning. Protects against a runaway/malformed LLM response
# producing an unreasonably large DAG before pruning even has a chance to run.
MAX_RAW_NODES = 40


# ----------------------------------------------------------------------------------
# LLM-facing schema (internal only — never exposed outside this module)
# ----------------------------------------------------------------------------------

def _clean_option_strings(raw_items: list[Any]) -> list[str]:
    cleaned: list[str] = []
    ignored_keywords = {
        "question_id", "question_text", "options", "scope_focus",
        "needs_clarification", "reasoning", "clarification_question", "focus_options"
    }
    for item in raw_items:
        if not item:
            continue
        s = str(item).strip()
        if not s or s.lower() in ignored_keywords:
            continue
        # If the string itself is a bracketed representation of a list e.g. "[Unit 1: ..., Unit 2: ...]"
        if s.startswith("[") and s.endswith("]"):
            inner = s[1:-1].strip()
            parts = re.split(r",\s*(?=(?:Unit\s+\d+|Track\s+\d+|Section\s+\d+|Module\s+\d+|['\"]))", inner)
            for p in parts:
                p_clean = p.strip().strip("'\"")
                if p_clean and p_clean.lower() not in ignored_keywords:
                    cleaned.append(p_clean)
        else:
            cleaned.append(s)
    return cleaned


class _LLMScopeQuestion(BaseModel):
    """Targeted multiple-choice question to clarify an ambiguous topic."""
    question_id: str = Field(default="scope_focus", description="Unique slug, e.g. 'focus_domain'")
    question_text: str = Field(..., description="Targeted question asking the student to clarify their focus")
    options: list[str] = Field(default_factory=list, description="Clear, distinct options")

    @model_validator(mode="before")
    @classmethod
    def _normalize_question(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {
                "question_id": "scope_focus",
                "question_text": data.strip(),
                "options": ["Core Fundamentals and Theoretical Foundations", "Comprehensive Domain Coverage"],
            }
        if isinstance(data, dict):
            qid = data.get("question_id") or "scope_focus"
            qtext = data.get("question_text") or data.get("text") or data.get("prompt") or data.get("question") or "Which focus areas or units would you like to prioritize?"
            opts = data.get("options")
            opts = _clean_option_strings(opts if isinstance(opts, list) else ([opts] if opts else []))
            if len(opts) < 2:
                opts = opts + [
                    "Foundational Concepts and Principles",
                    "Advanced Applications and Problem-Solving",
                ][: max(0, 2 - len(opts))]
            return {
                "question_id": str(qid),
                "question_text": str(qtext),
                "options": opts,
            }
        return data


class _LLMScopeAssessment(BaseModel):
    """Assessment of whether the topic is too broad, ambiguous, or has conflict with notes."""
    needs_clarification: bool = Field(default=False, description="True if topic is broad, ambiguous, or contradicts notes")
    reasoning: Optional[str] = Field(default="", description="Brief pedagogical rationale or explanation of conflict")
    clarification_question: Optional[str] = Field(
        default="",
        description="Targeted question asking the student to prioritize units or focus areas if needs_clarification is True",
    )
    focus_options: list[str] = Field(
        default_factory=list,
        description="List of distinct unit/topic choices for the student to select from (e.g. ['Unit 1: Introduction...', 'Unit 2: Database Design...', ...])",
    )
    questions: list[Any] = Field(default_factory=list, description="Targeted clarification questions (fallback/compat)")
    is_mismatch: bool = Field(default=False, description="True if entered topic contradicts uploaded study material")
    material_topic: Optional[str] = Field(default="", description="The overarching subject of the uploaded material")
    mismatch_explanation: Optional[str] = Field(default="", description="Clear, courteous explanation of the conflict")
    mismatch_options: list[str] = Field(default_factory=list, description="Concrete resolution options")
    inferred_topic: Optional[str] = Field(default="", description="Overarching topic inferred from uploaded notes if topic was blank")

    @model_validator(mode="before")
    @classmethod
    def _normalize_scope_assessment(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        for str_field in ("reasoning", "clarification_question", "material_topic", "mismatch_explanation", "inferred_topic"):
            if data.get(str_field) is None:
                data[str_field] = ""

        for list_field in ("focus_options", "mismatch_options", "questions"):
            if data.get(list_field) is None:
                data[list_field] = []

        # 1. Clean focus_options if provided
        raw_focus = data.get("focus_options") or []
        if isinstance(raw_focus, str):
            raw_focus = [raw_focus]
        data["focus_options"] = _clean_option_strings(raw_focus)

        # 2. Check fallback from raw 'questions' if focus_options is empty
        raw_questions = data.get("questions") or []
        if isinstance(raw_questions, dict):
            raw_questions = [raw_questions]
        elif isinstance(raw_questions, str):
            raw_questions = [raw_questions]

        if not data["focus_options"] and raw_questions:
            extracted_opts: list[str] = []
            extracted_q = ""
            for item in raw_questions:
                if isinstance(item, dict):
                    q_text = item.get("question_text") or item.get("prompt") or item.get("question") or ""
                    if q_text and not extracted_q:
                        extracted_q = str(q_text).strip()
                    opts = item.get("options") or []
                    if isinstance(opts, str):
                        opts = [opts]
                    extracted_opts.extend(_clean_option_strings(opts))
                elif isinstance(item, str):
                    s = item.strip()
                    if any(w in s.lower() for w in ("?", "which", "select", "choose", "prioritize", "would you like")):
                        if not extracted_q:
                            extracted_q = s
                    else:
                        extracted_opts.extend(_clean_option_strings([s]))

            if extracted_opts:
                data["focus_options"] = extracted_opts
            if extracted_q and not data.get("clarification_question"):
                data["clarification_question"] = extracted_q

        return data


class _LLMSyllabusNode(BaseModel):
    """One atomic concept as proposed by the LLM, before UUID resolution."""
    title: str = Field(..., description="Atomic concept title, e.g. 'Discriminant Formula'")
    estimated_minutes: int = Field(default=15, gt=0, le=120)
    prerequisite_titles: list[str] = Field(
        default_factory=list,
        description="Titles of other nodes in this same response that must come first",
    )
    source_file_name: Optional[str] = Field(default=None, description="Filename from uploaded materials that covers this concept")
    matched_section_titles: list[str] = Field(default_factory=list, description="Section or slide titles from notes corresponding to this concept")
    page_start: Optional[int] = Field(default=None, description="Start page (1-indexed) if applicable")
    page_end: Optional[int] = Field(default=None, description="End page (1-indexed) if applicable")
    slide_numbers: Optional[list[int]] = Field(default=None, description="Slide numbers (1-indexed) if applicable")

    @model_validator(mode="before")
    @classmethod
    def _normalize_syllabus_node(cls, data: Any) -> Any:
        if isinstance(data, str):
            return {"title": data.strip(), "estimated_minutes": 15, "prerequisite_titles": []}
        if not isinstance(data, dict):
            return data

        title = data.get("title") or data.get("name") or data.get("concept") or data.get("topic") or "Core Concept"
        data["title"] = str(title).strip()

        raw_mins = data.get("estimated_minutes") or data.get("duration") or data.get("minutes") or 15
        try:
            mins = int(float(raw_mins))
            data["estimated_minutes"] = max(5, min(120, mins))
        except (ValueError, TypeError):
            data["estimated_minutes"] = 15

        raw_prereqs = data.get("prerequisite_titles") or data.get("prerequisites") or []
        if isinstance(raw_prereqs, str):
            raw_prereqs = [p.strip() for p in raw_prereqs.split(",") if p.strip()]
        data["prerequisite_titles"] = [str(p).strip() for p in raw_prereqs if p]

        if "document_source" in data and not data.get("source_file_name"):
            data["source_file_name"] = str(data["document_source"]).strip()

        raw_matched = data.get("matched_section_titles") or []
        if isinstance(raw_matched, str):
            raw_matched = [raw_matched]
        data["matched_section_titles"] = [str(m).strip() for m in raw_matched if m]

        return data


class _LLMSyllabusResponse(BaseModel):
    """Top-level structured-output contract for Agent 1's decomposition call."""
    nodes: list[_LLMSyllabusNode] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_syllabus_response(cls, data: Any) -> Any:
        if isinstance(data, list):
            return {"nodes": data}
        if not isinstance(data, dict):
            return {"nodes": []}
        raw_nodes = (
            data.get("nodes")
            or data.get("curriculum")
            or data.get("concepts")
            or data.get("chapters")
            or data.get("syllabus")
            or data.get("items")
            or data.get("lessons")
            or data.get("units")
            or data.get("topics")
        )
        if raw_nodes is None:
            if "title" in data or "concept" in data or "name" in data:
                raw_nodes = [data]
            else:
                numbered_keys = sorted([k for k in data.keys() if "node" in k.lower() or "concept" in k.lower() or "chapter" in k.lower() or k.isdigit()])
                if numbered_keys:
                    raw_nodes = [data[k] for k in numbered_keys]
                else:
                    raw_nodes = []
        if isinstance(raw_nodes, str):
            raw_nodes = [raw_nodes]
        elif isinstance(raw_nodes, dict):
            raw_nodes = [raw_nodes]
        return {"nodes": raw_nodes}


class _LLMMacroModule(BaseModel):
    """High-level milestone module for hierarchical multi-pass expansion."""
    module_title: str = Field(..., description="Milestone module title, e.g. 'Linear Structures: Arrays & Linked Lists'")
    module_focus: str = Field(default="", description="Key primitives and mechanisms to cover in this module")

    @model_validator(mode="before")
    @classmethod
    def _normalize_macro_module(cls, data: Any) -> Any:
        if isinstance(data, str):
            s = data.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    import json
                    parsed = json.loads(s)
                    if isinstance(parsed, dict):
                        return cls._normalize_macro_module(parsed)
                except Exception:
                    pass
            parts = s.split(":", 1)
            title = parts[0].strip() if len(parts) > 1 else s
            focus = parts[1].strip() if len(parts) > 1 else s
            return {"module_title": title, "module_focus": focus}
        if isinstance(data, dict):
            title = (
                data.get("module_title")
                or data.get("title")
                or data.get("name")
                or data.get("unit_title")
                or "Core Foundations"
            )
            focus = (
                data.get("module_focus")
                or data.get("focus")
                or data.get("description")
                or data.get("topics")
                or str(title)
            )
            return {"module_title": str(title).strip(), "module_focus": str(focus).strip()}
        return {"module_title": "Foundational Primitives", "module_focus": "Core principles and syntax"}


class _LLMMacroCurriculumResponse(BaseModel):
    """Structured response for macro milestone decomposition."""
    modules: list[_LLMMacroModule] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_macro_curriculum(cls, data: Any) -> Any:
        if isinstance(data, list):
            return {"modules": data}
        if not isinstance(data, dict):
            return {"modules": []}

        raw_mods = (
            data.get("modules")
            or data.get("macro_modules")
            or data.get("units")
            or data.get("milestones")
            or data.get("curriculum")
            or data.get("chapters")
            or data.get("items")
        )

        if raw_mods is None and ("module_title" in data or "title" in data):
            raw_mods = [data]
        elif raw_mods is None:
            numbered_keys = sorted([k for k in data.keys() if "module" in k.lower() or "unit" in k.lower() or k.isdigit()])
            if numbered_keys:
                raw_mods = [data[k] for k in numbered_keys]
            else:
                raw_mods = []

        if isinstance(raw_mods, str):
            raw_mods = [raw_mods]
        elif isinstance(raw_mods, dict):
            raw_mods = [raw_mods]

        return {"modules": raw_mods}


class _LLMRemediationNode(BaseModel):
    """Minimal structured-output contract for a single authored remediation node."""
    title: str = Field(..., description="Title of the prerequisite gap-filling concept")
    estimated_minutes: int = Field(..., gt=0, le=60)


def _format_manifest_for_prompt(manifest: Optional[DocumentManifest]) -> str:
    """Formats high-level DocumentManifest into a compact prompt string (~1-2 KB)."""
    if not manifest or not manifest.files:
        return ""
    files_str = "\n".join(
        f"- File: '{f.get('file_name')}' ({f.get('file_type')}, ~{f.get('total_pages_or_slides')} pages/slides)"
        for f in manifest.files
    )
    sections_str = "\n".join(
        f"  * Section: '{s.title}' (File: '{s.file_name}', Pages: {s.page_start}-{s.page_end if s.page_end else ''}, Slides: {s.slide_numbers or 'N/A'})\n    Excerpt: {s.snippet[:160]}"
        for s in manifest.sections[:30]
    )
    return (
        f"UPLOADED STUDY MATERIALS:\n"
        f"Files Provided by Learner:\n{files_str}\n\n"
        f"Document Sections and Slide Headings:\n{sections_str}\n"
    )


def _resolve_document_reference(
    llm_node: _LLMSyllabusNode,
    manifest: Optional[DocumentManifest],
) -> Optional[DocumentReference]:
    """Resolves which document sections, pages, slides, and chunks back a proposed node."""
    if not manifest or not manifest.sections:
        return None

    target_file = (llm_node.source_file_name or "").strip().lower()
    target_titles = [t.strip().lower() for t in llm_node.matched_section_titles if t.strip()]

    matching_sections = []
    for sec in manifest.sections:
        sec_file = sec.file_name.lower()
        sec_title = sec.title.lower()
        is_match = False
        if target_file and target_file in sec_file:
            if not target_titles or any(tt in sec_title for tt in target_titles):
                is_match = True
        elif any(tt in sec_title for tt in target_titles):
            is_match = True
        elif any(word in sec_title for word in llm_node.title.lower().split() if len(word) > 4):
            is_match = True

        if is_match:
            matching_sections.append(sec)

    if not matching_sections and manifest.sections:
        for sec in manifest.sections:
            overlap = set(llm_node.title.lower().split()) & set(sec.title.lower().split())
            if any(len(w) > 3 for w in overlap):
                matching_sections.append(sec)

    if not matching_sections:
        # Fallback to the first available section so grounding is preserved
        matching_sections = [manifest.sections[0]]

    first_sec = matching_sections[0]
    matched_file_meta = next((f for f in manifest.files if f.get("file_id") == first_sec.file_id), None)
    file_type = matched_file_meta.get("file_type", "pdf") if matched_file_meta else "pdf"

    page_starts = [s.page_start for s in matching_sections if s.page_start is not None]
    page_ends = [s.page_end for s in matching_sections if s.page_end is not None]
    slides = []
    for s in matching_sections:
        if s.slide_numbers:
            slides.extend(s.slide_numbers)

    return DocumentReference(
        file_id=first_sec.file_id,
        file_name=first_sec.file_name,
        file_type=file_type,
        page_start=min(page_starts) if page_starts else llm_node.page_start,
        page_end=max(page_ends) if page_ends else llm_node.page_end,
        slide_numbers=sorted(list(set(slides))) if slides else llm_node.slide_numbers,
        section_titles=[s.title for s in matching_sections],
        chunk_ids=[s.section_id for s in matching_sections],
    )


# ----------------------------------------------------------------------------------
# Public entrypoints
# ----------------------------------------------------------------------------------

async def generate_syllabus(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    course_id: UUID | None = None,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> CourseGraph:
    """
    Full Step 4.2 pipeline:
    1. Multi-pass or single-pass LLM decomposition (grounded in document_manifest if uploaded)
    2. CPM pruning (bypassed if is_infinite_budget=True)
    3. PCE bridging
    4. Chapter 0 Course Orientation Roadmap injection

    Inputs:  topic, profile, time_budget_minutes, optional course_id, is_infinite_budget, document_manifest.
    Outputs: CourseGraph with Chapter 0 Orientation unlocked as root.
    """
    from app.core.pce_calculator import compute_pce_for_graph, inject_bridge_nodes

    # Decide if hierarchical multi-pass decomposition is appropriate:
    # Triggered for broad topics, high budgets, infinite budget, multi-track selections, or multi-section documents
    is_broad_scope = (
        is_infinite_budget
        or time_budget_minutes >= 120
        or "(Focused Scope:" in topic
        or (document_manifest is not None and len(document_manifest.sections) > 6)
        or any(k in topic.lower() for k in [
            "data structures", "algorithms", "full stack", "web development",
            "machine learning", "artificial intelligence", "deep learning",
            "operating systems", "computer networks", "database", "calculus"
        ])
    )

    if is_broad_scope:
        raw_graph = await _hierarchical_decompose_topic(
            topic, profile, time_budget_minutes, course_id=course_id, is_infinite_budget=is_infinite_budget, document_manifest=document_manifest
        )
    else:
        raw_graph = await _decompose_topic(
            topic, profile, time_budget_minutes, course_id=course_id, is_infinite_budget=is_infinite_budget, document_manifest=document_manifest
        )

    # CPM Pruning — bypassed if infinite / unconstrained time budget
    if is_infinite_budget or time_budget_minutes <= 0:
        pruned_graph = raw_graph
    else:
        pruned_graph = _apply_cpm_pruning(raw_graph, time_budget_minutes)

    scores = compute_pce_for_graph(pruned_graph)
    final_graph = inject_bridge_nodes(pruned_graph, scores)

    # Prepend Chapter 0: Course Orientation & Roadmap Node
    clean_topic = topic.split(" (Focused Scope:")[0].strip()
    orientation_id = uuid4()
    orientation_node = CourseNode(
        node_id=orientation_id,
        title=f"Course Orientation: {clean_topic} Roadmap & Motivation",
        estimated_minutes=10,
        is_orientation=True,
        requires_quiz=False,
        status=NodeStatus.UNLOCKED,
        prerequisite_ids=[],
    )

    # All initial root nodes (nodes with no prereqs) now depend on the orientation node and start LOCKED
    for node in final_graph.nodes:
        if not node.prerequisite_ids and node.node_id != orientation_id:
            node.prerequisite_ids.append(orientation_id)
            node.status = NodeStatus.LOCKED

    final_graph.nodes = [orientation_node] + final_graph.nodes
    _enforce_max_branching_factor(final_graph, max_children=2)
    final_graph.is_infinite_budget = is_infinite_budget
    if course_id is not None:
        final_graph.course_id = course_id

    return final_graph


async def _hierarchical_decompose_topic(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    course_id: UUID | None = None,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> CourseGraph:
    """
    Multi-Pass Decomposition for broad, extensive topics.
    Pass 1: Decomposes topic into 2 to 4 sequential high-level macro milestone modules.
    Pass 2..N: For each module, prompts Agent 1 to author atomic concepts specific to that module.
    Pass N+1: Stitches modules together with seamless prerequisite continuity.
    """
    from app.core.llm_gateway import execute_structured_call

    logger.info("Starting multi-pass hierarchical curriculum decomposition for %r", topic)
    macro_prompt = _build_macro_decomposition_prompt(
        topic, profile, time_budget_minutes, is_infinite_budget, document_manifest=document_manifest
    )
    macro_res = await execute_structured_call(
        agent_name="agent_syllabus",
        prompt=macro_prompt,
        response_schema=_LLMMacroCurriculumResponse,
        temperature=0.3,
    )

    all_llm_nodes: list[_LLMSyllabusNode] = []
    seen_titles: set[str] = set()
    prev_module_last_title: str | None = None

    for idx, mod in enumerate(macro_res.modules):
        if course_id:
            from app.core.status_tracker import set_course_status
            set_course_status(
                course_id,
                f"Structuring Module {idx + 1}/{len(macro_res.modules)}: {mod.module_title}...",
                step="syllabus",
            )
        mod_prompt = _build_module_expansion_prompt(
            topic=topic,
            module=mod,
            module_index=idx,
            total_modules=len(macro_res.modules),
            profile=profile,
            prev_module_title=prev_module_last_title,
            is_infinite_budget=is_infinite_budget,
            document_manifest=document_manifest,
        )
        mod_res = await execute_structured_call(
            agent_name="agent_syllabus",
            prompt=mod_prompt,
            response_schema=_LLMSyllabusResponse,
            temperature=0.4,
        )

        mod_nodes: list[_LLMSyllabusNode] = []
        for n in mod_res.nodes:
            norm_title = n.title.strip()
            if not norm_title or norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)
            mod_nodes.append(n)

        # Wire the entry node of this module to the terminal node of the previous module
        if mod_nodes and prev_module_last_title:
            if not mod_nodes[0].prerequisite_titles:
                mod_nodes[0].prerequisite_titles.append(prev_module_last_title)

        if mod_nodes:
            prev_module_last_title = mod_nodes[-1].title.strip()
            all_llm_nodes.extend(mod_nodes)

    if not all_llm_nodes:
        # Fallback to single-pass if multi-pass yielded empty
        return await _decompose_topic(
            topic, profile, time_budget_minutes, course_id=course_id, is_infinite_budget=is_infinite_budget, document_manifest=document_manifest
        )

    # Build CourseGraph from merged nodes
    title_to_id: dict[str, UUID] = {node.title.strip(): uuid4() for node in all_llm_nodes}
    course_nodes: list[CourseNode] = []
    for llm_node in all_llm_nodes:
        raw_prereqs = [
            title_to_id[title.strip()]
            for title in llm_node.prerequisite_titles
            if title.strip() in title_to_id and title.strip() != llm_node.title.strip()
        ]
        resolved_prereqs = list(dict.fromkeys(raw_prereqs))
        doc_ref = _resolve_document_reference(llm_node, document_manifest)
        course_nodes.append(
            CourseNode(
                node_id=title_to_id[llm_node.title.strip()],
                title=llm_node.title.strip(),
                prerequisite_ids=resolved_prereqs,
                estimated_minutes=llm_node.estimated_minutes,
                document_reference=doc_ref,
            )
        )

    graph = CourseGraph(
        course_id=course_id or uuid4(),
        topic=topic,
        grade_level=profile.academic_status_and_age,
        time_budget_minutes=time_budget_minutes,
        is_infinite_budget=is_infinite_budget,
        nodes=course_nodes,
    )
    _drop_cyclic_edges(graph)
    return graph


async def _decompose_topic(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    course_id: UUID | None = None,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> CourseGraph:
    """LLM call: topic string -> raw list[CourseNode] with prerequisite_ids wired."""
    from app.core.llm_gateway import execute_structured_call

    # Task 2.1: Call through centralized defensive LLM gateway with fallback routing
    llm_response = await execute_structured_call(
        agent_name="agent_syllabus",
        prompt=_build_decomposition_prompt(
            topic, profile, time_budget_minutes, is_infinite_budget=is_infinite_budget, document_manifest=document_manifest
        ),
        response_schema=_LLMSyllabusResponse,
        temperature=0.4,
    )

    # Dedupe titles up front — CourseGraph's own validator rejects duplicates, and
    # an LLM occasionally repeats a title verbatim across two branches of a DAG.
    # Keep first occurrence, drop the rest (and any prerequisite reference to it
    # simply resolves to the kept node, since resolution below is title -> id).
    seen_titles: set[str] = set()
    deduped_llm_nodes: list[_LLMSyllabusNode] = []
    for llm_node in llm_response.nodes:
        normalized = llm_node.title.strip()
        if not normalized or normalized in seen_titles:
            continue
        seen_titles.add(normalized)
        deduped_llm_nodes.append(llm_node)

    if not deduped_llm_nodes:
        raise ValueError(f"Gemini returned no usable syllabus nodes for topic={topic!r}")

    title_to_id: dict[str, UUID] = {node.title.strip(): uuid4() for node in deduped_llm_nodes}

    course_nodes: list[CourseNode] = []
    for llm_node in deduped_llm_nodes:
        raw_prereqs = [
            title_to_id[title.strip()]
            for title in llm_node.prerequisite_titles
            if title.strip() in title_to_id and title.strip() != llm_node.title.strip()
        ]
        resolved_prereqs = list(dict.fromkeys(raw_prereqs))
        doc_ref = _resolve_document_reference(llm_node, document_manifest)
        course_nodes.append(
            CourseNode(
                node_id=title_to_id[llm_node.title.strip()],
                title=llm_node.title.strip(),
                prerequisite_ids=resolved_prereqs,
                estimated_minutes=llm_node.estimated_minutes,
                document_reference=doc_ref,
            )
        )

    graph = CourseGraph(
        course_id=course_id or uuid4(),
        topic=topic,
        grade_level=profile.academic_status_and_age,
        time_budget_minutes=time_budget_minutes,
        is_infinite_budget=is_infinite_budget,
        nodes=course_nodes,
    )
    _drop_cyclic_edges(graph)
    return graph


def _apply_cpm_pruning(graph: CourseGraph, time_budget_minutes: int) -> CourseGraph:
    """
    Critical Path Method pruning: computes the longest weighted path (by
    estimated_minutes) through the DAG, and if it exceeds time_budget_minutes,
    repeatedly removes optional enrichment leaf nodes.
    Bypassed entirely when graph.is_infinite_budget is True.
    """
    if getattr(graph, "is_infinite_budget", False) or time_budget_minutes <= 0:
        logger.info("Infinite / unconstrained time budget selected — skipping CPM pruning.")
        return graph

    nodes = list(graph.nodes)

    while len(nodes) > 1:
        path_length, critical_ids = _critical_path_minutes(nodes)
        if path_length <= time_budget_minutes:
            break

        dependent_ids = _dependent_node_ids(nodes)
        leaf_candidates = [
            n for n in nodes if n.node_id not in dependent_ids and not n.is_bridge_node
        ]
        if not leaf_candidates:
            # Nothing prunable left (e.g. every remaining node has a dependent, or
            # everything left is a bridge node) — can't shrink further.
            break

        off_critical_leaves = [n for n in leaf_candidates if n.node_id not in critical_ids]
        pool = off_critical_leaves or leaf_candidates
        to_remove = max(pool, key=lambda n: n.estimated_minutes)

        nodes = [n for n in nodes if n.node_id != to_remove.node_id]
        for n in nodes:
            n.prerequisite_ids = [pid for pid in n.prerequisite_ids if pid != to_remove.node_id]

        logger.info(
            "CPM pruning removed node %r (%s min) — %s critical path",
            to_remove.title,
            to_remove.estimated_minutes,
            "off" if to_remove.node_id not in critical_ids else "on",
        )

    graph.nodes = nodes
    return graph


async def author_remediation_node(failed_node: CourseNode) -> CourseNode:
    """
    Called from state_manager.inject_remediation_node() on the Step 4.8 double-
    failure branch. Generates a single new prerequisite CourseNode that directly
    addresses the failed_node's likely conceptual gap.
    """
    from app.core.llm_gateway import execute_structured_call

    # Task 2.1: Call through centralized defensive LLM gateway with fallback routing
    llm_node = await execute_structured_call(
        agent_name="agent_syllabus",
        prompt=_build_remediation_prompt(failed_node),
        response_schema=_LLMRemediationNode,
        temperature=0.4,
    )

    return CourseNode(
        title=llm_node.title.strip() or f"Remediation: {failed_node.title}",
        estimated_minutes=llm_node.estimated_minutes,
    )


# ----------------------------------------------------------------------------------
# CPM helpers
# ----------------------------------------------------------------------------------

def _dependent_node_ids(nodes: list[CourseNode]) -> set[UUID]:
    """Every node_id that appears as *someone else's* prerequisite — i.e. every
    node that is NOT a leaf."""
    dependent_ids: set[UUID] = set()
    for node in nodes:
        dependent_ids.update(node.prerequisite_ids)
    return dependent_ids


def _topological_order(nodes: list[CourseNode]) -> list[CourseNode]:
    """Kahn's algorithm. Raises ValueError if the graph contains a cycle (should
    be unreachable after _drop_cyclic_edges, but kept as a hard safety check since
    CPM's longest-path DP is undefined on a cyclic graph)."""
    node_by_id = {n.node_id: n for n in nodes}
    in_degree = {n.node_id: 0 for n in nodes}
    for node in nodes:
        for prereq_id in node.prerequisite_ids:
            if prereq_id in node_by_id:
                in_degree[node.node_id] += 1

    queue = [nid for nid, deg in in_degree.items() if deg == 0]
    ordered: list[CourseNode] = []
    dependents: dict[UUID, list[UUID]] = {n.node_id: [] for n in nodes}
    for node in nodes:
        for prereq_id in node.prerequisite_ids:
            if prereq_id in node_by_id:
                dependents[prereq_id].append(node.node_id)

    while queue:
        current_id = queue.pop()
        ordered.append(node_by_id[current_id])
        for dep_id in dependents[current_id]:
            in_degree[dep_id] -= 1
            if in_degree[dep_id] == 0:
                queue.append(dep_id)

    if len(ordered) != len(nodes):
        raise ValueError("Cycle detected in prerequisite graph — cannot compute CPM")

    return ordered


def _critical_path_minutes(nodes: list[CourseNode]) -> tuple[float, set[UUID]]:
    """
    Longest weighted path (by estimated_minutes) through the DAG via topological
    DP. Returns (path_length_minutes, set_of_node_ids_on_that_path).
    """
    if not nodes:
        return 0.0, set()

    node_by_id = {n.node_id: n for n in nodes}
    ordered = _topological_order(nodes)

    best_length: dict[UUID, float] = {}
    predecessor: dict[UUID, UUID | None] = {}

    for node in ordered:
        valid_prereqs = [pid for pid in node.prerequisite_ids if pid in node_by_id]
        if not valid_prereqs:
            best_length[node.node_id] = node.estimated_minutes
            predecessor[node.node_id] = None
        else:
            best_prereq_id = max(valid_prereqs, key=lambda pid: best_length[pid])
            best_length[node.node_id] = best_length[best_prereq_id] + node.estimated_minutes
            predecessor[node.node_id] = best_prereq_id

    end_id = max(best_length, key=lambda nid: best_length[nid])
    path_length = best_length[end_id]

    path_ids: set[UUID] = set()
    cursor: UUID | None = end_id
    while cursor is not None:
        path_ids.add(cursor)
        cursor = predecessor[cursor]

    return path_length, path_ids


def _drop_cyclic_edges(graph: CourseGraph) -> None:
    """
    Defensive cycle breaker: uses DFS back-edge detection to pinpoint and remove
    ONLY the specific edge closing a cycle, rather than clearing prerequisites from innocent nodes.
    """
    node_by_id = {n.node_id: n for n in graph.nodes}

    while True:
        # State: 0 = unvisited, 1 = visiting (in stack), 2 = visited
        visit_state: dict[UUID, int] = {n.node_id: 0 for n in graph.nodes}
        cycle_edge: tuple[UUID, UUID] | None = None

        def dfs(u: UUID) -> bool:
            nonlocal cycle_edge
            visit_state[u] = 1
            u_node = node_by_id.get(u)
            if u_node:
                for v in list(u_node.prerequisite_ids):
                    if v not in node_by_id:
                        continue
                    if visit_state[v] == 1:
                        cycle_edge = (u, v)
                        return True
                    if visit_state[v] == 0:
                        if dfs(v):
                            return True
            visit_state[u] = 2
            return False

        has_cycle = False
        for node in graph.nodes:
            if visit_state[node.node_id] == 0:
                if dfs(node.node_id):
                    has_cycle = True
                    break

        if not has_cycle or cycle_edge is None:
            break

        u_id, v_id = cycle_edge
        u_node = node_by_id.get(u_id)
        if u_node and v_id in u_node.prerequisite_ids:
            u_node.prerequisite_ids.remove(v_id)
            logger.warning(
                "Dropped cyclic prerequisite edge: %r -> %r",
                node_by_id.get(v_id, v_id),
                u_node.title,
            )


def _enforce_max_branching_factor(graph: CourseGraph, max_children: int = 2) -> None:
    """
    Enforces a strict upper bound on node out-degree across the entire curriculum DAG.
    At most `max_children` (default 2) direct child nodes can branch from any parent node.
    If a parent has > max_children children, excess children are sequenced in parallel tracks:
      Track 0: c0 -> c2 -> c4 ...
      Track 1: c1 -> c3 -> c5 ...
    This prevents cognitive overload where completing one node floods the user with
    6-7 parallel choices.
    """
    for parent in list(graph.nodes):
        pid = parent.node_id
        children = [n for n in graph.nodes if pid in n.prerequisite_ids]
        if len(children) <= max_children:
            continue
        for i in range(max_children, len(children)):
            child = children[i]
            target_sibling = children[i - max_children]
            child.prerequisite_ids = [p for p in child.prerequisite_ids if p != pid]
            if target_sibling.node_id not in child.prerequisite_ids:
                child.prerequisite_ids.append(target_sibling.node_id)
    _drop_cyclic_edges(graph)


# ----------------------------------------------------------------------------------
# Prompt construction
# ----------------------------------------------------------------------------------

def _build_macro_decomposition_prompt(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> str:
    budget_str = "Unlimited / Comprehensive (Mastery Focus)" if is_infinite_budget else f"{time_budget_minutes} minutes"
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    manifest_context = _format_manifest_for_prompt(document_manifest) if document_manifest else ""

    doc_clause = ""
    if document_manifest and document_manifest.files:
        doc_clause = (
            "\nPRIMARY STUDY MATERIAL GROUNDING:\n"
            "The student uploaded specific course study materials. You MUST partition your macro modules so that they "
            "directly encompass the major parts, chapters, or units present in their uploaded files.\n"
        )

    return (
        f"You are a master curriculum architect specializing in high-level syllabus design.\n"
        f"The user wishes to master the extensive topic: \"{topic}\".\n\n"
        f"Target Learner Profile:\n"
        f"- Academic background and age: {profile.academic_status_and_age}\n"
        f"- Learning habits: {profile.learning_habits}\n"
        f"- Relevant personal interests: {interests}\n"
        f"- Time Budget: {budget_str}\n"
        f"{manifest_context}\n"
        f"{doc_clause}"
        "TASK:\n"
        "Decompose this comprehensive topic into 2 to 4 sequential high-level milestone MACRO MODULES.\n"
        "Each module must represent a major logical division/unit of the curriculum arranged in strict pedagogical sequence.\n"
        "Module 1 must contain the foundational primitives. Later modules build systematically on earlier ones.\n\n"
        "CRITICAL RULES:\n"
        f"1. Academic Level: Calibrate strictly to {profile.academic_status_and_age}. No university abstractions for school students, no trivialization for university/PhD learners.\n"
        "2. Strict Non-Overlapping Scope: Modules must partition the topic cleanly without topic duplication or redundancy.\n"
        "3. Provide: module_title (e.g. 'Foundational Primitives and Core Mechanics') and module_focus (succinct description of key concepts).\n"
    )


def _build_module_expansion_prompt(
    topic: str,
    module: _LLMMacroModule,
    module_index: int,
    total_modules: int,
    profile: UserProfile,
    prev_module_title: str | None = None,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> str:
    prereq_clause = (
        f"Concepts in this module build upon the preceding module ending with '{prev_module_title}'. "
        "The first node of this module may reference that prerequisite or start as an entry point for this section."
        if prev_module_title else
        "This is the initial module of the course. The earliest concepts must have empty prerequisite_titles."
    )
    manifest_context = _format_manifest_for_prompt(document_manifest) if document_manifest else ""

    doc_clause = ""
    if document_manifest and document_manifest.files:
        doc_clause = (
            "\nSTUDY MATERIAL MAPPING:\n"
            "For each concept you author, specify `source_file_name` (matching their file) and `matched_section_titles` "
            "from the uploaded notes that correspond to this chapter.\n"
        )

    return (
        f"You are an expert curriculum architect expanding Module {module_index + 1} of {total_modules} "
        f"for the course: \"{topic}\".\n\n"
        f"Current Module: \"{module.module_title}\"\n"
        f"Module Focus: {module.module_focus}\n"
        f"Learner Academic Level: {profile.academic_status_and_age}\n"
        f"Context: {prereq_clause}\n"
        f"{manifest_context}\n"
        f"{doc_clause}\n"
        "TASK:\n"
        "Generate 3 to 6 atomic, highly focused concepts/chapters strictly for this module.\n"
        "Each concept must have:\n"
        "- title: specific atomic concept name (e.g., 'Array Traversal & In-Place Reversal', not 'Arrays')\n"
        "- estimated_minutes: realistic focused duration (10 to 30 mins)\n"
        "- prerequisite_titles: titles of preceding concepts within this response or from the prior module that must be completed first.\n"
        "- source_file_name: filename of the uploaded notes covering this concept, if applicable.\n"
        "- matched_section_titles: list of section or slide titles from the uploaded notes covering this concept.\n\n"
        "CRITICAL RULES:\n"
        "1. ZERO CROSS-MODULE REDUNDANCY: Do NOT repeat concepts covered in other modules. Focus exclusively on the unique mechanics of this module.\n"
        "2. ATOMIC PROGRESSION: No cycles in prerequisites. Build strictly bottom-up.\n"
    )


def _build_decomposition_prompt(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    budget_str = "Unlimited / Comprehensive (Deep Mastery)" if is_infinite_budget else f"approximately {time_budget_minutes} minutes"
    manifest_context = _format_manifest_for_prompt(document_manifest) if document_manifest else ""

    doc_instructions = ""
    if document_manifest and document_manifest.files:
        doc_instructions = (
            "\nPRIMARY STUDY MATERIAL GROUNDING:\n"
            "The student uploaded their own primary course materials (lecture slides, notes, textbook chapters) provided above.\n"
            "You MUST ground the course progression directly in these materials:\n"
            "1. Chapter Structure: Align the chapters so they systematically walk through the modules and sections of the student's uploaded notes.\n"
            "2. Complete Coverage: Ensure all core sections from the material are represented in the progression.\n"
            "3. Source Reference Attribution: For each node, include `source_file_name` (exact filename from above), `matched_section_titles` (matching the section/slide headings), and page/slide numbers.\n"
        )

    return (
        f"You are an expert curriculum architect. Your task is to design a coherent, strictly bounded, "
        f"and pedagogically sound learning progression (DAG) for the topic: \"{topic}\".\n\n"
        f"Target Learner Profile:\n"
        f"- Academic background and age: {profile.academic_status_and_age}\n"
        f"- Learning habits: {profile.learning_habits}\n"
        f"- Relevant personal interests and analogies: {interests}\n"
        f"- Strict Total Time Budget: {budget_str}\n"
        f"{manifest_context}\n"
        f"{doc_instructions}\n"
        "UNIVERSAL CURRICULUM ARCHITECTURE PRINCIPLES (Apply to ALL subjects):\n"
        "1. FIRST-PRINCIPLES & FOUNDATIONAL PRIMITIVES FIRST: Build strictly bottom-up. "
        "The curriculum must start with the core foundational building blocks, primary syntax/axioms, "
        "and basic operational mechanisms of the topic before introducing complex composites or applications.\n"
        "2. ZERO SCOPE DRIFT: Strictly constrain the scope to what is necessary to understand the primary topic. "
        "Do NOT introduce advanced secondary specializations, separate high-level domain applications, or adjacent "
        "fields unless explicitly requested in the topic statement. Teach the core subject itself thoroughly first.\n"
        "3. RIGOROUS PREREQUISITE PROGRESSION: Every concept must be an atomic, focused concept (short specific title, "
        "not a vague chapter heading). The first concept(s) must have an empty prerequisite_titles list. "
        "Subsequent concepts must explicitly list the exact prerequisite titles from your own response that must be understood first. "
        "Prerequisite cycles are strictly forbidden.\n"
        "4. TIME-BUDGET CALIBRATION: The estimated_minutes for each node must be realistic for a focused mini-lesson. "
        "The total duration across the critical path must fit within the student's stated budget.\n"
        "5. STRICT ACADEMIC LEVEL & EDUCATIONAL CALIBRATION (CRITICAL FOR ALL AUDIENCES FROM SCHOOL TO PHD):\n"
        "You MUST calibrate the conceptual ceiling and pedagogical scope strictly to the student's stated academic background and age:\n"
        "- If the student is a school student (e.g., middle school, 9th/10th standard, high school): Confine the topics strictly to standard secondary school curriculum frameworks for this topic. Never pull in university-level or college-level machinery (for example, for secondary-school linear equations, teach coordinate graphing, algebraic substitution, and elimination; do NOT introduce matrices, determinants, matrix equations, vector spaces, or college-level linear algebra).\n"
        "- If the student is an undergraduate, graduate, or PhD researcher: Scale the theoretical depth, formal mathematical rigor, proofs, and advanced research frameworks to match their academic maturity.\n"
        "- Avoid both pedagogical overshoot (overly advanced topics for school students) and pedagogical undershoot (trivializing topics for advanced university/PhD students).\n"
        "6. ZERO REDUNDANCY ACROSS CHAPTERS: Each chapter must focus on a distinct, non-overlapping skill or concept. "
        "Do not create repetitive chapters that re-explain concepts established in prior chapters.\n\n"
        "Provide a list of atomic concepts with title, realistic estimated_minutes, prerequisite_titles, and document source references if notes were provided."
    )


def _build_remediation_prompt(failed_node: CourseNode) -> str:
    return (
        f"A student has failed their assessment on \"{failed_node.title}\" twice. "
        "Identify the single most likely missing prerequisite concept that, if taught first, "
        "would address the most common root-cause misunderstanding blocking mastery of "
        f"\"{failed_node.title}\". Respond with a short, specific title and a realistic "
        "estimated_minutes to teach it in one focused mini-lesson."
    )


def _build_scope_assessment_prompt(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> str:
    budget_str = "Unlimited / Comprehensive" if is_infinite_budget else f"{time_budget_minutes} minutes"
    manifest_context = _format_manifest_for_prompt(document_manifest) if document_manifest else ""

    topic_instruction = ""
    if document_manifest and document_manifest.files:
        topic_instruction = (
            "STUDY MATERIAL MISMATCH & TOPIC INFERENCE ANALYSIS (CRITICAL):\n"
            "The student has uploaded study materials (notes, slides, documents).\n"
            f"Entered Topic by Student: \"{topic}\"\n\n"
            "1. INFER MATERIAL TOPIC: Analyze the uploaded files, titles, and section excerpts above to determine the true primary subject/domain of the uploaded notes.\n"
            "   Write this concise subject in `material_topic`.\n"
            "2. TOPIC BLANK / UNENTERED:\n"
            "   If the student entered an empty or blank topic (or 'auto'/'infer'), set `inferred_topic` to the synthesized subject of the uploaded material.\n"
            "   Set `is_mismatch = False`.\n"
            "3. TOPIC CONFLICT / MISMATCH DETECTION:\n"
            "   If the student entered a topic (e.g., 'C++') but the uploaded material is on a completely different or unrelated subject (e.g., 'Digital Logic Design', 'Cellular Biology', 'Microprocessors'):\n"
            "   - You MUST identify this contradiction!\n"
            "   - Set `is_mismatch = True`\n"
            "   - Set `needs_clarification = True`\n"
            "   - In `mismatch_explanation`, politely explain the exact contradiction (e.g., 'You requested C++, but your uploaded notes focus on Digital Logic Design and Microprocessor architecture.').\n"
            "   - In `mismatch_options`, provide 3 clear choices:\n"
            "     1) \"Study [material_topic] using uploaded notes\"\n"
            "     2) \"Study [topic] without uploaded notes (use general web curriculum)\"\n"
            "     3) \"Cancel and re-upload the correct notes for [topic]\"\n"
            "   - Leave `questions` empty or place this mismatch question there.\n"
            "4. TOPIC MATCHES MATERIAL:\n"
            "   If the entered topic genuinely aligns with the uploaded notes (e.g. 'C++' and slides on C++ classes/templates, or 'Linear Equations' and algebra notes):\n"
            "   - Set `is_mismatch = False`\n"
            "   - Evaluate whether the topic or material is broad enough to need learning track options as described below.\n\n"
        )

    return (
        "You are an expert educational advisor evaluating whether a student's learning request is clear and focused "
        "or overly broad/ambiguous for an interactive micro-curriculum.\n\n"
        f"Proposed Topic: \"{topic}\"\n"
        f"Learner Academic Background: {profile.academic_status_and_age}\n"
        f"Time Budget: {budget_str}\n"
        f"{manifest_context}\n"
        f"{topic_instruction}"
        "UNIVERSAL SCOPE EVALUATION RULES:\n"
        "1. SPECIFIC / WELL-BOUNDED TOPICS:\n"
        "If the topic already specifies a clear, manageable sub-domain, specific chapter, or concrete goal "
        "(e.g., 'Quadratic equations by factoring', 'Basic loops and conditional statements in C', 'Newton's laws of motion'), "
        "set needs_clarification = False and leave questions empty.\n\n"
        "2. BROAD / AMBIGUOUS / MULTI-FACETED TOPICS:\n"
        "If the topic is broad (e.g., 'C language', 'Calculus', 'Biology', 'Machine Learning', 'Data Structures and Algorithms', 'Economics') "
        "or represents an entire multi-unit academic syllabus (e.g. 'Database Management Systems' with multiple units/chapters), "
        "set needs_clarification = True.\n"
        "Formulate a concise clarification_question (e.g. 'Which syllabus modules or units would you like to prioritize?').\n"
        "In focus_options, provide the distinct units or learning tracks extracted from the syllabus or topic (e.g. ['Unit 1: Introduction...', 'Unit 2: Database Design...', ...]).\n"
        "Provide as many distinct options as the topic's breadth warrants (e.g. 3 to 10 concrete learning tracks/units). "
        "The student will be able to select MULTIPLE options to combine tracks. "
        "Ensure options are distinct, self-contained, and informative.\n\n"
        "FIELD FORMATTING RULES:\n"
        "- If is_mismatch is False, set mismatch_explanation to \"\", material_topic to \"\", and mismatch_options to []. Do NOT output null.\n"
        "Return needs_clarification, reasoning, clarification_question, focus_options, is_mismatch, material_topic, mismatch_explanation, mismatch_options, and inferred_topic."
    )


async def assess_topic_scope(
    topic: str,
    profile: UserProfile,
    time_budget_minutes: int,
    is_infinite_budget: bool = False,
    document_manifest: Optional[DocumentManifest] = None,
) -> ScopeAssessmentResponse:
    """
    Evaluates topic ambiguity, checks for conflicts between entered topic and uploaded materials,
    or infers the topic from uploaded notes if left blank.
    Runs pre-flight before generating the full course DAG.
    """
    from app.core.llm_gateway import execute_structured_call

    llm_res = await execute_structured_call(
        agent_name="agent_syllabus",
        prompt=_build_scope_assessment_prompt(
            topic,
            profile,
            time_budget_minutes,
            is_infinite_budget=is_infinite_budget,
            document_manifest=document_manifest,
        ),
        response_schema=_LLMScopeAssessment,
        temperature=0.2,
    )

    if llm_res.is_mismatch:
        mismatch_details = TopicMismatchResult(
            is_mismatch=True,
            user_topic=topic,
            material_topic=llm_res.material_topic,
            explanation=llm_res.mismatch_explanation,
            suggested_options=llm_res.mismatch_options,
        )
        mismatch_question = ScopeAssessmentQuestion(
            question_id="topic_mismatch_clarification",
            question_text=(
                f"Topic Conflict Detected: You entered '{topic}', but your uploaded notes appear to be about "
                f"'{llm_res.material_topic or 'a different subject'}'. How would you like to proceed?"
            ),
            options=llm_res.mismatch_options or [
                f"Study {llm_res.material_topic} (using uploaded notes)",
                f"Study {topic} (ignore uploaded notes)",
                f"Upload different study notes for {topic}",
            ],
            is_multi_select=False,
        )
        return ScopeAssessmentResponse(
            needs_clarification=True,
            reasoning=llm_res.mismatch_explanation,
            questions=[mismatch_question],
            is_mismatch=True,
            mismatch_details=mismatch_details,
            inferred_topic=llm_res.inferred_topic or None,
        )

    questions: list[ScopeAssessmentQuestion] = []
    if llm_res.needs_clarification:
        opts = [o.strip() for o in llm_res.focus_options if o and o.strip()]
        if not opts:
            opts = ["Core Fundamentals and Theoretical Foundations", "Comprehensive Domain Coverage"]
        q_text = llm_res.clarification_question or "Which syllabus modules or units would you like to prioritize?"
        questions.append(
            ScopeAssessmentQuestion(
                question_id="scope_focus",
                question_text=q_text,
                options=opts,
                is_multi_select=True,
            )
        )

    return ScopeAssessmentResponse(
        needs_clarification=llm_res.needs_clarification,
        reasoning=llm_res.reasoning,
        questions=questions,
        is_mismatch=False,
        mismatch_details=None,
        inferred_topic=llm_res.inferred_topic or None,
    )

    questions = [
        ScopeAssessmentQuestion(
            question_id=q.question_id,
            question_text=q.question_text,
            options=q.options,
            is_multi_select=True,
        )
        for q in llm_res.questions
    ]

    return ScopeAssessmentResponse(
        needs_clarification=llm_res.needs_clarification,
        reasoning=llm_res.reasoning,
        questions=questions,
        is_mismatch=False,
        mismatch_details=None,
        inferred_topic=llm_res.inferred_topic or None,
    )

