"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getUserProfile, saveUserProfile } from "@/lib/api_client";
import type { UserProfile } from "@/types";

const ACADEMIC_PRESETS = [
  "9th-10th Grade High School Student",
  "11th-12th Grade (Pre-College / STEM)",
  "Undergraduate Student",
  "Graduate / PhD Researcher",
  "Working Professional / Lifelong Learner",
];

const HABIT_PRESETS = [
  "Visual breakdowns with interactive diagrams and steps",
  "Hands-on code snippets and practical applications",
  "First-principles mathematical proofs and derivations",
  "Intuitive real-world analogies and narrative explanations",
];

const ANALOGY_PRESETS = [
  "🎮 Gaming Mechanics",
  "🚀 Space & Astronomy",
  "⚽ Sports & Tactics",
  "💻 Software Engineering",
  "🍳 Culinary Arts",
  "📈 Finance & Markets",
  "🎵 Music Theory",
  "🏗️ Architecture & Physics",
  "🎬 Cinema & Storytelling",
  "🌿 Biology & Nature",
];

export default function SignupPage() {
  const router = useRouter();

  // Step state (0: Name, 1: Academic level, 2: Learning habits, 3: Interests & Analogies)
  const [currentStep, setCurrentStep] = useState(0);

  const [fullName, setFullName] = useState("");
  const [academicStatus, setAcademicStatus] = useState("");
  const [learningHabits, setLearningHabits] = useState("");
  const [selectedAnalogies, setSelectedAnalogies] = useState<string[]>([
    "🎮 Gaming Mechanics",
    "💻 Software Engineering",
  ]);
  const [customAnalogy, setCustomAnalogy] = useState("");

  const [isSaving, setIsSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Load existing profile if present
  useEffect(() => {
    async function fetchProfile() {
      try {
        const existing = await getUserProfile();
        if (existing) {
          if (existing.full_name) setFullName(existing.full_name);
          if (existing.academic_status_and_age) setAcademicStatus(existing.academic_status_and_age);
          if (existing.learning_habits) setLearningHabits(existing.learning_habits);
          if (existing.interests_and_analogies && existing.interests_and_analogies.length > 0) {
            setSelectedAnalogies(existing.interests_and_analogies);
          }
        }
      } catch (err) {
        console.warn("No existing profile found:", err);
      }
    }
    fetchProfile();
  }, []);

  const totalSteps = 4;
  const progressPercent = ((currentStep + 1) / totalSteps) * 100;

  const toggleAnalogy = (item: string) => {
    if (selectedAnalogies.includes(item)) {
      setSelectedAnalogies(selectedAnalogies.filter((a) => a !== item));
    } else {
      setSelectedAnalogies([...selectedAnalogies, item]);
    }
  };

  const handleAddCustomAnalogy = (e: React.KeyboardEvent | React.MouseEvent) => {
    if ("key" in e && e.key !== "Enter") return;
    e.preventDefault();
    const trimmed = customAnalogy.trim();
    if (trimmed && !selectedAnalogies.includes(trimmed)) {
      setSelectedAnalogies([...selectedAnalogies, trimmed]);
      setCustomAnalogy("");
    }
  };

  const removeAnalogy = (item: string) => {
    setSelectedAnalogies(selectedAnalogies.filter((a) => a !== item));
  };

  const handleNext = () => {
    setErrorMessage(null);
    if (currentStep === 0 && !fullName.trim()) {
      setErrorMessage("Please enter your name or handle.");
      return;
    }
    if (currentStep === 1 && !academicStatus.trim()) {
      setErrorMessage("Please select or describe your academic background.");
      return;
    }
    if (currentStep === 2 && !learningHabits.trim()) {
      setErrorMessage("Please select or specify your learning preference.");
      return;
    }
    if (currentStep < totalSteps - 1) {
      setCurrentStep(currentStep + 1);
    }
  };

  const handleBack = () => {
    setErrorMessage(null);
    if (currentStep > 0) {
      setCurrentStep(currentStep - 1);
    }
  };

  const handleFinish = async () => {
    setErrorMessage(null);
    setIsSaving(true);
    try {
      const profilePayload: UserProfile = {
        user_id: "00000000-0000-0000-0000-000000000001",
        full_name: fullName.trim() || "Learner",
        academic_status_and_age: academicStatus.trim() || "Undergraduate Student",
        interests_and_analogies: selectedAnalogies.length > 0 ? selectedAnalogies : ["general science", "everyday analogies"],
        learning_habits: learningHabits.trim() || "Visual and step-by-step",
      };

      await saveUserProfile(profilePayload);
      if (typeof window !== "undefined") {
        localStorage.setItem("user_profile", JSON.stringify(profilePayload));
      }

      router.push("/");
    } catch (err) {
      console.error("Failed to save profile:", err);
      setErrorMessage(err instanceof Error ? err.message : "Failed to save profile. Please try again.");
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="relative min-h-screen bg-[#07090e] text-slate-100 flex flex-col justify-between overflow-hidden selection:bg-indigo-500/30">
      {/* Futuristic ambient backdrops */}
      <div className="pointer-events-none absolute -top-40 left-1/4 w-[600px] h-[600px] bg-indigo-500/10 rounded-full blur-[160px]" />
      <div className="pointer-events-none absolute bottom-[-100px] right-1/4 w-[500px] h-[500px] bg-cyan-500/10 rounded-full blur-[160px]" />

      {/* Top Header */}
      <header className="relative z-10 w-full max-w-4xl mx-auto px-6 py-8 flex items-center justify-between">
        <div className="flex items-center gap-3 group cursor-default">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-indigo-500 via-purple-500 to-cyan-400 p-[1px] shadow-lg shadow-indigo-500/20 group-hover:shadow-indigo-500/40 transition-all duration-300">
            <div className="w-full h-full bg-slate-950 rounded-[11px] flex items-center justify-center">
              <svg className="w-5 h-5 text-indigo-400 group-hover:rotate-12 transition-transform duration-300" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 10V3L4 14h7v7l9-11h-7z" />
              </svg>
            </div>
          </div>
          <div>
            <div className="font-display font-bold text-lg tracking-tight bg-gradient-to-r from-white via-slate-200 to-slate-400 bg-clip-text text-transparent">
              Micro-Curriculum
            </div>
            <div className="text-[11px] text-indigo-400 font-medium tracking-wide">Personalized Learning Studio</div>
          </div>
        </div>

        {/* Step indicator */}
        <div className="flex items-center gap-3">
          <div className="text-xs text-slate-400 font-medium">
            Step <span className="text-white font-semibold">{currentStep + 1}</span> of {totalSteps}
          </div>
          <div className="w-24 h-1.5 bg-slate-800 rounded-full overflow-hidden">
            <div
              className="h-full bg-gradient-to-r from-indigo-500 to-cyan-400 rounded-full transition-all duration-500 ease-out"
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        </div>
      </header>

      {/* Step Container (Zero scrolling, perfectly centered) */}
      <main className="relative z-10 w-full max-w-xl mx-auto px-6 py-4 flex-1 flex flex-col justify-center">
        <div className="relative rounded-3xl bg-slate-900/60 backdrop-blur-2xl border border-slate-800/80 hover:border-slate-700/80 transition-all duration-500 shadow-2xl p-8 sm:p-10 overflow-hidden">
          {/* Top subtle AI glow line */}
          <div className="absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r from-transparent via-indigo-500 to-transparent opacity-80" />

          {errorMessage && (
            <div className="mb-6 p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center gap-2.5 animate-fadeIn">
              <svg className="w-4 h-4 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
              </svg>
              <span>{errorMessage}</span>
            </div>
          )}

          {/* STEP 0: Full Name */}
          {currentStep === 0 && (
            <div className="space-y-6">
              <div>
                <span className="text-xs font-semibold tracking-wider uppercase text-indigo-400">Welcome</span>
                <h1 className="text-2xl sm:text-3xl font-display font-bold text-white mt-1">
                  What should we call you?
                </h1>
                <p className="text-xs text-slate-400 mt-2">
                  Enter your name or preferred handle to personalize your lessons and study workspace.
                </p>
              </div>

              <div className="relative group">
                <input
                  type="text"
                  autoFocus
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleNext()}
                  placeholder="e.g. Alex Chen"
                  className="w-full px-5 py-4 rounded-2xl bg-slate-950/80 border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500/80 focus:ring-2 focus:ring-indigo-500/20 text-base transition-all duration-200 group-hover:border-slate-700"
                />
                <div className="absolute right-4 top-4 text-slate-500 group-hover:text-indigo-400 transition-colors">
                  <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
                  </svg>
                </div>
              </div>
            </div>
          )}

          {/* STEP 1: Academic Background */}
          {currentStep === 1 && (
            <div className="space-y-6">
              <div>
                <span className="text-xs font-semibold tracking-wider uppercase text-indigo-400">Background</span>
                <h1 className="text-2xl sm:text-3xl font-display font-bold text-white mt-1">
                  What is your academic stage?
                </h1>
                <p className="text-xs text-slate-400 mt-2">
                  Choose or write your current level so explanations match your expected rigor.
                </p>
              </div>

              <input
                type="text"
                value={academicStatus}
                onChange={(e) => setAcademicStatus(e.target.value)}
                placeholder="e.g. 9th Grade High School, or 2nd Year CS Undergrad"
                className="w-full px-4 py-3 rounded-xl bg-slate-950/80 border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500/80 focus:ring-1 focus:ring-indigo-500/20 text-sm transition-all"
              />

              <div className="flex flex-col gap-2">
                {ACADEMIC_PRESETS.map((preset) => {
                  const isSelected = academicStatus === preset;
                  return (
                    <button
                      type="button"
                      key={preset}
                      onClick={() => setAcademicStatus(preset)}
                      className={`text-left px-4 py-2.5 rounded-xl text-xs font-medium border transition-all duration-200 cursor-pointer flex items-center justify-between ${
                        isSelected
                          ? "bg-indigo-500/20 border-indigo-400 text-white shadow-sm shadow-indigo-500/10"
                          : "bg-slate-950/40 border-slate-800/80 text-slate-400 hover:text-slate-200 hover:border-slate-700 hover:bg-slate-800/50 hover:translate-x-1"
                      }`}
                    >
                      <span>{preset}</span>
                      {isSelected && <span className="text-indigo-400 font-bold">✓</span>}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* STEP 2: Learning Habits */}
          {currentStep === 2 && (
            <div className="space-y-6">
              <div>
                <span className="text-xs font-semibold tracking-wider uppercase text-indigo-400">Pedagogy</span>
                <h1 className="text-2xl sm:text-3xl font-display font-bold text-white mt-1">
                  How do you learn best?
                </h1>
                <p className="text-xs text-slate-400 mt-2">
                  Pick your preferred explanation style or type your specific learning habit.
                </p>
              </div>

              <input
                type="text"
                value={learningHabits}
                onChange={(e) => setLearningHabits(e.target.value)}
                placeholder="Describe your learning habit..."
                className="w-full px-4 py-3 rounded-xl bg-slate-950/80 border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500/80 focus:ring-1 focus:ring-indigo-500/20 text-sm transition-all"
              />

              <div className="flex flex-col gap-2">
                {HABIT_PRESETS.map((preset) => {
                  const isSelected = learningHabits === preset;
                  return (
                    <button
                      type="button"
                      key={preset}
                      onClick={() => setLearningHabits(preset)}
                      className={`text-left px-4 py-2.5 rounded-xl text-xs font-medium border transition-all duration-200 cursor-pointer flex items-center justify-between ${
                        isSelected
                          ? "bg-indigo-500/20 border-indigo-400 text-white shadow-sm shadow-indigo-500/10"
                          : "bg-slate-950/40 border-slate-800/80 text-slate-400 hover:text-slate-200 hover:border-slate-700 hover:bg-slate-800/50 hover:translate-x-1"
                      }`}
                    >
                      <span>{preset}</span>
                      {isSelected && <span className="text-indigo-400 font-bold">✓</span>}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* STEP 3: Analogy Domains & Interests */}
          {currentStep === 3 && (
            <div className="space-y-6">
              <div>
                <span className="text-xs font-semibold tracking-wider uppercase text-indigo-400">Mental Models</span>
                <h1 className="text-2xl sm:text-3xl font-display font-bold text-white mt-1">
                  What analogies resonate with you?
                </h1>
                <p className="text-xs text-slate-400 mt-2">
                  Select favorite domains. We will craft custom analogies using these metaphors.
                </p>
              </div>

              {/* Chips Grid */}
              <div className="flex flex-wrap gap-2 max-h-48 overflow-y-auto pr-1">
                {ANALOGY_PRESETS.map((analogy) => {
                  const isSelected = selectedAnalogies.includes(analogy);
                  return (
                    <button
                      type="button"
                      key={analogy}
                      onClick={() => toggleAnalogy(analogy)}
                      className={`text-xs px-3.5 py-1.5 rounded-full border transition-all duration-200 cursor-pointer flex items-center gap-1.5 ${
                        isSelected
                          ? "bg-indigo-500/25 border-indigo-400 text-indigo-100 shadow-sm shadow-indigo-500/20 scale-[1.02]"
                          : "bg-slate-950/60 border-slate-800 text-slate-400 hover:border-slate-600 hover:text-slate-200 hover:bg-slate-800/40"
                      }`}
                    >
                      <span>{analogy}</span>
                      {isSelected ? (
                        <span className="text-indigo-300 font-bold">✓</span>
                      ) : (
                        <span className="text-slate-500">+</span>
                      )}
                    </button>
                  );
                })}
              </div>

              {/* Custom Tag Input */}
              <div className="flex gap-2">
                <input
                  type="text"
                  value={customAnalogy}
                  onChange={(e) => setCustomAnalogy(e.target.value)}
                  onKeyDown={handleAddCustomAnalogy}
                  placeholder="Add custom domain (e.g. Formula 1, Robotics)..."
                  className="flex-1 px-3.5 py-2.5 rounded-xl bg-slate-950/80 border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 text-xs"
                />
                <button
                  type="button"
                  onClick={handleAddCustomAnalogy}
                  className="px-4 py-2.5 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl text-xs font-medium transition-colors cursor-pointer"
                >
                  Add
                </button>
              </div>

              {/* Selected custom pills */}
              {selectedAnalogies.filter((a) => !ANALOGY_PRESETS.includes(a)).length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {selectedAnalogies
                    .filter((a) => !ANALOGY_PRESETS.includes(a))
                    .map((custom) => (
                      <span
                        key={custom}
                        className="inline-flex items-center gap-1.5 text-xs px-3 py-1 rounded-full bg-cyan-500/10 border border-cyan-500/30 text-cyan-300"
                      >
                        {custom}
                        <button
                          type="button"
                          onClick={() => removeAnalogy(custom)}
                          className="hover:text-cyan-100 ml-1"
                        >
                          ×
                        </button>
                      </span>
                    ))}
                </div>
              )}
            </div>
          )}

          {/* Navigation Buttons */}
          <div className="pt-6 flex items-center justify-between border-t border-slate-800/60 mt-8">
            {currentStep > 0 ? (
              <button
                type="button"
                onClick={handleBack}
                className="px-5 py-2.5 rounded-xl border border-slate-800 hover:border-slate-700 text-slate-400 hover:text-slate-200 text-xs font-medium transition-colors cursor-pointer"
              >
                ← Back
              </button>
            ) : (
              <div />
            )}

            {currentStep < totalSteps - 1 ? (
              <button
                type="button"
                onClick={handleNext}
                className="px-6 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold shadow-lg shadow-indigo-600/30 hover:shadow-indigo-600/50 hover:scale-[1.02] active:scale-[0.98] transition-all duration-200 flex items-center gap-2 cursor-pointer"
              >
                <span>Continue</span>
                <span>→</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={handleFinish}
                disabled={isSaving}
                className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-indigo-500 via-purple-600 to-cyan-500 hover:opacity-95 text-white text-xs font-semibold shadow-lg shadow-indigo-500/30 hover:shadow-indigo-500/50 hover:scale-[1.02] active:scale-[0.98] transition-all duration-200 flex items-center gap-2 cursor-pointer disabled:opacity-50"
              >
                {isSaving ? (
                  <>
                    <div className="w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin" />
                    <span>Saving Profile...</span>
                  </>
                ) : (
                  <>
                    <span>Enter Studio</span>
                    <span>→</span>
                  </>
                )}
              </button>
            )}
          </div>
        </div>
      </main>

      {/* Footer */}
      <footer className="relative z-10 w-full max-w-4xl mx-auto px-6 py-6 text-center text-[11px] text-slate-500">
        Autonomous Micro-Curriculum Architect
      </footer>
    </div>
  );
}
