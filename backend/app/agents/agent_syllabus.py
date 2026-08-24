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
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.schemas.course_schemas import CourseGraph, CourseNode, UserProfile

logger = logging.getLogger(__name__)

# Hard ceiling on how many atomic nodes Agent 1 will ever propose for one course,
# independent of CPM pruning. Protects against a runaway/malformed LLM response
# producing an unreasonably large DAG before pruning even has a chance to run.
MAX_RAW_NODES = 40


# ----------------------------------------------------------------------------------
# LLM-facing schema (internal only — never exposed outside this module)
# ----------------------------------------------------------------------------------

class _LLMSyllabusNode(BaseModel):
    """One atomic concept as proposed by the LLM, before UUID resolution."""
    title: str = Field(..., description="Atomic concept title, e.g. 'Discriminant Formula'")
    estimated_minutes: int = Field(..., gt=0, le=120)
    prerequisite_titles: list[str] = Field(
        default_factory=list,
        description="Titles of other nodes in this same response that must come first",
    )


class _LLMSyllabusResponse(BaseModel):
    """Top-level structured-output contract for Agent 1's decomposition call."""
    nodes: list[_LLMSyllabusNode] = Field(..., min_length=1, max_length=MAX_RAW_NODES)


class _LLMRemediationNode(BaseModel):
    """Minimal structured-output contract for a single authored remediation node."""
    title: str = Field(..., description="Title of the prerequisite gap-filling concept")
    estimated_minutes: int = Field(..., gt=0, le=60)


# ----------------------------------------------------------------------------------
# Public entrypoints
# ----------------------------------------------------------------------------------

async def generate_syllabus(topic: str, profile: UserProfile, time_budget_minutes: int) -> CourseGraph:
    """
    Full Step 4.2 pipeline: LLM decomposition -> CPM pruning -> PCE bridging.

    Inputs:  topic, profile (for grade-level/pacing calibration), time_budget_minutes.
    Outputs: a CourseGraph ready to be handed to agent_hunter.py (Agent 2).
    """
    # Imported here (rather than module-level) to avoid importing pce_calculator's
    # transitive dependencies before generate_syllabus is actually invoked, and to
    # keep the import graph symmetrical with how workflow.py already imports both
    # agent_syllabus and app.core.pce_calculator independently.
    from app.core.pce_calculator import compute_pce_for_graph, inject_bridge_nodes

    raw_graph = await _decompose_topic(topic, profile, time_budget_minutes)
    pruned_graph = _apply_cpm_pruning(raw_graph, time_budget_minutes)

    scores = compute_pce_for_graph(pruned_graph)
    final_graph = inject_bridge_nodes(pruned_graph, scores)
    return final_graph


async def _decompose_topic(topic: str, profile: UserProfile, time_budget_minutes: int) -> CourseGraph:
    """LLM call: topic string -> raw list[CourseNode] with prerequisite_ids wired."""
    llm_response = await _call_gemini_structured(
        prompt=_build_decomposition_prompt(topic, profile, time_budget_minutes),
        response_schema=_LLMSyllabusResponse,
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
        # Only resolve prerequisite titles that actually exist in this same
        # response — a hallucinated or out-of-batch reference is dropped rather
        # than raising, since a missing prerequisite edge is recoverable (the PCE
        # engine may still bridge the gap) whereas failing the whole generation
        # over one bad reference is not a good tradeoff.
        resolved_prereqs = [
            title_to_id[title.strip()]
            for title in llm_node.prerequisite_titles
            if title.strip() in title_to_id and title.strip() != llm_node.title.strip()
        ]
        course_nodes.append(
            CourseNode(
                node_id=title_to_id[llm_node.title.strip()],
                title=llm_node.title.strip(),
                prerequisite_ids=resolved_prereqs,
                estimated_minutes=llm_node.estimated_minutes,
            )
        )

    graph = CourseGraph(
        topic=topic,
        grade_level=profile.academic_status_and_age,
        time_budget_minutes=time_budget_minutes,
        nodes=course_nodes,
    )
    _drop_cyclic_edges(graph)
    return graph


def _apply_cpm_pruning(graph: CourseGraph, time_budget_minutes: int) -> CourseGraph:
    """
    Critical Path Method pruning: computes the longest weighted path (by
    estimated_minutes) through the DAG, and if it exceeds time_budget_minutes,
    repeatedly removes optional enrichment leaf nodes (is_bridge_node=False, no
    downstream dependents, not on the current critical path) until the graph fits
    the Minimal Viable Learning Path. If no purely optional leaves remain but the
    critical path is still too long, falls back to trimming leaves that *are* on
    the critical path (as a last resort — the course genuinely cannot fit the
    budget without shortening its essential chain).
    """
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

    Note: state_manager.py, as previously written, calls this synchronously
    (`author_remediation_node(failed_node)`, no await) from a non-async function.
    Since this function performs a real LLM call, it must be awaited — see the
    integration note at the end of this response for the required state_manager.py
    fix.
    """
    llm_node = await _call_gemini_structured(
        prompt=_build_remediation_prompt(failed_node),
        response_schema=_LLMRemediationNode,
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
    Defensive pass applied right after LLM decomposition: if the model produced a
    prerequisite cycle (rare, but structured-output constraints don't guarantee
    DAG-ness), repeatedly drop the last edge that closes a cycle until the graph
    is acyclic, rather than failing the entire syllabus generation over it.
    """
    try:
        _topological_order(graph.nodes)
        return  # already acyclic
    except ValueError:
        pass

    node_by_id = {n.node_id: n for n in graph.nodes}
    for node in graph.nodes:
        while True:
            try:
                _topological_order(graph.nodes)
                break
            except ValueError:
                if not node.prerequisite_ids:
                    break
                removed = node.prerequisite_ids.pop()
                logger.warning(
                    "Dropped cyclic prerequisite edge: %r -> %r",
                    node_by_id.get(removed, removed),
                    node.title,
                )


# ----------------------------------------------------------------------------------
# Gemini call plumbing
# ----------------------------------------------------------------------------------

def _build_decomposition_prompt(topic: str, profile: UserProfile, time_budget_minutes: int) -> str:
    interests = ", ".join(profile.interests_and_analogies) or "no specific interests provided"
    return (
        f"You are an expert curriculum designer. Break the topic \"{topic}\" down into a set "
        f"of atomic, sequential prerequisite concepts for a student described as: "
        f"{profile.academic_status_and_age}. The student's learning habits: "
        f"{profile.learning_habits}. Their interests/analogies to draw on: {interests}. "
        f"The full course must be teachable within roughly {time_budget_minutes} minutes.\n\n"
        "Each concept should be a short, specific title (not a vague chapter name), with a "
        "realistic estimated_minutes to teach it, and a list of prerequisite_titles referencing "
        "the exact titles of OTHER concepts in your own response that must be understood first. "
        "The first concept(s) a student would learn should have an empty prerequisite_titles list. "
        "Do not create prerequisite cycles."
    )


def _build_remediation_prompt(failed_node: CourseNode) -> str:
    return (
        f"A student has failed their assessment on \"{failed_node.title}\" twice. "
        "Identify the single most likely missing prerequisite concept that, if taught first, "
        "would address the most common root-cause misunderstanding blocking mastery of "
        f"\"{failed_node.title}\". Respond with a short, specific title and a realistic "
        "estimated_minutes to teach it in one focused mini-lesson."
    )


async def _call_gemini_structured(prompt: str, response_schema: type[BaseModel]) -> BaseModel:
    """
    Thin wrapper around langchain-google-genai's structured-output call. Isolated
    into its own function so every LLM call site in this module goes through one
    place for model selection, error surfacing, and (later) retry/backoff policy.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI

    settings = get_settings()
    model = ChatGoogleGenerativeAI(
        model=settings.gemini_model_name,
        google_api_key=settings.gemini_api_key,
        temperature=0.4,
    )
    structured_model = model.with_structured_output(response_schema)

    try:
        result = await structured_model.ainvoke(prompt)
    except Exception as exc:
        raise RuntimeError(f"Gemini structured-output call failed: {exc}") from exc

    if not isinstance(result, response_schema):
        # Some langchain versions return a dict under certain configurations rather
        # than the pydantic instance directly — normalize defensively.
        result = response_schema.model_validate(result)

    return result