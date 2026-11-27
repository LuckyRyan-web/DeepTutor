"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { CheckCircle2, Clock, Play, Send } from "lucide-react";

import { AsyncJobView } from "@/components/shared/AsyncJobView";
import {
  cancelAsyncJob,
  fetchJob,
  listAsyncJobs,
  type AsyncJob,
} from "@/lib/async-jobs-api";
import {
  startSingleTutorReview,
  submitSingleTutorReview,
  type InterleavedDueItem,
} from "@/lib/tutor-api";

const START_PREFIX = "tutor:review_start:";
const SUBMIT_PREFIX = "tutor:review_submit:";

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
  const [error, setError] = useState<string | null>(null);
  const [startJob, setStartJob] = useState<AsyncJob | null>(null);
  const [submitJob, setSubmitJob] = useState<AsyncJob | null>(null);
  const [cancellingStart, setCancellingStart] = useState(false);
  const [cancellingSubmit, setCancellingSubmit] = useState(false);
  const [result, setResult] = useState<{
    kp_name: string;
    score: number;
    passed: boolean;
    feedback: string;
    recall: string;
  } | null>(null);

  const keyFor = (item: InterleavedDueItem) => `${item.path_id}:${item.kp_id}`;

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [startJobs, submitJobs] = await Promise.all([
          listAsyncJobs({ status: "running", scopePrefix: START_PREFIX, limit: 100 }),
          listAsyncJobs({ status: "running", scopePrefix: SUBMIT_PREFIX, limit: 100 }),
        ]);
        if (cancelled) return;
        const runningStart = startJobs.find((j) => j.status === "running");
        if (runningStart) {
          const active = runningStart.scope_key.slice(START_PREFIX.length);
          setActiveKey(active);
          setStartJob(runningStart);
        }
        const runningSubmit = submitJobs.find((j) => j.status === "running");
        if (runningSubmit) {
          const active = runningSubmit.scope_key.slice(SUBMIT_PREFIX.length);
          setActiveKey(active);
          setSubmitJob(runningSubmit);
        }
      } catch {
        // Best-effort recovery after refresh
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!startJob || startJob.status !== "running") return undefined;
    let disposed = false;
    const poll = () => {
      void fetchJob(startJob.job_id)
        .then((job) => {
          if (disposed) return;
          if (job.status === "succeeded") {
            const payload = job.result as { q?: string } | null;
            setQuestion(String(payload?.q ?? ""));
            setStartJob(null);
          } else if (job.status === "cancelled") {
            setStartJob(null);
            if (!question) setActiveKey(null);
          } else if (job.status === "failed" || job.status === "interrupted") {
            setStartJob(null);
            setError(job.error || t("Failed to generate review prompt."));
            if (!question) setActiveKey(null);
          } else {
            setStartJob(job);
          }
        })
        .catch(() => {
          // Keep polling on transient errors
        });
    };
    poll();
    const id = window.setInterval(poll, 1500);
    return () => {
      disposed = true;
      window.clearInterval(id);
    };
  }, [question, startJob, t]);

  useEffect(() => {
    if (!submitJob || submitJob.status !== "running") return undefined;
    let disposed = false;
    const poll = () => {
      void fetchJob(submitJob.job_id)
        .then((job) => {
          if (disposed) return;
          if (job.status === "succeeded") {
            setResult(
              job.result as {
                kp_name: string;
                score: number;
                passed: boolean;
                feedback: string;
                recall: string;
              },
            );
            setSubmitJob(null);
            onCompleted();
          } else if (job.status === "cancelled") {
            setSubmitJob(null);
          } else if (job.status === "failed" || job.status === "interrupted") {
            setSubmitJob(null);
            setError(job.error || t("Failed to grade transfer review."));
          } else {
            setSubmitJob(job);
          }
        })
        .catch(() => {
          // Keep polling on transient errors
        });
    };
    poll();
    const id = window.setInterval(poll, 1500);
    return () => {
      disposed = true;
      window.clearInterval(id);
    };
  }, [onCompleted, submitJob, t]);

  const handleStart = async (item: InterleavedDueItem) => {
    const k = keyFor(item);
    setActiveKey(k);
    setResult(null);
    setAnswer("");
    setError(null);
    setSubmitJob(null);
    try {
      const { job } = await startSingleTutorReview(item.path_id, item.kp_id);
      setStartJob(job);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to generate review prompt."),
      );
      setActiveKey(null);
    }
  };

  const handleSubmit = async (item: InterleavedDueItem) => {
    setError(null);
    try {
      const { job } = await submitSingleTutorReview({
        path_id: item.path_id,
        kp_id: item.kp_id,
        question,
        answer,
      });
      setSubmitJob(job);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to grade transfer review."),
      );
    }
  };

  const handleCancelStart = async () => {
    if (!startJob?.job_id) return;
    setCancellingStart(true);
    try {
      const updated = await cancelAsyncJob(startJob.job_id);
      if (updated.status === "cancelled") {
        setStartJob(null);
        if (!question) setActiveKey(null);
      } else {
        setStartJob(updated);
      }
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to generate review prompt."),
      );
    } finally {
      setCancellingStart(false);
    }
  };

  const handleCancelSubmit = async () => {
    if (!submitJob?.job_id) return;
    setCancellingSubmit(true);
    try {
      const updated = await cancelAsyncJob(submitJob.job_id);
      if (updated.status === "cancelled") {
        setSubmitJob(null);
      } else {
        setSubmitJob(updated);
      }
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to grade transfer review."),
      );
    } finally {
      setCancellingSubmit(false);
    }
  };

  const startRunning = startJob?.status === "running";
  const submitRunning = submitJob?.status === "running";
  const panelBusy = startRunning || submitRunning;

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
                  disabled={panelBusy}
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
                {startRunning && (
                  <AsyncJobView
                    compact
                    title={t("Crafting novel transfer prompt...")}
                    stage={startJob?.stage}
                    startedAt={startJob?.created_at}
                    onCancel={() => void handleCancelStart()}
                    cancelling={cancellingStart}
                  />
                )}
                {submitRunning && (
                  <AsyncJobView
                    compact
                    title={t("Grading transfer review…")}
                    stage={submitJob?.stage}
                    startedAt={submitJob?.created_at}
                    onCancel={() => void handleCancelSubmit()}
                    cancelling={cancellingSubmit}
                  />
                )}
                {!startRunning && question && (
                  <>
                    <p className="rounded-xl bg-[var(--background)] p-3 text-sm text-[var(--foreground)]">
                      {question}
                    </p>
                    {!result && !submitRunning ? (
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
                            onClick={() => {
                              setActiveKey(null);
                              setStartJob(null);
                              setSubmitJob(null);
                            }}
                            className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted-foreground)]"
                          >
                            {t("Cancel")}
                          </button>
                          <button
                            type="button"
                            disabled={submitRunning || !answer.trim()}
                            onClick={() => void handleSubmit(item)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 py-1.5 text-xs font-semibold text-[var(--primary-foreground)] disabled:opacity-50"
                          >
                            <Send className="h-3.5 w-3.5" />
                            {t("Submit Review")}
                          </button>
                        </div>
                      </>
                    ) : result ? (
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
                    ) : null}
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