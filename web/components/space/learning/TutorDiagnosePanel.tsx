"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  CheckCircle2,
  Compass,
  Loader2,
  RotateCcw,
  Sparkles,
} from "lucide-react";

import { AsyncJobView } from "@/components/shared/AsyncJobView";
import { useAsyncJob } from "@/hooks/useAsyncJob";
import { fetchActiveJob } from "@/lib/async-jobs-api";
import type { MasteryTopic } from "@/lib/learning-api";
import { masteryTopicRoute } from "@/lib/learning-routes";
import {
  buildTutorRoadmap,
  fetchTutorDiagnosis,
  stepTutorDiagnosis,
  type DiagAskItem,
  type TutorDiagnosis,
} from "@/lib/tutor-api";
import { scopedUrl } from "@/lib/workspace-scope";

export function TutorDiagnosePanel({
  pathId,
  onRoadmapBuilt,
  onCancel,
}: {
  pathId: string;
  onRoadmapBuilt: (topic: MasteryTopic) => void;
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const [diag, setDiag] = useState<TutorDiagnosis | null>(null);
  const [loading, setLoading] = useState(true);
  const [stepping, setStepping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const buildScopeKey = `tutor:diagnose_build:${pathId}`;
  const stepScopeKey = `tutor:diagnose_step:${pathId}`;
  const {
    job: buildJob,
    isRunning: building,
    isCancelling: buildCancelling,
    elapsedSec: buildElapsedSec,
    attachJob: attachBuildJob,
    cancel: cancelBuildJob,
    clearError: clearJobError,
  } = useAsyncJob(buildScopeKey, {
    onSucceeded: (job) => {
      const payload = job.result as { topic?: MasteryTopic } | null;
      if (payload?.topic) {
        onRoadmapBuilt(payload.topic);
      }
    },
    onFailed: (job) => {
      setError(job.error || t("Failed to build DAG roadmap."));
    },
    onCancelled: () => {
      setError(t("Roadmap generation was cancelled."));
    },
  });
  const {
    job: stepJob,
    isRunning: stepRunning,
    isCancelling: stepCancelling,
    elapsedSec: stepElapsedSec,
    attachJob: attachStepJob,
    cancel: cancelStepJob,
  } = useAsyncJob(stepScopeKey, {
    onSucceeded: (job) => {
      const payload = job.result as { diagnosis?: TutorDiagnosis } | null;
      if (payload?.diagnosis) {
        setDiag(payload.diagnosis);
        syncInputsForPending(payload.diagnosis.pending_ask ?? []);
      }
      setStepping(false);
    },
    onFailed: (job) => {
      setError(job.error || t("Failed to submit diagnostic round."));
      setStepping(false);
    },
    onCancelled: () => {
      setError(t("Diagnostic step was cancelled."));
      setStepping(false);
    },
  });

  const [tab, setTab] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [customInputs, setCustomInputs] = useState<string[]>([]);
  const [customMode, setCustomMode] = useState<boolean[]>([]);

  const syncInputsForPending = useCallback((ask: DiagAskItem[]) => {
    setTab(0);
    setSelected(ask.map(() => ""));
    setCustomInputs(ask.map(() => ""));
    setCustomMode(ask.map(() => false));
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void (async () => {
      try {
        const res = await fetchTutorDiagnosis(pathId);
        if (!active) return;
        if (res.diagnosis) {
          setDiag(res.diagnosis);
          syncInputsForPending(res.diagnosis.pending_ask ?? []);
        } else {
          const activeStep = await fetchActiveJob(stepScopeKey);
          if (!active) return;
          if (activeStep) {
            attachStepJob(activeStep);
          } else if (!res.active_job) {
            const started = await stepTutorDiagnosis(pathId, {});
            if (!active) return;
            attachStepJob(started.job);
          }
        }
        const activeFromDiagnose = res.active_job ?? null;
        if (activeFromDiagnose) {
          attachBuildJob(activeFromDiagnose);
        }
      } catch (err) {
        if (!active) return;
        setError(
          err instanceof Error ? err.message : t("Failed to start diagnostic."),
        );
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [attachBuildJob, attachStepJob, pathId, stepScopeKey, syncInputsForPending, t]);

  const ask = diag?.pending_ask ?? [];
  const activeQuestion = ask[tab];
  const uniqueOptions = activeQuestion
    ? activeQuestion.options.reduce<string[]>((acc, raw) => {
        const trimmed = raw.trim();
        if (trimmed && !acc.includes(trimmed)) {
          acc.push(trimmed);
        }
        return acc;
      }, [])
    : [];
  const effectiveAnswers = ask.map((_, idx) =>
    customMode[idx] ? customInputs[idx].trim() : selected[idx]?.trim() || "",
  );
  const allAnswered =
    ask.length > 0 && effectiveAnswers.every((ans) => ans.length > 0);

  const handleSubmitRound = async (finishEarly = false) => {
    setStepping(true);
    setError(null);
    try {
      const res = await stepTutorDiagnosis(pathId, {
        answers: effectiveAnswers,
        finish: finishEarly,
      });
      attachStepJob(res.job);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to submit diagnostic round."),
      );
    } finally {
      setStepping(false);
    }
  };

  const handleRestart = async () => {
    setStepping(true);
    setError(null);
    try {
      const res = await stepTutorDiagnosis(pathId, { restart: true });
      attachStepJob(res.job);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to restart diagnosis."),
      );
    } finally {
      setStepping(false);
    }
  };

  const handleBuildRoadmap = async () => {
    setError(null);
    clearJobError();
    try {
      const res = await buildTutorRoadmap(pathId, diag?.diag_id);
      attachBuildJob(res.job);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to build DAG roadmap."),
      );
    }
  };

  const stageLabel =
    buildJob?.stage === "llm_roadmap"
      ? t("Generating personalized DAG roadmap…")
      : buildJob?.stage || t("Building personalized DAG roadmap…");

  if (building) {
    return (
      <AsyncJobView
        title={t("Building Personalized DAG Roadmap")}
        stage={stageLabel}
        startedAt={buildJob?.created_at}
        elapsedSec={buildElapsedSec}
        onCancel={() => void cancelBuildJob()}
        cancelling={buildCancelling}
      />
    );
  }

  if (stepRunning) {
    return (
      <AsyncJobView
        title={t("Running adaptive diagnostic step…")}
        stage={stepJob?.stage}
        startedAt={stepJob?.created_at}
        elapsedSec={stepElapsedSec}
        onCancel={() => void cancelStepJob()}
        cancelling={stepCancelling}
      />
    );
  }

  if (loading) {
    return (
      <div className="my-6 flex items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 text-sm text-[var(--muted-foreground)]">
        <Loader2 className="h-4 w-4 animate-spin text-[var(--primary)]" />
        {t("Preparing adaptive diagnostic questions...")}
      </div>
    );
  }

  const profile = diag?.profile;
  const roundNumber = (diag?.rounds?.length ?? 0) + 1;

  return (
    <div className="my-6 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-3">
        <div className="flex items-center gap-2">
          <Compass className="h-4 w-4 text-[var(--primary)]" />
          <h3 className="text-sm font-semibold text-[var(--foreground)]">
            {t("Baseline Diagnostic Assessment")}
          </h3>
          {diag?.status === "diagnosing" && (
            <span className="rounded-full bg-[var(--muted)] px-2 py-0.5 text-[11px] font-medium text-[var(--muted-foreground)]">
              {t("Round {{round}}", { round: roundNumber })}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {diag && (
            <button
              type="button"
              onClick={() => void handleRestart()}
              disabled={stepping || building}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] hover:text-[var(--foreground)] disabled:opacity-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              {t("Restart")}
            </button>
          )}
          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              className="rounded-lg px-2 py-1 text-xs text-[var(--muted-foreground)] transition hover:bg-[var(--accent)]"
            >
              {t("Dismiss")}
            </button>
          )}
          <Link
            href={scopedUrl(masteryTopicRoute(pathId))}
            className="rounded-lg px-2 py-1 text-xs text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
          >
            {t("Edit modules manually")}
          </Link>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300">
          {error}
        </div>
      )}

      {diag?.status === "diagnosing" && ask.length > 0 && (
        <div className="mt-4">
          <div className="flex flex-wrap items-center gap-1.5">
            {ask.map((item, i) => {
              const answered = effectiveAnswers[i].length > 0;
              const isActive = tab === i;
              return (
                <button
                  key={`${item.dim}-${i}`}
                  type="button"
                  onClick={() => setTab(i)}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                    isActive
                      ? "border-[var(--primary)] bg-[var(--primary)]/10 text-[var(--primary)]"
                      : "border-[var(--border)] bg-[var(--background)] text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
                  }`}
                >
                  <span>
                    {t("Q{{num}}", { num: i + 1 })} · {item.dim}
                  </span>
                  {answered && (
                    <CheckCircle2 className="h-3 w-3 text-emerald-600 dark:text-emerald-400" />
                  )}
                </button>
              );
            })}
          </div>

          {activeQuestion && (
            <div className="mt-4 space-y-3">
              <p className="text-sm font-medium leading-relaxed text-[var(--foreground)]">
                {activeQuestion.q}
              </p>

              <div className="grid gap-2">
                {uniqueOptions.map((opt, optIdx) => {
                  const isPicked = !customMode[tab] && selected[tab] === opt;
                  return (
                    <button
                      key={`${opt}-${optIdx}`}
                      type="button"
                      onClick={() => {
                        setCustomMode((prev) =>
                          prev.map((v, i) => (i === tab ? false : v)),
                        );
                        setSelected((prev) =>
                          prev.map((v, i) => (i === tab ? opt : v)),
                        );
                        if (tab < ask.length - 1) {
                          setTab(tab + 1);
                        }
                      }}
                      className={`rounded-xl border px-3.5 py-2.5 text-left text-xs leading-relaxed transition ${
                        isPicked
                          ? "border-[var(--primary)] bg-[var(--primary)]/10 font-medium text-[var(--foreground)]"
                          : "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] hover:bg-[var(--accent)]"
                      }`}
                    >
                      {opt}
                    </button>
                  );
                })}

                <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-2.5">
                  <button
                    type="button"
                    onClick={() =>
                      setCustomMode((prev) =>
                        prev.map((v, i) => (i === tab ? true : v)),
                      )
                    }
                    className={`text-xs font-medium ${
                      customMode[tab]
                        ? "text-[var(--primary)]"
                        : "text-[var(--muted-foreground)]"
                    }`}
                  >
                    {t("Other (describe in your own words)")}
                  </button>
                  {customMode[tab] && (
                    <textarea
                      rows={2}
                      value={customInputs[tab] ?? ""}
                      onChange={(e) => {
                        const val = e.target.value;
                        setCustomInputs((prev) =>
                          prev.map((v, i) => (i === tab ? val : v)),
                        );
                      }}
                      placeholder={t("Type your current understanding or goal...")}
                      className="mt-2 w-full rounded-lg border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-xs text-[var(--foreground)] focus:outline-none focus:ring-1 focus:ring-[var(--primary)]"
                    />
                  )}
                </div>
              </div>
            </div>
          )}

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3">
            <button
              type="button"
              onClick={() => void handleSubmitRound(true)}
              disabled={stepping || building}
              className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-xs font-medium text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] hover:text-[var(--foreground)] disabled:opacity-50"
            >
              {t("Finish early & build profile")}
            </button>
            <button
              type="button"
              onClick={() => void handleSubmitRound(false)}
              disabled={!allAnswered || stepping || building}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-4 py-1.5 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
            >
              {stepping && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t("Submit Diagnostic Round")}
            </button>
          </div>
        </div>
      )}

      {diag && diag.status !== "diagnosing" && profile && (
        <div className="mt-4 space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-3.5">
              <div className="text-[11px] font-medium text-[var(--muted-foreground)]">
                {t("Estimated Level")}
              </div>
              <div className="mt-1 text-sm font-semibold text-[var(--foreground)]">
                {profile.level || t("Intermediate")}
              </div>
              {profile.goal && (
                <p className="mt-1.5 text-xs text-[var(--muted-foreground)]">
                  {t("Goal")}: {profile.goal}
                </p>
              )}
              <div className="mt-2 text-[11px] text-[var(--primary)]">
                {t("Suggested nodes: {{count}}", { count: profile.suggestNodes })}
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-3.5 text-xs space-y-2">
              {profile.known.length > 0 && (
                <div>
                  <div className="font-medium text-emerald-700 dark:text-emerald-300">
                    {t("Already Familiar")}
                  </div>
                  <div className="mt-1 text-[var(--muted-foreground)]">
                    {profile.known.join(" · ")}
                  </div>
                </div>
              )}
              {profile.gaps.length > 0 && (
                <div>
                  <div className="font-medium text-amber-700 dark:text-amber-300">
                    {t("Focus Gaps")}
                  </div>
                  <div className="mt-1 text-[var(--muted-foreground)]">
                    {profile.gaps.join(" · ")}
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2">
            <button
              type="button"
              onClick={() => void handleBuildRoadmap()}
              disabled={building}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
            >
              {building ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              {building
                ? t("Building personalized DAG roadmap...")
                : t("Build Personalized DAG Roadmap")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
