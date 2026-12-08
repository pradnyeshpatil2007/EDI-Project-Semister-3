// ====================================================================================
// frontend/src/components/content/LessonViewer.tsx
// ====================================================================================

/**
 * frontend/src/components/content/LessonViewer.tsx
 *
 * Renders the personalized lesson: Markdown+LaTeX body via react-markdown +
 * remark-math + rehype-katex, plus sub-renderers for VisualSpecs (mermaid / plotly / svg).
 *
 * Features:
 * 1. Dark theme typography (prose-invert) with crisp LaTeX math rendering.
 * 2. Standard text-selection doubt/rephrase flow.
 * 3. Screenshot-style Box Selection (Snipping Tool): drag a rectangular box over any
 *    content/formula/diagram to extract text and ask doubts.
 * 4. Can be activated via inline button OR the top-right workspace doubt button.
 */

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkMath from "remark-math";
import remarkGfm from "remark-gfm";
import rehypeKatex from "rehype-katex";
import dynamic from "next/dynamic";
import MarkdownText from "../common/MarkdownText";
import type { AssessmentCard, LessonContent, QuestionType, QuizDifficulty, VisualSpec } from "@/types";

const MermaidRenderer = dynamic(() => import("./MermaidRenderer"), { ssr: false });
const InteractivePlot = dynamic(() => import("./InteractivePlot"), { ssr: false });

interface LessonViewerProps {
  lesson: LessonContent;
  onRephraseRequest: (highlightedText: string, doubtQuery?: string) => Promise<void> | void;
  externalSnippingTrigger?: number;
  onRetakeAssessment?: (difficulty?: QuizDifficulty, count?: number, types?: QuestionType[]) => void;
  onDeleteCard?: (cardId: string) => Promise<void> | void;
}

interface SelectionDoubtState {
  text: string;
  top: number;
  left: number;
}

interface BoxCoords {
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
}

function renderVisual(visual: VisualSpec) {
  switch (visual.visual_type) {
    case "mermaid":
      return <MermaidRenderer key={visual.visual_id} code={visual.raw_code} />;
    case "interactive-plot":
      return <InteractivePlot key={visual.visual_id} spec={visual.raw_code} />;
    case "svg":
      return (
        <div
          key={visual.visual_id}
          className="my-6 rounded-xl border border-slate-800 bg-slate-950/60 p-4"
          role="img"
          aria-label="Diagram"
          dangerouslySetInnerHTML={{ __html: visual.raw_code }}
        />
      );
    default:
      return null;
  }
}

/**
 * Extracts all text nodes whose bounding rect overlaps the selected drag rectangle.
 */
function extractTextInRect(
  container: HTMLElement,
  rect: { left: number; top: number; right: number; bottom: number }
): string {
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  const matchedTexts: string[] = [];
  let currentNode = walker.nextNode();

  while (currentNode) {
    const parent = currentNode.parentElement;
    if (parent && parent.tagName !== "BUTTON" && !parent.closest("[data-no-snip]")) {
      const parentRect = parent.getBoundingClientRect();
      const intersects = !(
        parentRect.right < rect.left ||
        parentRect.left > rect.right ||
        parentRect.bottom < rect.top ||
        parentRect.top > rect.bottom
      );
      if (intersects) {
        const text = currentNode.textContent?.trim();
        if (text && !matchedTexts.includes(text)) {
          matchedTexts.push(text);
        }
      }
    }
    currentNode = walker.nextNode();
  }

  return matchedTexts.join(" ").trim();
}

/** Wraps bare LaTeX tokens (outside $...$ and `...`) in $...$ so KaTeX renders them cleanly */
function wrapBareLatexInLine(line: string): string {
  // Split by existing $...$ or `...` spans so we never double-wrap
  const segments = line.split(/(\$[^$]+\$|`[^`]+`)/g);
  return segments
    .map((seg, idx) => {
      // Odd indices are already $...$ or `...`
      if (idx % 2 === 1) return seg;
      // Wrap standalone LaTeX expressions like P_{C \leftarrow B}, 90^{\circ}, \mathbf{e}_1, \mathbf{i}
      return seg.replace(
        /(?:[A-Za-z0-9]+(?:_|\^)\{[^{}]+\}|\\[a-zA-Z]+(?:\{[^{}]*\})*(?:_[A-Za-z0-9]+|\^\{[^{}]*\})*)/g,
        (match) => `$${match}$`
      );
    })
    .join("");
}

/** Sanitizes math blocks, tables, and unpaired dollars so remark-math & remark-gfm parse cleanly */
function prepareMarkdown(raw: string): string {
  if (!raw) return "";

  // 1. Clean legacy corrupted 'dollars' artifacts (e.g. '0 dollars$' -> '$0$')
  let cleaned = raw.replace(/([0-9]+(?:\.[0-9]+)?)\s*dollars\\?\$?/gi, (_m, num) => `$${num}$`);

  // 2. Process outside fenced code blocks (``` ... ```)
  const blocks = cleaned.split(/(```[\s\S]*?```)/g);
  const processedBlocks = blocks.map((block, idx) => {
    if (idx % 2 === 1) return block; // Leave fenced code/mermaid blocks untouched

    // Convert \[...\] and \(...\) to $$...$$ and $...$
    let text = block
      .replace(/\\\[([\s\S]*?)\\\]/g, (_m, math) => `$$${math}$$`)
      .replace(/\\\(([\s\S]*?)\\\)/g, (_m, math) => `$${math}$`);

    // Fix malformed single-line display math where LLM ended $$... with | or \$| instead of $$
    text = text.replace(
      /^\s*\$\$([^\n$]+?)(?:\\?\$)?\|\s*$/gm,
      (_m, inner) => `$$${inner.trim()}$$`
    );

    // Ensure markdown tables have a preceding blank line so GFM parses them as tables
    text = text.replace(/([^\n])\n(\|[^\n]+\|\n\|[\s:-]+\|)/g, "$1\n\n$2");

    // Line-by-line display math & inline math balancing so an unclosed $$ can NEVER swallow later sections
    const lines = text.split("\n");
    const outLines: string[] = [];
    let inMultiLineDisplay = false;

    for (let i = 0; i < lines.length; i++) {
      let line = lines[i];

      if (inMultiLineDisplay) {
        // If we hit a blank line, heading, or table before closing $$, force-close on previous line
        if (/^\s*$/.test(line) || /^\s*#{1,6}\s/.test(line) || /^\s*\|/.test(line)) {
          if (outLines.length > 0) {
            outLines[outLines.length - 1] = `${outLines[outLines.length - 1]} $$`;
          }
          inMultiLineDisplay = false;
        } else {
          if (line.includes("$$")) {
            inMultiLineDisplay = false;
          }
          outLines.push(line);
          continue;
        }
      }

      // Count $$ occurrences on this line
      const ddMatches = line.match(/\$\$/g) || [];
      if (ddMatches.length % 2 === 1) {
        // Check if a closing $$ exists before the next blank line, heading, or table
        let foundCloser = false;
        for (let j = i + 1; j < lines.length; j++) {
          const nextLine = lines[j];
          if (/^\s*$/.test(nextLine) || /^\s*#{1,6}\s/.test(nextLine) || /^\s*\|/.test(nextLine)) {
            break;
          }
          if (nextLine.includes("$$")) {
            foundCloser = true;
            break;
          }
        }
        if (foundCloser) {
          inMultiLineDisplay = true;
        } else {
          // Unclosed $$ on this line: close it cleanly at the end of the line (or strip if trailing)
          const trimmed = line.trim();
          if (trimmed.startsWith("$$") && trimmed.length > 2) {
            line = `${line.trimEnd()}$$`;
          } else if (trimmed.endsWith("$$") && trimmed.length > 2) {
            line = `$$${line.trimStart()}`;
          } else {
            line = line.replace(/\$\$/g, "");
          }
        }
      }

      // Clean nested single '$' inside any $$...$$ on this line
      line = line.replace(/\$\$([^$]*?)\$\$/g, (_m, inner) => `$$${inner.replace(/\$/g, "")}$$`);

      // Balance any stray single '$' on this line (outside $$...$$)
      const displayParts = line.split("$$");
      for (let p = 0; p < displayParts.length; p++) {
        // Only process outside $$...$$ (even indices)
        if (p % 2 === 0) {
          const singleCount = (displayParts[p].match(/(?<!\\)\$/g) || []).length;
          if (singleCount % 2 !== 0) {
            displayParts[p] = displayParts[p].replace(/(?<!\\)\$(?!\$)/g, "\\$");
          }
          // Wrap any bare LaTeX commands in prose or table cells
          if (/\\[a-zA-Z]+/.test(displayParts[p])) {
            displayParts[p] = wrapBareLatexInLine(displayParts[p]);
          }
        }
      }

      outLines.push(displayParts.join("$$"));
    }

    if (inMultiLineDisplay && outLines.length > 0) {
      outLines[outLines.length - 1] = `${outLines[outLines.length - 1]} $$`;
    }

    let result = outLines.join("\n");
    // Ensure standalone $$...$$ display math lines have blank lines around them for proper block rendering
    result = result.replace(/([^\n])\n(\s*\$\$[^\n]+\$\$\s*)(?=\n|$)/g, "$1\n\n$2");
    result = result.replace(/(^|\n)(\s*\$\$[^\n]+\$\$\s*)\n([^\n])/g, "$1$2\n\n$3");
    return result;
  });

  return processedBlocks.join("");
}

export default function LessonViewer({
  lesson,
  onRephraseRequest,
  externalSnippingTrigger,
  onRetakeAssessment,
  onDeleteCard,
}: LessonViewerProps) {
  const articleRef = useRef<HTMLElement>(null);
  const [doubtCard, setDoubtCard] = useState<SelectionDoubtState | null>(null);
  const [doubtText, setDoubtText] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [expandedCardId, setExpandedCardId] = useState<string | null>(null);

  // Box selection (screenshot-style snipping mode)
  const [isSnippingMode, setIsSnippingMode] = useState(false);
  const [boxCoords, setBoxCoords] = useState<BoxCoords | null>(null);
  const isDraggingBox = useRef(false);

  // Toggle snipping mode when external header button is clicked
  useEffect(() => {
    if (externalSnippingTrigger && externalSnippingTrigger > 0) {
      setIsSnippingMode((prev) => !prev);
      setDoubtCard(null);
      setBoxCoords(null);
    }
  }, [externalSnippingTrigger]);

  // 1. Standard text selection handling
  const handleTextSelection = useCallback(() => {
    if (isSnippingMode) return;

    const selection = window.getSelection();
    const text = selection?.toString().trim() ?? "";

    if (!text || !selection || selection.rangeCount === 0) {
      return;
    }

    const anchorNode = selection.anchorNode;
    if (!articleRef.current || !anchorNode || !articleRef.current.contains(anchorNode)) {
      return;
    }

    const range = selection.getRangeAt(0);
    const rect = range.getBoundingClientRect();
    const containerRect = articleRef.current.getBoundingClientRect();

    setDoubtCard({
      text,
      top: Math.max(10, rect.bottom - containerRect.top + 10),
      left: Math.max(10, Math.min(rect.left - containerRect.left, containerRect.width - 340)),
    });
    setDoubtText("");
  }, [isSnippingMode]);

  // 2. Screenshot-style box selection mouse handlers
  const handleMouseDown = (e: React.MouseEvent<HTMLElement>) => {
    if (!isSnippingMode || !articleRef.current) return;
    if ((e.target as HTMLElement).closest("[data-no-snip]")) return;

    const containerRect = articleRef.current.getBoundingClientRect();
    const startX = e.clientX - containerRect.left;
    const startY = e.clientY - containerRect.top;

    isDraggingBox.current = true;
    setBoxCoords({ startX, startY, currentX: startX, currentY: startY });
    setDoubtCard(null);
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLElement>) => {
    if (!isSnippingMode || !isDraggingBox.current || !articleRef.current || !boxCoords) return;

    const containerRect = articleRef.current.getBoundingClientRect();
    const currentX = Math.max(0, Math.min(e.clientX - containerRect.left, containerRect.width));
    const currentY = Math.max(0, Math.min(e.clientY - containerRect.top, containerRect.height));

    setBoxCoords((prev) => (prev ? { ...prev, currentX, currentY } : null));
  };

  const handleMouseUp = () => {
    if (!isSnippingMode || !isDraggingBox.current || !articleRef.current || !boxCoords) {
      handleTextSelection();
      return;
    }

    isDraggingBox.current = false;
    const containerRect = articleRef.current.getBoundingClientRect();

    const x1 = Math.min(boxCoords.startX, boxCoords.currentX);
    const x2 = Math.max(boxCoords.startX, boxCoords.currentX);
    const y1 = Math.min(boxCoords.startY, boxCoords.currentY);
    const y2 = Math.max(boxCoords.startY, boxCoords.currentY);

    const width = x2 - x1;
    const height = y2 - y1;

    // Minimum drag threshold
    if (width > 20 && height > 15) {
      const clientRect = {
        left: containerRect.left + x1,
        top: containerRect.top + y1,
        right: containerRect.left + x2,
        bottom: containerRect.top + y2,
      };

      const extracted = extractTextInRect(articleRef.current, clientRect);
      if (extracted) {
        setDoubtCard({
          text: extracted,
          top: y2 + 10,
          left: Math.max(10, Math.min(x1, containerRect.width - 340)),
        });
        setDoubtText("");
      }
    }

    setBoxCoords(null);
    setIsSnippingMode(false);
  };

  // Dismiss on Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setIsSnippingMode(false);
        setBoxCoords(null);
        setDoubtCard(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  async function handleSubmitDoubt(useSimpleExplanation: boolean = false) {
    if (!doubtCard || isSubmitting) return;
    setIsSubmitting(true);
    try {
      const query = useSimpleExplanation
        ? "Please rephrase and explain this section more simply with an intuitive analogy."
        : doubtText.trim() || undefined;

      await onRephraseRequest(doubtCard.text, query);
      setDoubtCard(null);
      setDoubtText("");
      window.getSelection()?.removeAllRanges();
    } finally {
      setIsSubmitting(false);
    }
  }

  const boxStyle = boxCoords
    ? {
        left: Math.min(boxCoords.startX, boxCoords.currentX),
        top: Math.min(boxCoords.startY, boxCoords.currentY),
        width: Math.abs(boxCoords.currentX - boxCoords.startX),
        height: Math.abs(boxCoords.currentY - boxCoords.startY),
      }
    : null;

  return (
    <div className="relative">
      {/* Subtle Selection / Snipping Toolbar */}
      <div
        className="mb-5 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/70 bg-slate-950/40 px-3.5 py-2"
        data-no-snip="true"
      >
        <div className="text-[11px] text-slate-400 flex items-center gap-2">
          <span className="text-indigo-400">💡</span>
          <span>Highlight any text or drag a box over formulas & diagrams to clarify doubts.</span>
        </div>
        <button
          type="button"
          onClick={() => {
            setIsSnippingMode((prev) => !prev);
            setDoubtCard(null);
            setBoxCoords(null);
          }}
          className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${
            isSnippingMode
              ? "bg-indigo-600 text-white shadow-[0_0_12px_rgba(99,102,241,0.5)]"
              : "border border-slate-700/80 bg-slate-900/80 text-slate-300 hover:bg-slate-800 hover:text-white"
          }`}
          title="Drag a box over any content to ask a doubt or request clarification"
        >
          <span>✂️</span>
          <span>{isSnippingMode ? "Cancel Snipping (Esc)" : "Box Select"}</span>
        </button>
      </div>

      {isSnippingMode && (
        <div
          className="mb-3 rounded-xl border border-indigo-500/50 bg-indigo-950/40 p-2.5 text-xs text-indigo-200 flex items-center justify-between shadow-lg"
          data-no-snip="true"
        >
          <span className="flex items-center gap-2">
            <span className="animate-pulse">🎯</span>
            <span>
              <strong>Snipping Tool Active:</strong> Click and drag a box across any formula, paragraph, or graph.
            </span>
          </span>
          <button
            type="button"
            onClick={() => setIsSnippingMode(false)}
            className="text-xs text-indigo-300 hover:text-white underline font-semibold"
          >
            Cancel
          </button>
        </div>
      )}

      {/* Main article container with dark prose */}
      <article
        ref={articleRef}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        className={`relative prose prose-invert prose-slate max-w-none select-text prose-headings:font-display prose-headings:tracking-tight prose-h2:mt-8 prose-h2:mb-3 prose-h2:text-lg prose-h2:text-indigo-100 prose-h3:text-base prose-h3:text-slate-100 prose-p:text-slate-300 prose-p:leading-7 prose-li:text-slate-300 prose-strong:text-white ${
          isSnippingMode ? "cursor-crosshair select-none" : ""
        }`}
      >
        <ReactMarkdown
          remarkPlugins={[remarkMath, remarkGfm]}
          rehypePlugins={[rehypeKatex]}
          components={{
            table({ children }) {
              return (
                <div className="my-6 overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/60 shadow-lg">
                  <table className="w-full text-left text-xs text-slate-200 divide-y divide-slate-800">
                    {children}
                  </table>
                </div>
              );
            },
            thead({ children }) {
              return <thead className="bg-slate-900/90 text-slate-100 font-semibold">{children}</thead>;
            },
            th({ children }) {
              return (
                <th className="px-4 py-3 text-xs font-bold text-indigo-300 uppercase tracking-wider">
                  {children}
                </th>
              );
            },
            td({ children }) {
              return (
                <td className="px-4 py-3 text-xs text-slate-300 border-t border-slate-800/60">
                  {children}
                </td>
              );
            },
            tr({ children }) {
              return <tr className="hover:bg-slate-900/40 transition-colors">{children}</tr>;
            },
            code({ className, children, ...props }: any) {
              const match = /language-(\w+)/.exec(className || "");
              const codeContent = String(children).replace(/\n$/, "");
              const isInline = props.inline ?? (!match && !codeContent.includes("\n"));
              const trimmed = codeContent.trim();
              const firstToken = trimmed.split(/[\s\n]+/)[0]?.toLowerCase();
              const MERMAID_DIAGRAM_TYPES = new Set([
                "graph", "flowchart", "sequencediagram", "statediagram", "statediagram-v2",
                "erdiagram", "classdiagram", "journey", "gantt", "pie", "mindmap",
                "timeline", "gitgraph", "c4context", "zenuml", "sankey-beta", "xychart-beta"
              ]);
              const isMermaid =
                match?.[1]?.toLowerCase() === "mermaid" ||
                MERMAID_DIAGRAM_TYPES.has(firstToken);

              if (!isInline && isMermaid) {
                return (
                  <div
                    className="my-6 overflow-hidden rounded-xl border border-slate-800 bg-[#080d1a] p-4 shadow-xl"
                    data-no-snip="true"
                  >
                    <MermaidRenderer code={codeContent} />
                  </div>
                );
              }

              return isInline ? (
                <code className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-xs text-indigo-300" {...props}>
                  {children}
                </code>
              ) : (
                <div className="my-4 overflow-x-auto rounded-xl border border-slate-800 bg-[#080d1a] p-4 text-xs font-mono text-slate-300">
                  <code className={className} {...props}>
                    {children}
                  </code>
                </div>
              );
            },
          }}
        >
          {prepareMarkdown(lesson.markdown_body)}
        </ReactMarkdown>

        {lesson.visuals.map(renderVisual)}

        {/* Interactive Assessment Cards / Chapter Test History */}
        {lesson.test_cards && lesson.test_cards.length > 0 && (
          <section
            className="my-10 pt-8 border-t border-slate-800 space-y-6"
            data-no-snip="true"
          >
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <span className="text-xl">🗂️</span>
                <div>
                  <h3 className="text-sm font-bold text-slate-100 uppercase tracking-wider">
                    Interactive Assessment Cards & AI Explanations
                  </h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Saved attempts and in-depth AI concept re-explanations for this chapter.
                  </p>
                </div>
              </div>
              <span className="self-start sm:self-auto text-xs font-semibold px-2.5 py-1 rounded-full bg-indigo-950/70 border border-indigo-800/50 text-indigo-300">
                {lesson.test_cards.length} {lesson.test_cards.length === 1 ? "Test Saved" : "Tests Saved"}
              </span>
            </div>

            <div className="space-y-4">
              {lesson.test_cards.map((card, idx) => {
                const isExpanded =
                  expandedCardId === card.card_id || (expandedCardId === null && idx === 0);
                const testDate = new Date(card.created_at).toLocaleString(undefined, {
                  month: "short",
                  day: "numeric",
                  hour: "2-digit",
                  minute: "2-digit",
                });

                return (
                  <div
                    key={card.card_id}
                    className={`rounded-2xl border transition-all duration-200 overflow-hidden shadow-lg ${
                      isExpanded
                        ? "border-indigo-500/50 bg-slate-900/90 shadow-indigo-500/10"
                        : "border-slate-800/80 bg-slate-950/60 hover:border-slate-700"
                    }`}
                  >
                    {/* Card Header Bar */}
                    <div
                      onClick={() => setExpandedCardId(isExpanded ? "" : card.card_id)}
                      className="flex cursor-pointer items-center justify-between p-4 bg-slate-900/40 hover:bg-slate-800/50 transition select-none"
                    >
                      <div className="flex flex-wrap items-center gap-3">
                        <span className="text-sm font-bold text-slate-200">
                          Assessment #{lesson.test_cards!.length - idx}
                        </span>
                        <span className="capitalize text-[10px] font-semibold px-2 py-0.5 rounded-full border border-indigo-500/30 bg-indigo-950/50 text-indigo-300">
                          {card.difficulty}
                        </span>
                        <span
                          className={`text-xs font-bold px-2.5 py-0.5 rounded-full border ${
                            card.passed
                              ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/30"
                              : "bg-amber-500/20 text-amber-300 border-amber-500/30"
                          }`}
                        >
                          {card.score_percent.toFixed(0)}% • {card.passed ? "Passed 🎉" : "Needs Review"}
                        </span>
                        <span className="text-[11px] text-slate-500">
                          {testDate}
                        </span>
                      </div>

                      <div className="flex items-center gap-2">
                        {onDeleteCard && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              if (window.confirm("Are you sure you want to delete this saved test card and AI explanation?")) {
                                onDeleteCard(card.card_id);
                              }
                            }}
                            className="p-1.5 rounded-lg text-slate-500 hover:text-rose-400 hover:bg-rose-950/40 transition"
                            title="Delete this test card"
                          >
                            <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                            </svg>
                          </button>
                        )}
                        <span className="text-xs text-indigo-400 font-semibold hidden sm:inline">
                          {isExpanded ? "Collapse" : "Revisit & Review"}
                        </span>
                        <span className="text-slate-400 text-xs font-bold transition-transform duration-200">
                          {isExpanded ? "▲" : "▼"}
                        </span>
                      </div>
                    </div>

                    {/* Card Body */}
                    {isExpanded && (
                      <div className="p-5 border-t border-slate-800 space-y-5">
                        {/* 1. AI Concept Re-Explanation */}
                        <div className="rounded-xl border border-indigo-500/30 bg-gradient-to-br from-indigo-950/40 to-slate-950/80 p-4 space-y-3">
                          <div className="flex items-center gap-2 border-b border-indigo-900/50 pb-2">
                            <span className="text-base">🧠</span>
                            <h4 className="text-xs font-bold uppercase tracking-wider text-indigo-200">
                              AI Concept Re-Explanation & Mental Models
                            </h4>
                          </div>
                          <div className="text-xs sm:text-sm text-slate-200 leading-relaxed space-y-2">
                            <MarkdownText content={card.concept_re_explanation} />
                          </div>
                        </div>

                        {/* 2. Questions Review Breakdown */}
                        {card.questions_review && card.questions_review.length > 0 && (
                          <div className="space-y-3">
                            <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                              <span>📋</span> Questions & Responses Breakdown:
                            </h4>
                            <div className="space-y-2.5">
                              {card.questions_review.map((q, qIdx) => (
                                <div
                                  key={q.question_id || qIdx}
                                  className={`rounded-xl border p-3.5 space-y-2 ${
                                    q.is_correct
                                      ? "border-emerald-500/20 bg-emerald-950/10"
                                      : "border-amber-500/30 bg-amber-950/15"
                                  }`}
                                >
                                  <div className="flex items-start justify-between gap-2">
                                    <div className="text-xs font-semibold text-slate-200 flex-1">
                                      <span className="text-indigo-400 mr-1.5 font-bold">{qIdx + 1}.</span>
                                      <MarkdownText content={q.prompt} inline />
                                    </div>
                                    <span
                                      className={`text-[10px] font-bold px-2 py-0.5 rounded shrink-0 border ${
                                        q.is_correct
                                          ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                                          : "bg-amber-500/20 text-amber-300 border-amber-500/40"
                                      }`}
                                    >
                                      {q.is_correct ? "✓ Correct" : "✕ Flagged"}
                                    </span>
                                  </div>

                                  <div className="text-[11px] sm:text-xs grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 border-t border-slate-800/60 text-slate-300">
                                    <div>
                                      <span className="text-slate-500 block font-medium">Your Response:</span>
                                      <span className={q.is_correct ? "text-emerald-200 font-medium" : "text-amber-200"}>
                                        <MarkdownText content={q.user_answer || "None"} inline />
                                      </span>
                                    </div>
                                    <div>
                                      <span className="text-slate-500 block font-medium">Correct / Target Concept:</span>
                                      <span className="text-slate-200 font-medium">
                                        <MarkdownText content={q.correct_answer || "N/A"} inline />
                                      </span>
                                    </div>
                                  </div>

                                  {q.explanation && (
                                    <div className="text-[11px] text-slate-400 bg-slate-950/50 p-2 rounded border border-slate-800/80">
                                      <span className="text-indigo-400 font-medium mr-1">Note:</span>
                                      <MarkdownText content={q.explanation} inline />
                                    </div>
                                  )}
                                </div>
                              ))}
                            </div>
                          </div>
                        )}

                        {/* 3. Retake Action Button */}
                        {onRetakeAssessment && (
                          <div className="flex items-center justify-end pt-2 border-t border-slate-800">
                            <button
                              type="button"
                              onClick={() => onRetakeAssessment(card.difficulty)}
                              className="flex items-center gap-1.5 rounded-xl border border-indigo-500/40 bg-indigo-950/60 hover:bg-indigo-900/60 px-4 py-2 text-xs font-bold text-indigo-200 transition shadow-sm"
                            >
                              <span>Practice Again with Fresh Questions</span>
                              <span>→</span>
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* Dragging Box Selection Rectangle Overlay */}
        {boxStyle && (
          <div
            style={boxStyle}
            className="absolute pointer-events-none border-2 border-dashed border-indigo-400 bg-indigo-500/20 z-20 rounded-lg shadow-[0_0_15px_rgba(99,102,241,0.3)]"
          />
        )}

        {/* In-Node Doubt / Rephrase Clarification Card */}
        {doubtCard && (
          <div
            data-no-snip="true"
            style={{ top: doubtCard.top, left: doubtCard.left }}
            className="absolute z-30 w-80 sm:w-96 rounded-2xl border border-slate-700/80 bg-[#0f172a]/95 p-4 shadow-2xl backdrop-blur-xl transition"
          >
            <div className="flex items-center justify-between border-b border-slate-800 pb-2 mb-2.5">
              <span className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
                <span>💬</span> Ask Doubt / Clarify This Section
              </span>
              <button
                type="button"
                onClick={() => setDoubtCard(null)}
                className="text-slate-400 hover:text-slate-200 text-xs font-bold"
              >
                ✕
              </button>
            </div>

            <div className="mb-2.5 rounded-lg bg-slate-950/70 border border-slate-800/80 p-2 text-[11px] text-slate-300 max-h-20 overflow-y-auto italic">
              &quot;{doubtCard.text.slice(0, 160)}
              {doubtCard.text.length > 160 ? "…" : ""}&quot;
            </div>

            <div className="mb-3">
              <label htmlFor="doubt-input" className="block text-[11px] font-medium text-slate-400 mb-1">
                What is your doubt or what should be clarified?
              </label>
              <textarea
                id="doubt-input"
                rows={2}
                value={doubtText}
                onChange={(e) => setDoubtText(e.target.value)}
                placeholder="e.g., Why does the sign change? Can you explain with a simpler analogy?"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 text-xs text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => handleSubmitDoubt(true)}
                className="rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 transition"
                title="Rephrase with an intuitive analogy"
              >
                Explain Simply
              </button>

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={isSubmitting}
                  onClick={() => setDoubtCard(null)}
                  className="rounded-lg px-2.5 py-1.5 text-xs text-slate-400 hover:text-slate-200 transition"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={isSubmitting}
                  onClick={() => handleSubmitDoubt(false)}
                  className="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:bg-indigo-900/50 shadow-sm transition"
                >
                  {isSubmitting ? (
                    <>
                      <span className="animate-spin inline-block h-3 w-3 border-2 border-white border-t-transparent rounded-full" />
                      <span>Clarifying…</span>
                    </>
                  ) : (
                    <span>Ask Doubt →</span>
                  )}
                </button>
              </div>
            </div>
          </div>
        )}
      </article>
    </div>
  );
}