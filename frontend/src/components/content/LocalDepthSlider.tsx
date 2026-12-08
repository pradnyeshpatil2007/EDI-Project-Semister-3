// ====================================================================================
// frontend/src/components/content/LocalDepthSlider.tsx
// ====================================================================================

/**
 * frontend/src/components/content/LocalDepthSlider.tsx
 *
 * Three-position depth cursor: ELI5 / Standard / Advanced.
 * Modern dark segmented control matching the dark studio aesthetic.
 */

"use client";

import type { DepthLevel } from "@/types";

const LEVELS: { value: DepthLevel; label: string; desc: string }[] = [
  { value: "eli5", label: "ELI5", desc: "Intuitive analogies" },
  { value: "standard", label: "Standard", desc: "Rigorous & balanced" },
  { value: "advanced", label: "Advanced", desc: "Formal & deep-dive" },
];

interface LocalDepthSliderProps {
  value: DepthLevel;
  onChange: (level: DepthLevel) => void;
  disabled?: boolean;
}

export default function LocalDepthSlider({ value, onChange, disabled = false }: LocalDepthSliderProps) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
        Explanation Depth:
      </span>
      <div
        role="radiogroup"
        aria-label="Explanation depth"
        className="inline-flex items-center rounded-xl border border-slate-800 bg-slate-950/80 p-1 shadow-inner"
      >
        {LEVELS.map((level) => {
          const isActive = level.value === value;
          return (
            <button
              key={level.value}
              type="button"
              role="radio"
              aria-checked={isActive}
              disabled={disabled}
              title={level.desc}
              onClick={() => {
                if (!disabled && !isActive) onChange(level.value);
              }}
              className={[
                "rounded-lg px-3 py-1.5 text-xs font-semibold transition-all duration-150",
                isActive
                  ? "bg-indigo-600 text-white shadow-[0_0_12px_rgba(99,102,241,0.4)]"
                  : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60",
                disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer",
              ].join(" ")}
            >
              {level.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}