// ====================================================================================
// frontend/src/components/content/MermaidRenderer.tsx
// ====================================================================================

/**
 * frontend/src/components/content/MermaidRenderer.tsx
 *
 * Renders sanitized Mermaid syntax with securityLevel: 'strict'. This is a second,
 * client-side layer of defense on top of tools/sanitizer.py's server-side
 * _validate_mermaid_strict check — securityLevel is NEVER relaxed here even
 * though the backend already validated the diagram type/content, because a
 * client-side strict mode is what actually disables Mermaid's own internal
 * script-execution and unsafe-link-target behaviors at render time.
 *
 * A unique, stable id per instance is required by mermaid.render() — generated
 * via React's useId() (stable across re-renders of the same mounted instance,
 * unlike a Math.random()/counter approach) and sanitized to only the character
 * set Mermaid's own id parameter accepts (alphanumeric + hyphen).
 */

"use client";

import { useEffect, useId, useRef, useState } from "react";
import mermaid from "mermaid";

interface MermaidRendererProps {
  code: string;
}

let mermaidInitialized = false;

/** mermaid.initialize() is a global, one-time call — calling it repeatedly on
 * every mount is wasteful and, per Mermaid's own docs, not guaranteed idempotent
 * across versions. Guarded by a module-level flag so it runs exactly once per
 * page load regardless of how many MermaidRenderer instances mount. */
function ensureMermaidInitialized() {
  if (mermaidInitialized) return;
  mermaid.initialize({
    securityLevel: "strict",
    startOnLoad: false,
    theme: "neutral",
  });
  mermaidInitialized = true;
}

export default function MermaidRenderer({ code }: MermaidRendererProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const rawId = useId();
  const diagramId = `mermaid-${rawId.replace(/[^a-zA-Z0-9-]/g, "")}`;
  const [renderError, setRenderError] = useState<string | null>(null);

  useEffect(() => {
    ensureMermaidInitialized();

    let cancelled = false;

    async function renderDiagram() {
      setRenderError(null);
      try {
        // mermaid.render validates + throws on genuinely malformed syntax rather
        // than silently producing broken markup — caught below rather than
        // letting it bubble up and crash the surrounding LessonViewer.
        const { svg } = await mermaid.render(diagramId, code);
        if (!cancelled && containerRef.current) {
          containerRef.current.innerHTML = svg;
        }
      } catch (err) {
        if (!cancelled) {
          setRenderError(err instanceof Error ? err.message : "Failed to render diagram");
        }
      }
    }

    void renderDiagram();

    return () => {
      cancelled = true;
    };
  }, [code, diagramId]);

  if (renderError) {
    return (
      <div
        role="alert"
        className="my-4 rounded border border-red-300 bg-red-50 p-3 text-sm text-red-700"
      >
        Couldn&apos;t render this diagram.
      </div>
    );
  }

  return <div ref={containerRef} role="img" aria-label="Diagram" className="my-4 overflow-x-auto" />;
}