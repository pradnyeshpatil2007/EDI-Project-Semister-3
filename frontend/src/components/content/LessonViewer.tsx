// ====================================================================================
// frontend/src/components/content/LessonViewer.tsx
// ====================================================================================

/**
 * frontend/src/components/content/LessonViewer.tsx
 *
 * Renders the personalized lesson: Markdown+LaTeX body via react-markdown +
 * remark-math + rehype-katex, plus one sub-renderer per VisualSpec (mermaid /
 * plotly / svg). Also captures text selection to power the Step 4.6
 * rephrase-on-highlight flow.
 *
 * SELECTION CAPTURE DESIGN: firing onRephraseRequest directly on every mouseup
 * (the original skeleton's TODO sketch) would trigger a rewrite on every
 * incidental click-drag, including accidental ones and ones the student makes
 * while just reading. Instead, a mouseup with a non-empty selection shows a
 * small floating "Rephrase this" popover positioned near the selection's
 * bounding rect; onRephraseRequest only fires when the student explicitly
 * clicks that button, and the exact string captured is read fresh from
 * window.getSelection() at popover-render time (via useState, not a stale
 * closure) so what's sent is exactly what's still highlighted.
 */

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import type { LessonContent, VisualSpec } from "@/types";
import MermaidRenderer from "./MermaidRenderer";
import InteractivePlot from "./InteractivePlot";

interface LessonViewerProps {
  lesson: LessonContent;
  onRephraseRequest: (highlightedText: string) => void;
}

interface SelectionPopoverState {
  text: string;
  top: number;
  left: number;
}

function renderVisual(visual: VisualSpec) {
  switch (visual.visual_type) {
    case "mermaid":
      return <MermaidRenderer key={visual.visual_id} code={visual.raw_code} />;
    case "interactive-plot":
      return <InteractivePlot key={visual.visual_id} spec={visual.raw_code} />;
    case "svg":
      // Safe ONLY because tools/sanitizer.py's _sanitize_svg already stripped
      // <script>, event-handler attributes, and non-fragment hrefs server-side
      // before this content ever reached the client — see that file's
      // production notes. Never render an unsanitized VisualSpec this way.
      return (
        <div
          key={visual.visual_id}
          className="my-4"
          role="img"
          aria-label="Diagram"
          dangerouslySetInnerHTML={{ __html: visual.raw_code }}
        />
      );
    default:
      return null;
  }
}

export default function LessonViewer({ lesson, onRephraseRequest }: LessonViewerProps) {
  const articleRef = useRef<HTMLElement>(null);
  const [popover, setPopover] = useState<SelectionPopoverState | null>(null);

  const handleTextSelection = useCallback(() => {
    const selection = window.getSelection();
    const text = selection?.toString().trim() ?? "";

    if (!text || !selection || selection.rangeCount === 0) {
      setPopover(null);
      return;
    }

    // Ignore selections made outside this lesson's own text (e.g. a drag that
    // starts in the article and ends over a sibling component, or a selection
    // left over from elsewhere on the page).
    const anchorNode = selection.anchorNode;
    if (!articleRef.current || !anchorNode || !articleRef.current.contains(anchorNode)) {
      setPopover(null);
      return;
    }

    const range = selection.getRangeAt(0);
    const rect = range.getBoundingClientRect();
    const containerRect = articleRef.current.getBoundingClientRect();

    setPopover({
      text,
      // Positioned relative to the article container (which is the nearest
      // positioned ancestor, see className below) so the popover stays
      // correctly placed even if the page scrolls between selection and click.
      top: rect.top - containerRect.top - 40,
      left: rect.left - containerRect.left,
    });
  }, []);

  // Dismiss the popover on any click elsewhere (including a click that just
  // collapses the selection without making a new one, which doesn't fire a
  // fresh mouseup-with-selection event).
  useEffect(() => {
    function handleDocumentMouseDown(event: MouseEvent) {
      const target = event.target as Node;
      if (articleRef.current && !articleRef.current.contains(target)) {
        setPopover(null);
      }
    }
    document.addEventListener("mousedown", handleDocumentMouseDown);
    return () => document.removeEventListener("mousedown", handleDocumentMouseDown);
  }, []);

  function handleRephraseClick() {
    if (!popover) return;
    onRephraseRequest(popover.text);
    setPopover(null);
    window.getSelection()?.removeAllRanges();
  }

  return (
    <article
      ref={articleRef}
      onMouseUp={handleTextSelection}
      className="relative prose prose-slate max-w-none"
    >
      <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex]}>
        {lesson.markdown_body}
      </ReactMarkdown>

      {lesson.visuals.map(renderVisual)}

      {popover && (
        <button
          type="button"
          onClick={handleRephraseClick}
          style={{ top: popover.top, left: popover.left }}
          className="absolute z-10 rounded-md bg-gray-900 px-3 py-1.5 text-xs font-medium text-white shadow-lg hover:bg-gray-800"
        >
          Rephrase this
        </button>
      )}
    </article>
  );
}