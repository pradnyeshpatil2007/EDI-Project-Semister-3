"use client";

import { useEffect, useId, useRef, useState } from "react";
import mermaid from "mermaid";

interface MermaidRendererProps {
  code: string;
}

let mermaidInitialized = false;

function ensureMermaidInitialized() {
  if (mermaidInitialized) return;
  mermaid.initialize({
    securityLevel: "strict",
    startOnLoad: false,
    theme: "dark",
    themeVariables: {
      darkMode: true,
      background: "#080d1a",
      primaryColor: "#312e81",
      primaryTextColor: "#e0e7ff",
      primaryBorderColor: "#6366f1",
      lineColor: "#818cf8",
      secondaryColor: "#1e1b4b",
      tertiaryColor: "#0f172a",
      fontSize: "13px",
      fontFamily: "ui-sans-serif, system-ui, sans-serif",
    },
  });
  mermaidInitialized = true;
}

function sanitizeMermaid(raw: string): string {
  if (!raw) return "";
  let sanitized = raw.trim();
  // Strip code block fences if accidentally passed
  if (sanitized.startsWith("```")) {
    const lines = sanitized.split("\n");
    if (lines[0].startsWith("```")) lines.shift();
    if (lines.length > 0 && lines[lines.length - 1].trim() === "```") lines.pop();
    sanitized = lines.join("\n").trim();
  }
  // 1. Sanitize subgraphs with parentheses: e.g. "subgraph Clock Cycle ($T$)" -> 'subgraph Clock_Cycle ["Clock Cycle (T)"]'
  sanitized = sanitized.replace(/subgraph\s+([^\n\[]+?)\s*\(([^)]+)\)/g, (_m, title, paren) => {
    const cleanId = (title + "_" + paren).replace(/[^a-zA-Z0-9_]/g, "_");
    const label = `${title.trim()} (${paren.replace(/\$/g, "").trim()})`;
    return `subgraph ${cleanId} ["${label}"]`;
  });
  // 2. Fix edge labels with spaces/quotes/parens inside pipes: e.g. -->| "Label (X)" | -> -->|Label X|
  sanitized = sanitized.replace(/\|\s*"?([^"\n|]+?)"?\s*\|/g, (_m, lbl) => {
    const clean = lbl.replace(/[()]/g, "").replace(/\s+/g, " ").trim();
    return `|${clean}|`;
  });
  // 3. Automatically quote unquoted node labels with special characters (parentheses, equals, math)
  sanitized = sanitized.replace(/(\b[a-zA-Z0-9_-]+)\[([^"\]\n]*[\(\)=][^"\]\n]*)\]/g, '$1["$2"]');
  return sanitized;
}

function cleanupMermaidScratchDom(ids: string[]) {
  if (typeof document === "undefined") return;
  for (const id of ids) {
    document.getElementById(id)?.remove();
    document.getElementById(`d${id}`)?.remove();
  }
  // Sweep any stray mermaid error containers appended directly to document.body
  document.body
    .querySelectorAll(':scope > div[id^="dmmd-"], :scope > svg[id^="mmd-"]')
    .forEach((el) => el.remove());
}

export default function MermaidRenderer({ code }: MermaidRendererProps) {
  const rawId = useId();
  const [svgHtml, setSvgHtml] = useState<string | null>(null);
  const [renderError, setRenderError] = useState<string | null>(null);

  useEffect(() => {
    ensureMermaidInitialized();

    let cancelled = false;

    async function renderDiagram() {
      setRenderError(null);
      const cleanId = rawId.replace(/[^a-zA-Z0-9-]/g, "") || "diag";
      const renderId = `mmd-${cleanId}-${Math.random().toString(36).substring(2, 9)}`;
      const retryId = `${renderId}-r`;
      const cleanCode = sanitizeMermaid(code);

      try {
        await mermaid.parse(cleanCode);
        const { svg } = await mermaid.render(renderId, cleanCode);
        if (!cancelled) {
          setSvgHtml(svg);
        }
      } catch {
        // Fallback retry with raw code if custom sanitization was too aggressive
        try {
          const fallbackCode = code.replace(/^```[a-z]*\n?/i, "").replace(/\n?```$/i, "").trim();
          await mermaid.parse(fallbackCode);
          const { svg } = await mermaid.render(retryId, fallbackCode);
          if (!cancelled) {
            setSvgHtml(svg);
          }
        } catch (err2) {
          if (!cancelled) {
            setRenderError(err2 instanceof Error ? err2.message : "Failed to render diagram");
          }
        }
      } finally {
        cleanupMermaidScratchDom([renderId, retryId]);
      }
    }

    void renderDiagram();

    return () => {
      cancelled = true;
    };
  }, [code, rawId]);

  if (renderError) {
    return (
      <div className="my-3 rounded-xl border border-slate-800/80 bg-slate-950/70 p-4 font-mono text-xs text-slate-300 overflow-x-auto">
        <div className="text-[10px] uppercase font-bold text-indigo-400 mb-2 flex items-center gap-1.5">
          <span>📊</span> Process Diagram
        </div>
        <pre className="whitespace-pre-wrap leading-relaxed text-slate-400">{code}</pre>
      </div>
    );
  }

  if (!svgHtml) {
    return (
      <div className="my-4 flex items-center justify-center p-6 text-slate-500 text-xs animate-pulse">
        <span>Rendering diagram…</span>
      </div>
    );
  }

  return (
    <div
      role="img"
      aria-label="Diagram"
      className="my-4 overflow-x-auto flex justify-center [&_svg]:max-w-full [&_svg]:h-auto"
      dangerouslySetInnerHTML={{ __html: svgHtml }}
    />
  );
}
