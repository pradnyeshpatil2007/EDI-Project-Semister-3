// ====================================================================================
// frontend/src/components/content/LocalDepthSlider.tsx
// ====================================================================================

/**
 * frontend/src/components/content/LocalDepthSlider.tsx
 *
 * Three-position depth cursor: ELI5 / Standard / Advanced. Implemented as a
 * segmented control (radiogroup semantics) rather than a continuous <input
 * type="range">, since DepthLevel is a fixed 3-value enum, not a numeric scale —
 * a segmented control communicates "3 discrete choices" more accurately than a
 * slider thumb implies "infinite positions along a line."
 *
 * Fires onChange on every position change; per the file's original purpose
 * doc, the PARENT page is responsible for debouncing + calling the depth-change
 * API (agent_personalizer.regenerate_at_depth, via a route not yet wired up in
 * routes_course.py) — this component has no knowledge of network calls at all.
 */

"use client";

import type { DepthLevel } from "@/types";

const LEVELS: { value: DepthLevel; label: string }[] = [
  { value: "eli5", label: "ELI5" },
  { value: "standard", label: "Standard" },
  { value: "advanced", label: "Advanced" },
];

interface LocalDepthSliderProps {
  value: DepthLevel;
  onChange: (level: DepthLevel) => void;
  disabled?: boolean;
}

export default function LocalDepthSlider({ value, onChange, disabled = false }: LocalDepthSliderProps) {
  return (
    <div
      role="radiogroup"
      aria-label="Explanation depth"
      className="inline-flex rounded-lg border border-gray-300 bg-gray-50 p-1"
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
            onClick={() => {
              if (!disabled && !isActive) onChange(level.value);
            }}
            className={[
              "rounded-md px-3 py-1.5 text-sm font-medium transition-colors",
              isActive ? "bg-white text-gray-900 shadow-sm" : "text-gray-500 hover:text-gray-700",
              disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer",
            ].join(" ")}
          >
            {level.label}
          </button>
        );
      })}
    </div>
  );
}