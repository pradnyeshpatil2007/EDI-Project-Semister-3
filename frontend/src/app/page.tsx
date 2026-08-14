/**
 * frontend/src/app/page.tsx
 *
 * Onboarding landing page (Step 4.1). Collects academic status/age, interests &
 * analogies, learning habits, topic, and time budget, then kicks off course
 * generation via startCourse().
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { startCourse } from "@/lib/api_client";

export default function OnboardingPage() {
  const router = useRouter();
  const [academicStatusAndAge, setAcademicStatusAndAge] = useState("");
  const [interests, setInterests] = useState<string[]>([]);
  const [learningHabits, setLearningHabits] = useState("");
  const [topic, setTopic] = useState("");
  const [timeBudgetMinutes, setTimeBudgetMinutes] = useState(45);
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit() {
    setIsSubmitting(true);
    try {
      // TODO: const { course_graph } = await startCourse({
      //   profile: { user_id: crypto.randomUUID(), academic_status_and_age: academicStatusAndAge,
      //              interests_and_analogies: interests, learning_habits: learningHabits },
      //   topic, time_budget_minutes: timeBudgetMinutes,
      // });
      // TODO: router.push(`/course/${course_graph.course_id}`);
    } finally {
      setIsSubmitting(false);
    }
  }

  // TODO: render form inputs for each field above, wired to their setState functions
  return null;
}