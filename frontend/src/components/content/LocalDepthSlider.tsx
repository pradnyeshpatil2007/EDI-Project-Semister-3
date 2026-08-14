/**
 * frontend/src/components/content/LocalDepthSlider.tsx
 *
 * Three-position depth cursor: ELI5 / Standard / Advanced. Fires onChange on every
 * position change; the parent page is responsible for debouncing + calling the
 * (not-yet-templated) depth-change API route.
 */

import type { DepthLevel } from "@/types";

const LEVELS: DepthLevel[] = ["eli5", "standard", "advanced"];

interface LocalDepthSliderProps {
  value: DepthLevel;
  onChange: (level: DepthLevel) => void;
}

export default function LocalDepthSlider({ value, onChange }: LocalDepthSliderProps) {
  // TODO: render a 3-position segmented control / range input over LEVELS,
  //       calling onChange(LEVELS[index]) on each change
  return null;
}