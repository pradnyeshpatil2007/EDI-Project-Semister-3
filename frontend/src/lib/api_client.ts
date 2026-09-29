// ====================================================================================
// frontend/src/lib/api_client.ts  (FULL FILE — reissued with two new functions)
// ====================================================================================

/**
 * frontend/src/lib/api_client.ts
 *
 * Thin fetch wrapper around routes_course.py / routes_quiz.py. Every function here
 * corresponds 1:1 to a FastAPI route — keep it that way so the mapping stays obvious.
 *
 * PHASE 5 ADDITIONS: getCourse (GET /{courseId}) and changeDepth
 * (PATCH /{courseId}/node/{nodeId}/depth), matching the two new routes_course.py
 * endpoints. Both reuse the same request()/ApiError plumbing as every other
 * function here — no new error-handling patterns introduced.
 */

import type {
  CourseGraph,
  DepthLevel,
  LessonContent,
  NodeContentResponse,
  PublicQuizPackage,
  QuizResult,
  QuizSubmission,
  StartCourseRequest,
  StartCourseResponse,
} from "@/types";

const BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  public readonly status: number;
  public readonly isLocked: boolean; // 423 — node prerequisites not yet met
  public readonly isConflict: boolean; // 409 — operation doesn't match current state
  public readonly isNotFound: boolean; // 404 — course/node/session doesn't exist

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.isLocked = status === 423;
    this.isConflict = status === 409;
    this.isNotFound = status === 404;
  }
}

async function extractErrorMessage(res: Response): Promise<string> {
  const rawText = await res.text();
  try {
    const parsed = JSON.parse(rawText);
    if (typeof parsed?.detail === "string") {
      return parsed.detail;
    }
    if (parsed?.detail !== undefined) {
      return JSON.stringify(parsed.detail);
    }
  } catch {
    // Not JSON — fall through to the raw text below.
  }
  return rawText || `Request failed with status ${res.status}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE_URL}${path}`, {
      headers: { "Content-Type": "application/json" },
      ...init,
    });
  } catch (networkError) {
    const message = networkError instanceof Error ? networkError.message : "Network request failed";
    throw new ApiError(0, message);
  }

  if (!res.ok) {
    const message = await extractErrorMessage(res);
    throw new ApiError(res.status, message);
  }

  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** POST /api/course/start — Step 4.1-4.2 onboarding submit. */
export function startCourse(payload: StartCourseRequest): Promise<StartCourseResponse> {
  return request("/api/course/start", { method: "POST", body: JSON.stringify(payload) });
}

/**
 * GET /api/course/{courseId} — Phase 5 addition. Returns the CURRENT CourseGraph,
 * reflecting any server-side unlocks or remediation-node injections since the
 * course started. Callers should treat a 404 (`error.isNotFound`) as "no
 * server-side session for this id" and fall back to any locally cached graph.
 */
export function getCourse(courseId: string): Promise<CourseGraph> {
  return request(`/api/course/${courseId}`);
}

/**
 * GET /api/course/{courseId}/node/{nodeId} — Step 4.4-4.5 lazy node open.
 * Callers should check `error.isLocked` (423 — node still LOCKED) distinctly
 * from other ApiErrors.
 */
export function openNode(courseId: string, nodeId: string): Promise<NodeContentResponse> {
  return request(`/api/course/${courseId}/node/${nodeId}`);
}

/**
 * POST /api/course/{courseId}/node/{nodeId}/rephrase — Step 4.6 highlight handler.
 * Returns the full updated LessonContent directly.
 */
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

/**
 * PATCH /api/course/{courseId}/node/{nodeId}/depth — Phase 5 addition, Step 4.6
 * local depth slider handler. Returns the full updated LessonContent. A 409
 * (`error.isConflict`) means this node isn't the one with an active lesson
 * loaded — the caller should open the node before changing its depth.
 */
export function changeDepth(
  courseId: string,
  nodeId: string,
  newDepth: DepthLevel
): Promise<LessonContent> {
  return request(`/api/course/${courseId}/node/${nodeId}/depth`, {
    method: "PATCH",
    body: JSON.stringify({ new_depth: newDepth }),
  });
}

/**
 * GET /api/quiz/{nodeId} — Step 4.7 quiz fetch (answer-key already stripped
 * server-side via PublicQuizPackage). A 409 (`error.isConflict`) means this node
 * isn't the one most recently opened in this course session.
 */
export function getQuiz(nodeId: string): Promise<PublicQuizPackage> {
  return request(`/api/quiz/${nodeId}`);
}

/**
 * POST /api/quiz/{nodeId}/submit — Step 4.8 grading + branch trigger.
 * A 409 (`error.isConflict`) covers both "no active quiz for this node" and "the
 * submission's quiz_id doesn't match the currently active quiz".
 */
export function submitQuiz(nodeId: string, submission: QuizSubmission): Promise<QuizResult> {
  return request(`/api/quiz/${nodeId}/submit`, {
    method: "POST",
    body: JSON.stringify(submission),
  });
}