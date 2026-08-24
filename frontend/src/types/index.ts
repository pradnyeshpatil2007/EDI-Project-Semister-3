/**
 * frontend/src/types/index.ts
 *
 * Mirrors backend/app/schemas/course_schemas.py. Field names and enum values are
 * kept identical (snake_case) to the JSON the API actually returns, so there is no
 * silent remapping layer that can drift out of sync with the backend.
 *
 * NOTE: internal-only fields (correct_option_index, expected_expression) are
 * intentionally absent — the frontend only ever sees the "Public*" shapes.
 */

// ---- Section 1: Enums ----

export type NodeStatus =
  | "locked"
  | "unlocked"
  | "in_progress"
  | "assessment"
  | "completed"
  | "remediation"
  | "human_review";

export type VisualType = "mermaid" | "interactive-plot" | "svg";

export type DepthLevel = "eli5" | "standard" | "advanced";

// ---- Section 2: DAG / Course structure ----

export interface CourseNode {
  node_id: string;
  title: string;
  prerequisite_ids: string[];
  status: NodeStatus;
  estimated_minutes: number;
  is_bridge_node: boolean;
  injection_depth: number;
  lesson_content_id: string | null;
  quiz_id: string | null;
}

export interface CourseGraph {
  course_id: string;
  topic: string;
  grade_level: string;
  time_budget_minutes: number;
  nodes: CourseNode[];
  created_at: string; // ISO datetime
}

// ---- Section 3: Profile (only the onboarding-relevant subset) ----

export interface UserProfile {
  user_id: string;
  academic_status_and_age: string;
  interests_and_analogies: string[];
  learning_habits: string;
}

// ---- Section 5: Lesson content ----

export interface VisualSpec {
  visual_id: string;
  visual_type: VisualType;
  raw_code: string;
  is_sanitized: boolean;
}

export interface LessonContent {
  content_id: string;
  node_id: string;
  depth_level: DepthLevel;
  markdown_body: string;
  visuals: VisualSpec[];
  source_resource_ids: string[];
  generated_at: string;
}

// ---- Section 7: Quiz (public/answer-key-stripped shapes only) ----

export interface PublicMCQQuestion {
  question_id: string;
  prompt: string;
  options: string[];
}

export interface PublicQuizPackage {
  quiz_id: string;
  node_id: string;
  mcqs: PublicMCQQuestion[];
  subjective_prompt: string;
  hint_texts: string[];
}

export interface QuizSubmission {
  quiz_id: string;
  mcq_answers: Record<string, number>; // question_id -> selected option index
  subjective_answer_text: string;
  hints_used: string[]; // tier ids revealed
}

export interface QuizResult {
  quiz_id: string;
  node_id: string;
  score_percent: number;
  passed: boolean;
  remediation_notes: string | null;
  resulting_node_status: NodeStatus;
}

// ---- Section 10: API wrappers ----

export interface StartCourseRequest {
  profile: UserProfile;
  topic: string;
  time_budget_minutes: number;
}

export interface StartCourseResponse {
  course_graph: CourseGraph;
}

export interface NodeContentResponse {
  lesson: LessonContent;
  audit: { verdict: "pass" | "corrected" | "flagged"; similarity_score: number };
}