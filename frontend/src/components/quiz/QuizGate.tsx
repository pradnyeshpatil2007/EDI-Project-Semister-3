/**
 * frontend/src/components/quiz/QuizGate.tsx
 *
 * The assessment gate UI. Collects MCQ selections + the subjective free-text
 * answer + which hint tiers were revealed, submits via api_client.submitQuiz,
 * and reports the QuizResult upward so the parent page can react to the
 * COMPLETED / REMEDIATION / HUMAN_REVIEW branch.
 */
"use client";
import { useState } from "react";
import type { PublicQuizPackage, QuizResult } from "@/types";
import { submitQuiz } from "@/lib/api_client";
import HintAccordion from "./HintAccordion";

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

  async function handleSubmit() {
    setIsSubmitting(true);
    try {
      const result = await submitQuiz(nodeId, {
        quiz_id: quiz.quiz_id,
        mcq_answers: mcqAnswers,
        subjective_answer_text: subjectiveAnswer,
        hints_used: hintsUsed,
      });
      onResult(result);
    } finally {
      setIsSubmitting(false);
    }
  }

  // TODO: render quiz.mcqs as radio groups writing into mcqAnswers
  // TODO: render a textarea for subjectiveAnswer
  // TODO: render <HintAccordion .../> feeding into hintsUsed
  // TODO: submit button calling handleSubmit, disabled while isSubmitting
  return null;
}