/**
 * frontend/src/components/content/LessonViewer.tsx
 *
 * Renders the personalized lesson: Markdown+LaTeX body via react-markdown +
 * rehype-katex, plus one sub-renderer per VisualSpec (mermaid / plotly / svg).
 * Also captures text selection to power the Step 4.6 rephrase-on-highlight flow.
 */
"use client";

import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import type { LessonContent } from "@/types";
import MermaidRenderer from "./MermaidRenderer";
import InteractivePlot from "./InteractivePlot";

interface LessonViewerProps {
  lesson: LessonContent;
  onRephraseRequest: (highlightedText: string) => void;
}

export default function LessonViewer({ lesson, onRephraseRequest }: LessonViewerProps) {
  function handleTextSelection() {
    const selection = window.getSelection()?.toString().trim();
    // TODO: if selection is non-empty, show a small "Rephrase this" popover button
    //       that calls onRephraseRequest(selection) when clicked
  }

  return (
    <article onMouseUp={handleTextSelection}>
      <ReactMarkdown rehypePlugins={[rehypeKatex]}>{lesson.markdown_body}</ReactMarkdown>

      {lesson.visuals.map((visual) => {
        // TODO: dispatch on visual.visual_type:
        //   "mermaid" -> <MermaidRenderer code={visual.raw_code} />
        //   "interactive-plot" -> <InteractivePlot spec={visual.raw_code} />
        //   "svg" -> dangerouslySetInnerHTML (safe ONLY because sanitizer.py already ran)
        return null;
      })}
    </article>
  );
}