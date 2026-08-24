/**
 * frontend/src/lib/api_client.ts
 *
 * Thin fetch wrapper around routes_course.py / routes_quiz.py. Every function here
 * corresponds 1:1 to a FastAPI route — keep it that way so the mapping stays obvious.
 *
 * ERROR HANDLING: the backend's two routers use specific HTTP status codes as part
 * of their actual contract, not just generic failure signals:
 *   - 423 Locked   (routes_course.open_node)   — the node's prerequisites aren't
 *                                                 COMPLETED yet.
 *   - 404 Not Found (both routers)             — course/node/session doesn't exist
 *                                                 (includes routes_quiz's
 *                                                 _NODE_TO_COURSE / _SESSION_STORE misses).
 *   - 409 Conflict  (routes_course.rephrase_node_section,
 *                     routes_quiz.get_quiz / submit_quiz) — the requested
 *                                                 operation doesn't match current
 *                                                 state (no active lesson/quiz for
 *                                                 that node, or a stale quiz_id).
 * ApiError carries the numeric status plus three boolean convenience flags so
 * callers (DagCanvas, LessonViewer, QuizGate) can branch on the specific case
 * without string-matching the detail message or repeating `error.status === 423`
 * inline at every call site.
 */

import type {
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

/**
 * FastAPI's default error body shape is `{ "detail": string | object }`. This
 * extracts a human-readable message from that shape, falling back to the raw
 * response text if the body isn't JSON or doesn't match the expected shape (e.g.
 * a raw 502 from a proxy in front of the API, which won't be FastAPI-formatted).
 */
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
    // fetch() itself throws on network failure (offline, DNS, CORS preflight
    // rejection, etc.) — normalize this into the same ApiError type so every
    // caller has one error shape to handle, rather than a mix of ApiError and
    // raw TypeError depending on failure mode. Status 0 signals "never reached
    // the server" as distinct from any real HTTP status.
    const message = networkError instanceof Error ? networkError.message : "Network request failed";
    throw new ApiError(0, message);
  }

  if (!res.ok) {
    const message = await extractErrorMessage(res);
    throw new ApiError(res.status, message);
  }

  // A 204 No Content or empty body would break res.json() — none of the current
  // routes return one, but guarding here avoids a confusing parse error if a
  // future endpoint (e.g. a DELETE) is added to either router without updating
  // this client.
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** POST /api/course/start — Step 4.1-4.2 onboarding submit. */
export function startCourse(payload: StartCourseRequest): Promise<StartCourseResponse> {
  return request("/api/course/start", { method: "POST", body: JSON.stringify(payload) });
}

/**
 * GET /api/course/{courseId}/node/{nodeId} — Step 4.4-4.5 lazy node open.
 * Callers should check `error.isLocked` (423 — node still LOCKED) distinctly
 * from other ApiErrors, e.g.:
 *   try {
 *     const content = await openNode(courseId, nodeId);
 *   } catch (err) {
 *     if (err instanceof ApiError && err.isLocked) { ... show "still locked" ... }
 *     else { ... show a generic error ... }
 *   }
 */
export function openNode(courseId: string, nodeId: string): Promise<NodeContentResponse> {
  return request(`/api/course/${courseId}/node/${nodeId}`);
}

/**
 * POST /api/course/{courseId}/node/{nodeId}/rephrase — Step 4.6 highlight handler.
 * Returns the full updated LessonContent directly (routes_course.py's
 * rephrase_node_section has response_model=LessonContent, not a wrapper object).
 * A 409 (`error.isConflict`) means the node has no active lesson loaded yet —
 * the caller should prompt opening the node first rather than retrying blindly.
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
 * GET /api/quiz/{nodeId} — Step 4.7 quiz fetch (answer-key already stripped
 * server-side via PublicQuizPackage). A 409 (`error.isConflict`) means this node
 * isn't the one most recently opened in this course session (routes_quiz.py's
 * single-slot active_quiz design) — the caller should re-open the node before
 * retrying. A 404 (`error.isNotFound`) means the node/session doesn't exist at all.
 */
export function getQuiz(nodeId: string): Promise<PublicQuizPackage> {
  return request(`/api/quiz/${nodeId}`);
}

/**
 * POST /api/quiz/{nodeId}/submit — Step 4.8 grading + branch trigger.
 * A 409 (`error.isConflict`) covers both "no active quiz for this node" and "the
 * submission's quiz_id doesn't match the currently active quiz" (e.g. the quiz
 * was regenerated by re-opening the node in another tab) — the caller should
 * refetch via getQuiz() before letting the student resubmit.
 */
export function submitQuiz(nodeId: string, submission: QuizSubmission): Promise<QuizResult> {
  return request(`/api/quiz/${nodeId}/submit`, {
    method: "POST",
    body: JSON.stringify(submission),
  });
}