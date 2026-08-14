/**
 * frontend/src/components/content/MermaidRenderer.tsx
 *
 * Renders sanitized Mermaid syntax with securityLevel: 'strict'. This is a second,
 * client-side layer of defense on top of tools/sanitizer.py's server-side check —
 * never relax securityLevel here even though the backend already validated it.
 */
"use client";
import { useEffect, useRef } from "react";
import mermaid from "mermaid";

interface MermaidRendererProps {
  code: string;
}

export default function MermaidRenderer({ code }: MermaidRendererProps) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    mermaid.initialize({ securityLevel: "strict", startOnLoad: false });
    // TODO: mermaid.render(uniqueId, code).then(({svg}) => { if (containerRef.current) containerRef.current.innerHTML = svg })
  }, [code]);

  return <div ref={containerRef} role="img" aria-label="Diagram" />;
}