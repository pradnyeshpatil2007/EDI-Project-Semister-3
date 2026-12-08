"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { deleteUserProfile, getUserProfile, saveUserProfile } from "@/lib/api_client";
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

export default function ProfilePage() {
  const router = useRouter();

  const [fullName, setFullName] = useState("");
  const [academicStatus, setAcademicStatus] = useState("");
  const [learningHabits, setLearningHabits] = useState("");
  const [selectedAnalogies, setSelectedAnalogies] = useState<string[]>([]);
  const [customAnalogy, setCustomAnalogy] = useState("");

  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    async function fetchProfile() {
      try {
        const profile = await getUserProfile();
        if (profile) {
          if (profile.full_name) setFullName(profile.full_name);
          if (profile.academic_status_and_age) setAcademicStatus(profile.academic_status_and_age);
          if (profile.learning_habits) setLearningHabits(profile.learning_habits);
          if (profile.interests_and_analogies) setSelectedAnalogies(profile.interests_and_analogies);
        } else {
          router.push("/signup");
        }
      } catch (err) {
        console.error("Error fetching profile:", err);
      } finally {
        setIsLoading(false);
      }
    }
    fetchProfile();
  }, [router]);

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

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);
    setSaveSuccess(false);

    if (!fullName.trim() || !academicStatus.trim() || !learningHabits.trim()) {
      setErrorMessage("Please complete all required fields.");
      return;
    }

    setIsSaving(true);
    try {
      const updated: UserProfile = {
        user_id: "00000000-0000-0000-0000-000000000001",
        full_name: fullName.trim(),
        academic_status_and_age: academicStatus.trim(),
        interests_and_analogies: selectedAnalogies,
        learning_habits: learningHabits.trim(),
      };
      await saveUserProfile(updated);
      if (typeof window !== "undefined") {
        localStorage.setItem("user_profile", JSON.stringify(updated));
      }
      setSaveSuccess(true);
      setTimeout(() => setSaveSuccess(false), 3000);
    } catch (err) {
      console.error("Failed to update profile:", err);
      setErrorMessage("Failed to save changes. Please try again.");
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!confirm("Are you sure you want to delete your profile? This will reset all personalized settings.")) return;
    setIsDeleting(true);
    try {
      await deleteUserProfile();
      if (typeof window !== "undefined") {
        localStorage.removeItem("user_profile");
      }
      router.push("/signup");
    } catch (err) {
      console.error("Failed to delete profile:", err);
      setErrorMessage("Failed to delete profile. Please try again.");
      setIsDeleting(false);
    }
  };

  if (isLoading) {
    return (
      <div className="min-h-screen bg-[#07090e] flex items-center justify-center">
        <div className="w-8 h-8 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#07090e] text-slate-100 font-sans flex flex-col justify-between selection:bg-indigo-500/30">
      {/* Ambient background glows */}
      <div className="pointer-events-none absolute -top-40 left-1/4 w-[600px] h-[600px] bg-indigo-500/10 rounded-full blur-[160px]" />
      <div className="pointer-events-none absolute bottom-[-100px] right-1/4 w-[500px] h-[500px] bg-cyan-500/10 rounded-full blur-[160px]" />

      {/* Top Header */}
      <header className="relative z-10 w-full max-w-4xl mx-auto px-6 py-8 flex items-center justify-between">
        <button
          onClick={() => router.push("/")}
          className="flex items-center gap-2 text-xs font-medium text-slate-400 hover:text-white transition-colors cursor-pointer group"
        >
          <span className="group-hover:-translate-x-1 transition-transform">←</span>
          <span>Back to Studio</span>
        </button>

        <div className="text-xs font-semibold text-slate-400">Account & Personalization</div>
      </header>

      {/* Profile Editor Card */}
      <main className="relative z-10 w-full max-w-2xl mx-auto px-6 py-4 flex-1">
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-2xl border border-slate-800/80 shadow-2xl p-8 sm:p-10 space-y-8 relative overflow-hidden">
          <div className="absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r from-transparent via-indigo-500 to-transparent" />

          {/* Profile Header */}
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-4">
              <div className="w-14 h-14 rounded-2xl bg-gradient-to-br from-indigo-500 to-cyan-400 p-[1px] shadow-lg shadow-indigo-500/20">
                <div className="w-full h-full bg-slate-950 rounded-[15px] flex items-center justify-center font-display font-bold text-lg text-white">
                  {fullName ? fullName.charAt(0).toUpperCase() : "U"}
                </div>
              </div>
              <div>
                <h1 className="text-2xl font-display font-bold text-white tracking-tight">{fullName || "Learner"}</h1>
                <p className="text-xs text-slate-400">{academicStatus || "Cognitive Profile"}</p>
              </div>
            </div>

            <button
              onClick={handleDelete}
              disabled={isDeleting}
              className="text-xs px-3 py-1.5 rounded-xl border border-rose-500/30 text-rose-400 hover:bg-rose-500/10 hover:border-rose-500/50 transition-colors cursor-pointer disabled:opacity-50"
            >
              {isDeleting ? "Deleting..." : "Reset Profile"}
            </button>
          </div>

          {saveSuccess && (
            <div className="p-3.5 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs flex items-center gap-2">
              <span>✓ Profile updated successfully! Your subsequent courses will calibrate to these settings.</span>
            </div>
          )}

          {errorMessage && (
            <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center gap-2">
              <span>{errorMessage}</span>
            </div>
          )}

          {/* Form */}
          <form onSubmit={handleSave} className="space-y-6">
            {/* Full Name */}
            <div>
              <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
                Full Name or Handle
              </label>
              <input
                type="text"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full px-4 py-3 rounded-xl bg-slate-950/80 border border-slate-800 text-white text-sm focus:outline-none focus:border-indigo-500 transition-all"
                required
              />
            </div>

            {/* Academic Stage */}
            <div>
              <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
                Academic Background & Level
              </label>
              <input
                type="text"
                value={academicStatus}
                onChange={(e) => setAcademicStatus(e.target.value)}
                className="w-full px-4 py-3 rounded-xl bg-slate-950/80 border border-slate-800 text-white text-sm focus:outline-none focus:border-indigo-500 transition-all mb-2"
                required
              />
              <div className="flex flex-wrap gap-1.5">
                {ACADEMIC_PRESETS.map((p) => (
                  <button
                    type="button"
                    key={p}
                    onClick={() => setAcademicStatus(p)}
                    className={`text-[11px] px-2.5 py-1 rounded-lg border transition-all ${
                      academicStatus === p
                        ? "bg-indigo-600 border-indigo-500 text-white"
                        : "bg-slate-950/50 border-slate-800 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>

            {/* Learning Habits */}
            <div>
              <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
                Learning Habits & Style
              </label>
              <input
                type="text"
                value={learningHabits}
                onChange={(e) => setLearningHabits(e.target.value)}
                className="w-full px-4 py-3 rounded-xl bg-slate-950/80 border border-slate-800 text-white text-sm focus:outline-none focus:border-indigo-500 transition-all mb-2"
                required
              />
              <div className="flex flex-wrap gap-1.5">
                {HABIT_PRESETS.map((p) => (
                  <button
                    type="button"
                    key={p}
                    onClick={() => setLearningHabits(p)}
                    className={`text-[11px] px-2.5 py-1 rounded-lg border transition-all ${
                      learningHabits === p
                        ? "bg-indigo-600 border-indigo-500 text-white"
                        : "bg-slate-950/50 border-slate-800 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>

            {/* Interests & Analogies */}
            <div>
              <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
                Interests & Analogy Domains
              </label>
              <div className="flex flex-wrap gap-2 mb-3">
                {ANALOGY_PRESETS.map((a) => {
                  const isSel = selectedAnalogies.includes(a);
                  return (
                    <button
                      type="button"
                      key={a}
                      onClick={() => toggleAnalogy(a)}
                      className={`text-xs px-3 py-1.5 rounded-full border transition-all ${
                        isSel
                          ? "bg-indigo-500/25 border-indigo-400 text-indigo-100"
                          : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {isSel ? "✓ " : "+ "}
                      {a}
                    </button>
                  );
                })}
              </div>

              <div className="flex gap-2">
                <input
                  type="text"
                  value={customAnalogy}
                  onChange={(e) => setCustomAnalogy(e.target.value)}
                  onKeyDown={handleAddCustomAnalogy}
                  placeholder="Add custom interest..."
                  className="flex-1 px-3 py-2 rounded-xl bg-slate-950/80 border border-slate-800 text-white text-xs focus:outline-none focus:border-indigo-500"
                />
                <button
                  type="button"
                  onClick={handleAddCustomAnalogy}
                  className="px-3.5 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl text-xs font-medium transition-colors"
                >
                  Add
                </button>
              </div>

              {selectedAnalogies.filter((a) => !ANALOGY_PRESETS.includes(a)).length > 0 && (
                <div className="flex flex-wrap gap-1.5 mt-2.5">
                  {selectedAnalogies
                    .filter((a) => !ANALOGY_PRESETS.includes(a))
                    .map((custom) => (
                      <span
                        key={custom}
                        className="inline-flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full bg-cyan-500/10 border border-cyan-500/30 text-cyan-300"
                      >
                        {custom}
                        <button
                          type="button"
                          onClick={() => removeAnalogy(custom)}
                          className="hover:text-cyan-100"
                        >
                          ×
                        </button>
                      </span>
                    ))}
                </div>
              )}
            </div>

            {/* Save Button */}
            <div className="pt-4 flex justify-end gap-3">
              <button
                type="button"
                onClick={() => router.push("/")}
                className="px-5 py-2.5 rounded-xl border border-slate-800 hover:border-slate-700 text-slate-400 hover:text-white text-xs font-medium transition-colors"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSaving}
                className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-indigo-500 via-purple-600 to-cyan-500 hover:opacity-95 text-white text-xs font-semibold shadow-lg shadow-indigo-500/30 transition-all cursor-pointer disabled:opacity-50"
              >
                {isSaving ? "Saving Settings..." : "Save Changes"}
              </button>
            </div>
          </form>
        </div>
      </main>

      <footer className="relative z-10 w-full max-w-4xl mx-auto px-6 py-6 text-center text-[11px] text-slate-500">
        Autonomous Micro-Curriculum Architect
      </footer>
    </div>
  );
}
