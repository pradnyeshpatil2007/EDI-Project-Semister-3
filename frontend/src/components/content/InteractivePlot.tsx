/**
 * frontend/src/components/content/InteractivePlot.tsx
 *
 * Renders a Plotly.js chart from a schema-validated JSON spec. Slider drags only
 * mutate local component state and re-render the chart — no backend round-trip,
 * per the blueprint's "updates real-time graph transformations" language (Step 4.6).
 */
"use client";
import { useMemo, useState } from "react";
import Plot from "react-plotly.js";

interface InteractivePlotProps {
  spec: string; // JSON string: { data, layout, config } — see tools/sanitizer.py PLOTLY_ALLOWED_KEYS
}

export default function InteractivePlot({ spec }: InteractivePlotProps) {
  const parsed = useMemo(() => JSON.parse(spec), [spec]);
  const [sliderValue, setSliderValue] = useState(0);

  // TODO: derive plotData from parsed.data + sliderValue (e.g. recompute a curve's
  //       parameter live as the user drags), render <Plot data={...} layout={parsed.layout} />
  // TODO: render the actual <input type="range"> slider control wired to setSliderValue
  return null;
}