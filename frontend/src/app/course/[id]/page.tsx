// ====================================================================================
// frontend/src/app/course/[id]/page.tsx  (FULL FILE — reissued for Phase 5)
// ====================================================================================

/**
 * frontend/src/app/course/[id]/page.tsx
 *
 * Interactive workspace: DAG tree + lesson reader + quiz gate, composed together.
 * Owns activeNodeId / lesson / audit / quiz / quizResult as top-level state.
 *
 * PHASE 5 CHANGES:
 *   1. Initial graph load now tries GET /api/course/{id} (getCourse) FIRST.
 *      sessionStorage is now a FALLBACK for the specific case where the backend
 *      session genuinely doesn't exist yet at mount time (e.g. this page mounts
 *      before start_course's response has round-tripped in some edge case) or
 *      the server process restarted (in-memory _SESSION_STORE lost). A 404 from
 *      getCourse is the expected/handled case for "fall back to sessionStorage";
 *      if sessionStorage ALSO has nothing, that's the genuine "no session at
 *      all" error state.
 *   2. handleQuizResult now REFETCHES the graph from the backend via getCourse
 *      instead of (only) patching the local graph client-side. This is what
 *      actually surfaces a server-authored remediation node after a bounded
 *      double-failure — applyQuizResultLocally is kept as an optimistic
 *      immediate update (so the UI doesn't sit blank while the refetch is in
 *      flight) but the refetch result is what's ultimately persisted.
 *   3. LocalDepthSlider is now mounted above the lesson body, wired to
 *      changeDepth.
 */

"use client";

import { useEffect, useState } from "react";
import type {
  CourseGraph,
  CourseNode,
  DepthLevel,
  LessonContent,
  NodeContentResponse,
  PublicQuizPackage,
  QuizResult,
} from "@/types";
import { ApiError, changeDepth, getCourse, getQuiz, openNode, requestRephrase } from "@/lib/api_client";
import DagCanvas from "@/components/dag/DagCanvas";
import LessonViewer from "@/components/content/LessonViewer";
import LocalDepthSlider from "@/components/content/LocalDepthSlider";
import QuizGate from "@/components/quiz/QuizGate";

type ViewMode = "lesson" | "quiz";

/**
 * Optimistic, client-side mirror of state_manager.unlock_dependent_nodes' own
 * logic, applied immediately after a quiz submission so the UI doesn't sit idle
 * while the authoritative getCourse() refetch is in flight. The refetch result
 * (see handleQuizResult) supersedes this the moment it lands — this function's
 * output is a best-effort intermediate state, never the final source of truth.
 */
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
  const [isLoadingQuiz, setIsLoadingQuiz] = useState(false);
  const [isChangingDepth, setIsChangingDepth] = useState(false);
  const [nodeError, setNodeError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadGraph() {
      // Primary source: the authoritative backend session.
      try {
        const graph = await getCourse(courseId);
        if (!cancelled) {
          setCourseGraph(graph);
          sessionStorage.setItem(`course:${courseId}`, JSON.stringify(graph));
        }
        return;
      } catch (err) {
        if (!(err instanceof ApiError) || !err.isNotFound) {
          // A non-404 failure (network error, 500, etc.) is a real problem,
          // not a "fall back to cache" case — surface it distinctly below
          // rather than silently trying sessionStorage for an unrelated failure.
          if (!cancelled) {
            setSessionError("Couldn't reach the server to load this course. Please try again.");
          }
          return;
        }
      }

      // Fallback: the sessionStorage handoff from page.tsx, for the narrow
      // window where the backend session doesn't exist yet or was lost
      // (e.g. server restart) but the browser still has the onboarding result.
      const stored = sessionStorage.getItem(`course:${courseId}`);
      if (!stored) {
        if (!cancelled) {
          setSessionError(
            "We couldn't find this course session. It may have expired, or you navigated here directly — please start a new course."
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
    setIsLoadingNode(true);

    try {
      const content = await openNode(courseId, nodeId);
      setLesson(content.lesson);
      setAudit(content.audit);

      if (courseGraph) {
        persistGraphLocally({
          ...courseGraph,
          nodes: courseGraph.nodes.map((n) => (n.node_id === nodeId ? { ...n, status: "assessment" } : n)),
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

  async function handleTakeQuiz() {
    if (!activeNodeId) return;
    setIsLoadingQuiz(true);
    setNodeError(null);

    try {
      const fetchedQuiz = await getQuiz(activeNodeId);
      setQuiz(fetchedQuiz);
      setViewMode("quiz");
    } catch (err) {
      if (err instanceof ApiError && err.isConflict) {
        setNodeError("This lesson's quiz isn't active anymore — try reopening the topic.");
      } else if (err instanceof ApiError) {
        setNodeError(err.message);
      } else {
        setNodeError("Something went wrong loading the quiz.");
      }
    } finally {
      setIsLoadingQuiz(false);
    }
  }

  async function handleRephrase(highlightedText: string) {
    if (!activeNodeId) return;
    try {
      const updatedLesson = await requestRephrase(courseId, activeNodeId, highlightedText);
      setLesson(updatedLesson);
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : "Something went wrong requesting that rephrase.";
      setNodeError(message);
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
        err instanceof ApiError ? err.message : "Something went wrong changing the explanation depth.";
      setNodeError(message);
    } finally {
      setIsChangingDepth(false);
    }
  }

  async function handleQuizResult(result: QuizResult) {
    setQuizResult(result);

    // Optimistic immediate patch so the UI reflects the outcome without delay...
    if (courseGraph) {
      persistGraphLocally(applyQuizResultLocally(courseGraph, result));
    }

    // ...then refetch the AUTHORITATIVE graph from the backend. This is what
    // actually surfaces a server-authored remediation node (title/pacing from
    // agent_syllabus.author_remediation_node) after a bounded double-failure —
    // the optimistic patch above has no way to know that node's content.
    try {
      const refreshedGraph = await getCourse(courseId);
      persistGraphLocally(refreshedGraph);
    } catch {
      // Non-fatal: the optimistic patch above already reflects the immediate
      // outcome for this one node. A failed refetch just means a newly
      // injected remediation node (if any) won't appear until the next
      // successful getCourse call — logged rather than shown to the student,
      // since the quiz result itself is already correctly displayed.
      console.warn("Failed to refetch course graph after quiz submission");
    }
  }

  if (sessionError) {
    return (
      <main className="mx-auto max-w-lg px-6 py-16 text-center">
        <p className="text-gray-700">{sessionError}</p>
        <a href="/" className="mt-4 inline-block text-sm font-medium text-blue-600 hover:underline">
          Start a new course
        </a>
      </main>
    );
  }

  if (!courseGraph) {
    return (
      <main className="mx-auto max-w-lg px-6 py-16 text-center text-sm text-gray-400">
        Loading course…
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-6xl px-6 py-8">
      <h1 className="text-xl font-bold text-gray-900">{courseGraph.topic}</h1>

      <div className="mt-6 flex flex-col gap-6 lg:flex-row">
        <aside className="lg:w-80 lg:shrink-0">
          <DagCanvas graph={courseGraph} activeNodeId={activeNodeId} onNodeSelect={handleNodeSelect} />
        </aside>

        <section className="min-w-0 flex-1">
          {nodeError && (
            <p role="alert" className="mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800">
              {nodeError}
            </p>
          )}

          {isLoadingNode && <p className="text-sm text-gray-400">Loading lesson…</p>}

          {!isLoadingNode && !activeNodeId && (
            <p className="text-sm text-gray-400">Select an unlocked topic from the graph to begin.</p>
          )}

          {!isLoadingNode && viewMode === "lesson" && lesson && (
            <div>
              {audit && audit.verdict === "flagged" && (
                <p className="mb-4 rounded-md border border-red-200 bg-red-50 p-2 text-xs text-red-700">
                  This lesson has been flagged for review — some content may need verification.
                </p>
              )}

              <div className="mb-4 flex items-center justify-between">
                <LocalDepthSlider value={lesson.depth_level} onChange={handleDepthChange} disabled={isChangingDepth} />
                {isChangingDepth && <span className="text-xs text-gray-400">Regenerating…</span>}
              </div>

              <LessonViewer lesson={lesson} onRephraseRequest={handleRephrase} />

              <button
                type="button"
                onClick={handleTakeQuiz}
                disabled={isLoadingQuiz}
                className="mt-6 rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-gray-300"
              >
                {isLoadingQuiz ? "Loading quiz…" : "Ready for the quiz?"}
              </button>
            </div>
          )}

          {!isLoadingNode && viewMode === "quiz" && quiz && !quizResult && (
            <QuizGate nodeId={activeNodeId!} quiz={quiz} onResult={handleQuizResult} />
          )}

          {quizResult && (
            <div
              className={[
                "rounded-lg border p-4",
                quizResult.passed ? "border-green-300 bg-green-50" : "border-orange-300 bg-orange-50",
              ].join(" ")}
            >
              <p className="font-semibold text-gray-900">
                Scored {quizResult.score_percent.toFixed(0)}% — {quizResult.passed ? "Passed!" : "Not quite yet"}
              </p>
              {quizResult.remediation_notes && (
                <p className="mt-2 text-sm text-gray-700">{quizResult.remediation_notes}</p>
              )}
              {quizResult.resulting_node_status === "human_review" && (
                <p className="mt-2 text-sm text-red-700">
                  This topic has been paused for instructor review after repeated attempts.
                </p>
              )}
              {quizResult.passed && (
                <p className="mt-2 text-sm text-gray-600">
                  Nice work — check the graph for newly unlocked topics.
                </p>
              )}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}