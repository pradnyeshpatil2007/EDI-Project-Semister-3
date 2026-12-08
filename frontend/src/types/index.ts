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

export interface DocumentReference {
  file_id: string;
  file_name: string;
  file_type: string;
  page_start?: number | null;
  page_end?: number | null;
  slide_numbers?: number[] | null;
  section_titles: string[];
  chunk_ids: string[];
}

export interface DocumentSection {
  section_id: string;
  file_id: string;
  file_name: string;
  title: string;
  page_start?: number | null;
  page_end?: number | null;
  slide_numbers?: number[] | null;
  snippet: string;
  char_count: number;
}

export interface DocumentManifest {
  files: Array<{
    file_id: string;
    file_name: string;
    file_type: string;
    total_pages_or_slides: number;
    outline_sample?: string[];
  }>;
  sections: DocumentSection[];
  detected_topic?: string | null;
  total_chunks: number;
}

export interface CourseNode {
  node_id: string;
  title: string;
  prerequisite_ids: string[];
  status: NodeStatus;
  estimated_minutes: number;
  is_bridge_node: boolean;
  injection_depth: number;
  is_orientation?: boolean;
  requires_quiz?: boolean;
  lesson_content_id: string | null;
  quiz_id: string | null;
  document_reference?: DocumentReference | null;
}

export interface CourseGraph {
  course_id: string;
  title?: string;
  topic: string;
  grade_level: string;
  time_budget_minutes: number;
  is_infinite_budget?: boolean;
  nodes: CourseNode[];
  created_at: string; // ISO datetime
}

// ---- Section 3: Profile (only the onboarding-relevant subset) ----

export interface UserProfile {
  user_id: string;
  full_name?: string;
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

export interface TestQuestionReview {
  question_id: string;
  prompt: string;
  question_type: QuestionType | string;
  user_answer?: string | null;
  correct_answer?: string | null;
  is_correct: boolean;
  explanation?: string | null;
}

export interface AssessmentCard {
  card_id: string;
  quiz_id: string;
  node_id: string;
  difficulty: QuizDifficulty;
  score_percent: number;
  passed: boolean;
  created_at: string;
  total_questions: number;
  incorrect_count: number;
  concept_re_explanation: string;
  questions_review: TestQuestionReview[];
}

export interface VerifiedYouTubeVideo {
  video_id: string;
  title: string;
  channel_name: string;
  duration_seconds: number;
  embed_url: string;
  watch_url: string;
  relevance_score: number;
  verification_summary: string;
  key_concepts_covered: string[];
  recommended_start_seconds: number;
  verified_at: string;
}

export interface YouTubeSearchResponse {
  found: boolean;
  video?: VerifiedYouTubeVideo | null;
  message: string;
  candidates_checked: number;
  queries_used: string[];
}

export interface LessonContent {
  content_id: string;
  node_id: string;
  depth_level: DepthLevel;
  markdown_body: string;
  visuals: VisualSpec[];
  source_resource_ids: string[];
  generated_at: string;
  test_cards?: AssessmentCard[];
  youtube_video?: VerifiedYouTubeVideo | null;
}

export interface RephraseRequest {
  node_id: string;
  highlighted_text: string;
  doubt_query?: string;
}

// ---- Section 7: Quiz (public/answer-key-stripped shapes only) ----

export type QuizDifficulty = "beginner" | "intermediate" | "advanced";
export type QuestionType = "mcq" | "subjective" | "match" | "case_study";

export interface PublicMCQQuestion {
  question_id: string;
  prompt: string;
  options: string[];
}

export interface PublicMatchQuestion {
  question_id: string;
  prompt: string;
  left_items: string[];
  right_items: string[];
}

export interface PublicCaseStudyQuestion {
  question_id: string;
  scenario: string;
  prompt: string;
}

export interface PublicQuizPackage {
  quiz_id: string;
  node_id: string;
  mcqs: PublicMCQQuestion[];
  subjective_prompt?: string;
  hint_texts: string[];
  match_questions?: PublicMatchQuestion[];
  case_studies?: PublicCaseStudyQuestion[];
  difficulty?: QuizDifficulty;
}

export interface QuizSubmission {
  quiz_id: string;
  mcq_answers?: Record<string, number>; // question_id -> selected option index
  subjective_answer_text?: string;
  subjective_image_base64?: string; // Optional base64 image data URL
  hints_used?: string[]; // tier ids revealed
  match_answers?: Record<string, Record<string, string>>; // question_id -> {left: right}
  case_study_answers?: Record<string, string>; // question_id -> analysis text
}

export interface CustomQuizRequest {
  difficulty: QuizDifficulty;
  total_questions: number;
  question_types: QuestionType[];
}

export interface QuizResult {
  quiz_id: string;
  node_id: string;
  score_percent: number;
  passed: boolean;
  remediation_notes: string | null;
  resulting_node_status: NodeStatus;
  incorrect_topics?: string[];
  concept_re_explanation?: string | null;
  card_id?: string | null;
  assessment_card?: AssessmentCard | null;
}

// ---- Section 10: API wrappers ----

export interface MaterialUploadResponse {
  session_id: string;
  manifest: DocumentManifest;
  total_files: number;
  total_chunks: number;
}

export interface TopicMismatchResult {
  is_mismatch: boolean;
  user_topic: string;
  material_topic: string;
  explanation: string;
  suggested_options: string[];
}

export interface StartCourseRequest {
  // Task 4: Optional client-generated course_id to allow real-time status polling during startCourse
  course_id?: string;
  course_title?: string;
  profile: UserProfile;
  topic: string;
  time_budget_minutes: number;
  is_infinite_budget?: boolean;
  clarification_answers?: Record<string, string[] | string>;
  uploaded_file_ids?: string[];
  document_manifest?: DocumentManifest | null;
}

export interface RenameCourseRequest {
  title: string;
}

export interface CourseSummary {
  course_id: string;
  title: string;
  topic: string;
  created_at: string;
  total_nodes: number;
  completed_nodes: number;
  grade_level: string;
}

export interface StartCourseResponse {
  course_graph: CourseGraph;
}

export interface NodeContentResponse {
  lesson: LessonContent;
  audit: { verdict: "pass" | "corrected" | "flagged"; similarity_score: number };
  quiz?: PublicQuizPackage | null;
}

export interface GenerationStatus {
  course_id: string;
  status: string;
  step: string;
  node_id: string | null;
  updated_at: string;
}

export interface ScopeAssessmentQuestion {
  question_id: string;
  question_text: string;
  options: string[];
  is_multi_select?: boolean;
}

export interface ScopeAssessmentRequest {
  topic: string;
  profile: UserProfile;
  time_budget_minutes: number;
  is_infinite_budget?: boolean;
  uploaded_file_ids?: string[];
  document_manifest?: DocumentManifest | null;
}

export interface ScopeAssessmentResponse {
  needs_clarification: boolean;
  reasoning?: string;
  questions: ScopeAssessmentQuestion[];
  is_mismatch?: boolean;
  mismatch_details?: TopicMismatchResult | null;
  inferred_topic?: string | null;
}