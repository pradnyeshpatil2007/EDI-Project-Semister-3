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
  AssessmentCard,
  CourseGraph,
  CourseSummary,
  CustomQuizRequest,
  DepthLevel,
  GenerationStatus,
  LessonContent,
  MaterialUploadResponse,
  NodeContentResponse,
  PublicQuizPackage,
  QuizResult,
  QuizSubmission,
  ScopeAssessmentRequest,
  ScopeAssessmentResponse,
  StartCourseRequest,
  StartCourseResponse,
  UserProfile,
  YouTubeSearchResponse,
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

/** GET /api/course/{courseId}/status — Task 4.2 real-time generation status polling. */
export function getCourseStatus(courseId: string): Promise<GenerationStatus> {
  return request(`/api/course/${courseId}/status`);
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
 * POST /api/course/{courseId}/node/{nodeId}/rephrase — Step 4.6 highlight & doubt handler.
 * Returns the full updated LessonContent directly.
 */
export function requestRephrase(
  courseId: string,
  nodeId: string,
  highlightedText: string,
  doubtQuery?: string
): Promise<LessonContent> {
  return request(`/api/course/${courseId}/node/${nodeId}/rephrase`, {
    method: "POST",
    body: JSON.stringify({
      node_id: nodeId,
      highlighted_text: highlightedText,
      doubt_query: doubtQuery,
    }),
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
  * POST /api/quiz/{nodeId}/custom — Generate a tailored practice / retake assessment.
  */
export function createCustomQuiz(nodeId: string, config: CustomQuizRequest): Promise<PublicQuizPackage> {
  return request(`/api/quiz/${nodeId}/custom`, {
    method: "POST",
    body: JSON.stringify(config),
  });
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

/**
 * GET /api/quiz/{nodeId}/cards — Retrieve all saved interactive assessment cards for a chapter.
 */
export function getNodeAssessmentCards(nodeId: string): Promise<AssessmentCard[]> {
  return request(`/api/quiz/${nodeId}/cards`);
}

/**
 * DELETE /api/quiz/{nodeId}/cards/{cardId} — Delete a saved interactive assessment card.
 */
export function deleteAssessmentCard(
  nodeId: string,
  cardId: string
): Promise<{ deleted: boolean; card_id: string }> {
  return request(`/api/quiz/${nodeId}/cards/${cardId}`, {
    method: "DELETE",
  });
}

/**
 * POST /api/course/assess-scope — Pre-flight check to assess topic clarity.
 */
export function assessTopicScope(payload: ScopeAssessmentRequest): Promise<ScopeAssessmentResponse> {
  return request(`/api/course/assess-scope`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * POST /api/course/{courseId}/node/{nodeId}/complete-orientation — Completes Chapter 0 orientation and unlocks subsequent nodes.
 */
export function completeOrientation(courseId: string, nodeId: string): Promise<CourseGraph> {
  return request(`/api/course/${courseId}/node/${nodeId}/complete-orientation`, {
    method: "POST",
  });
}

/**
 * POST /api/course/materials/upload — Uploads study materials (PDF, PPTX, DOCX, TXT, MD).
 */
export async function uploadMaterials(
  files: File[],
  sessionId?: string
): Promise<MaterialUploadResponse> {
  const formData = new FormData();
  files.forEach((f) => formData.append("files", f));
  if (sessionId) {
    formData.append("session_id", sessionId);
  }

  let res: Response;
  try {
    res = await fetch(`${BASE_URL}/api/course/materials/upload`, {
      method: "POST",
      body: formData,
    });
  } catch (networkError) {
    const message = networkError instanceof Error ? networkError.message : "Network request failed";
    throw new ApiError(0, message);
  }

  if (!res.ok) {
    const message = await extractErrorMessage(res);
    throw new ApiError(res.status, message);
  }

  return (await res.json()) as MaterialUploadResponse;
}

/**
 * GET /api/user/profile — Fetches the saved user profile.
 */
export async function getUserProfile(): Promise<UserProfile | null> {
  try {
    return await request<UserProfile>(`/api/user/profile`);
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      return null;
    }
    throw err;
  }
}

/**
 * POST /api/user/profile — Saves/updates the user profile.
 */
export function saveUserProfile(profile: UserProfile): Promise<UserProfile> {
  return request<UserProfile>(`/api/user/profile`, {
    method: "POST",
    body: JSON.stringify(profile),
  });
}

/**
 * DELETE /api/user/profile — Deletes the saved user profile.
 */
export function deleteUserProfile(): Promise<{ status: string }> {
  return request<{ status: string }>(`/api/user/profile`, {
    method: "DELETE",
  });
}

/**
 * GET /api/course/history — Fetches the list of saved courses from disk.
 */
export function getCourseHistory(): Promise<CourseSummary[]> {
  return request<CourseSummary[]>(`/api/course/history`);
}

/**
 * PATCH /api/course/{courseId}/rename — Renames a course.
 */
export function renameCourse(courseId: string, title: string): Promise<CourseGraph> {
  return request<CourseGraph>(`/api/course/${courseId}/rename`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  });
}

/**
 * DELETE /api/course/{courseId} — Deletes a course.
 */
export function deleteCourse(courseId: string): Promise<{ status: string; message: string }> {
  return request<{ status: string; message: string }>(`/api/course/${courseId}`, {
    method: "DELETE",
  });
}

/**
 * POST /api/course/{courseId}/node/{nodeId}/youtube — Runs the concept-scoped
 * YouTube search & LLM transcript verification agent for a single chapter node.
 */
export function searchNodeYouTubeVideo(
  courseId: string,
  nodeId: string,
  forceRefresh: boolean = false
): Promise<YouTubeSearchResponse> {
  return request<YouTubeSearchResponse>(`/api/course/${courseId}/node/${nodeId}/youtube`, {
    method: "POST",
    body: JSON.stringify({ force_refresh: forceRefresh }),
  });
}
