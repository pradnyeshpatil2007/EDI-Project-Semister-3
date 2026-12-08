// ====================================================================================
// frontend/src/components/quiz/QuizGate.tsx
// ====================================================================================

/**
 * frontend/src/components/quiz/QuizGate.tsx
 *
 * The assessment gate UI supporting all question types:
 * 1. Multiple Choice Questions (MCQs) with LaTeX / Markdown rendering.
 * 2. Subjective / Proof / Derivation questions with text reasoning & photo solution upload.
 * 3. Match the Following questions with interactive pairing dropdowns.
 * 4. Applied Case Study questions with real-world scenarios and analytical response fields.
 *
 * All text and math expressions are rendered through MarkdownText (KaTeX)
 * rather than raw strings to ensure clean mathematical notation ($...$, \frac, etc.).
 */

"use client";

import { useState } from "react";
import type { PublicQuizPackage, QuizResult, QuizSubmission } from "@/types";
import { ApiError, submitQuiz } from "@/lib/api_client";
import MarkdownText from "@/components/common/MarkdownText";
import HintAccordion from "./HintAccordion";

const AHDP_HINT_COUNT = 4;

interface QuizGateProps {
  nodeId: string;
  quiz: PublicQuizPackage;
  onResult: (result: QuizResult) => void;
}

export default function QuizGate({ nodeId, quiz, onResult }: QuizGateProps) {
  const [mcqAnswers, setMcqAnswers] = useState<Record<string, number>>({});
  const [subjectiveAnswer, setSubjectiveAnswer] = useState("");
  const [subjectiveImage, setSubjectiveImage] = useState<string | null>(null);
  const [hintsUsed, setHintsUsed] = useState<string[]>([]);
  const [matchAnswers, setMatchAnswers] = useState<Record<string, Record<string, string>>>({});
  const [caseStudyAnswers, setCaseStudyAnswers] = useState<Record<string, string>>({});
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  // Validation across all present question types
  const allMcqsAnswered =
    !quiz.mcqs || quiz.mcqs.length === 0 || quiz.mcqs.every((mcq) => mcqAnswers[mcq.question_id] !== undefined);

  const subjectiveComplete =
    !quiz.subjective_prompt || subjectiveAnswer.trim().length > 0 || Boolean(subjectiveImage);

  const allMatchAnswered =
    !quiz.match_questions ||
    quiz.match_questions.length === 0 ||
    quiz.match_questions.every((mq) =>
      mq.left_items.every((left) => Boolean(matchAnswers[mq.question_id]?.[left]))
    );

  const allCaseStudiesAnswered =
    !quiz.case_studies ||
    quiz.case_studies.length === 0 ||
    quiz.case_studies.every((cs) => Boolean(caseStudyAnswers[cs.question_id]?.trim()));

  const canSubmit =
    allMcqsAnswered && subjectiveComplete && allMatchAnswered && allCaseStudiesAnswered && !isSubmitting;

  function handleMcqSelect(questionId: string, optionIndex: number) {
    setMcqAnswers((prev) => ({ ...prev, [questionId]: optionIndex }));
  }

  function handleMatchSelect(questionId: string, leftItem: string, selectedRight: string) {
    setMatchAnswers((prev) => ({
      ...prev,
      [questionId]: {
        ...(prev[questionId] || {}),
        [leftItem]: selectedRight,
      },
    }));
  }

  function handleCaseStudyChange(questionId: string, text: string) {
    setCaseStudyAnswers((prev) => ({ ...prev, [questionId]: text }));
  }

  function handleHintRevealed(tierIndex: number) {
    setHintsUsed((prev) => (prev.includes(String(tierIndex)) ? prev : [...prev, String(tierIndex)]));
  }

  function handleImageSelect(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        setSubjectiveImage(reader.result);
      }
    };
    reader.readAsDataURL(file);
  }

  async function fetchHintText(tierIndex: number): Promise<string> {
    if (quiz.hint_texts && quiz.hint_texts[tierIndex]) {
      return Promise.resolve(quiz.hint_texts[tierIndex]);
    }
    return Promise.resolve("No hint available for this tier.");
  }

  async function handleSubmit() {
    if (!canSubmit) return;
    setIsSubmitting(true);
    setSubmitError(null);

    const submission: QuizSubmission = {
      quiz_id: quiz.quiz_id,
      mcq_answers: mcqAnswers,
      subjective_answer_text: subjectiveAnswer,
      subjective_image_base64: subjectiveImage ?? undefined,
      hints_used: hintsUsed,
      match_answers: matchAnswers,
      case_study_answers: caseStudyAnswers,
    };

    try {
      const result = await submitQuiz(nodeId, submission);
      onResult(result);
    } catch (err) {
      if (err instanceof ApiError && err.isConflict) {
        setSubmitError("This quiz session has expired — please reopen the lesson to get the current version.");
      } else if (err instanceof ApiError) {
        setSubmitError(err.message);
      } else {
        setSubmitError("Something went wrong submitting your answers. Please try again.");
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div className="space-y-6">
      {/* Quiz Header & Difficulty Tag */}
      {quiz.difficulty && (
        <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
          <span className="text-xs font-bold uppercase tracking-wider text-slate-400">
            Assessment Gate
          </span>
          <span className="inline-flex items-center rounded-full bg-indigo-500/15 px-3 py-0.5 text-xs font-semibold text-indigo-300 capitalize border border-indigo-500/30">
            {quiz.difficulty} Level
          </span>
        </div>
      )}

      {/* 1. Multiple Choice Questions */}
      {quiz.mcqs && quiz.mcqs.length > 0 && (
        <div className="space-y-4">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
            Multiple Choice Questions
          </h3>
          {quiz.mcqs.map((mcq, index) => (
            <fieldset
              key={mcq.question_id}
              className="rounded-xl border border-slate-800/90 p-4 bg-slate-900/60 backdrop-blur-sm shadow-md"
            >
              <legend className="px-2 text-sm font-semibold text-slate-200">
                <span className="mr-1 text-indigo-400 font-bold">{index + 1}.</span>
                <MarkdownText content={mcq.prompt} inline />
              </legend>
              <div className="mt-3 space-y-2">
                {mcq.options.map((option, optionIndex) => {
                  const isSelected = mcqAnswers[mcq.question_id] === optionIndex;
                  return (
                    <label
                      key={optionIndex}
                      className={`group flex cursor-pointer items-center gap-3.5 rounded-lg border px-3.5 py-3 text-xs sm:text-sm transition-all duration-150 ${
                        isSelected
                          ? "border-indigo-500 bg-indigo-950/40 text-indigo-100 font-medium shadow-sm shadow-indigo-950/50"
                          : "border-slate-800/80 bg-slate-950/40 hover:bg-slate-800/50 hover:border-slate-700 text-slate-300"
                      }`}
                    >
                      <input
                        type="radio"
                        name={`mcq-${mcq.question_id}`}
                        checked={isSelected}
                        onChange={() => handleMcqSelect(mcq.question_id, optionIndex)}
                        className="h-4 w-4 shrink-0 text-indigo-600 focus:ring-indigo-500 border-slate-700 bg-slate-900"
                      />
                      <div className="flex-1 overflow-x-auto py-0.5 text-slate-200">
                        <MarkdownText content={option} inline />
                      </div>
                    </label>
                  );
                })}
              </div>
            </fieldset>
          ))}
        </div>
      )}

      {/* 2. Match the Following Questions */}
      {quiz.match_questions && quiz.match_questions.length > 0 && (
        <div className="space-y-4">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
            Match the Following
          </h3>
          {quiz.match_questions.map((mq, qIdx) => (
            <div
              key={mq.question_id}
              className="rounded-xl border border-slate-800/90 p-4 bg-slate-900/60 backdrop-blur-sm shadow-md space-y-3"
            >
              <div className="text-sm font-semibold text-slate-200">
                <span className="mr-1 text-indigo-400 font-bold">M{qIdx + 1}.</span>
                <MarkdownText content={mq.prompt} inline />
              </div>
              <div className="grid grid-cols-1 gap-2.5">
                {mq.left_items.map((left, idx) => (
                  <div
                    key={idx}
                    className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-2.5 rounded-lg border border-slate-800/80 bg-slate-950/50"
                  >
                    <div className="text-xs sm:text-sm font-medium text-slate-200 flex-1">
                      <span className="text-xs font-bold text-indigo-400 mr-2">[{idx + 1}]</span>
                      <MarkdownText content={left} inline />
                    </div>
                    <div className="sm:w-64">
                      <select
                        aria-label={`Match for item ${idx + 1}`}
                        value={matchAnswers[mq.question_id]?.[left] || ""}
                        onChange={(e) => handleMatchSelect(mq.question_id, left, e.target.value)}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
                      >
                        <option value="">-- Select Match --</option>
                        {mq.right_items.map((right, rIdx) => (
                          <option key={rIdx} value={right}>
                            {right}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 3. Case Studies / Applied Problem Solving */}
      {quiz.case_studies && quiz.case_studies.length > 0 && (
        <div className="space-y-4">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
            Case Study Analysis
          </h3>
          {quiz.case_studies.map((cs, cIdx) => (
            <div
              key={cs.question_id}
              className="rounded-xl border border-indigo-500/30 bg-slate-900/60 p-4 shadow-md space-y-3"
            >
              <div className="rounded-lg border border-indigo-500/20 bg-indigo-950/30 p-3">
                <span className="text-[10px] font-bold uppercase tracking-wider text-indigo-300 block mb-1">
                  Scenario {cIdx + 1}
                </span>
                <MarkdownText content={cs.scenario} className="text-xs sm:text-sm text-slate-300" />
              </div>

              <div className="text-xs sm:text-sm font-semibold text-slate-100">
                <span className="text-indigo-400 font-bold mr-1">Challenge:</span>
                <MarkdownText content={cs.prompt} inline />
              </div>

              <textarea
                rows={4}
                value={caseStudyAnswers[cs.question_id] || ""}
                onChange={(e) => handleCaseStudyChange(cs.question_id, e.target.value)}
                placeholder="Write your detailed analysis, deduction, or proposed solution here…"
                className="w-full rounded-lg border border-slate-700 bg-slate-950/60 p-3 text-xs sm:text-sm text-slate-200 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          ))}
        </div>
      )}

      {/* 4. Subjective / Proof / Derivation Question */}
      {quiz.subjective_prompt && (
        <div className="rounded-xl border border-slate-800/90 p-4 bg-slate-900/60 backdrop-blur-sm shadow-md space-y-3">
          <div className="text-sm font-semibold text-slate-200">
            <span className="text-xs font-bold uppercase tracking-wider text-indigo-400 block mb-1">
              Subjective Reasoning & Derivation
            </span>
            <MarkdownText content={quiz.subjective_prompt} />
          </div>

          <textarea
            id="subjective-answer"
            value={subjectiveAnswer}
            onChange={(e) => setSubjectiveAnswer(e.target.value)}
            rows={5}
            placeholder="Write out your reasoning or mathematical derivation step-by-step (or upload a photo of your handwritten work below)…"
            className="w-full rounded-lg border border-slate-700 bg-slate-950/60 p-3 text-xs sm:text-sm text-slate-200 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
          />

          {/* Solution Image Upload */}
          <div className="border-t border-slate-800/80 pt-3">
            <label className="block text-xs font-medium text-slate-400">
              📷 Upload photo of your handwritten solution (optional):
            </label>
            <input
              type="file"
              accept="image/*"
              onChange={handleImageSelect}
              className="mt-1.5 block text-xs text-slate-400 file:mr-2 file:rounded-lg file:border file:border-slate-700 file:bg-slate-800 file:px-2.5 file:py-1 file:text-xs file:font-medium file:text-slate-200 hover:file:bg-slate-700"
            />
            {subjectiveImage && (
              <div className="mt-2.5 flex items-center gap-3">
                <img
                  src={subjectiveImage}
                  alt="Uploaded handwritten solution preview"
                  className="h-20 w-auto rounded-lg border border-slate-700 object-contain shadow-sm"
                />
                <button
                  type="button"
                  onClick={() => setSubjectiveImage(null)}
                  className="text-xs text-rose-400 underline hover:text-rose-300 font-medium"
                >
                  Remove image
                </button>
              </div>
            )}
          </div>

          {/* AHDP Progressive Hints */}
          {quiz.hint_texts && quiz.hint_texts.length > 0 && (
            <div className="mt-3 border-t border-slate-800/80 pt-3">
              <HintAccordion
                hintCount={Math.min(AHDP_HINT_COUNT, quiz.hint_texts.length)}
                onReveal={handleHintRevealed}
                fetchHintText={fetchHintText}
              />
            </div>
          )}
        </div>
      )}

      {submitError && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-300">
          {submitError}
        </div>
      )}

      <button
        type="button"
        onClick={handleSubmit}
        disabled={!canSubmit}
        className={`w-full rounded-xl px-5 py-3 text-xs font-bold text-white shadow-lg transition ${
          canSubmit
            ? "cursor-pointer bg-gradient-to-r from-indigo-600 to-purple-600 hover:opacity-95 shadow-indigo-600/30"
            : "cursor-not-allowed bg-slate-800 text-slate-500 opacity-60"
        }`}
      >
        {isSubmitting ? "Evaluating Solutions…" : "Submit Assessment →"}
      </button>
    </div>
  );
}