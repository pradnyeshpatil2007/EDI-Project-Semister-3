// ====================================================================================
// frontend/src/app/course/[id]/page.tsx
// ====================================================================================

/**
 * frontend/src/app/course/[id]/page.tsx
 *
 * Phase 3: Graphify-Style Interactive Course Workspace:
 * - Left Panel: Interactive Graphify DAG Canvas (pan, zoom, fit-to-view, curved glowing edges).
 * - Right Panel: Chapter Workspace with Markdown/LaTeX reader, visuals, and depth control.
 * - Top-Right: Persistent Screenshot / Box-Select Doubt Tool button.
 * - Test Gate: Streamlined difficulty options only (Beginner, Intermediate, Advanced).
 * - Node Progression: "Proceed to Next Chapter →" button rendered when completing a node.
 * - Retake Assessment: Supported anytime even after passing.
 */

"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type {
  CourseGraph,
  CourseNode,
  DepthLevel,
  LessonContent,
  NodeContentResponse,
  PublicQuizPackage,
  QuestionType,
  QuizDifficulty,
  QuizResult,
  YouTubeSearchResponse,
} from "@/types";

const ALL_QUESTION_TYPES: { type: QuestionType; label: string; desc: string; icon: string }[] = [
  { type: "mcq", label: "Multiple Choice", desc: "Validate core concepts", icon: "🔘" },
  { type: "subjective", label: "Reasoning & Derivation", desc: "Written logic & step-by-step proofs", icon: "✍️" },
  { type: "match", label: "Match the Following", desc: "Connect terms with definitions & formulas", icon: "🔗" },
  { type: "case_study", label: "Real-World Case Study", desc: "Applied scenario analysis", icon: "💼" },
];
import {
  ApiError,
  changeDepth,
  completeOrientation,
  createCustomQuiz,
  deleteAssessmentCard,
  getCourse,
  getCourseStatus,
  getQuiz,
  openNode,
  requestRephrase,
  searchNodeYouTubeVideo,
} from "@/lib/api_client";
import DagCanvas from "@/components/dag/DagCanvas";
import LessonViewer from "@/components/content/LessonViewer";
import LocalDepthSlider from "@/components/content/LocalDepthSlider";
import YouTubeVideoCard from "@/components/content/YouTubeVideoCard";
import QuizGate from "@/components/quiz/QuizGate";
import MarkdownText from "@/components/common/MarkdownText";

type ViewMode = "lesson" | "quiz";

function applyQuizResultLocally(courseGraph: CourseGraph, result: QuizResult): CourseGraph {
  let nodes: CourseNode[] = courseGraph.nodes.map((node) =>
    node.node_id === result.node_id ? { ...node, status: result.resulting_node_status } : node
  );

  if (result.passed) {
    const completedIds = new Set(nodes.filter((n) => n.status === "completed").map((n) => n.node_id));
    nodes = nodes.map((node) =>
      node.status === "locked" && node.prerequisite_ids.every((id) => completedIds.has(id))
        ? { ...node, status: "unlocked" as const }
        : node
    );
  }

  return { ...courseGraph, nodes };
}

/** Finds the next unlocked or available node to proceed to after completing a chapter */
function findNextNodeId(graph: CourseGraph, currentNodeId: string): string | null {
  const currentIndex = graph.nodes.findIndex((n) => n.node_id === currentNodeId);
  // Look forward in syllabus order
  for (let i = currentIndex + 1; i < graph.nodes.length; i++) {
    if (graph.nodes[i].status !== "locked") {
      return graph.nodes[i].node_id;
    }
  }
  // If none forward, find any non-completed unlocked node
  const nextUnlocked = graph.nodes.find((n) => n.status === "unlocked" && n.node_id !== currentNodeId);
  if (nextUnlocked) return nextUnlocked.node_id;

  // Or any non-locked node
  const anyNonLocked = graph.nodes.find((n) => n.status !== "locked" && n.node_id !== currentNodeId);
  return anyNonLocked ? anyNonLocked.node_id : null;
}

export default function CourseWorkspacePage({ params }: { params: { id: string } }) {
  const courseId = params.id;

  const [courseGraph, setCourseGraph] = useState<CourseGraph | null>(null);
  const [sessionError, setSessionError] = useState<string | null>(null);

  const [activeNodeId, setActiveNodeId] = useState<string | null>(null);
  const [lesson, setLesson] = useState<LessonContent | null>(null);
  const [audit, setAudit] = useState<NodeContentResponse["audit"] | null>(null);
  const [quiz, setQuiz] = useState<PublicQuizPackage | null>(null);
  const [quizResult, setQuizResult] = useState<QuizResult | null>(null);
  const [viewMode, setViewMode] = useState<ViewMode>("lesson");

  const [isLoadingNode, setIsLoadingNode] = useState(false);
  const [nodeStatusText, setNodeStatusText] = useState<string | null>(null);
  const [isLoadingQuiz, setIsLoadingQuiz] = useState(false);
  const [isChangingDepth, setIsChangingDepth] = useState(false);
  const [nodeError, setNodeError] = useState<string | null>(null);

  // Top-right screenshot / snipping trigger counter
  const [snippingTrigger, setSnippingTrigger] = useState(0);

  // Test Gate: Difficulty, Question Count & Types Configuration
  const [selectedDifficulty, setSelectedDifficulty] = useState<QuizDifficulty>("intermediate");
  const [totalQuestions, setTotalQuestions] = useState<number>(4);
  const [selectedQuestionTypes, setSelectedQuestionTypes] = useState<QuestionType[]>([
    "mcq",
    "subjective",
  ]);
  const [showCustomConfigInRetake, setShowCustomConfigInRetake] = useState(false);

  // Graph panel minimization toggle (25% vs collapsed)
  const [isGraphMinimized, setIsGraphMinimized] = useState(false);

  // Concept-scoped YouTube Video Companion state
  const [isSearchingYouTube, setIsSearchingYouTube] = useState(false);
  const [youtubeResult, setYoutubeResult] = useState<YouTubeSearchResponse | null>(null);
  const [youtubeError, setYoutubeError] = useState<string | null>(null);
  const [isYouTubeDismissed, setIsYouTubeDismissed] = useState(false);

  // Poll generation status while a node is opening
  useEffect(() => {
    if (!isLoadingNode || !courseId) {
      setNodeStatusText(null);
      return;
    }
    let cancelled = false;
    const interval = setInterval(async () => {
      try {
        const res = await getCourseStatus(courseId);
        if (!cancelled && res.status) {
          setNodeStatusText(res.status);
        }
      } catch {
        // Status polling error is non-fatal
      }
    }, 800);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [isLoadingNode, courseId]);

  useEffect(() => {
    let cancelled = false;

    async function loadGraph() {
      try {
        const graph = await getCourse(courseId);
        if (!cancelled) {
          setCourseGraph(graph);
          sessionStorage.setItem(`course:${courseId}`, JSON.stringify(graph));
        }
        return;
      } catch (err) {
        if (!(err instanceof ApiError) || !err.isNotFound) {
          if (!cancelled) {
            setSessionError("Couldn't reach the server to load this course. Please try again.");
          }
          return;
        }
      }

      // Fallback: sessionStorage handoff
      const stored = sessionStorage.getItem(`course:${courseId}`);
      if (!stored) {
        if (!cancelled) {
          setSessionError(
            "We couldn't find this course session. It may have expired, or you navigated here directly — please return to Home."
          );
        }
        return;
      }
      try {
        if (!cancelled) setCourseGraph(JSON.parse(stored) as CourseGraph);
      } catch {
        if (!cancelled) setSessionError("This course session is corrupted. Please start a new course.");
      }
    }

    void loadGraph();
    return () => {
      cancelled = true;
    };
  }, [courseId]);

  // Auto-select node from ?node= query param, or current unlocked chapter, or orientation
  useEffect(() => {
    if (courseGraph && !activeNodeId && !isLoadingNode) {
      const urlParams = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
      const requestedNodeId = urlParams?.get("node");
      const paramNode = requestedNodeId ? courseGraph.nodes.find((n) => n.node_id === requestedNodeId) : null;

      const targetNode =
        paramNode ||
        courseGraph.nodes.find((n) => n.status === "unlocked") ||
        courseGraph.nodes.find((n) => n.is_orientation) ||
        courseGraph.nodes[0];
      if (targetNode) {
        void handleNodeSelect(targetNode.node_id);
      }
    }
  }, [courseGraph, activeNodeId, isLoadingNode]);

  function persistGraphLocally(graph: CourseGraph) {
    setCourseGraph(graph);
    sessionStorage.setItem(`course:${courseId}`, JSON.stringify(graph));
  }

  async function handleNodeSelect(nodeId: string) {
    setActiveNodeId(nodeId);
    setLesson(null);
    setAudit(null);
    setQuiz(null);
    setQuizResult(null);
    setViewMode("lesson");
    setNodeError(null);
    setYoutubeResult(null);
    setYoutubeError(null);
    setIsYouTubeDismissed(false);
    setIsLoadingNode(true);

    try {
      const content = await openNode(courseId, nodeId);
      setLesson(content.lesson);
      setAudit(content.audit);
      if (content.quiz) {
        setQuiz(content.quiz);
      }

      if (courseGraph) {
        persistGraphLocally({
          ...courseGraph,
          nodes: courseGraph.nodes.map((n) => {
            if (n.node_id === nodeId) {
              const preservedStatus = n.status === "completed" ? "completed" : "assessment";
              return { ...n, status: preservedStatus };
            }
            return n;
          }),
        });
      }
    } catch (err) {
      if (err instanceof ApiError && err.isLocked) {
        setNodeError("This topic is still locked — complete its prerequisites first.");
      } else if (err instanceof ApiError) {
        setNodeError(err.message);
      } else {
        setNodeError("Something went wrong loading this lesson.");
      }
    } finally {
      setIsLoadingNode(false);
    }
  }

  async function handleLaunchAssessment(
    difficulty: QuizDifficulty = selectedDifficulty,
    count: number = totalQuestions,
    types: QuestionType[] = selectedQuestionTypes,
    forceNew: boolean = true
  ) {
    if (!activeNodeId) return;
    setIsLoadingQuiz(true);
    setNodeError(null);
    setQuizResult(null);

    // Only reuse existing quiz if user explicitly chose NOT to generate a fresh one
    if (!forceNew && quiz && quiz.node_id === activeNodeId) {
      setViewMode("quiz");
      setIsLoadingQuiz(false);
      return;
    }

    const safeTypes = types && types.length > 0 ? types : ["mcq" as QuestionType];
    const safeCount = Math.max(2, Math.min(10, count || 4));

    try {
      // Generate fresh quiz tailored to student's exact choice of difficulty, count, and types
      const fetchedQuiz = await createCustomQuiz(activeNodeId, {
        difficulty,
        total_questions: safeCount,
        question_types: safeTypes,
      });
      setQuiz(fetchedQuiz);
      setViewMode("quiz");
    } catch {
      // Fallback to standard getQuiz
      try {
        const standardQuiz = await getQuiz(activeNodeId);
        setQuiz(standardQuiz);
        setViewMode("quiz");
      } catch (err) {
        const message = err instanceof ApiError ? err.message : "Something went wrong loading the quiz.";
        setNodeError(message);
      }
    } finally {
      setIsLoadingQuiz(false);
    }
  }

  async function handleRephrase(highlightedText: string, doubtQuery?: string) {
    if (!activeNodeId) return;
    try {
      const updatedLesson = await requestRephrase(courseId, activeNodeId, highlightedText, doubtQuery);
      setLesson(updatedLesson);
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : "Something went wrong requesting that rephrase.";
      setNodeError(message);
    }
  }

  async function handleDeleteAssessmentCard(cardId: string) {
    if (!activeNodeId) return;
    try {
      await deleteAssessmentCard(activeNodeId, cardId);
      setLesson((prev) =>
        prev
          ? {
              ...prev,
              test_cards: (prev.test_cards || []).filter((c) => c.card_id !== cardId),
            }
          : null
      );
    } catch (err) {
      console.error("Failed to delete assessment card:", err);
    }
  }

  async function handleSearchYouTube(forceRefresh: boolean = false) {
    if (!activeNodeId || isSearchingYouTube) return;
    setIsSearchingYouTube(true);
    setYoutubeError(null);
    setIsYouTubeDismissed(false);

    try {
      const res = await searchNodeYouTubeVideo(courseId, activeNodeId, forceRefresh);
      setYoutubeResult(res);
      if (res.found && res.video) {
        setLesson((prev) => (prev ? { ...prev, youtube_video: res.video } : null));
      }
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.message
          : "Something went wrong searching YouTube for this concept.";
      setYoutubeError(message);
    } finally {
      setIsSearchingYouTube(false);
    }
  }

  async function handleDepthChange(newDepth: DepthLevel) {
    if (!activeNodeId || !lesson) return;
    setIsChangingDepth(true);
    setNodeError(null);

    try {
      const updatedLesson = await changeDepth(courseId, activeNodeId, newDepth);
      setLesson(updatedLesson);
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : "Something went wrong changing explanation depth.";
      setNodeError(message);
    } finally {
      setIsChangingDepth(false);
    }
  }

  const [isCompletingOrientation, setIsCompletingOrientation] = useState(false);

  async function handleCompleteOrientation() {
    if (!activeNodeId) return;
    setIsCompletingOrientation(true);
    setNodeError(null);

    try {
      const updatedGraph = await completeOrientation(courseId, activeNodeId);
      persistGraphLocally(updatedGraph);

      // Auto-advance to the first unlocked chapter!
      const firstChapter = updatedGraph.nodes.find((n) => !n.is_orientation && n.status === "unlocked");
      if (firstChapter) {
        await handleNodeSelect(firstChapter.node_id);
      }
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : "Failed to complete course orientation.";
      setNodeError(message);
    } finally {
      setIsCompletingOrientation(false);
    }
  }

  async function handleQuizResult(result: QuizResult) {
    setQuizResult(result);

    // Sync newly created interactive assessment card directly into local lesson state
    if (result.assessment_card) {
      setLesson((prev) =>
        prev
          ? {
              ...prev,
              test_cards: [
                result.assessment_card!,
                ...(prev.test_cards || []).filter((c) => c.card_id !== result.assessment_card!.card_id),
              ],
            }
          : null
      );
    }

    if (courseGraph) {
      persistGraphLocally(applyQuizResultLocally(courseGraph, result));
    }

    try {
      const refreshedGraph = await getCourse(courseId);
      persistGraphLocally(refreshedGraph);
    } catch {
      console.warn("Failed to refetch course graph after quiz submission");
    }
  }

  function handleProceedToNext() {
    if (!courseGraph || !activeNodeId) return;
    const nextId = findNextNodeId(courseGraph, activeNodeId);
    if (nextId) {
      void handleNodeSelect(nextId);
    }
  }

  const activeNode = courseGraph?.nodes.find((n) => n.node_id === activeNodeId);
  const nextNodeId = courseGraph && activeNodeId ? findNextNodeId(courseGraph, activeNodeId) : null;
  const nextNode = courseGraph?.nodes.find((n) => n.node_id === nextNodeId);

  if (sessionError) {
    return (
      <main className="min-h-screen bg-[#07090e] text-slate-100 flex items-center justify-center p-6">
        <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900/80 p-8 text-center backdrop-blur-xl shadow-2xl space-y-4">
          <div className="text-3xl">⚠️</div>
          <p className="text-sm text-slate-300">{sessionError}</p>
          <Link
            href="/"
            className="inline-block rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-indigo-500 shadow-lg shadow-indigo-500/25 transition"
          >
            ← Return to Courses
          </Link>
        </div>
      </main>
    );
  }

  if (!courseGraph) {
    return (
      <main className="min-h-screen bg-[#07090e] text-slate-100 flex items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <span className="animate-spin inline-block h-8 w-8 border-3 border-indigo-500 border-t-transparent rounded-full shadow-[0_0_15px_rgba(99,102,241,0.5)]" />
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Synthesizing Workspace…
          </span>
        </div>
      </main>
    );
  }

  return (
    <div className="min-h-screen h-screen overflow-hidden bg-[#07090e] text-slate-100 flex flex-col">
      {/* Top Studio Header */}
      <header className="h-14 shrink-0 flex items-center justify-between border-b border-slate-800/90 bg-[#070a12]/95 px-5 backdrop-blur-xl z-20">
        {/* Left: Home Navigation & Course Title */}
        <div className="flex items-center gap-4 min-w-0">
          <Link
            href="/"
            className="flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/80 px-2.5 py-1.5 text-xs font-semibold text-slate-300 hover:bg-slate-800 hover:text-white transition"
          >
            <span>←</span>
            <span>Studio</span>
          </Link>

          <div className="h-5 w-[1px] bg-slate-800" />

          <div className="min-w-0">
            <h1 className="truncate text-sm font-bold text-slate-100 flex items-center gap-2">
              <span>{courseGraph.title || courseGraph.topic}</span>
              {courseGraph.grade_level && (
                <span className="rounded-full border border-indigo-500/30 bg-indigo-500/15 px-2 py-0.5 text-[10px] font-medium text-indigo-300">
                  {courseGraph.grade_level}
                </span>
              )}
            </h1>
            <p className="truncate text-[11px] text-slate-400">
              {activeNode ? activeNode.title : "Select a chapter to begin"}
            </p>
          </div>
        </div>

        {/* Right: Persistent Screenshot / Box Doubt Tool Button */}
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setSnippingTrigger((prev) => prev + 1)}
            className="flex items-center gap-2 rounded-xl border border-indigo-500/50 bg-indigo-950/40 px-3.5 py-2 text-xs font-semibold text-indigo-200 hover:bg-indigo-900/50 hover:text-white shadow-[0_0_15px_rgba(99,102,241,0.2)] hover:shadow-[0_0_20px_rgba(99,102,241,0.4)] transition"
            title="Drag a rectangular box over any paragraph, formula, or diagram to ask a doubt or request clarification"
          >
            <span>✂️</span>
            <span>Box Select Doubt Tool</span>
          </button>
        </div>
      </header>

      {/* Main Two-Panel Workspace: 25% Graph / 75% Chapter Reader */}
      <main className="flex-1 h-[calc(100vh-3.5rem)] flex flex-row overflow-hidden p-3 gap-3 w-full">
        {/* LEFT PANEL: Graphify-Style Interactive DAG Workspace (25% or Minimized) */}
        {!isGraphMinimized ? (
          <aside className="w-1/4 min-w-[280px] max-w-[360px] h-full flex flex-col shrink-0 rounded-2xl border border-slate-800/90 bg-slate-900/60 overflow-hidden relative backdrop-blur-xl shadow-xl transition-all duration-300">
            {/* Header with Minimize Button */}
            <div className="flex items-center justify-between px-3.5 py-2.5 border-b border-slate-800/80 bg-slate-950/70 shrink-0">
              <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                <span className="text-indigo-400">🗺️</span>
                <span>Curriculum Map</span>
              </span>
              <button
                type="button"
                onClick={() => setIsGraphMinimized(true)}
                title="Minimize graph to expand chapter reading view"
                className="flex items-center gap-1 text-[11px] font-semibold text-slate-400 hover:text-white px-2 py-0.5 rounded-lg hover:bg-slate-800 transition"
              >
                <span>◀</span>
                <span>Minimize</span>
              </button>
            </div>
            <div className="flex-1 w-full h-full min-h-0 relative">
              <DagCanvas
                graph={courseGraph}
                activeNodeId={activeNodeId}
                onNodeSelect={handleNodeSelect}
              />
            </div>
          </aside>
        ) : (
          <aside className="w-11 h-full flex flex-col items-center py-3 bg-slate-900/80 border border-slate-800/90 rounded-2xl shrink-0 backdrop-blur-xl transition-all duration-300">
            <button
              type="button"
              onClick={() => setIsGraphMinimized(false)}
              title="Expand Curriculum Graph (25%)"
              className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600/30 text-indigo-300 hover:bg-indigo-600 hover:text-white transition shadow-sm"
            >
              ▶
            </button>
            <span className="mt-8 text-[10px] font-bold uppercase tracking-widest text-slate-500 [writing-mode:vertical-lr] rotate-180">
              Curriculum Map
            </span>
          </aside>
        )}

        {/* RIGHT PANEL: Chapter Details, Lesson Reader, & Test Gate (75% or 100% when minimized) */}
        <section className="flex-1 h-full overflow-y-auto rounded-2xl border border-slate-800/90 bg-slate-900/50 p-6 sm:p-8 backdrop-blur-xl shadow-2xl space-y-6">
            {nodeError && (
              <div
                role="alert"
                className="mb-5 rounded-xl border border-amber-500/40 bg-amber-950/30 p-3.5 text-xs text-amber-200 shadow-md"
              >
                {nodeError}
              </div>
            )}

            {/* Real-time status text during node generation */}
            {isLoadingNode && (
              <div className="py-20 flex flex-col items-center justify-center gap-3 text-center">
                <span className="animate-spin inline-block h-7 w-7 border-3 border-indigo-500 border-t-transparent rounded-full shadow-[0_0_15px_rgba(99,102,241,0.5)]" />
                <p className="text-xs font-medium text-slate-300 animate-pulse">
                  {nodeStatusText || "Loading chapter content…"}
                </p>
              </div>
            )}

            {!isLoadingNode && !activeNodeId && (
              <div className="py-24 text-center text-slate-400 text-sm">
                Select an unlocked chapter from the knowledge graph to begin learning.
              </div>
            )}

            {/* View Mode: Lesson Reader */}
            {!isLoadingNode && viewMode === "lesson" && lesson && (
              <div className="space-y-6">
                {/* Remediation Banner if previous quiz failed */}
                {quizResult && !quizResult.passed && (
                  <div className="rounded-xl border border-amber-500/40 bg-amber-950/30 p-4 text-xs text-amber-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 shadow-lg">
                    <div>
                      <span className="font-bold text-amber-300">⚠️ Remediation Mode:</span> Review the
                      flagged concepts below. Use the depth slider (e.g. ELI5) or box-select any formula to
                      rephrase.
                    </div>
                    <button
                      type="button"
                      onClick={() => handleLaunchAssessment(selectedDifficulty, totalQuestions, selectedQuestionTypes)}
                      disabled={isLoadingQuiz}
                      className="self-start sm:self-auto rounded-lg bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-500 shadow-sm transition disabled:opacity-50"
                    >
                      {isLoadingQuiz ? "Generating…" : `Retake Quiz (${totalQuestions} Qs) →`}
                    </button>
                  </div>
                )}

                {audit && audit.verdict === "flagged" && (
                  <p className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-300">
                    This lesson has been flagged for review — some content may need verification.
                  </p>
                )}

                {/* Source Notes Grounding Badge */}
                {(() => {
                  const docRef = activeNode?.document_reference;
                  if (!docRef) return null;
                  return (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/30 bg-amber-950/25 px-4 py-2.5 text-xs text-amber-200">
                      <div className="flex items-center gap-2">
                        <span>📄</span>
                        <div>
                          <span className="font-semibold text-amber-100">Source Notes Grounding:</span>{" "}
                          <span>{docRef.file_name}</span>
                          {docRef.section_titles && docRef.section_titles.length > 0 && (
                            <span className="text-amber-300/80">
                              {" "}
                              — {docRef.section_titles.join(", ")}
                            </span>
                          )}
                        </div>
                      </div>
                      {(docRef.page_start || docRef.slide_numbers) && (
                        <span className="rounded bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
                          {docRef.page_start
                            ? `Pages ${docRef.page_start}${docRef.page_end ? `–${docRef.page_end}` : ""}`
                            : `Slides ${docRef.slide_numbers?.join(", ")}`}
                        </span>
                      )}
                    </div>
                  );
                })()}

                {/* Chapter Controls: Explanation Depth Slider */}
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 pb-4">
                  <LocalDepthSlider
                    value={lesson.depth_level}
                    onChange={handleDepthChange}
                    disabled={isChangingDepth}
                  />
                  {isChangingDepth && (
                    <span className="text-xs text-indigo-400 animate-pulse font-medium">
                      Regenerating explanation…
                    </span>
                  )}
                </div>

                {/* Main Lesson Body with LaTeX & Snipping Support */}
                <LessonViewer
                  lesson={lesson}
                  onRephraseRequest={handleRephrase}
                  externalSnippingTrigger={snippingTrigger}
                  onDeleteCard={handleDeleteAssessmentCard}
                  onRetakeAssessment={(diff) =>
                    handleLaunchAssessment(
                      diff || selectedDifficulty,
                      totalQuestions,
                      selectedQuestionTypes,
                      true
                    )
                  }
                />

                {/* Bottom Chapter Completion & Assessment Gate Flow */}
                {(() => {
                  const isOrientation = Boolean(
                    activeNode?.is_orientation || activeNode?.requires_quiz === false
                  );
                  const isCompleted = activeNode?.status === "completed";

                  // 1. Orientation Flow
                  if (isOrientation) {
                    return isCompleted ? (
                      <div className="mt-8 rounded-2xl border border-emerald-500/40 bg-emerald-950/25 p-5 space-y-4 shadow-lg">
                        <div className="flex items-center gap-2 text-emerald-300 font-semibold text-sm">
                          <span className="text-base">✓</span>
                          <span>Orientation Completed! Subsequent chapters are unlocked.</span>
                        </div>
                        {nextNode && (
                          <button
                            type="button"
                            onClick={handleProceedToNext}
                            className="flex items-center gap-2 rounded-xl bg-gradient-to-r from-emerald-600 to-indigo-600 px-5 py-2.5 text-xs font-semibold text-white hover:opacity-95 shadow-lg shadow-emerald-500/20 transition"
                          >
                            <span>Proceed to Next Chapter ({nextNode.title})</span>
                            <span>→</span>
                          </button>
                        )}
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={handleCompleteOrientation}
                        disabled={isCompletingOrientation}
                        className="mt-8 flex items-center gap-2 rounded-xl bg-gradient-to-r from-emerald-600 to-indigo-600 px-6 py-3 text-sm font-semibold text-white hover:opacity-95 disabled:opacity-50 shadow-lg shadow-emerald-500/25 transition"
                      >
                        {isCompletingOrientation
                          ? "Unlocking chapters…"
                          : "Complete Orientation & Begin Learning →"}
                      </button>
                    );
                  }

                  // 2. Already Completed Flow (Revisit & Custom Practice / Retake)
                  if (isCompleted) {
                    return (
                      <div className="mt-8 rounded-2xl border border-emerald-500/30 bg-gradient-to-b from-emerald-950/25 to-slate-900/60 p-5 space-y-4 shadow-xl backdrop-blur-md">
                        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-emerald-900/40 pb-3">
                          <div className="flex items-center gap-3">
                            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-emerald-500/20 text-emerald-400 font-bold text-sm">✓</span>
                            <div>
                              <span className="text-sm font-bold text-emerald-200">Chapter Mastered</span>
                              <p className="text-xs text-slate-400">Review anytime, practice retake with custom questions, or proceed forward.</p>
                            </div>
                          </div>

                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => setShowCustomConfigInRetake(!showCustomConfigInRetake)}
                              className="rounded-lg border border-emerald-500/40 bg-emerald-950/40 px-3 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-900/50 transition flex items-center gap-1.5"
                            >
                              <span>⚙️</span>
                              <span>{showCustomConfigInRetake ? "Hide Quiz Settings" : "Configure Custom Quiz"}</span>
                            </button>

                            {nextNode && (
                              <button
                                type="button"
                                onClick={handleProceedToNext}
                                className="rounded-lg bg-gradient-to-r from-emerald-600 to-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:opacity-95 shadow-md shadow-emerald-600/20 transition flex items-center gap-1.5"
                              >
                                <span>Next Chapter ({nextNode.title})</span>
                                <span>→</span>
                              </button>
                            )}
                          </div>
                        </div>

                        {/* Expandable Custom Quiz Settings for Retake */}
                        {showCustomConfigInRetake && (
                          <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-4 space-y-4">
                            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                              {/* 1. Difficulty */}
                              <div className="space-y-1.5">
                                <label className="text-[11px] font-semibold text-slate-300 uppercase tracking-wider">
                                  Difficulty Tier
                                </label>
                                <div className="flex items-center rounded-lg bg-slate-900 p-0.5 border border-slate-800">
                                  {(["beginner", "intermediate", "advanced"] as QuizDifficulty[]).map((diff) => (
                                    <button
                                      key={diff}
                                      type="button"
                                      onClick={() => setSelectedDifficulty(diff)}
                                      className={`flex-1 rounded-md py-1 px-1.5 text-[11px] font-semibold capitalize text-center transition ${
                                        selectedDifficulty === diff
                                          ? "bg-emerald-600 text-white shadow-sm"
                                          : "text-slate-400 hover:text-slate-200"
                                      }`}
                                    >
                                      {diff}
                                    </button>
                                  ))}
                                </div>
                              </div>

                              {/* 2. Question Count */}
                              <div className="space-y-1.5">
                                <div className="flex items-center justify-between">
                                  <label className="text-[11px] font-semibold text-slate-300 uppercase tracking-wider">
                                    Question Count
                                  </label>
                                  <span className="text-xs font-bold text-emerald-300 bg-emerald-950/60 px-2 py-0.5 rounded border border-emerald-800/40">
                                    {totalQuestions} Qs
                                  </span>
                                </div>
                                <div className="flex items-center gap-2">
                                  <input
                                    type="range"
                                    min={2}
                                    max={10}
                                    value={totalQuestions}
                                    onChange={(e) => setTotalQuestions(Number(e.target.value))}
                                    className="w-full accent-emerald-500 cursor-pointer h-1.5 bg-slate-800 rounded-lg"
                                  />
                                  <div className="flex items-center gap-1 shrink-0">
                                    {[2, 4, 6, 8, 10].map((count) => (
                                      <button
                                        key={count}
                                        type="button"
                                        onClick={() => setTotalQuestions(count)}
                                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold transition ${
                                          totalQuestions === count
                                            ? "bg-emerald-600 text-white"
                                            : "bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800"
                                        }`}
                                      >
                                        {count}
                                      </button>
                                    ))}
                                  </div>
                                </div>
                              </div>

                              {/* 3. Question Types */}
                              <div className="space-y-1.5 md:col-span-1">
                                <label className="text-[11px] font-semibold text-slate-300 uppercase tracking-wider">
                                  Question Types
                                </label>
                                <div className="flex flex-wrap gap-1.5">
                                  {ALL_QUESTION_TYPES.map((qt) => {
                                    const isSelected = selectedQuestionTypes.includes(qt.type);
                                    return (
                                      <button
                                        key={qt.type}
                                        type="button"
                                        onClick={() => {
                                          if (isSelected) {
                                            if (selectedQuestionTypes.length > 1) {
                                              setSelectedQuestionTypes(selectedQuestionTypes.filter((t) => t !== qt.type));
                                            }
                                          } else {
                                            setSelectedQuestionTypes([...selectedQuestionTypes, qt.type]);
                                          }
                                        }}
                                        className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition border ${
                                          isSelected
                                            ? "bg-emerald-600/30 border-emerald-500 text-emerald-100 shadow-sm"
                                            : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                                        }`}
                                      >
                                        <span>{qt.icon}</span>
                                        <span>{qt.label}</span>
                                        <span className={`text-[10px] ${isSelected ? "text-emerald-300 font-bold" : "opacity-40"}`}>
                                          {isSelected ? "✓" : "+"}
                                        </span>
                                      </button>
                                    );
                                  })}
                                </div>
                              </div>
                            </div>
                          </div>
                        )}

                        <div className="flex items-center justify-end pt-1">
                          <button
                            type="button"
                            onClick={() => handleLaunchAssessment(selectedDifficulty, totalQuestions, selectedQuestionTypes, true)}
                            disabled={isLoadingQuiz}
                            className="rounded-xl border border-emerald-500/40 bg-emerald-950/60 hover:bg-emerald-900/60 px-5 py-2 text-xs font-bold text-emerald-300 disabled:opacity-50 transition shadow-md flex items-center gap-2"
                          >
                            {isLoadingQuiz ? (
                              <>
                                <span className="animate-spin inline-block h-3.5 w-3.5 border-2 border-emerald-300 border-t-transparent rounded-full" />
                                <span>Synthesizing {totalQuestions} Fresh Questions…</span>
                              </>
                            ) : (
                              <span>Generate Fresh {selectedDifficulty.toUpperCase()} Assessment ({totalQuestions} Qs) 🎯</span>
                            )}
                          </button>
                        </div>
                      </div>
                    );
                  }

                  // 3. Ready for First-Time Test Gate: Full Interactive Custom Quiz Configuration
                  return (
                    <div className="mt-8 rounded-2xl border border-indigo-500/30 bg-gradient-to-b from-indigo-950/30 to-slate-900/70 p-5 space-y-4 shadow-xl backdrop-blur-md">
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-indigo-900/40 pb-3">
                        <div>
                          <div className="flex items-center gap-2 text-sm font-bold text-indigo-200">
                            <span>🎯</span>
                            <span>Chapter Assessment Gate</span>
                          </div>
                          <p className="text-xs text-slate-400 mt-0.5">
                            Decide question count, difficulty, and question types to unlock the subsequent chapter.
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5 text-xs text-indigo-300/80 bg-indigo-950/60 px-3 py-1 rounded-full border border-indigo-800/40">
                          <span>⚙️ Custom Quiz Ready</span>
                        </div>
                      </div>

                      {/* Controls Grid */}
                      <div className="space-y-4">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          {/* 1. Difficulty Tier */}
                          <div className="space-y-1.5">
                            <label className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                              Difficulty Tier
                            </label>
                            <div className="flex items-center rounded-xl bg-slate-950/80 p-1 border border-slate-800">
                              {(["beginner", "intermediate", "advanced"] as QuizDifficulty[]).map((diff) => (
                                <button
                                  key={diff}
                                  type="button"
                                  onClick={() => setSelectedDifficulty(diff)}
                                  className={`flex-1 rounded-lg py-1.5 px-2 text-xs font-semibold capitalize text-center transition ${
                                    selectedDifficulty === diff
                                      ? "bg-indigo-600 text-white shadow-sm"
                                      : "text-slate-400 hover:text-slate-200"
                                  }`}
                                >
                                  {diff}
                                </button>
                              ))}
                            </div>
                          </div>

                          {/* 2. Question Count Selector & Slider */}
                          <div className="space-y-1.5">
                            <div className="flex items-center justify-between">
                              <label className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                                Question Count
                              </label>
                              <span className="text-xs font-bold text-indigo-300 bg-indigo-950/60 px-2.5 py-0.5 rounded-md border border-indigo-800/40">
                                {totalQuestions} {totalQuestions === 1 ? "Question" : "Questions"}
                              </span>
                            </div>
                            <div className="flex items-center gap-3 rounded-xl bg-slate-950/80 px-3 py-2 border border-slate-800">
                              <input
                                type="range"
                                min={2}
                                max={10}
                                value={totalQuestions}
                                onChange={(e) => setTotalQuestions(Number(e.target.value))}
                                className="w-full accent-indigo-500 cursor-pointer h-1.5 bg-slate-800 rounded-lg"
                              />
                              <div className="flex items-center gap-1 shrink-0">
                                {[2, 4, 6, 8, 10].map((count) => (
                                  <button
                                    key={count}
                                    type="button"
                                    onClick={() => setTotalQuestions(count)}
                                    className={`rounded-md px-2 py-0.5 text-[11px] font-semibold transition ${
                                      totalQuestions === count
                                        ? "bg-indigo-600 text-white"
                                        : "bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800"
                                    }`}
                                  >
                                    {count}
                                  </button>
                                ))}
                              </div>
                            </div>
                          </div>
                        </div>

                        {/* 3. Question Types Multi-Select */}
                        <div className="space-y-1.5">
                          <label className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                            Include Question Types
                          </label>
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                            {ALL_QUESTION_TYPES.map((qt) => {
                              const isSelected = selectedQuestionTypes.includes(qt.type);
                              return (
                                <button
                                  key={qt.type}
                                  type="button"
                                  onClick={() => {
                                    if (isSelected) {
                                      if (selectedQuestionTypes.length > 1) {
                                        setSelectedQuestionTypes(selectedQuestionTypes.filter((t) => t !== qt.type));
                                      }
                                    } else {
                                      setSelectedQuestionTypes([...selectedQuestionTypes, qt.type]);
                                    }
                                  }}
                                  className={`flex items-center justify-between gap-1.5 rounded-xl px-3 py-2 text-xs font-medium transition border ${
                                    isSelected
                                      ? "bg-indigo-600/25 border-indigo-500/70 text-indigo-100 shadow-sm"
                                      : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200 hover:border-slate-700"
                                  }`}
                                  title={qt.desc}
                                >
                                  <span className="flex items-center gap-1.5 truncate">
                                    <span>{qt.icon}</span>
                                    <span className="truncate">{qt.label}</span>
                                  </span>
                                  <span className={`text-[10px] shrink-0 ${isSelected ? "text-indigo-300 font-bold" : "opacity-40"}`}>
                                    {isSelected ? "✓" : "+"}
                                  </span>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      </div>

                      {/* Launch Button */}
                      <div className="flex items-center justify-end pt-2">
                        <button
                          type="button"
                          onClick={() => handleLaunchAssessment(selectedDifficulty, totalQuestions, selectedQuestionTypes)}
                          disabled={isLoadingQuiz}
                          className="flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-purple-600 px-6 py-2.5 text-xs font-bold text-white hover:opacity-95 shadow-lg shadow-indigo-600/25 disabled:opacity-50 transition"
                        >
                          {isLoadingQuiz ? (
                            <span className="flex items-center gap-2">
                              <span className="animate-spin inline-block h-3.5 w-3.5 border-2 border-white border-t-transparent rounded-full" />
                              <span>Synthesizing {totalQuestions} Custom Questions…</span>
                            </span>
                          ) : (
                            <span>
                              Start {selectedDifficulty.toUpperCase()} Assessment ({totalQuestions} Qs) →
                            </span>
                          )}
                        </button>
                      </div>
                    </div>
                  );
                })()}

                {/* Concept-Scoped YouTube Video Companion (Right below Quiz Gate) */}
                {!activeNode?.is_orientation && (
                  <YouTubeVideoCard
                    video={isYouTubeDismissed ? null : lesson.youtube_video}
                    searchResult={isYouTubeDismissed ? null : youtubeResult}
                    isLoading={isSearchingYouTube}
                    error={youtubeError}
                    onSearch={handleSearchYouTube}
                    onDismiss={() => setIsYouTubeDismissed(true)}
                  />
                )}
              </div>
            )}

            {/* View Mode: Active Quiz Gate */}
            {!isLoadingNode && viewMode === "quiz" && quiz && !quizResult && (
              <div className="space-y-5">
                <div className="flex items-center justify-between pb-3 border-b border-slate-800">
                  <button
                    type="button"
                    onClick={() => setViewMode("lesson")}
                    className="text-xs text-indigo-400 hover:text-indigo-300 font-semibold flex items-center gap-1.5 transition"
                  >
                    <span>←</span>
                    <span>Back to Lesson Reader</span>
                  </button>
                  <span className="rounded-full border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-0.5 text-[10px] font-semibold text-indigo-300 uppercase tracking-wider">
                    {quiz.difficulty || selectedDifficulty} Assessment
                  </span>
                </div>
                <QuizGate nodeId={activeNodeId!} quiz={quiz} onResult={handleQuizResult} />
              </div>
            )}

            {/* View Mode: Quiz Evaluation Result */}
            {quizResult && (
              <div
                className={[
                  "rounded-2xl border p-6 space-y-5 shadow-2xl transition-all",
                  quizResult.passed
                    ? "border-emerald-500/40 bg-emerald-950/20"
                    : "border-amber-500/40 bg-amber-950/20",
                ].join(" ")}
              >
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-lg font-bold text-slate-100">
                      Scored {quizResult.score_percent.toFixed(0)}% —{" "}
                      {quizResult.passed ? "Passed! 🎉" : "Needs Review"}
                    </p>
                    <p className="text-xs text-slate-400 mt-0.5">Passing threshold: 80%</p>
                  </div>
                  <span
                    className={[
                      "rounded-full px-3 py-1 text-xs font-semibold border",
                      quizResult.passed
                        ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/30"
                        : "bg-amber-500/20 text-amber-300 border-amber-500/30",
                    ].join(" ")}
                  >
                    {quizResult.passed ? "Mastered" : "Remediation"}
                  </span>
                </div>

                {quizResult.incorrect_topics && quizResult.incorrect_topics.length > 0 && (
                  <div className="rounded-xl border border-amber-500/30 bg-slate-950/70 p-4 space-y-2.5">
                    <h4 className="text-xs font-bold text-amber-300 uppercase tracking-wider flex items-center gap-1.5">
                      <span>⚠️</span> Incorrect Questions & Flagged Topics:
                    </h4>
                    <div className="space-y-2">
                      {quizResult.incorrect_topics.map((topic, idx) => (
                        <div
                          key={idx}
                          className="rounded-lg bg-amber-950/25 p-3 text-xs text-amber-200 border border-amber-500/20 leading-relaxed"
                        >
                          <MarkdownText content={topic} />
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {quizResult.remediation_notes &&
                  (!quizResult.incorrect_topics || quizResult.incorrect_topics.length === 0) && (
                    <p className="text-xs text-slate-300 whitespace-pre-line bg-slate-950/60 p-3.5 rounded-xl border border-slate-800">
                      {quizResult.remediation_notes}
                    </p>
                  )}

                {/* AI Concept Re-Explanation Section */}
                {quizResult.concept_re_explanation && (
                  <div className="rounded-xl border border-indigo-500/30 bg-gradient-to-br from-indigo-950/40 to-slate-950/80 p-5 space-y-3 shadow-lg">
                    <div className="flex items-center gap-2 border-b border-indigo-900/50 pb-2.5">
                      <span className="text-base">🧠</span>
                      <h4 className="text-xs font-bold uppercase tracking-wider text-indigo-200">
                        AI Concept Re-Explanation & Pedagogical Insights
                      </h4>
                    </div>
                    <div className="text-xs sm:text-sm text-slate-200 leading-relaxed space-y-2">
                      <MarkdownText content={quizResult.concept_re_explanation} />
                    </div>
                    <div className="pt-2.5 border-t border-indigo-900/40 flex items-center justify-between text-[11px] text-indigo-300/80">
                      <span className="flex items-center gap-1.5">
                        <span>🗂️</span>
                        <span>Saved as an interactive card in your Chapter Lesson reader.</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => setViewMode("lesson")}
                        className="underline hover:text-indigo-200 font-semibold"
                      >
                        View in Lesson →
                      </button>
                    </div>
                  </div>
                )}

                {quizResult.passed ? (
                  <div className="pt-2 flex flex-wrap items-center gap-3">
                    {nextNode && (
                      <button
                        type="button"
                        onClick={handleProceedToNext}
                        className="flex items-center gap-2 rounded-xl bg-gradient-to-r from-emerald-600 to-indigo-600 px-5 py-2.5 text-xs font-bold text-white shadow-lg shadow-emerald-500/20 hover:opacity-95 transition"
                      >
                        <span>Proceed to Next Chapter ({nextNode.title})</span>
                        <span>→</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setViewMode("lesson")}
                      className="rounded-xl border border-slate-700 bg-slate-800/80 px-4 py-2.5 text-xs font-semibold text-slate-200 hover:bg-slate-700 transition"
                    >
                      📖 Return to Lesson
                    </button>
                    <button
                      type="button"
                      onClick={() => handleLaunchAssessment(selectedDifficulty, totalQuestions, selectedQuestionTypes, true)}
                      disabled={isLoadingQuiz}
                      className="rounded-xl border border-indigo-500/40 bg-indigo-950/60 hover:bg-indigo-900/60 px-4 py-2.5 text-xs font-semibold text-indigo-200 transition shadow-sm disabled:opacity-50"
                    >
                      {isLoadingQuiz ? "Generating Fresh Test…" : `🎯 Generate Fresh Practice Test (${totalQuestions} Qs)`}
                    </button>
                  </div>
                ) : (
                  <div className="pt-2 flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      onClick={() => setViewMode("lesson")}
                      className="rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-bold text-white shadow-lg shadow-indigo-600/25 hover:bg-indigo-500 transition"
                    >
                      📖 Review Lesson & Explanations
                    </button>
                    <button
                      type="button"
                      onClick={() => handleLaunchAssessment(selectedDifficulty, totalQuestions, selectedQuestionTypes, true)}
                      disabled={isLoadingQuiz}
                      className="rounded-xl border border-slate-700 bg-slate-800/80 px-4 py-2.5 text-xs font-semibold text-slate-200 hover:bg-slate-700 transition disabled:opacity-50"
                    >
                      {isLoadingQuiz ? "Synthesizing Fresh Questions…" : `🔄 Retake Assessment with Fresh Questions (${totalQuestions} Qs)`}
                    </button>
                  </div>
                )}
              </div>
            )}
          </section>
      </main>
    </div>
  );
}