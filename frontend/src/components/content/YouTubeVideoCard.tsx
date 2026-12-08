"use client";

import type { VerifiedYouTubeVideo, YouTubeSearchResponse } from "@/types";

interface YouTubeVideoCardProps {
  video?: VerifiedYouTubeVideo | null;
  searchResult?: YouTubeSearchResponse | null;
  isLoading: boolean;
  error?: string | null;
  onSearch: (forceRefresh?: boolean) => void;
  onDismiss?: () => void;
}

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "";
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  const secs = seconds % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export default function YouTubeVideoCard({
  video,
  searchResult,
  isLoading,
  error,
  onSearch,
  onDismiss,
}: YouTubeVideoCardProps) {
  const activeVideo = video ?? searchResult?.video ?? null;
  const noMatchMessage =
    !activeVideo && searchResult && !searchResult.found ? searchResult.message : null;

  return (
    <div className="mt-6 rounded-2xl border border-slate-800/90 bg-slate-950/60 p-5 space-y-4 shadow-xl backdrop-blur-md">
      {/* Header Row with Action Button */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-base">
            🎬
          </span>
          <div>
            <h3 className="text-sm font-bold text-slate-100">
              Concept Video Companion
            </h3>
            <p className="text-xs text-slate-400 mt-0.5">
              AI searches YouTube strictly for this chapter&apos;s concept, inspects video transcripts, and embeds the single best match.
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => onSearch(Boolean(activeVideo))}
          disabled={isLoading}
          className="self-start sm:self-auto shrink-0 flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-950/50 hover:bg-rose-900/50 px-4 py-2 text-xs font-bold text-rose-200 disabled:opacity-50 transition shadow-sm"
        >
          {isLoading ? (
            <>
              <span className="animate-spin inline-block h-3.5 w-3.5 border-2 border-rose-300 border-t-transparent rounded-full" />
              <span>Searching &amp; Verifying…</span>
            </>
          ) : activeVideo ? (
            <>
              <span>↻</span>
              <span>Search Again</span>
            </>
          ) : (
            <>
              <span>▶</span>
              <span>Search YouTube</span>
            </>
          )}
        </button>
      </div>

      {/* Loading Progress Status */}
      {isLoading && (
        <div className="rounded-xl border border-indigo-500/30 bg-indigo-950/25 p-4 text-xs text-indigo-200 flex items-center gap-3">
          <span className="animate-pulse text-base">🔎</span>
          <div className="space-y-0.5">
            <p className="font-semibold text-indigo-100">
              Analyzing concept &amp; verifying candidate YouTube transcripts…
            </p>
            <p className="text-[11px] text-indigo-300/80">
              Fetching multiple videos, reading their spoken content, and confirming exact topic alignment.
            </p>
          </div>
        </div>
      )}

      {/* Error State */}
      {!isLoading && error && (
        <div
          role="alert"
          className="rounded-xl border border-amber-500/30 bg-amber-950/30 p-3.5 text-xs text-amber-200"
        >
          {error}
        </div>
      )}

      {/* Explicit No-Match State */}
      {!isLoading && !error && noMatchMessage && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-950/20 p-4 space-y-1.5">
          <div className="flex items-center gap-2 text-xs font-bold text-amber-300">
            <span>⚠️</span>
            <span>No Verified Video Match Found</span>
          </div>
          <p className="text-xs text-slate-300 leading-relaxed">{noMatchMessage}</p>
          {searchResult && searchResult.candidates_checked > 0 && (
            <p className="text-[11px] text-slate-500">
              Inspected {searchResult.candidates_checked} candidate videos across {searchResult.queries_used.length || 1} concept-focused queries.
            </p>
          )}
        </div>
      )}

      {/* Embedded Interactable Verified Video Card */}
      {!isLoading && activeVideo && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 overflow-hidden shadow-lg">
          {/* Responsive 16:9 Embedded Player */}
          <div className="relative w-full aspect-video bg-black">
            <iframe
              key={`${activeVideo.video_id}-${activeVideo.recommended_start_seconds}`}
              src={`${activeVideo.embed_url}?start=${activeVideo.recommended_start_seconds || 0}&rel=0&modestbranding=1`}
              title={activeVideo.title}
              className="absolute inset-0 h-full w-full border-0"
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
              referrerPolicy="strict-origin-when-cross-origin"
              allowFullScreen
            />
          </div>

          {/* Metadata & AI Verification Summary */}
          <div className="p-4 space-y-3 border-t border-slate-800/80">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-1 min-w-0 flex-1">
                <h4 className="text-sm font-bold text-slate-100 leading-snug">
                  {activeVideo.title}
                </h4>
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                  <span className="font-medium text-slate-300">{activeVideo.channel_name}</span>
                  {activeVideo.duration_seconds > 0 && (
                    <span>• {formatDuration(activeVideo.duration_seconds)}</span>
                  )}
                  {activeVideo.recommended_start_seconds > 0 && (
                    <span className="text-indigo-300">
                      • Starts at {formatDuration(activeVideo.recommended_start_seconds)}
                    </span>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-bold text-emerald-300">
                  <span>✓</span>
                  <span>AI Verified • {activeVideo.relevance_score}%</span>
                </span>
                {onDismiss && (
                  <button
                    type="button"
                    onClick={onDismiss}
                    className="rounded-lg px-2 py-1 text-xs text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition"
                    title="Hide video card"
                  >
                    ✕
                  </button>
                )}
              </div>
            </div>

            <p className="text-xs text-slate-300 leading-relaxed bg-slate-950/60 rounded-lg p-3 border border-slate-800/70">
              <span className="text-indigo-300 font-semibold">Why this matches: </span>
              {activeVideo.verification_summary}
            </p>

            {activeVideo.key_concepts_covered && activeVideo.key_concepts_covered.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                {activeVideo.key_concepts_covered.map((concept, idx) => (
                  <span
                    key={idx}
                    className="rounded-md border border-slate-700/70 bg-slate-950/80 px-2 py-0.5 text-[11px] text-slate-300"
                  >
                    {concept}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
