// ====================================================================================
// frontend/src/components/dag/DagCanvas.tsx
// ====================================================================================

/**
 * frontend/src/components/dag/DagCanvas.tsx
 *
 * Graphify-style interactive DAG workspace:
 * - Freeform click-and-drag pan across the canvas
 * - Non-passive native wheel listener: ONLY the graph zooms, NOT the whole screen!
 * - Vibrant dual-layer solid SVG lines connecting nodes (no invisible gradients)
 * - Directional arrow markers showing prerequisite progression
 * - Responsive fit inside the collapsible 25% sidebar
 */

"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dagre from "dagre";
import type { CourseGraph, CourseNode } from "@/types";
import NodeCard, { NODE_HEIGHT, NODE_WIDTH } from "./NodeCard";

interface DagCanvasProps {
  graph: CourseGraph;
  activeNodeId: string | null;
  onNodeSelect: (nodeId: string) => void;
}

const HORIZONTAL_SPACING = 60; // dagre nodesep
const VERTICAL_SPACING = 90; // dagre ranksep
const CANVAS_PADDING = 48;

interface LaidOutNode {
  node: CourseNode;
  x: number; // top-left
  y: number;
}

interface LaidOutEdge {
  id: string;
  sourceId: string;
  targetId: string;
  path: string;
  isCompleted: boolean;
}

interface DagLayout {
  nodes: LaidOutNode[];
  edges: LaidOutEdge[];
  width: number;
  height: number;
  nodesById: Map<string, LaidOutNode>;
}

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

  const rawNodesById = new Map(graph.nodes.map((n) => [n.node_id, n]));

  const laidOutNodes: LaidOutNode[] = g.nodes().map((id) => {
    const pos = g.node(id);
    return {
      node: rawNodesById.get(id)!,
      x: pos.x - NODE_WIDTH / 2,
      y: pos.y - NODE_HEIGHT / 2,
    };
  });

  const nodesById = new Map(laidOutNodes.map((n) => [n.node.node_id, n]));

  // Build smooth cubic Bezier paths between connected nodes
  const laidOutEdges: LaidOutEdge[] = g.edges().map((edge) => {
    const src = nodesById.get(edge.v);
    const tgt = nodesById.get(edge.w);

    if (src && tgt) {
      const startX = src.x + NODE_WIDTH / 2;
      const startY = src.y + NODE_HEIGHT;
      const endX = tgt.x + NODE_WIDTH / 2;
      const endY = tgt.y;

      const dy = Math.max(10, endY - startY);
      const c1y = startY + dy * 0.45;
      const c2y = endY - dy * 0.45;

      const path = `M ${startX} ${startY} C ${startX} ${c1y}, ${endX} ${c2y}, ${endX} ${endY}`;
      const isCompleted = src.node.status === "completed" && tgt.node.status === "completed";

      return {
        id: `${edge.v}->${edge.w}`,
        sourceId: edge.v,
        targetId: edge.w,
        path,
        isCompleted,
      };
    }

    return {
      id: `${edge.v}->${edge.w}`,
      sourceId: edge.v,
      targetId: edge.w,
      path: "",
      isCompleted: false,
    };
  });

  const graphDims = g.graph();
  return {
    nodes: laidOutNodes,
    edges: laidOutEdges,
    width: (graphDims.width ?? 0) + CANVAS_PADDING * 2,
    height: (graphDims.height ?? 0) + CANVAS_PADDING * 2,
    nodesById,
  };
}

export default function DagCanvas({ graph, activeNodeId, onNodeSelect }: DagCanvasProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const layout = useMemo(() => computeLayout(graph), [graph]);

  // Pan & Zoom state
  const [zoom, setZoom] = useState(1.0);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const dragStartRef = useRef({ x: 0, y: 0 });
  const panStartRef = useRef({ x: 0, y: 0 });

  // Center the graph initially inside container
  const centerGraph = useCallback(() => {
    if (!containerRef.current) return;
    const containerWidth = containerRef.current.clientWidth;
    const containerHeight = containerRef.current.clientHeight;

    const scaleX = (containerWidth - 40) / Math.max(layout.width, 1);
    const scaleY = (containerHeight - 40) / Math.max(layout.height, 1);
    const fitScale = Math.min(1.0, Math.max(0.55, Math.min(scaleX, scaleY)));

    const initialX = Math.round((containerWidth - layout.width * fitScale) / 2);
    const initialY = Math.round(Math.max(20, (containerHeight - layout.height * fitScale) / 2));

    setZoom(fitScale);
    setPan({ x: initialX, y: initialY });
  }, [layout.width, layout.height]);

  useEffect(() => {
    centerGraph();
  }, [centerGraph]);

  // NON-PASSIVE wheel listener: ONLY the graph zooms, NOT the entire browser window!
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const handleWheelNative = (e: WheelEvent) => {
      e.preventDefault();
      e.stopPropagation();
      const zoomFactor = -e.deltaY * 0.0015;
      setZoom((prev) => Math.min(1.8, Math.max(0.45, Number((prev + zoomFactor).toFixed(2)))));
    };

    container.addEventListener("wheel", handleWheelNative, { passive: false });
    return () => {
      container.removeEventListener("wheel", handleWheelNative);
    };
  }, []);

  // Mouse Pan Handlers
  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button") || (e.target as HTMLElement).closest("[role='treeitem']")) {
      return;
    }
    setIsDragging(true);
    dragStartRef.current = { x: e.clientX, y: e.clientY };
    panStartRef.current = { x: pan.x, y: pan.y };
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isDragging) return;
    const dx = e.clientX - dragStartRef.current.x;
    const dy = e.clientY - dragStartRef.current.y;
    setPan({
      x: panStartRef.current.x + dx,
      y: panStartRef.current.y + dy,
    });
  };

  const handleMouseUp = () => {
    setIsDragging(false);
  };

  const zoomIn = () => setZoom((prev) => Math.min(1.8, Number((prev + 0.15).toFixed(2))));
  const zoomOut = () => setZoom((prev) => Math.max(0.45, Number((prev - 0.15).toFixed(2))));

  return (
    <div
      ref={containerRef}
      role="tree"
      aria-label={`Curriculum knowledge graph for ${graph.topic}`}
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={handleMouseUp}
      className={[
        "relative h-full w-full select-none overflow-hidden bg-[#070a12] transition-all",
        isDragging ? "cursor-grabbing" : "cursor-grab",
      ].join(" ")}
    >
      {/* Background Dot Grid */}
      <svg
        className="pointer-events-none absolute inset-0 h-full w-full opacity-35"
        xmlns="http://www.w3.org/2000/svg"
      >
        <defs>
          <pattern id="dag-dot-grid" width="24" height="24" patternUnits="userSpaceOnUse">
            <circle cx="2" cy="2" r="1.2" fill="#6366f1" opacity="0.3" />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill="url(#dag-dot-grid)" />
      </svg>

      {/* Floating Canvas Controls (Bottom Right) */}
      <div className="absolute bottom-3 right-3 z-20 flex items-center gap-1 rounded-xl border border-slate-800/90 bg-slate-950/85 p-1 shadow-2xl backdrop-blur-md">
        <button
          type="button"
          onClick={zoomOut}
          title="Zoom Out"
          className="flex h-6 w-6 items-center justify-center rounded-lg text-xs font-bold text-slate-400 hover:bg-slate-800 hover:text-white transition"
        >
          −
        </button>
        <span className="px-1 text-[10px] font-mono font-medium text-slate-400">
          {Math.round(zoom * 100)}%
        </span>
        <button
          type="button"
          onClick={zoomIn}
          title="Zoom In"
          className="flex h-6 w-6 items-center justify-center rounded-lg text-xs font-bold text-slate-400 hover:bg-slate-800 hover:text-white transition"
        >
          +
        </button>
        <div className="h-3.5 w-[1px] bg-slate-800 mx-0.5" />
        <button
          type="button"
          onClick={centerGraph}
          title="Center / Fit Graph to View"
          className="flex h-6 px-1.5 items-center justify-center rounded-lg text-[10px] font-semibold text-indigo-300 hover:bg-indigo-950/50 hover:text-indigo-200 transition"
        >
          Fit ⛶
        </button>
      </div>

      {/* Transformable Canvas Content */}
      <div
        className="absolute left-0 top-0 origin-top-left transition-transform duration-75 ease-out"
        style={{
          transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
          width: layout.width,
          height: layout.height,
        }}
      >
        {/* SVG Bezier Edges with Solid Glow and Visible Arrows */}
        <svg
          width={layout.width}
          height={layout.height}
          className="pointer-events-none absolute left-0 top-0 overflow-visible"
          aria-hidden="true"
        >
          <defs>
            <marker
              id="arrow-indigo"
              viewBox="0 0 10 10"
              refX="6"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path d="M 0 1 L 9 5 L 0 9 z" fill="#818cf8" />
            </marker>
            <marker
              id="arrow-emerald"
              viewBox="0 0 10 10"
              refX="6"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path d="M 0 1 L 9 5 L 0 9 z" fill="#34d399" />
            </marker>
          </defs>

          {layout.edges.map((edge) => (
            <g key={edge.id}>
              {/* Soft neon halo line */}
              <path
                d={edge.path}
                fill="none"
                stroke={edge.isCompleted ? "rgba(16, 185, 129, 0.3)" : "rgba(99, 102, 241, 0.35)"}
                strokeWidth={7}
                strokeLinecap="round"
              />
              {/* Vibrant solid core line */}
              <path
                d={edge.path}
                fill="none"
                stroke={edge.isCompleted ? "#34d399" : "#818cf8"}
                strokeWidth={2.5}
                strokeLinecap="round"
                markerEnd={edge.isCompleted ? "url(#arrow-emerald)" : "url(#arrow-indigo)"}
              />
            </g>
          ))}
        </svg>

        {/* Node Cards */}
        {layout.nodes.map(({ node, x, y }) => (
          <div
            key={node.node_id}
            className="absolute transition-transform"
            style={{ left: x, top: y }}
            role="treeitem"
          >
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