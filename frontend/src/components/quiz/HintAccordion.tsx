// ====================================================================================
// frontend/src/components/quiz/HintAccordion.tsx
// ====================================================================================

/**
 * frontend/src/components/quiz/HintAccordion.tsx
 *
 * Progressive hint reveal UI for AHDP probing. The component only ever knows
 * hint tiers by their numeric index (0..hintCount-1) — it has NO knowledge of
 * HintKind at all, by design: showing the student which hints are real vs decoy
 * defeats the entire measurement (see the original file-purpose note this
 * component was templated from). Hint TEXT is fetched on demand per tier via
 * fetchHintText, not bundled up front — see the flagged backend gap at the end
 * of this response for why that fetch currently has nowhere real to land.
 *
 * REVEAL ORDER: enforced strictly sequential (tier N+1 cannot be opened before
 * tier N has been revealed) — "progressive hint ladder" in the blueprint implies
 * an ordered reveal, and letting a student jump straight to the most-revealing
 * final tier would undermine the whole point of a graduated ladder.
 */

"use client";

import { useState } from "react";
import MarkdownText from "@/components/common/MarkdownText";

interface HintAccordionProps {
  hintCount: number;
  onReveal: (tierIndex: number) => void;
  fetchHintText: (tierIndex: number) => Promise<string>;
}

type TierState =
  | { status: "hidden" }
  | { status: "loading" }
  | { status: "loaded"; text: string }
  | { status: "error"; message: string };

export default function HintAccordion({ hintCount, onReveal, fetchHintText }: HintAccordionProps) {
  const [tierStates, setTierStates] = useState<TierState[]>(
    () => Array.from({ length: hintCount }, () => ({ status: "hidden" as const }))
  );

  const revealedCount = tierStates.filter((t) => t.status === "loaded").length;

  async function handleReveal(tierIndex: number) {
    // Sequential gate: can only reveal the next tier in line.
    if (tierIndex !== revealedCount) return;
    if (tierStates[tierIndex].status === "loading" || tierStates[tierIndex].status === "loaded") return;

    setTierStates((prev) => prev.map((t, i) => (i === tierIndex ? { status: "loading" } : t)));

    try {
      const text = await fetchHintText(tierIndex);
      setTierStates((prev) => prev.map((t, i) => (i === tierIndex ? { status: "loaded", text } : t)));
      onReveal(tierIndex);
    } catch {
      setTierStates((prev) =>
        prev.map((t, i) => (i === tierIndex ? { status: "error", message: "Couldn't load this hint." } : t))
      );
    }
  }

  return (
    <div className="space-y-2">
      <p className="text-sm font-medium text-gray-700">Need a hint?</p>
      {tierStates.map((tierState, tierIndex) => {
        const isUnlocked = tierIndex <= revealedCount;
        return (
          <div key={tierIndex} className="rounded-md border border-gray-200">
            <button
              type="button"
              disabled={!isUnlocked || tierState.status === "loading"}
              onClick={() => handleReveal(tierIndex)}
              className={[
                "flex w-full items-center justify-between px-3 py-2 text-left text-sm",
                isUnlocked ? "cursor-pointer text-gray-800 hover:bg-gray-50" : "cursor-not-allowed text-gray-300",
              ].join(" ")}
            >
              <span>Hint {tierIndex + 1}</span>
              {tierState.status === "loading" && <span className="text-xs text-gray-400">Loading…</span>}
              {tierState.status === "hidden" && isUnlocked && <span className="text-xs text-gray-400">Reveal</span>}
            </button>

            {tierState.status === "loaded" && (
              <div className="border-t border-gray-100 px-3 py-2 text-sm text-gray-600">
                <MarkdownText content={tierState.text} />
              </div>
            )}
            {tierState.status === "error" && (
              <p role="alert" className="border-t border-gray-100 px-3 py-2 text-sm text-red-600">
                {tierState.message}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}