// ====================================================================================
// frontend/src/components/dag/NodeCard.tsx
// ====================================================================================

/**
 * frontend/src/components/dag/NodeCard.tsx
 *
 * Presentational card for one CourseNode in the Graphify-style DAG.
 * Uses a sleek dark glassmorphism design with status-driven neon accents,
 * clear chapter numbering, and smooth hover interactions.
 */

import type { CourseNode } from "@/types";

export const NODE_WIDTH = 220;
export const NODE_HEIGHT = 80;

interface NodeCardProps {
  node: CourseNode;
  isActive: boolean;
  onSelect: () => void;
}

const STATUS_CONFIG: Record<
  CourseNode["status"],
  {
    border: string;
    bg: string;
    text: string;
    accent: string;
    dot: string;
    label: string;
    icon: string;
  }
> = {
  completed: {
    border: "border-emerald-500/50 hover:border-emerald-400",
    bg: "bg-emerald-950/25 hover:bg-emerald-950/35",
    text: "text-emerald-200",
    accent: "bg-emerald-500/20 text-emerald-300 border-emerald-500/30",
    dot: "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]",
    label: "Mastered",
    icon: "✓",
  },
  unlocked: {
    border: "border-indigo-500/60 hover:border-indigo-400",
    bg: "bg-indigo-950/30 hover:bg-indigo-950/45",
    text: "text-indigo-100",
    accent: "bg-indigo-500/20 text-indigo-300 border-indigo-500/30",
    dot: "bg-indigo-400 shadow-[0_0_8px_rgba(129,140,248,0.8)]",
    label: "Ready",
    icon: "⚡",
  },
  in_progress: {
    border: "border-amber-500/60 hover:border-amber-400",
    bg: "bg-amber-950/30 hover:bg-amber-950/45",
    text: "text-amber-100",
    accent: "bg-amber-500/20 text-amber-300 border-amber-500/30",
    dot: "bg-amber-400 animate-pulse shadow-[0_0_8px_rgba(251,191,36,0.8)]",
    label: "Generating…",
    icon: "⏳",
  },
  assessment: {
    border: "border-purple-500/60 hover:border-purple-400",
    bg: "bg-purple-950/30 hover:bg-purple-950/45",
    text: "text-purple-100",
    accent: "bg-purple-500/20 text-purple-300 border-purple-500/30",
    dot: "bg-purple-400 shadow-[0_0_8px_rgba(192,132,252,0.8)]",
    label: "Test Gate",
    icon: "🎯",
  },
  locked: {
    border: "border-slate-800/80 hover:border-slate-700",
    bg: "bg-slate-900/40",
    text: "text-slate-500",
    accent: "bg-slate-800/40 text-slate-500 border-slate-700/30",
    dot: "bg-slate-600",
    label: "Locked",
    icon: "🔒",
  },
  remediation: {
    border: "border-orange-500/60 hover:border-orange-400",
    bg: "bg-orange-950/30 hover:bg-orange-950/45",
    text: "text-orange-200",
    accent: "bg-orange-500/20 text-orange-300 border-orange-500/30",
    dot: "bg-orange-400 shadow-[0_0_8px_rgba(251,146,60,0.8)]",
    label: "Needs Review",
    icon: "⚠️",
  },
  human_review: {
    border: "border-rose-500/60 hover:border-rose-400",
    bg: "bg-rose-950/30 hover:bg-rose-950/45",
    text: "text-rose-200",
    accent: "bg-rose-500/20 text-rose-300 border-rose-500/30",
    dot: "bg-rose-400 shadow-[0_0_8px_rgba(244,63,94,0.8)]",
    label: "Review Paused",
    icon: "⏸",
  },
};

export default function NodeCard({ node, isActive, onSelect }: NodeCardProps) {
  const isClickable = node.status !== "locked";
  const conf = STATUS_CONFIG[node.status] || STATUS_CONFIG.locked;

  return (
    <button
      type="button"
      disabled={!isClickable}
      onClick={onSelect}
      aria-current={isActive ? "true" : undefined}
      style={{ width: NODE_WIDTH, height: NODE_HEIGHT }}
      className={[
        "relative flex flex-col justify-between rounded-xl border p-2.5 text-left backdrop-blur-md transition-all duration-200 select-none group",
        conf.border,
        conf.bg,
        isClickable
          ? "cursor-pointer hover:scale-[1.02] hover:shadow-lg shadow-black/40"
          : "cursor-not-allowed opacity-50",
        isActive
          ? "ring-2 ring-indigo-400 ring-offset-2 ring-offset-[#07090e] shadow-[0_0_20px_rgba(99,102,241,0.35)] scale-[1.02]"
          : "",
      ].join(" ")}
    >
      {/* Top Header: Dot Indicator & Title */}
      <div className="flex items-center gap-2 min-w-0">
        <span className={`h-2 w-2 shrink-0 rounded-full ${conf.dot}`} aria-hidden="true" />
        <span
          className={`truncate text-xs font-semibold ${
            isClickable ? "text-slate-100 group-hover:text-white" : "text-slate-500"
          }`}
          title={node.title}
        >
          {node.title}
        </span>
      </div>

      {/* Bottom Row: Status Tag, Time, Special Badges */}
      <div className="flex items-center justify-between gap-1 pt-1 border-t border-white/5">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className={`text-[10px] font-medium ${conf.text} flex items-center gap-1`}>
            <span>{conf.icon}</span>
            <span>{conf.label}</span>
          </span>
          {node.estimated_minutes > 0 && (
            <span className="text-[10px] text-slate-500">· {node.estimated_minutes}m</span>
          )}
        </div>

        <div className="flex items-center gap-1 shrink-0">
          {node.is_orientation && (
            <span className="rounded border border-emerald-500/30 bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-300">
              Map
            </span>
          )}
          {node.document_reference && (
            <span
              className="rounded border border-amber-500/30 bg-amber-500/15 px-1 py-0.5 text-[9px] font-semibold text-amber-300"
              title={`Source Notes: ${node.document_reference.file_name}`}
            >
              📄
            </span>
          )}
          {node.is_bridge_node && (
            <span className="rounded border border-slate-700 bg-slate-800/60 px-1 py-0.5 text-[9px] font-medium text-slate-400">
              Bridge
            </span>
          )}
        </div>
      </div>
    </button>
  );
}
