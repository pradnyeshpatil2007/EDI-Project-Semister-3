/**
 * frontend/src/components/dag/DagCanvas.tsx
 *
 * Visual DAG tree. Computes a layout from CourseGraph.nodes' prerequisite_ids
 * edges and renders one NodeCard per node. Newly-unlocked nodes (per Step 4.8)
 * should animate — that signal will come from a websocket/SSE push once wired up
 * server-side (not yet templated in routes_course.py).
 */

import type { CourseGraph } from "@/types";
import NodeCard from "./NodeCard";

interface DagCanvasProps {
  graph: CourseGraph;
  activeNodeId: string | null;
  onNodeSelect: (nodeId: string) => void;
}

export default function DagCanvas({ graph, activeNodeId, onNodeSelect }: DagCanvasProps) {
  // TODO: compute a DAG layout (e.g. dagre.js) from graph.nodes + prerequisite_ids
  // TODO: render edges as SVG lines/paths between computed node positions
  // TODO: render one <NodeCard> per node at its computed position
  return (
    <div role="tree" aria-label={`Prerequisite graph for ${graph.topic}`}>
      {graph.nodes.map((node) => (
        <NodeCard
          key={node.node_id}
          node={node}
          isActive={node.node_id === activeNodeId}
          onSelect={() => onNodeSelect(node.node_id)}
        />
      ))}
    </div>
  );
}