// ====================================================================================
// frontend/src/components/content/InteractivePlot.tsx
// ====================================================================================

/**
 * frontend/src/components/content/InteractivePlot.tsx
 *
 * Renders a Plotly.js chart from a schema-validated JSON spec ({ data, layout,
 * config } — see tools/sanitizer.py's PLOTLY_ALLOWED_KEYS).
 * Uses client-only lightweight dynamic import of plotly-basic to avoid AST memory
 * crashes on constrained-RAM environments.
 */

"use client";

import { useEffect, useMemo, useRef, useState } from "react";

interface InteractivePlotProps {
  spec: string; // JSON string: { data, layout, config } — see tools/sanitizer.py PLOTLY_ALLOWED_KEYS
}

interface ParsedPlotlySpec {
  data: any[];
  layout?: Record<string, any>;
  config?: Record<string, any>;
}

export default function InteractivePlot({ spec }: InteractivePlotProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [plotError, setPlotError] = useState<string | null>(null);

  const { parsed, parseError } = useMemo<{
    parsed: ParsedPlotlySpec | null;
    parseError: string | null;
  }>(() => {
    try {
      const candidate = JSON.parse(spec);
      if (!candidate || typeof candidate !== "object" || !Array.isArray(candidate.data)) {
        throw new Error("Plot spec missing a valid 'data' array");
      }
      return { parsed: candidate as ParsedPlotlySpec, parseError: null };
    } catch (err) {
      return {
        parsed: null,
        parseError: err instanceof Error ? err.message : "Invalid plot specification",
      };
    }
  }, [spec]);

  useEffect(() => {
    if (!containerRef.current || !parsed) return;

    let isMounted = true;
    let resizeListener: (() => void) | null = null;

    async function initPlot() {
      try {
        // Dynamically load pre-compiled basic bundle client-side only
        // @ts-ignore
        const PlotlyModule = await import("plotly.js/dist/plotly-basic.min.js");
        const Plotly = PlotlyModule.default || PlotlyModule;

        if (!isMounted || !containerRef.current) return;

        await Plotly.newPlot(
          containerRef.current,
          parsed.data,
          {
            autosize: true,
            ...parsed.layout,
          },
          {
            displaylogo: false,
            ...parsed.config,
          }
        );

        resizeListener = () => {
          if (containerRef.current) {
            Plotly.Plots.resize(containerRef.current);
          }
        };
        window.addEventListener("resize", resizeListener);
      } catch (err) {
        if (isMounted) {
          setPlotError(err instanceof Error ? err.message : "Failed to initialize plot");
        }
      }
    }

    initPlot();

    return () => {
      isMounted = false;
      if (resizeListener) {
        window.removeEventListener("resize", resizeListener);
      }
      if (containerRef.current) {
        try {
          // @ts-ignore
          if (typeof window !== "undefined" && (window as any).Plotly) {
            // @ts-ignore
            (window as any).Plotly.purge(containerRef.current);
          }
        } catch {
          // Ignore purge errors on unmount
        }
      }
    };
  }, [parsed]);

  if (parseError || plotError || !parsed) {
    return (
      <div
        role="alert"
        className="my-4 rounded-xl border border-rose-500/30 bg-rose-950/30 p-4 text-xs text-rose-300"
      >
        Couldn&apos;t render this interactive chart.
      </div>
    );
  }

  return (
    <div className="my-4 w-full">
      <div
        ref={containerRef}
        style={{ width: "100%", minHeight: "400px" }}
      />
    </div>
  );
}
