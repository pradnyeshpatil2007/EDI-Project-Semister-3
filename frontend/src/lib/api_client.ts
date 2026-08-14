/**
 * frontend/src/lib/api_client.ts
 *
 * Thin fetch wrapper around routes_course.py / routes_quiz.py. Every function here
 * corresponds 1:1 to a FastAPI route — keep it that way so the mapping stays obvious.
 */

import type {
  NodeContentResponse,
  PublicQuizPackage,
  QuizResult,
  QuizSubmission,
  StartCourseRequest,
  StartCourseResponse,
  LessonContent,
} from "@/types";

const BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // TODO: fetch(`${BASE_URL}${path}`, { headers: {"Content-Type": "application/json"}, ...init })
  // TODO: if (!res.ok) throw new ApiError(res.status, await res.text())
  // TODO: return res.json() as Promise<T>
  throw new Error("Not implemented");
}

/** POST /api/course/start — Step 4.1-4.2 onboarding submit. */
export function startCourse(payload: StartCourseRequest): Promise<StartCourseResponse> {
  return request("/api/course/start", { method: "POST", body: JSON.stringify(payload) });
}

/** GET /api/course/{courseId}/node/{nodeId} — Step 4.4-4.5 lazy node open.
 * Callers should catch a 423 (node still LOCKED) distinctly from other errors. */
export function openNode(courseId: string, nodeId: string): Promise<NodeContentResponse> {
  return request(`/api/course/${courseId}/node/${nodeId}`);
}

/** POST /api/course/{courseId}/node/{nodeId}/rephrase — Step 4.6 highlight handler. */
export function requestRephrase(
  courseId: string,
  nodeId: string,
  highlightedText: string
): Promise<LessonContent> {
  return request(`/api/course/${courseId}/node/${nodeId}/rephrase`, {
    method: "POST",
    body: JSON.stringify({ node_id: nodeId, highlighted_text: highlightedText }),
  });
}

/** GET /api/quiz/{nodeId} — Step 4.7 quiz fetch (answer-key already stripped server-side). */
export function getQuiz(nodeId: string): Promise<PublicQuizPackage> {
  return request(`/api/quiz/${nodeId}`);
}

/** POST /api/quiz/{nodeId}/submit — Step 4.8 grading + branch trigger. */
export function submitQuiz(nodeId: string, submission: QuizSubmission): Promise<QuizResult> {
  return request(`/api/quiz/${nodeId}/submit`, {
    method: "POST",
    body: JSON.stringify(submission),
  });
}