"use client";

import ReactMarkdown from "react-markdown";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";

export function formatLatexMath(raw: string): string {
  if (!raw || typeof raw !== "string") return "";

  // 1. Convert bracket/parenthesis delimiters to dollar delimiters
  let text = raw
    .replace(/\\\[([\s\S]*?)\\\]/g, (_, math) => `$$${math}$$`)
    .replace(/\\\(([\s\S]*?)\\\)/g, (_, math) => `$${math}$`);

  // 2. Detect un-enclosed LaTeX commands (e.g. \frac, \sqrt, \pm)
  const hasLatexCommand = /\\[a-zA-Z]+/.test(text);
  const hasDollar = text.includes("$");

  if (hasLatexCommand && !hasDollar) {
    // Check if it's a math expression / option (e.g. "x = -\frac{b}{2a}") vs English prose
    const words = text.trim().split(/\s+/);
    const nonMathWords = words.filter(
      (w) => w.length > 3 && !w.startsWith("\\") && !/[0-9=+\-*/^_()]/.test(w)
    );
    // If few or no normal text words, treat the entire string as a math formula
    if (nonMathWords.length <= 2) {
      return `$${text.trim()}$`;
    }

    // Otherwise, wrap individual bare LaTeX expressions in $ ... $
    text = text.replace(
      /(?<!\$)(?:[a-zA-Z0-9_]*\s*=\s*)?\\(?:frac|sqrt|pm|mp|times|cdot|div|sum|prod|int|lim|to|alpha|beta|gamma|delta|theta|lambda|pi|sigma|omega|le|ge|neq|approx|infty|quad)\b(?:\{[^{}]*\}|[^{}\s$])*(?:\s*[+\-*/=]\s*(?:\{[^{}]*\}|[^{}\s$])+)*(?!\$)/g,
      (m) => `$${m.trim()}$`
    );
  }

  return text;
}

interface MarkdownTextProps {
  content: string;
  className?: string;
  inline?: boolean;
}

export default function MarkdownText({ content, className = "", inline = false }: MarkdownTextProps) {
  if (!content) return null;

  const formattedContent = formatLatexMath(content);

  return (
    <span className={`inline-markdown text-inherit leading-normal ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          p: ({ node, ...props }) => (inline ? <span {...props} /> : <p className="my-1" {...props} />),
        }}
      >
        {formattedContent}
      </ReactMarkdown>
    </span>
  );
}
