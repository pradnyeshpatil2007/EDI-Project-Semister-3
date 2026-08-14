/**
 * frontend/src/components/dag/NodeCard.tsx
 *
 * Presentational card for one CourseNode. Color/icon driven entirely by
 * node.status — no business logic lives here, only rendering.
 */

import type { CourseNode } from "@/types";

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

export default function NodeCard({ node, isActive, onSelect }: NodeCardProps) {
  const isClickable = node.status !== "locked";

  // TODO: render a card with node.title, STATUS_LABELS[node.status], a bridge-node
  //       indicator if node.is_bridge_node, disabled/greyed styling if !isClickable
  return (
    <button disabled={!isClickable} onClick={onSelect} aria-current={isActive}>
      {/* TODO */}
    </button>
  );
}