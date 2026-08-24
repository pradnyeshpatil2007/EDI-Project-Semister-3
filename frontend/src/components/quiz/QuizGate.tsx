// ====================================================================================
// frontend/src/components/quiz/QuizGate.tsx
// ====================================================================================

/**
 * frontend/src/components/quiz/QuizGate.tsx
 *
 * The assessment gate UI. Collects MCQ selections + the subjective free-text
 * answer + which hint tiers were revealed, submits via api_client.submitQuiz,
 * and reports the QuizResult upward so the parent page can react to the
 * COMPLETED / REMEDIATION / HUMAN_REVIEW branch.
 *
 * HINT COUNT: mirrors agent_quiz.py's AHDP_HINT_COUNT constant (4) — PublicQuizPackage
 * carries no hint-count field of its own (hints aren't exposed on it at all; see
 * the flagged backend gap at the end of this response), so this is hardcoded to
 * match the backend's fixed constant rather than derived from quiz data.
 *
 * HINT TEXT FETCH: fetchHintText below calls a hint-retrieval endpoint
 * (GET /api/quiz/{nodeId}/hint/{tierIndex}) that does NOT exist in routes_quiz.py
 * as currently written — deliberately NOT added to the shared api_client.ts
 * (already finalized) so this gap stays visibly local to this one component
 * rather than looking like a real, working client method. See the flagged note
 * at the end of this response for the full scope of the issue and two ways to fix it.
 */

"use client";

import { useState } from "react";
import type { PublicQuizPackage, QuizResult, QuizSubmission } from "@/types";
import { ApiError, submitQuiz } from "@/lib/api_client";
import HintAccordion from "./HintAccordion";

// Mirrors backend/app/agents/agent_quiz.py's AHDP_HINT_COUNT. Keep these in sync
// manually until/unless PublicQuizPackage grows a hint_count field of its own.
const AHDP_HINT_COUNT = 4;

const BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

interface QuizGateProps {
  nodeId: string;
  quiz: PublicQuizPackage;
  onResult: (result: QuizResult) => void;
}

export default function QuizGate({ nodeId, quiz, onResult }: QuizGateProps) {
  const [mcqAnswers, setMcqAnswers] = useState<Record<string, number>>({});
  const [subjectiveAnswer, setSubjectiveAnswer] = useState("");
  const [hintsUsed, setHintsUsed] = useState<string[]>([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const allMcqsAnswered = quiz.mcqs.every((mcq) => mcqAnswers[mcq.question_id] !== undefined);
  const subjectiveComplete = subjectiveAnswer.trim().length > 0;
  const canSubmit = allMcqsAnswered && subjectiveComplete && !isSubmitting;

  function handleMcqSelect(questionId: string, optionIndex: number) {
    setMcqAnswers((prev) => ({ ...prev, [questionId]: optionIndex }));
  }

  function handleHintRevealed(tierIndex: number) {
    setHintsUsed((prev) => (prev.includes(String(tierIndex)) ? prev : [...prev, String(tierIndex)]));
  }

  // NOT part of api_client.ts — see module docstring. Uses the same BASE_URL /
  // error-shape conventions as that file so it's a drop-in move once the
  // backend endpoint exists.
  async function fetchHintText(tierIndex: number): Promise<string> {
    // We now have the hints directly in the quiz package!
    return Promise.resolve(quiz.hint_texts[tierIndex]);
  }

  async function handleSubmit() {
    if (!canSubmit) return;
    setIsSubmitting(true);
    setSubmitError(null);

    const submission: QuizSubmission = {
      quiz_id: quiz.quiz_id,
      mcq_answers: mcqAnswers,
      subjective_answer_text: subjectiveAnswer,
      hints_used: hintsUsed,
    };

    try {
      const result = await submitQuiz(nodeId, submission);
      onResult(result);
    } catch (err) {
      if (err instanceof ApiError && err.isConflict) {
        setSubmitError("This quiz is out of date — please reopen the lesson to get the current version.");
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
      <div className="space-y-4">
        {quiz.mcqs.map((mcq, index) => (
          <fieldset key={mcq.question_id} className="rounded-lg border border-gray-200 p-4">
            <legend className="px-1 text-sm font-semibold text-gray-800">
              {index + 1}. {mcq.prompt}
            </legend>
            <div className="mt-2 space-y-1.5">
              {mcq.options.map((option, optionIndex) => (
                <label
                  key={optionIndex}
                  className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-sm text-gray-700 hover:bg-gray-50"
                >
                  <input
                    type="radio"
                    name={`mcq-${mcq.question_id}`}
                    checked={mcqAnswers[mcq.question_id] === optionIndex}
                    onChange={() => handleMcqSelect(mcq.question_id, optionIndex)}
                    className="h-4 w-4"
                  />
                  {option}
                </label>
              ))}
            </div>
          </fieldset>
        ))}
      </div>

      <div className="rounded-lg border border-gray-200 p-4">
        <label htmlFor="subjective-answer" className="block text-sm font-semibold text-gray-800">
          {quiz.subjective_prompt}
        </label>
        <textarea
          id="subjective-answer"
          value={subjectiveAnswer}
          onChange={(e) => setSubjectiveAnswer(e.target.value)}
          rows={6}
          placeholder="Write out your reasoning step by step…"
          className="mt-2 w-full rounded-md border border-gray-300 p-2 text-sm focus:border-blue-500 focus:outline-none"
        />

        <div className="mt-4">
          <HintAccordion hintCount={AHDP_HINT_COUNT} onReveal={handleHintRevealed} fetchHintText={fetchHintText} />
        </div>
      </div>

      {submitError && (
        <p role="alert" className="text-sm text-red-600">
          {submitError}
        </p>
      )}

      <button
        type="button"
        onClick={handleSubmit}
        disabled={!canSubmit}
        className={[
          "w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white transition-colors",
          canSubmit ? "cursor-pointer bg-blue-600 hover:bg-blue-700" : "cursor-not-allowed bg-gray-300",
        ].join(" ")}
      >
        {isSubmitting ? "Submitting…" : "Submit Quiz"}
      </button>
    </div>
  );
}