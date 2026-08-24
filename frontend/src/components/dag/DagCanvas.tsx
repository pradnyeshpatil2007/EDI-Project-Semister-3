// ====================================================================================
// frontend/src/components/dag/DagCanvas.tsx
// ====================================================================================

/**
 * frontend/src/components/dag/DagCanvas.tsx
 *
 * Visual DAG tree. Computes a top-to-bottom layout via dagre from
 * CourseGraph.nodes' prerequisite_ids edges, renders edges as an SVG overlay,
 * and positions one NodeCard per node absolutely on top of it.
 *
 * LAYOUT APPROACH: dagre operates on plain graph data (node ids + dimensions,
 * edge pairs) and returns x/y coordinates — it doesn't render anything itself.
 * This component runs dagre.layout() once per graph change (memoized), then
 * renders two overlapping layers at those coordinates: an absolutely-positioned
 * <svg> for edge lines (paths), and absolutely-positioned <div>-wrapped
 * NodeCards for the nodes themselves. This "SVG lines + HTML nodes" split
 * (rather than everything-in-SVG via <foreignObject>) is deliberate — it lets
 * NodeCard stay an ordinary React/Tailwind component with normal button
 * semantics and hover states, which foreignObject support for is inconsistent
 * enough across browsers to avoid for an interactive control.
 *
 * NEW DEPENDENCY: @types/dagre is not yet in package.json's devDependencies
 * (only the runtime `dagre` package is) — see the flagged note at the end of
 * this response.
 */

"use client";

import { useMemo } from "react";
import dagre from "dagre";
import type { CourseGraph, CourseNode } from "@/types";
import NodeCard, { NODE_HEIGHT, NODE_WIDTH } from "./NodeCard";

interface DagCanvasProps {
  graph: CourseGraph;
  activeNodeId: string | null;
  onNodeSelect: (nodeId: string) => void;
}

const HORIZONTAL_SPACING = 60; // dagre nodesep — gap between nodes on the same rank
const VERTICAL_SPACING = 80; // dagre ranksep — gap between prerequisite tiers
const CANVAS_PADDING = 24;

interface LaidOutNode {
  node: CourseNode;
  x: number; // top-left, in canvas coordinates
  y: number;
}

interface LaidOutEdge {
  id: string;
  path: string; // SVG path `d` attribute
}

interface DagLayout {
  nodes: LaidOutNode[];
  edges: LaidOutEdge[];
  width: number;
  height: number;
}

/**
 * Runs dagre's layered (Sugiyama-style) layout algorithm over the graph's
 * prerequisite edges. Dangling prerequisite_ids (referencing a node_id not
 * present in graph.nodes — shouldn't happen given course_schemas.py's own
 * validation, but defensive since this reads the graph as delivered over HTTP,
 * not a value this component constructed itself) are silently skipped rather
 * than crashing dagre.
 */
function computeLayout(graph: CourseGraph): DagLayout {
  const g = new dagre.graphlib.Graph();
  g.setGraph({
    rankdir: "TB",
    nodesep: HORIZONTAL_SPACING,
    ranksep: VERTICAL_SPACING,
    marginx: CANVAS_PADDING,
    marginy: CANVAS_PADDING,
  });
  g.setDefaultEdgeLabel(() => ({}));

  const nodeIds = new Set(graph.nodes.map((n) => n.node_id));

  for (const node of graph.nodes) {
    g.setNode(node.node_id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }

  for (const node of graph.nodes) {
    for (const prereqId of node.prerequisite_ids) {
      if (nodeIds.has(prereqId)) {
        g.setEdge(prereqId, node.node_id);
      }
    }
  }

  dagre.layout(g);

  const nodesById = new Map(graph.nodes.map((n) => [n.node_id, n]));

  const laidOutNodes: LaidOutNode[] = g.nodes().map((id) => {
    const pos = g.node(id);
    return {
      node: nodesById.get(id)!,
      x: pos.x - NODE_WIDTH / 2,
      y: pos.y - NODE_HEIGHT / 2,
    };
  });

  const laidOutEdges: LaidOutEdge[] = g.edges().map((edge) => {
    const edgeData = g.edge(edge);
    const points = edgeData.points as { x: number; y: number }[];
    const path = points
      .map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`)
      .join(" ");
    return { id: `${edge.v}->${edge.w}`, path };
  });

  const graphDims = g.graph();
  return {
    nodes: laidOutNodes,
    edges: laidOutEdges,
    width: (graphDims.width ?? 0) + CANVAS_PADDING * 2,
    height: (graphDims.height ?? 0) + CANVAS_PADDING * 2,
  };
}

export default function DagCanvas({ graph, activeNodeId, onNodeSelect }: DagCanvasProps) {
  const layout = useMemo(() => computeLayout(graph), [graph]);

  return (
    <div
      role="tree"
      aria-label={`Prerequisite graph for ${graph.topic}`}
      className="relative overflow-auto rounded-lg border border-gray-200 bg-white"
      style={{ maxHeight: 600 }}
    >
      <div className="relative" style={{ width: layout.width, height: layout.height }}>
        <svg
          width={layout.width}
          height={layout.height}
          className="pointer-events-none absolute left-0 top-0"
          aria-hidden="true"
        >
          {layout.edges.map((edge) => (
            <path
              key={edge.id}
              d={edge.path}
              fill="none"
              stroke="#cbd5e1" // Tailwind slate-300 — deliberately neutral; edge
              // color doesn't encode COMPLETED/LOCKED status, since that's
              // already carried by the two nodes it connects.
              strokeWidth={2}
            />
          ))}
        </svg>

        {layout.nodes.map(({ node, x, y }) => (
          <div key={node.node_id} className="absolute" style={{ left: x, top: y }} role="treeitem">
            <NodeCard
              node={node}
              isActive={node.node_id === activeNodeId}
              onSelect={() => onNodeSelect(node.node_id)}
            />
          </div>
        ))}
      </div>
    </div>
  );
}