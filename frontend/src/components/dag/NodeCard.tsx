// ====================================================================================
// frontend/src/components/dag/NodeCard.tsx
// ====================================================================================

/**
 * frontend/src/components/dag/NodeCard.tsx
 *
 * Presentational card for one CourseNode. Color/icon driven entirely by
 * node.status — no business logic lives here, only rendering. Sized to exactly
 * NODE_WIDTH x NODE_HEIGHT (exported) so DagCanvas.tsx's dagre layout, which
 * must know each node's dimensions BEFORE it can compute positions, stays in
 * sync with what actually renders — if this component's size changes, update
 * the exported constants here and DagCanvas will pick it up automatically.
 */

import type { CourseNode } from "@/types";

export const NODE_WIDTH = 200;
export const NODE_HEIGHT = 72;

interface NodeCardProps {
  node: CourseNode;
  isActive: boolean;
  onSelect: () => void;
}

const STATUS_LABELS: Record<CourseNode["status"], string> = {
  locked: "Locked",
  unlocked: "Ready",
  in_progress: "Generating…",
  assessment: "Quiz",
  completed: "Completed",
  remediation: "Needs Review",
  human_review: "Paused — Instructor Review",
};

/** Tailwind class groups per status: [border, background, text, dot]. Kept as a
 * single lookup so adding a new NodeStatus value later only means editing this
 * one object plus the union type in types/index.ts. */
const STATUS_STYLES: Record<CourseNode["status"], { border: string; bg: string; text: string; dot: string }> = {
  locked: { border: "border-gray-300", bg: "bg-gray-100", text: "text-gray-400", dot: "bg-gray-300" },
  unlocked: { border: "border-blue-400", bg: "bg-blue-50", text: "text-blue-900", dot: "bg-blue-500" },
  in_progress: { border: "border-amber-400", bg: "bg-amber-50", text: "text-amber-900", dot: "bg-amber-500" },
  assessment: { border: "border-purple-400", bg: "bg-purple-50", text: "text-purple-900", dot: "bg-purple-500" },
  completed: { border: "border-green-500", bg: "bg-green-50", text: "text-green-900", dot: "bg-green-500" },
  remediation: { border: "border-orange-400", bg: "bg-orange-50", text: "text-orange-900", dot: "bg-orange-500" },
  human_review: { border: "border-red-400", bg: "bg-red-50", text: "text-red-900", dot: "bg-red-500" },
};

export default function NodeCard({ node, isActive, onSelect }: NodeCardProps) {
  const isClickable = node.status !== "locked";
  const styles = STATUS_STYLES[node.status];

  return (
    <button
      type="button"
      disabled={!isClickable}
      onClick={onSelect}
      aria-current={isActive ? "true" : undefined}
      style={{ width: NODE_WIDTH, height: NODE_HEIGHT }}
      className={[
        "flex flex-col justify-center gap-1 rounded-lg border-2 px-3 py-2 text-left shadow-sm transition-shadow",
        styles.border,
        styles.bg,
        isClickable ? "cursor-pointer hover:shadow-md" : "cursor-not-allowed opacity-70",
        isActive ? "ring-2 ring-offset-2 ring-blue-500" : "",
      ].join(" ")}
    >
      <div className="flex items-center gap-1.5">
        <span className={`h-2 w-2 shrink-0 rounded-full ${styles.dot}`} aria-hidden="true" />
        <span className={`truncate text-sm font-semibold ${styles.text}`} title={node.title}>
          {node.title}
        </span>
      </div>

      <div className="flex items-center justify-between gap-1">
        <span className={`text-xs ${styles.text} opacity-80`}>{STATUS_LABELS[node.status]}</span>
        {node.is_bridge_node && (
          <span className="rounded bg-white/70 px-1.5 py-0.5 text-[10px] font-medium text-gray-500">
            Bridge
          </span>
        )}
      </div>
    </button>
  );
}
