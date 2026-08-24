// ====================================================================================
// frontend/src/components/content/InteractivePlot.tsx
// ====================================================================================

/**
 * frontend/src/components/content/InteractivePlot.tsx
 *
 * Renders a Plotly.js chart from a schema-validated JSON spec ({ data, layout,
 * config } — see tools/sanitizer.py's PLOTLY_ALLOWED_KEYS).
 *
 * IMPLEMENTATION NOTE ON "no backend round-trip" interactivity: rather than
 * hand-rolling a separate React <input type="range"> that recomputes plotData
 * client-side, this renders the Plotly figure directly and lets Plotly's OWN
 * native layout.sliders / layout.updatemenus mechanism handle drag interactions
 * internally. This isn't a shortcut — it's the mechanism sanitizer.py's
 * _validate_control_methods was actually built around: that function validates
 * every slider/updatemenu step's `method` against Plotly's own built-in control
 * vocabulary (restyle/relayout/animate/update/skip), which is meaningless unless
 * the spec is expected to use Plotly's native slider feature. Native Plotly
 * sliders update the chart via direct DOM/canvas manipulation inside the Plotly
 * library itself — genuinely local, real-time, and requiring no React state
 * loop or backend call, exactly matching "updates real-time graph
 * transformations" (Step 4.6) with no extra code needed here to achieve it.
 */

"use client";

import { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import type { Data, Layout, Config } from "plotly.js";

// react-plotly.js touches `window` at import time, which breaks Next.js's
// server-side render pass. Loaded dynamically, client-only, exactly like every
// other "use client" visual component in this lesson (MermaidRenderer included).
const Plot = dynamic(() => import("react-plotly.js"), { ssr: false });

interface InteractivePlotProps {
  spec: string; // JSON string: { data, layout, config } — see tools/sanitizer.py PLOTLY_ALLOWED_KEYS
}

interface ParsedPlotlySpec {
  data: Data[];
  layout?: Partial<Layout>;
  config?: Partial<Config>;
}

export default function InteractivePlot({ spec }: InteractivePlotProps) {
  const [parseError, setParseError] = useState<string | null>(null);

  const parsed = useMemo<ParsedPlotlySpec | null>(() => {
    try {
      const candidate = JSON.parse(spec);
      if (!candidate || typeof candidate !== "object" || !Array.isArray(candidate.data)) {
        throw new Error("Plot spec missing a valid 'data' array");
      }
      return candidate as ParsedPlotlySpec;
    } catch (err) {
      setParseError(err instanceof Error ? err.message : "Invalid plot specification");
      return null;
    }
  }, [spec]);

  if (parseError || !parsed) {
    return (
      <div role="alert" className="my-4 rounded border border-red-300 bg-red-50 p-3 text-sm text-red-700">
        Couldn&apos;t render this chart.
      </div>
    );
  }

  return (
    <div className="my-4 w-full">
      <Plot
        data={parsed.data}
        layout={{
          autosize: true,
          ...parsed.layout,
        }}
        config={{
          // displaylogo: false is a sane default for an embedded lesson chart
          // (no Plotly branding link needed inline in course content); everything
          // else defers to whatever config the sanitized spec provided.
          displaylogo: false,
          ...parsed.config,
        }}
        useResizeHandler
        style={{ width: "100%", height: "400px" }}
      />
    </div>
  );
}
