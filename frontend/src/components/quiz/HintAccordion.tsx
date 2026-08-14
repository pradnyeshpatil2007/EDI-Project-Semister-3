/**
 * frontend/src/components/quiz/HintAccordion.tsx
 *
 * Progressive hint reveal UI for AHDP probing. IMPORTANT: the backend's
 * PublicQuizPackage / SubjectiveQuestion shapes should NOT expose HintKind to this
 * component — if you find yourself needing it here, that's a sign the "public"
 * schema in Section 10 needs another stripped-down hint type, since showing the
 * student which hints are decoys defeats the entire measurement.
 */
"use client";
interface HintAccordionProps {
  tierIds: string[]; // opaque ids only — no kind, no text until revealed
  onReveal: (tierId: string) => void;
}

export default function HintAccordion({ tierIds, onReveal }: HintAccordionProps) {
  // TODO: render one collapsed row per tierId; on expand, call onReveal(tierId)
  //       and (assuming a fetch-hint-text-on-demand endpoint you'll want to add)
  //       load that tier's actual hint text
  return null;
}