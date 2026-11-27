"use client";

import { useTranslation } from "react-i18next";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  RefreshCcw,
  Split,
  XCircle,
} from "lucide-react";

import type { TutorExam } from "@/lib/tutor-api";

const DIM_LABELS: Record<string, string> = {
  accuracy: "Accuracy",
  depth: "Depth",
  transfer: "Transfer",
  discrimination: "Discrimination",
};

export function TutorGateResultCard({
  exam,
  onRetake,
  onRemediate,
  onNextNode,
  onDeferNode,
  onSplitInOutline,
  onReviewPrereq,
}: {
  exam: TutorExam;
  onRetake?: () => void;
  onRemediate?: (gaps: string[]) => void;
  onNextNode?: () => void;
  onDeferNode?: () => void;
  onSplitInOutline?: () => void;
  onReviewPrereq?: () => void;
}) {
  const { t } = useTranslation();
  if (exam.status !== "graded") return null;

  const passed = Boolean(exam.passed);
  const floor = exam.floor ?? 60;
  const threshold = exam.threshold ?? 80;
  const score = exam.score ?? 0;

  return (
    <div
      className={`my-4 rounded-xl border p-5 ${
        passed
          ? "border-emerald-500/35 bg-emerald-500/[0.05]"
          : "border-red-500/30 bg-red-500/[0.04]"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {passed ? (
            <CheckCircle2 className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
          ) : (
            <XCircle className="h-5 w-5 text-red-600 dark:text-red-400" />
          )}
          <div>
            <div className="text-sm font-semibold text-[var(--foreground)]">
              {passed
                ? t("Gate cleared · {{score}} pts", { score })
                : t("Gate locked · {{score}} pts (need {{threshold}}, min {{floor}}/dim)", {
                    score,
                    threshold,
                    floor,
                  })}
            </div>
            <div className="text-xs text-[var(--muted-foreground)]">{exam.reason}</div>
          </div>
        </div>
        {exam.judge_label && (
          <span className="rounded-md bg-[var(--muted)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)]">
            {exam.judge_label}
          </span>
        )}
      </div>

      <div className="mt-4 grid gap-2.5 sm:grid-cols-2">
        {Object.entries(DIM_LABELS).map(([key, labelKey]) => {
          const val = Number(exam.dims?.[key] ?? 0);
          const belowFloor = val < floor;
          return (
            <div
              key={key}
              className="rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 py-2"
            >
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--foreground)]">{t(labelKey)}</span>
                <span
                  className={`font-semibold tabular-nums ${
                    belowFloor
                      ? "text-red-600 dark:text-red-400"
                      : val >= threshold
                        ? "text-emerald-600 dark:text-emerald-400"
                        : "text-[var(--foreground)]"
                  }`}
                >
                  {val}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[var(--muted)]">
                <div
                  className={`h-full rounded-full ${
                    belowFloor
                      ? "bg-red-500"
                      : val >= threshold
                        ? "bg-emerald-500"
                        : "bg-[var(--primary)]"
                  }`}
                  style={{ width: `${Math.max(0, Math.min(100, val))}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>

      {exam.gaps && exam.gaps.length > 0 && (
        <div className="mt-4 rounded-lg border border-red-500/20 bg-[var(--card)] px-3.5 py-2.5">
          <div className="text-xs font-semibold text-red-700 dark:text-red-300">
            {t("Gaps to fix")}
          </div>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-xs leading-5 text-[var(--foreground)]">
            {exam.gaps.map((gap, idx) => (
              <li key={idx}>{gap}</li>
            ))}
          </ul>
        </div>
      )}

      {exam.strengths && exam.strengths.length > 0 && (
        <div className="mt-3 text-xs leading-5 text-[var(--muted-foreground)]">
          <span className="font-medium text-[var(--foreground)]">{t("Solid points:")} </span>
          {exam.strengths.join("; ")}
        </div>
      )}

      {exam.evidence && (
        <div className="mt-2 rounded-lg bg-[var(--muted)]/50 px-3 py-2 text-[11.5px] leading-5 text-[var(--muted-foreground)]">
          <span className="font-medium text-[var(--foreground)]">{t("Quoted evidence:")} </span>
          {exam.evidence}
        </div>
      )}

      {exam.escalate && !passed && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-900 dark:text-amber-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>
              {t(
                "Failed 3+ attempts on this node. Consider splitting it smaller or deferring it to review prerequisites.",
              )}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {onSplitInOutline && (
              <button
                type="button"
                onClick={onSplitInOutline}
                className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 px-2.5 py-1 font-medium hover:bg-amber-500/15"
              >
                <Split className="h-3 w-3" />
                {t("Split node in outline")}
              </button>
            )}
            {onReviewPrereq && (
              <button
                type="button"
                onClick={onReviewPrereq}
                className="rounded-md border border-amber-500/40 px-2.5 py-1 font-medium hover:bg-amber-500/15"
              >
                {t("Review prerequisites")}
              </button>
            )}
            {onDeferNode && (
              <button
                type="button"
                onClick={onDeferNode}
                className="rounded-md border border-amber-500/40 px-2.5 py-1 font-medium hover:bg-amber-500/15"
              >
                {t("Defer node")}
              </button>
            )}
          </div>
        </div>
      )}

      <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
        {passed && onNextNode && (
          <button
            type="button"
            onClick={onNextNode}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 text-xs font-semibold text-white transition hover:opacity-90"
          >
            {t("Continue to next node")}
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        )}
        {!passed && onRemediate && (
          <button
            type="button"
            onClick={() => onRemediate(exam.gaps ?? [])}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90"
          >
            {t("Re-teach these gaps")}
          </button>
        )}
        {!passed && onRetake && (
          <button
            type="button"
            onClick={onRetake}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border)] px-3 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)]"
          >
            <RefreshCcw className="h-3.5 w-3.5" />
            {t("Retake exam")}
          </button>
        )}
      </div>
    </div>
  );
}
