"""
backend/app/core/pce_calculator.py

Prerequisite Coverage Entropy (PCE) engine — one of the two "Novel Research Metrics"
called out in the blueprint (Section 2). Runs once per freshly-generated CourseGraph,
before the graph is handed off to Agent 2 for resource hunting.

Implementation note: entropy is computed from a lightweight, dependency-free lexical
signal (tokenized-title Jaccard distance blended with a normalized Shannon entropy of
the merged token distribution) rather than an embedding-model call. This keeps the PCE
pass synchronous, free of network/API dependencies, and deterministic — which matters
because it runs on every syllabus generation, in the hot path between Agent 1's raw
decomposition and Agent 2's resource hunt. If a semantic-embedding-based distance is
substituted later, only `_entropy` needs to change; `compute_pce_for_graph` and
`inject_bridge_nodes` are agnostic to how the score is derived.
"""

import math
import re
from collections import Counter
from uuid import UUID

from app.schemas.course_schemas import CourseGraph, CourseNode, PCEScore

PCE_BRIDGE_THRESHOLD = 0.65  # Tune empirically; higher = fewer bridge nodes injected

# Fixed pacing budget for an auto-injected bridge node. Deliberately short — a bridge
# node exists to close a conceptual gap, not to teach a full topic in its own right.
_BRIDGE_ESTIMATED_MINUTES = 10

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "of", "to", "in", "on", "for", "and", "or", "with",
        "is", "are", "vs", "versus", "by", "from", "at", "as", "its", "it",
        "this", "that", "using", "use", "part", "intro", "introduction",
    }
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")


def _tokenize(text: str) -> Counter[str]:
    """
    Lowercases, strips punctuation, and drops stopwords from a node title.
    Returns a Counter rather than a set so repeated terms (e.g. "Linear Linear
    Regression" — unlikely but not impossible from an LLM) still weight correctly
    in the Shannon entropy calculation below.
    """
    tokens = [tok.lower() for tok in _TOKEN_RE.findall(text) if tok.lower() not in _STOPWORDS]
    return Counter(tokens)


def _jaccard_distance(a: Counter, b: Counter) -> float:
    """
    1 - Jaccard similarity over the two tokens' vocabularies (set membership, not
    frequency). 0.0 = identical vocabulary, 1.0 = no shared terms at all.
    """
    a_vocab, b_vocab = set(a), set(b)
    union = a_vocab | b_vocab
    if not union:
        # Both titles tokenized to nothing (e.g. pure symbols) — no signal either way.
        return 0.0
    intersection = a_vocab & b_vocab
    return 1.0 - (len(intersection) / len(union))


def _normalized_shannon_entropy(a: Counter, b: Counter) -> float:
    """
    Shannon entropy of the merged token distribution across both titles, normalized
    to [0, 1] by the maximum possible entropy for that many distinct tokens. High
    normalized entropy means the merged vocabulary is "spread out" (little repeated,
    shared structure) rather than dominated by a few common terms — a secondary
    signal that two titles don't share much conceptual scaffolding.
    """
    merged = a + b
    total = sum(merged.values())
    distinct = len(merged)
    if total == 0 or distinct <= 1:
        return 0.0

    entropy = 0.0
    for count in merged.values():
        p = count / total
        entropy -= p * math.log2(p)

    max_entropy = math.log2(distinct)
    return entropy / max_entropy if max_entropy > 0 else 0.0


def _entropy(from_node: CourseNode, to_node: CourseNode) -> float:
    """
    Core PCE math. Blends two lexical signals computed from the node titles:
      - Jaccard distance (70% weight): the dominant signal — how much vocabulary
        the two concepts share at all.
      - Normalized Shannon entropy of the merged distribution (30% weight): softens
        the score for title pairs that are lexically disjoint but still short/simple
        (e.g. two single-word titles share nothing but shouldn't score as high a gap
        as two long, structurally unrelated titles).

    Returns a value in [0.0, 1.0], where higher means a larger conceptual gap.
    """
    from_tokens = _tokenize(from_node.title)
    to_tokens = _tokenize(to_node.title)

    lexical_distance = _jaccard_distance(from_tokens, to_tokens)
    spread_entropy = _normalized_shannon_entropy(from_tokens, to_tokens)

    score = (0.7 * lexical_distance) + (0.3 * spread_entropy)
    return max(0.0, min(1.0, score))


def compute_pce_for_graph(graph: CourseGraph) -> list[PCEScore]:
    """
    Computes PCE(u -> v) for every directed prerequisite edge in the graph.

    Inputs:  graph (read-only pass).
    Outputs: list[PCEScore], one per edge, each flagging bridge_required when the
             entropy exceeds PCE_BRIDGE_THRESHOLD.
    """
    node_by_id: dict[UUID, CourseNode] = {node.node_id: node for node in graph.nodes}
    scores: list[PCEScore] = []

    for node in graph.nodes:
        for prereq_id in node.prerequisite_ids:
            prereq_node = node_by_id.get(prereq_id)
            if prereq_node is None:
                # Dangling reference (e.g. CPM pruning already removed the
                # prerequisite) — nothing to score, nothing to bridge.
                continue

            entropy_score = _entropy(prereq_node, node)
            scores.append(
                PCEScore(
                    from_node_id=prereq_node.node_id,
                    to_node_id=node.node_id,
                    entropy_score=entropy_score,
                    bridge_required=entropy_score > PCE_BRIDGE_THRESHOLD,
                )
            )

    return scores


def inject_bridge_nodes(graph: CourseGraph, scores: list[PCEScore]) -> CourseGraph:
    """
    For every PCEScore with bridge_required=True, splices a new is_bridge_node=True
    CourseNode between the two flagged nodes and rewires prerequisite_ids.

    Inputs:  graph, scores (from compute_pce_for_graph).
    Outputs: the mutated graph, and back-fills score.injected_bridge_node_id on each
             score whose edge actually got a bridge spliced in.
    """
    node_by_id: dict[UUID, CourseNode] = {node.node_id: node for node in graph.nodes}

    for score in scores:
        if not score.bridge_required:
            continue

        from_node = node_by_id.get(score.from_node_id)
        to_node = node_by_id.get(score.to_node_id)
        if from_node is None or to_node is None:
            # One side of the edge no longer exists in the graph — skip rather
            # than raise, since scores are computed as a separate pass and the
            # graph could in principle have been pruned in between.
            continue

        bridge_node = CourseNode(
            title=f"Bridging Concept: {from_node.title} \u2192 {to_node.title}",
            prerequisite_ids=[from_node.node_id],
            estimated_minutes=_BRIDGE_ESTIMATED_MINUTES,
            is_bridge_node=True,
        )

        # Rewire: to_node depended on from_node directly; now it depends on the
        # bridge, and the bridge itself depends on from_node.
        to_node.prerequisite_ids = [
            bridge_node.node_id if pid == from_node.node_id else pid
            for pid in to_node.prerequisite_ids
        ]

        graph.nodes.append(bridge_node)
        node_by_id[bridge_node.node_id] = bridge_node
        score.injected_bridge_node_id = bridge_node.node_id

    return graph
