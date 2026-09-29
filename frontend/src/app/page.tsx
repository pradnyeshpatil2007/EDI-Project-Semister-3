// ====================================================================================
// frontend/src/app/page.tsx
// ====================================================================================

/**
 * frontend/src/app/page.tsx
 *
 * Onboarding landing page (Step 4.1). Collects academic status/age, interests &
 * analogies, learning habits, topic, and time budget, then kicks off course
 * generation via startCourse().
 *
 * SESSION HANDOFF NOTE: routes_course.py has no GET /api/course/{id} endpoint —
 * only POST /start, GET /{id}/node/{id}, and POST /{id}/node/{id}/rephrase exist.
 * That means the workspace page (course/[id]/page.tsx) has no way to fetch the
 * CourseGraph on its own if the user navigates there directly or refreshes.
 * As a pragmatic bridge given that gap, this page stashes the freshly-generated
 * CourseGraph into sessionStorage (keyed by course_id) immediately before
 * navigating — the workspace page reads that as its only source for initial
 * graph state. This is a client-side workaround, not a real fix; see the
 * flagged note at the end of this response for what a proper fix looks like.
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ApiError, startCourse } from "@/lib/api_client";

export default function OnboardingPage() {
  const router = useRouter();

  const [academicStatusAndAge, setAcademicStatusAndAge] = useState("");
  const [interestsInput, setInterestsInput] = useState("");
  const [learningHabits, setLearningHabits] = useState("");
  const [topic, setTopic] = useState("");
  const [timeBudgetMinutes, setTimeBudgetMinutes] = useState(45);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canSubmit =
    academicStatusAndAge.trim().length > 0 &&
    learningHabits.trim().length > 0 &&
    topic.trim().length > 0 &&
    timeBudgetMinutes > 0 &&
    !isSubmitting;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canSubmit) return;

    setIsSubmitting(true);
    setError(null);

    const interests = interestsInput
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    try {
      const { course_graph } = await startCourse({
        profile: {
          user_id: crypto.randomUUID(),
          academic_status_and_age: academicStatusAndAge.trim(),
          interests_and_analogies: interests,
          learning_habits: learningHabits.trim(),
        },
        topic: topic.trim(),
        time_budget_minutes: timeBudgetMinutes,
      });

      // Bridges the missing GET /api/course/{id} endpoint — see module docstring.
      sessionStorage.setItem(`course:${course_graph.course_id}`, JSON.stringify(course_graph));

      router.push(`/course/${course_graph.course_id}`);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Something went wrong generating your course. Please try again.");
      }
      setIsSubmitting(false);
    }
  }

  return (
    <main className="mx-auto max-w-xl px-6 py-12">
      <h1 className="text-2xl font-bold text-gray-900">Let&apos;s build your course</h1>
      <p className="mt-1 text-sm text-gray-500">
        Tell us a bit about yourself and what you want to learn.
      </p>

      <form onSubmit={handleSubmit} className="mt-8 space-y-6">
        <div>
          <label htmlFor="academic-status" className="block text-sm font-medium text-gray-700">
            Academic status &amp; age
          </label>
          <input
            id="academic-status"
            type="text"
            value={academicStatusAndAge}
            onChange={(e) => setAcademicStatusAndAge(e.target.value)}
            placeholder="e.g. 10th-grade computer engineering enthusiast"
            className="mt-1 w-full rounded-md border border-gray-300 p-2 text-sm focus:border-blue-500 focus:outline-none"
            required
          />
        </div>

        <div>
          <label htmlFor="interests" className="block text-sm font-medium text-gray-700">
            Interests &amp; analogies (comma-separated)
          </label>
          <input
            id="interests"
            type="text"
            value={interestsInput}
            onChange={(e) => setInterestsInput(e.target.value)}
            placeholder="e.g. gaming mechanics, sports tactics, code snippets"
            className="mt-1 w-full rounded-md border border-gray-300 p-2 text-sm focus:border-blue-500 focus:outline-none"
          />
        </div>

        <div>
          <label htmlFor="learning-habits" className="block text-sm font-medium text-gray-700">
            Learning habits
          </label>
          <textarea
            id="learning-habits"
            value={learningHabits}
            onChange={(e) => setLearningHabits(e.target.value)}
            rows={3}
            placeholder="e.g. Prefers step-by-step visual breakdowns over dense prose"
            className="mt-1 w-full rounded-md border border-gray-300 p-2 text-sm focus:border-blue-500 focus:outline-none"
            required
          />
        </div>

        <div>
          <label htmlFor="topic" className="block text-sm font-medium text-gray-700">
            What do you want to learn?
          </label>
          <input
            id="topic"
            type="text"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="e.g. Quadratic Equations"
            className="mt-1 w-full rounded-md border border-gray-300 p-2 text-sm focus:border-blue-500 focus:outline-none"
            required
          />
        </div>

        <div>
          <label htmlFor="time-budget" className="block text-sm font-medium text-gray-700">
            Time budget (minutes)
          </label>
          <input
            id="time-budget"
            type="number"
            min={5}
            step={5}
            value={timeBudgetMinutes}
            onChange={(e) => setTimeBudgetMinutes(Number(e.target.value))}
            className="mt-1 w-32 rounded-md border border-gray-300 p-2 text-sm focus:border-blue-500 focus:outline-none"
            required
          />
        </div>

        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={!canSubmit}
          className={[
            "w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white transition-colors",
            canSubmit ? "cursor-pointer bg-blue-600 hover:bg-blue-700" : "cursor-not-allowed bg-gray-300",
          ].join(" ")}
        >
          {isSubmitting ? "Generating your course…" : "Generate Course"}
        </button>
      </form>
    </main>
  );
}