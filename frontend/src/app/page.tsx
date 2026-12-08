"use client";

import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ApiError,
  assessTopicScope,
  deleteCourse,
  getCourseHistory,
  getCourseStatus,
  getUserProfile,
  renameCourse,
  startCourse,
  uploadMaterials,
} from "@/lib/api_client";
import type {
  CourseSummary,
  DocumentManifest,
  ScopeAssessmentQuestion,
  TopicMismatchResult,
  UserProfile,
} from "@/types";

const FAMILIARITY_LEVELS = [
  { id: "beginner", label: "🌱 Complete Beginner", desc: "Start from absolute zero" },
  { id: "basics", label: "📖 Basic Idea", desc: "Know basic terms, need structured clarity" },
  { id: "intermediate", label: "⚡ Intermediate", desc: "Solve problems, deepen mechanics" },
  { id: "advanced", label: "🔬 Advanced", desc: "Rigorous proofs, edge cases & mastery" },
];

const PEDAGOGY_FOCUSES = [
  { id: "analogies", label: "💡 Intuitive Analogies & Visuals" },
  { id: "problem_solving", label: "🎯 Exam-Style Problem Solving" },
  { id: "code_practical", label: "💻 Hands-On Code & Implementation" },
  { id: "first_principles", label: "📐 Mathematical Proofs & Derivations" },
];

export default function HomePage() {
  const router = useRouter();
  const fileInputRef = useRef<HTMLInputElement>(null);

  // User Profile
  const [userProfile, setUserProfile] = useState<UserProfile | null>(null);
  const [mounted, setMounted] = useState(false);

  // Sidebar State
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [coursesHistory, setCoursesHistory] = useState<CourseSummary[]>([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);

  // Course Rename Modal State
  const [renamingCourse, setRenamingCourse] = useState<CourseSummary | null>(null);
  const [newTitleInput, setNewTitleInput] = useState("");
  const [isRenaming, setIsRenaming] = useState(false);

  // Core Course Inputs
  const [courseTitle, setCourseTitle] = useState("");
  const [topic, setTopic] = useState("");
  const [timeBudgetMinutes, setTimeBudgetMinutes] = useState(45);
  const [isInfiniteBudget, setIsInfiniteBudget] = useState(false);

  // Detail / Fine-Tune Tuning State
  const [showAdvancedTuning, setShowAdvancedTuning] = useState(false);
  const [familiarity, setFamiliarity] = useState("basics");
  const [pedagogyFocus, setPedagogyFocus] = useState("analogies");
  const [specificFocus, setSpecificFocus] = useState("");

  // Submission & Generation State
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Study Materials State
  const [uploadedFiles, setUploadedFiles] = useState<File[]>([]);
  const [isUploadingFiles, setIsUploadingFiles] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [documentManifest, setDocumentManifest] = useState<DocumentManifest | null>(null);
  const [uploadSessionId, setUploadSessionId] = useState<string | null>(null);

  // Scope Clarification State
  const [clarificationQuestions, setClarificationQuestions] = useState<ScopeAssessmentQuestion[]>([]);
  const [clarificationAnswers, setClarificationAnswers] = useState<Record<string, string[]>>({});
  const [showClarification, setShowClarification] = useState(false);

  // Topic Mismatch State
  const [mismatchData, setMismatchData] = useState<TopicMismatchResult | null>(null);

  // Hydration-safe initial load
  useEffect(() => {
    setMounted(true);
    if (typeof window !== "undefined") {
      try {
        const saved = localStorage.getItem("user_profile");
        if (saved) setUserProfile(JSON.parse(saved));
      } catch {}
    }

    async function init() {
      try {
        const profile = await getUserProfile();
        if (!profile || !profile.academic_status_and_age) {
          router.push("/signup");
          return;
        }
        setUserProfile(profile);
        if (typeof window !== "undefined") {
          localStorage.setItem("user_profile", JSON.stringify(profile));
        }
      } catch {
        router.push("/signup");
        return;
      }
      loadHistory();
    }
    init();
  }, [router]);

  async function loadHistory() {
    setIsLoadingHistory(true);
    try {
      const history = await getCourseHistory();
      setCoursesHistory(history);
    } catch (err) {
      console.warn("Failed to load course history:", err);
    } finally {
      setIsLoadingHistory(false);
    }
  }

  // File Upload Handlers
  async function handleFilesSelected(newFiles: FileList | null) {
    if (!newFiles || newFiles.length === 0) return;
    const fileArray = Array.from(newFiles);
    const combined = [...uploadedFiles, ...fileArray];
    setUploadedFiles(combined);
    setIsUploadingFiles(true);
    setUploadError(null);

    try {
      const res = await uploadMaterials(combined, uploadSessionId || undefined);
      setDocumentManifest(res.manifest);
      setUploadSessionId(res.session_id);

      if (!topic.trim() && res.manifest.detected_topic) {
        setTopic(res.manifest.detected_topic);
      }
      if (!courseTitle.trim() && res.manifest.detected_topic) {
        setCourseTitle(res.manifest.detected_topic.slice(0, 40));
      }
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        setUploadError(err.message);
      } else {
        setUploadError("Failed to parse study notes. Ensure files are valid PDF, PPT, DOCX, TXT, or MD.");
      }
    } finally {
      setIsUploadingFiles(false);
    }
  }

  function handleRemoveFile(index: number) {
    const remaining = uploadedFiles.filter((_, i) => i !== index);
    setUploadedFiles(remaining);
    if (remaining.length === 0) {
      setDocumentManifest(null);
      setUploadSessionId(null);
    }
  }

  // Course Rename & Delete Handlers
  async function handleConfirmRename() {
    if (!renamingCourse || !newTitleInput.trim()) return;
    setIsRenaming(true);
    try {
      await renameCourse(renamingCourse.course_id, newTitleInput.trim());
      setRenamingCourse(null);
      await loadHistory();
    } catch (err) {
      console.error("Failed to rename course:", err);
    } finally {
      setIsRenaming(false);
    }
  }

  async function handleDeleteCourse(courseId: string, e: React.MouseEvent) {
    e.stopPropagation();
    if (!confirm("Are you sure you want to delete this course from local storage?")) return;
    try {
      await deleteCourse(courseId);
      await loadHistory();
    } catch (err) {
      console.error("Failed to delete course:", err);
    }
  }

  // Course Generation Execution
  async function executeCourseGeneration(options: {
    overrideTopic?: string;
    clarifications?: Record<string, string[]>;
  }) {
    if (!userProfile) return;

    const clientId = crypto.randomUUID();
    setIsSubmitting(true);
    setError(null);
    setShowClarification(false);
    setMismatchData(null);
    setStatusMessage("Synthesizing personalized DAG...");

    const pollInterval = setInterval(async () => {
      try {
        const s = await getCourseStatus(clientId);
        if (s?.status && s.status !== "Idle") {
          setStatusMessage(s.status);
        }
      } catch {}
    }, 700);

    try {
      let finalTopic = options.overrideTopic !== undefined ? options.overrideTopic : topic.trim();

      // Enrich topic prompt with fine-tuned details
      const detailParts: string[] = [];
      const famObj = FAMILIARITY_LEVELS.find((f) => f.id === familiarity);
      if (famObj) detailParts.push(`Starting Familiarity: ${famObj.label}`);
      const pedObj = PEDAGOGY_FOCUSES.find((p) => p.id === pedagogyFocus);
      if (pedObj) detailParts.push(`Preferred Focus: ${pedObj.label}`);
      if (specificFocus.trim()) detailParts.push(`Specific Focus Areas: ${specificFocus.trim()}`);

      if (detailParts.length > 0) {
        finalTopic = `${finalTopic} [Details: ${detailParts.join(" | ")}]`;
      }

      const finalTitle = courseTitle.trim() || topic.trim().slice(0, 40) || "Untitled Course";

      const { course_graph } = await startCourse({
        course_id: clientId,
        course_title: finalTitle,
        profile: userProfile,
        topic: finalTopic,
        time_budget_minutes: isInfiniteBudget ? 0 : timeBudgetMinutes,
        is_infinite_budget: isInfiniteBudget,
        clarification_answers: options.clarifications,
        document_manifest: documentManifest,
        uploaded_file_ids: documentManifest?.files.map((f) => f.file_id) ?? [],
      });

      clearInterval(pollInterval);
      sessionStorage.setItem(`course:${course_graph.course_id}`, JSON.stringify(course_graph));
      router.push(`/course/${course_graph.course_id}`);
    } catch (err) {
      clearInterval(pollInterval);
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Something went wrong generating your course. Please try again.");
      }
      setIsSubmitting(false);
      setStatusMessage(null);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const hasTopicOrDoc = topic.trim().length > 0 || (documentManifest !== null && documentManifest.files.length > 0);
    if (!hasTopicOrDoc || !userProfile) return;

    setError(null);
    setMismatchData(null);
    setIsSubmitting(true);
    setStatusMessage("Assessing topic clarity & study materials...");

    try {
      const scopeRes = await assessTopicScope({
        topic: topic.trim(),
        profile: userProfile,
        time_budget_minutes: isInfiniteBudget ? 0 : timeBudgetMinutes,
        is_infinite_budget: isInfiniteBudget,
        document_manifest: documentManifest,
      });

      if (scopeRes.is_mismatch && scopeRes.mismatch_details) {
        setMismatchData(scopeRes.mismatch_details);
        setIsSubmitting(false);
        setStatusMessage(null);
        return;
      }

      if (!topic.trim() && scopeRes.inferred_topic) {
        setTopic(scopeRes.inferred_topic);
        if (!courseTitle.trim()) setCourseTitle(scopeRes.inferred_topic.slice(0, 40));
      }

      if (scopeRes.needs_clarification && scopeRes.questions && scopeRes.questions.length > 0) {
        setClarificationQuestions(scopeRes.questions);
        const initialAnswers: Record<string, string[]> = {};
        for (const q of scopeRes.questions) {
          if (q.options.length > 0) {
            initialAnswers[q.question_id] = [q.options[0]];
          }
        }
        setClarificationAnswers(initialAnswers);
        setShowClarification(true);
        setIsSubmitting(false);
        setStatusMessage(null);
        return;
      }
    } catch {
      // Proceed directly if assessment times out
    }

    await executeCourseGeneration({});
  }

  const hasTopicOrDoc = topic.trim().length > 0 || (documentManifest !== null && documentManifest.files.length > 0);
  const canSubmit = hasTopicOrDoc && !isSubmitting && !isUploadingFiles;

  return (
    <div className="flex h-screen bg-[#07090e] text-slate-100 overflow-hidden font-sans select-none">
      {/* 1. LEFT SIDEBAR */}
      <aside
        className={`${
          sidebarOpen ? "w-72" : "w-0 -translate-x-full"
        } transition-all duration-300 ease-in-out border-r border-slate-800/80 bg-[#090c14]/90 backdrop-blur-xl flex flex-col justify-between z-30 relative overflow-hidden`}
      >
        <div className="flex flex-col h-full min-w-[18rem] p-4">
          {/* Sidebar Top: Logo & New Course Button */}
          <div className="space-y-4 mb-3">
            <div className="flex items-center justify-between px-2 pt-2">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-indigo-500 via-purple-500 to-cyan-400 p-[1px]">
                  <div className="w-full h-full bg-slate-950 rounded-[7px] flex items-center justify-center">
                    <svg className="w-4 h-4 text-indigo-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 10V3L4 14h7v7l9-11h-7z" />
                    </svg>
                  </div>
                </div>
                <span className="font-display font-bold text-sm tracking-tight text-white">Curriculum Studio</span>
              </div>
              <button
                onClick={() => setSidebarOpen(false)}
                className="p-1 text-slate-500 hover:text-slate-300 rounded-md hover:bg-slate-800/60 transition-colors cursor-pointer"
                title="Collapse sidebar"
              >
                <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 19l-7-7 7-7m8 14l-7-7 7-7" />
                </svg>
              </button>
            </div>

            <button
              onClick={() => {
                setCourseTitle("");
                setTopic("");
                setSpecificFocus("");
                setUploadedFiles([]);
                setDocumentManifest(null);
                setUploadSessionId(null);
                setError(null);
              }}
              className="w-full py-2.5 px-3.5 rounded-xl bg-slate-900 hover:bg-slate-800/90 border border-slate-800 hover:border-indigo-500/40 text-slate-200 text-xs font-medium flex items-center gap-2.5 shadow-sm transition-all duration-200 group cursor-pointer"
            >
              <div className="w-5 h-5 rounded-md bg-indigo-500/20 text-indigo-400 flex items-center justify-center group-hover:bg-indigo-500 group-hover:text-white transition-colors">
                +
              </div>
              <span>New Course</span>
            </button>
          </div>

          {/* Past Courses Section */}
          <div className="flex-1 overflow-y-auto pr-1 space-y-1">
            <div className="px-2 py-2 text-[11px] font-semibold tracking-wider text-slate-500 uppercase">
              Recent Courses
            </div>

            {isLoadingHistory ? (
              <div className="px-3 py-6 text-center text-xs text-slate-500">Loading history...</div>
            ) : coursesHistory.length === 0 ? (
              <div className="px-3 py-8 text-center text-xs text-slate-500/80 leading-relaxed">
                No past courses saved yet. Start learning to populate your library.
              </div>
            ) : (
              coursesHistory.map((course) => (
                <div
                  key={course.course_id}
                  onClick={() => router.push(`/course/${course.course_id}`)}
                  className="group relative flex items-center justify-between px-3 py-2.5 rounded-xl text-xs text-slate-300 hover:text-white hover:bg-slate-800/60 border border-transparent hover:border-slate-700/60 cursor-pointer transition-all"
                >
                  <div className="flex-1 min-w-0 pr-2">
                    <div className="font-medium truncate">{course.title || course.topic}</div>
                    <div className="text-[10px] text-slate-500 truncate mt-0.5">
                      {course.total_nodes} chapters • {course.completed_nodes} completed
                    </div>
                  </div>

                  <div className="opacity-0 group-hover:opacity-100 flex items-center gap-1 transition-opacity">
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        setRenamingCourse(course);
                        setNewTitleInput(course.title);
                      }}
                      className="p-1 hover:text-indigo-300 rounded hover:bg-slate-700/60"
                      title="Rename course"
                    >
                      <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
                      </svg>
                    </button>
                    <button
                      onClick={(e) => handleDeleteCourse(course.course_id, e)}
                      className="p-1 hover:text-rose-400 rounded hover:bg-slate-700/60"
                      title="Delete course"
                    >
                      <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                      </svg>
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Sidebar Bottom: Profile Widget */}
          <div className="pt-3 border-t border-slate-800/80">
            <button
              onClick={() => router.push("/profile")}
              className="w-full flex items-center justify-between p-2.5 rounded-xl bg-slate-900/60 hover:bg-slate-800/80 border border-slate-800/80 hover:border-slate-700 text-left transition-all group cursor-pointer"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-8 h-8 rounded-full bg-gradient-to-tr from-indigo-600 to-cyan-500 flex items-center justify-center text-xs font-bold text-white shadow-sm">
                  {mounted && userProfile?.full_name ? userProfile.full_name.charAt(0).toUpperCase() : "U"}
                </div>
                <div className="min-w-0" suppressHydrationWarning>
                  <div className="text-xs font-semibold text-white truncate group-hover:text-indigo-300 transition-colors">
                    {mounted && userProfile?.full_name ? userProfile.full_name : "Learner"}
                  </div>
                  <div className="text-[10px] text-slate-400 truncate">
                    {mounted && userProfile?.academic_status_and_age ? userProfile.academic_status_and_age : "Profile settings"}
                  </div>
                </div>
              </div>
              <svg className="w-4 h-4 text-slate-500 group-hover:text-slate-300 transition-colors" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
              </svg>
            </button>
          </div>
        </div>
      </aside>

      {/* 2. MAIN PROMPT STUDIO */}
      <main className="flex-1 flex flex-col h-full overflow-y-auto relative z-10">
        {!sidebarOpen && (
          <button
            onClick={() => setSidebarOpen(true)}
            className="absolute top-5 left-5 z-40 p-2 rounded-xl bg-slate-900/80 border border-slate-800 hover:border-slate-700 text-slate-300 hover:text-white backdrop-blur shadow-lg transition-all cursor-pointer"
            title="Open sidebar"
          >
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>
        )}

        {/* Ambient subtle background glows */}
        <div className="pointer-events-none absolute top-12 left-1/3 w-[500px] h-[500px] bg-indigo-600/5 rounded-full blur-[140px]" />
        <div className="pointer-events-none absolute bottom-12 right-1/4 w-[500px] h-[500px] bg-cyan-600/5 rounded-full blur-[140px]" />

        {/* Studio Content Container */}
        <div className="flex-1 flex flex-col justify-center items-center px-6 py-8 max-w-2xl mx-auto w-full">
          {/* Greeting */}
          <div className="text-center mb-6 space-y-1.5" suppressHydrationWarning>
            <h1 className="text-3xl sm:text-4xl font-display font-bold text-white tracking-tight">
              What would you like to master today,{" "}
              <span className="bg-gradient-to-r from-indigo-400 via-purple-300 to-cyan-300 bg-clip-text text-transparent">
                {mounted && userProfile?.full_name ? userProfile.full_name : "Learner"}
              </span>
              ?
            </h1>
            <p className="text-xs text-slate-400 max-w-md mx-auto">
              Calibrated for {mounted && userProfile?.academic_status_and_age ? userProfile.academic_status_and_age : "your stage"}. Enter a concept or attach notes to synthesize a personalized curriculum.
            </p>
          </div>

          {/* Unified Concise Studio Card */}
          <div className="w-full rounded-3xl bg-slate-900/70 backdrop-blur-2xl border border-slate-800/80 hover:border-slate-700/80 shadow-2xl p-6 sm:p-7 transition-all duration-300 relative">
            <div className="absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r from-transparent via-indigo-500/70 to-transparent" />

            <form onSubmit={handleSubmit} className="space-y-4">
              {/* Row 1: Short Course Title & Attach Notes Button */}
              <div className="flex items-center gap-3">
                <input
                  type="text"
                  value={courseTitle}
                  onChange={(e) => setCourseTitle(e.target.value)}
                  placeholder="Course Title (e.g. Linear Equations in Two Variables)"
                  className="flex-1 px-4 py-2.5 rounded-xl bg-slate-950/80 border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500/80 focus:ring-1 focus:ring-indigo-500/20 text-xs font-medium transition-all"
                />

                <input
                  type="file"
                  ref={fileInputRef}
                  multiple
                  accept=".pdf,.pptx,.ppt,.docx,.txt,.md"
                  onChange={(e) => handleFilesSelected(e.target.files)}
                  className="hidden"
                />
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={isUploadingFiles}
                  className="px-3.5 py-2.5 rounded-xl bg-slate-800/80 hover:bg-slate-700/80 border border-slate-700/80 text-xs text-indigo-300 hover:text-white transition-all flex items-center gap-1.5 cursor-pointer whitespace-nowrap shrink-0"
                >
                  <svg className="w-3.5 h-3.5 text-indigo-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13" />
                  </svg>
                  <span>{isUploadingFiles ? "Extracting..." : "+ Notes / Slides"}</span>
                </button>
              </div>

              {/* Uploaded Files Chips */}
              {uploadedFiles.length > 0 && (
                <div className="flex flex-wrap gap-2 pt-1">
                  {uploadedFiles.map((file, i) => (
                    <div
                      key={i}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-indigo-950/40 border border-indigo-500/30 text-[11px] text-indigo-200"
                    >
                      <span className="truncate max-w-[160px]">{file.name}</span>
                      <button
                        type="button"
                        onClick={() => handleRemoveFile(i)}
                        className="text-slate-400 hover:text-rose-400 font-bold ml-1"
                      >
                        ×
                      </button>
                    </div>
                  ))}
                  {documentManifest && (
                    <span className="text-[10px] text-emerald-400 self-center font-medium">
                      ✓ {documentManifest.total_chunks} sections parsed
                    </span>
                  )}
                </div>
              )}
              {uploadError && <div className="text-xs text-rose-400">{uploadError}</div>}

              {/* Row 2: Main Concept or Goal Input */}
              <div className="relative">
                <textarea
                  value={topic}
                  onChange={(e) => setTopic(e.target.value)}
                  rows={2}
                  placeholder="What concept would you like to master? (e.g. Systems of linear equations, graphical methods & substitution)..."
                  className="w-full px-4 py-3 rounded-xl bg-slate-950/80 border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500/80 focus:ring-1 focus:ring-indigo-500/20 text-xs sm:text-sm resize-none transition-all"
                />
              </div>

              {/* Row 3: Pacing & Fine-Tune Detail Toggle */}
              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                {/* Session Pacing Pills */}
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] text-slate-500 font-medium mr-1">Pacing:</span>
                  {[15, 30, 45, 60].map((mins) => (
                    <button
                      type="button"
                      key={mins}
                      onClick={() => {
                        setTimeBudgetMinutes(mins);
                        setIsInfiniteBudget(false);
                      }}
                      className={`text-[11px] px-2.5 py-1 rounded-lg border transition-all cursor-pointer ${
                        !isInfiniteBudget && timeBudgetMinutes === mins
                          ? "bg-indigo-600 border-indigo-500 text-white font-medium shadow-sm shadow-indigo-600/30"
                          : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {mins}m
                    </button>
                  ))}
                  <button
                    type="button"
                    onClick={() => setIsInfiniteBudget(!isInfiniteBudget)}
                    className={`text-[11px] px-2.5 py-1 rounded-lg border transition-all cursor-pointer ${
                      isInfiniteBudget
                        ? "bg-purple-600 border-purple-500 text-white font-medium shadow-sm shadow-purple-600/30"
                        : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    ∞ Deep
                  </button>
                </div>

                {/* Fine-Tune Detail Toggle */}
                <button
                  type="button"
                  onClick={() => setShowAdvancedTuning(!showAdvancedTuning)}
                  className={`text-[11px] px-3 py-1 rounded-lg border flex items-center gap-1.5 transition-all cursor-pointer ${
                    showAdvancedTuning
                      ? "bg-indigo-500/20 border-indigo-400 text-indigo-300 font-medium"
                      : "bg-slate-950/40 border-slate-800 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <svg className={`w-3.5 h-3.5 transition-transform ${showAdvancedTuning ? "rotate-90 text-indigo-400" : ""}`} fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 6V4m0 2a2 2 0 100 4m0-4a2 2 0 110 4m-6 8a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4m6 6v10m6-2a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4" />
                  </svg>
                  <span>{showAdvancedTuning ? "Hide Tuning" : "Fine-Tune Details"}</span>
                </button>
              </div>

              {/* Expandable Fine-Tune Details Section */}
              {showAdvancedTuning && (
                <div className="p-4 rounded-2xl bg-slate-950/90 border border-slate-800/80 space-y-3.5 animate-fadeIn">
                  {/* Familiarity Level */}
                  <div>
                    <label className="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1.5">
                      Current Familiarity Level
                    </label>
                    <div className="grid grid-cols-2 gap-2">
                      {FAMILIARITY_LEVELS.map((f) => (
                        <button
                          type="button"
                          key={f.id}
                          onClick={() => setFamiliarity(f.id)}
                          className={`p-2 rounded-xl text-left border transition-all cursor-pointer ${
                            familiarity === f.id
                              ? "bg-indigo-500/20 border-indigo-400 text-white shadow-sm"
                              : "bg-slate-900/60 border-slate-800 text-slate-400 hover:text-slate-200 hover:bg-slate-800/40"
                          }`}
                        >
                          <div className="text-xs font-medium">{f.label}</div>
                          <div className="text-[10px] text-slate-500 mt-0.5">{f.desc}</div>
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Pedagogy Focus */}
                  <div>
                    <label className="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1.5">
                      Pedagogical Focus
                    </label>
                    <div className="grid grid-cols-2 gap-2">
                      {PEDAGOGY_FOCUSES.map((p) => (
                        <button
                          type="button"
                          key={p.id}
                          onClick={() => setPedagogyFocus(p.id)}
                          className={`px-3 py-2 rounded-xl text-left border text-xs transition-all cursor-pointer ${
                            pedagogyFocus === p.id
                              ? "bg-indigo-500/20 border-indigo-400 text-white font-medium"
                              : "bg-slate-900/60 border-slate-800 text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Specific Emphases or Exclusions */}
                  <div>
                    <label className="block text-[10px] font-semibold text-slate-400 uppercase tracking-wider mb-1">
                      Specific Areas to Focus or Avoid (Optional)
                    </label>
                    <input
                      type="text"
                      value={specificFocus}
                      onChange={(e) => setSpecificFocus(e.target.value)}
                      placeholder="e.g. Focus on word problems & elimination, avoid matrix algebra..."
                      className="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-800 text-white placeholder-slate-500 text-xs focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                </div>
              )}

              {/* Status or Error Notifications */}
              {statusMessage && (
                <div className="p-3 rounded-xl bg-indigo-500/10 border border-indigo-500/20 text-indigo-300 text-xs flex items-center gap-2.5">
                  <div className="w-3.5 h-3.5 border-2 border-indigo-400 border-t-transparent rounded-full animate-spin" />
                  <span>{statusMessage}</span>
                </div>
              )}

              {error && (
                <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center gap-2">
                  <span>{error}</span>
                </div>
              )}

              {/* Submit Button */}
              <div className="pt-2 flex justify-end">
                <button
                  type="submit"
                  disabled={!canSubmit}
                  className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-indigo-500 via-purple-600 to-cyan-500 text-white font-semibold text-xs shadow-lg shadow-indigo-500/25 hover:shadow-indigo-500/40 hover:opacity-95 active:scale-[0.99] transition-all flex items-center gap-2 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                >
                  {isSubmitting ? (
                    <>
                      <div className="w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin" />
                      <span>Synthesizing Course...</span>
                    </>
                  ) : (
                    <>
                      <span>Generate Course</span>
                      <span>→</span>
                    </>
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      </main>

      {/* 3. MODAL: Topic Mismatch Detection */}
      {mismatchData && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="w-full max-w-lg rounded-2xl bg-slate-900 border border-amber-500/40 p-6 shadow-2xl space-y-4">
            <div className="flex items-start gap-3">
              <div className="p-2 rounded-xl bg-amber-500/10 text-amber-400">
                <svg className="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                </svg>
              </div>
              <div>
                <h3 className="font-display font-bold text-white text-base">Study Notes Mismatch</h3>
                <p className="text-xs text-slate-300 mt-1 leading-relaxed">{mismatchData.explanation}</p>
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 text-xs space-y-1.5">
              <div>
                <span className="text-slate-500">You requested: </span>
                <span className="text-indigo-300 font-semibold">{mismatchData.user_topic}</span>
              </div>
              <div>
                <span className="text-slate-500">Your notes contain: </span>
                <span className="text-amber-300 font-semibold">{mismatchData.material_topic}</span>
              </div>
            </div>

            <div className="space-y-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setTopic(mismatchData.material_topic);
                  setCourseTitle(mismatchData.material_topic.slice(0, 40));
                  setMismatchData(null);
                  executeCourseGeneration({ overrideTopic: mismatchData.material_topic });
                }}
                className="w-full py-2.5 px-4 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium text-left transition-colors cursor-pointer"
              >
                1. Study notes topic: &ldquo;{mismatchData.material_topic}&rdquo;
              </button>
              <button
                type="button"
                onClick={() => {
                  setUploadedFiles([]);
                  setDocumentManifest(null);
                  setUploadSessionId(null);
                  setMismatchData(null);
                  executeCourseGeneration({});
                }}
                className="w-full py-2.5 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium text-left transition-colors cursor-pointer"
              >
                2. Discard notes & study &ldquo;{mismatchData.user_topic}&rdquo; using online sources
              </button>
              <button
                type="button"
                onClick={() => setMismatchData(null)}
                className="w-full py-2.5 px-4 rounded-xl border border-slate-700 text-slate-400 hover:text-white text-xs text-center transition-colors cursor-pointer"
              >
                Cancel & re-upload notes
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 4. MODAL: Multi-track Scope Clarification */}
      {showClarification && clarificationQuestions.length > 0 && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="w-full max-w-lg rounded-2xl bg-slate-900 border border-indigo-500/40 p-6 shadow-2xl space-y-4 max-h-[90vh] overflow-y-auto">
            <h3 className="font-display font-bold text-white text-base">Select Your Learning Focus</h3>
            <p className="text-xs text-slate-400">
              This topic has multiple rich focus areas. Select all the concepts you want to include:
            </p>

            <div className="space-y-4">
              {clarificationQuestions.map((q) => (
                <div key={q.question_id} className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2">
                  <div className="text-xs font-medium text-slate-200">{q.question_text}</div>
                  <div className="space-y-1.5">
                    {q.options.map((opt) => {
                      const isSelected = clarificationAnswers[q.question_id]?.includes(opt);
                      return (
                        <button
                          type="button"
                          key={opt}
                          onClick={() => {
                            const current = clarificationAnswers[q.question_id] || [];
                            const updated = current.includes(opt)
                              ? current.filter((x) => x !== opt)
                              : [...current, opt];
                            setClarificationAnswers({ ...clarificationAnswers, [q.question_id]: updated });
                          }}
                          className={`w-full text-left px-3 py-2 rounded-lg text-xs border transition-colors flex items-center justify-between cursor-pointer ${
                            isSelected
                              ? "bg-indigo-600/20 border-indigo-500 text-white font-medium"
                              : "bg-slate-900/60 border-slate-800 text-slate-400 hover:text-slate-200"
                          }`}
                        >
                          <span>{opt}</span>
                          {isSelected && <span className="text-indigo-400 font-bold">✓</span>}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowClarification(false)}
                className="px-4 py-2 rounded-xl text-xs text-slate-400 hover:text-white transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => executeCourseGeneration({ clarifications: clarificationAnswers })}
                className="px-5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold shadow transition-colors cursor-pointer"
              >
                Generate Tailored Course →
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 5. MODAL: Rename Course */}
      {renamingCourse && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="w-full max-w-sm rounded-2xl bg-slate-900 border border-slate-800 p-6 shadow-2xl space-y-4">
            <h3 className="font-display font-bold text-white text-base">Rename Course</h3>
            <div>
              <label className="block text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-1.5">
                New Course Title
              </label>
              <input
                type="text"
                autoFocus
                value={newTitleInput}
                onChange={(e) => setNewTitleInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleConfirmRename()}
                className="w-full px-3.5 py-2.5 rounded-xl bg-slate-950 border border-slate-800 text-white text-xs focus:outline-none focus:border-indigo-500"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setRenamingCourse(null)}
                className="px-4 py-2 rounded-xl text-xs text-slate-400 hover:text-white transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmRename}
                disabled={isRenaming || !newTitleInput.trim()}
                className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors disabled:opacity-50 cursor-pointer"
              >
                {isRenaming ? "Saving..." : "Save Title"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}