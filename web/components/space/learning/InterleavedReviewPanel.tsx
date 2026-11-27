"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CheckCircle2, Clock, Loader2, Play, Send } from "lucide-react";

import {
  startSingleTutorReview,
  submitSingleTutorReview,
  type InterleavedDueItem,
} from "@/lib/tutor-api";

export function InterleavedReviewPanel({
  dueItems,
  onCompleted,
}: {
  dueItems: InterleavedDueItem[];
  onCompleted: () => void;
}) {
  const { t } = useTranslation();
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<{
    kp_name: string;
    score: number;
    passed: boolean;
    feedback: string;
    recall: string;
  } | null>(null);

  const keyFor = (item: InterleavedDueItem) => `${item.path_id}:${item.kp_id}`;

  const handleStart = async (item: InterleavedDueItem) => {
    const k = keyFor(item);
    setActiveKey(k);
    setResult(null);
    setAnswer("");
    setError(null);
    setLoading(true);
    try {
      const started = await startSingleTutorReview(item.path_id, item.kp_id);
      setQuestion(started.q);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to generate review prompt."),
      );
      setActiveKey(null);
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = async (item: InterleavedDueItem) => {
    setLoading(true);
    setError(null);
    try {
      const graded = await submitSingleTutorReview({
        path_id: item.path_id,
        kp_id: item.kp_id,
        question,
        answer,
      });
      setResult(graded);
      onCompleted();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to grade transfer review."),
      );
    } finally {
      setLoading(false);
    }
  };

  if (dueItems.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--card)] p-8 text-center">
        <CheckCircle2 className="mx-auto h-8 w-8 text-emerald-500" />
        <p className="mt-2 text-sm font-medium text-[var(--foreground)]">
          {t("No spaced reviews are due right now.")}
        </p>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">
          {t(
            "Pass node gate exams to schedule interleaved cross-path reviews here.",
          )}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {error && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2 text-xs text-red-700 dark:text-red-300">
          {error}
        </div>
      )}

      {dueItems.map((item) => {
        const k = keyFor(item);
        const isActive = activeKey === k;
        return (
          <div
            key={k}
            className="rounded-2xl border border-[var(--border)] bg-[var(--card)] p-4 shadow-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--muted-foreground)]">
                  <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 font-medium text-[var(--foreground)]">
                    {item.path_name}
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <Clock className="h-3 w-3" />
                    {t("Reviews: {{count}}", { count: item.review_count })}
                  </span>
                </div>
                <h4 className="mt-1 text-sm font-semibold text-[var(--foreground)]">
                  {item.kp_name}
                </h4>
                {item.kp_brief && (
                  <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                    {item.kp_brief}
                  </p>
                )}
              </div>

              {!isActive && (
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => void handleStart(item)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3.5 py-1.5 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
                >
                  <Play className="h-3.5 w-3.5" />
                  {t("Review Now")}
                </button>
              )}
            </div>

            {isActive && (
              <div className="mt-4 space-y-3 border-t border-[var(--border)] pt-3">
                {loading && !question ? (
                  <div className="flex items-center gap-2 text-xs text-[var(--muted-foreground)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {t("Crafting novel transfer prompt...")}
                  </div>
                ) : (
                  <>
                    <p className="rounded-xl bg-[var(--background)] p-3 text-sm text-[var(--foreground)]">
                      {question}
                    </p>
                    {!result ? (
                      <>
                        <textarea
                          rows={3}
                          value={answer}
                          onChange={(e) => setAnswer(e.target.value)}
                          placeholder={t("Write your transfer answer...")}
                          className="w-full rounded-xl border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-sm text-[var(--foreground)] focus:outline-none focus:ring-1 focus:ring-[var(--primary)]"
                        />
                        <div className="flex justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => setActiveKey(null)}
                            className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted-foreground)]"
                          >
                            {t("Cancel")}
                          </button>
                          <button
                            type="button"
                            disabled={loading || !answer.trim()}
                            onClick={() => void handleSubmit(item)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 py-1.5 text-xs font-semibold text-[var(--primary-foreground)] disabled:opacity-50"
                          >
                            {loading ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Send className="h-3.5 w-3.5" />
                            )}
                            {t("Submit Review")}
                          </button>
                        </div>
                      </>
                    ) : (
                      <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-3.5 text-xs space-y-1.5">
                        <div className="font-semibold text-[var(--foreground)]">
                          {t("Score: {{score}}/100", { score: result.score })} ·{" "}
                          {result.passed ? t("Retained") : t("Needs refresh")}
                        </div>
                        {result.feedback && (
                          <p className="text-[var(--muted-foreground)]">
                            {result.feedback}
                          </p>
                        )}
                        {result.recall && (
                          <p className="text-[var(--foreground)]">
                            {t("Anchor")}: {result.recall}
                          </p>
                        )}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
