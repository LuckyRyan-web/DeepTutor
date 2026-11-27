"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { GitMerge, Loader2, Send } from "lucide-react";

import type { CrossReviewItem } from "@/lib/tutor-api";

export function CrossReviewCard({
  item,
  busy = false,
  onSubmit,
}: {
  item: CrossReviewItem;
  busy?: boolean;
  onSubmit?: (crossId: string, answer: string) => void;
}) {
  const { t } = useTranslation();
  const [answer, setAnswer] = useState(item.answer || "");
  const done = item.status === "done";
  const result = item.result ?? {};
  const bridged = Boolean(result.bridged);

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--primary)]">
          <GitMerge className="h-4 w-4" />
          {t("Cross-Node Synthesis Challenge")}
        </div>
        {done && (
          <span
            className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
              bridged
                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
            }`}
          >
            {bridged
              ? t("Bridged both concepts")
              : t("Not bridged (score capped at 70)")}
          </span>
        )}
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        {item.nodes.map((node, idx) => (
          <span
            key={`${node.path_id}-${node.kp_id}-${idx}`}
            className="rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-xs"
          >
            <span className="text-[var(--muted-foreground)]">
              {node.path_name} ·{" "}
            </span>
            <span className="font-medium text-[var(--foreground)]">
              {node.kp_name}
            </span>
          </span>
        ))}
      </div>

      <p className="mt-4 rounded-xl border border-[var(--border)] bg-[var(--background)] p-3.5 text-sm leading-relaxed text-[var(--foreground)]">
        {item.question}
      </p>

      {!done ? (
        <div className="mt-4 space-y-2.5">
          <textarea
            rows={4}
            value={answer}
            disabled={busy}
            onChange={(e) => setAnswer(e.target.value)}
            placeholder={t(
              "Explain how these two concepts interact or constrain one another...",
            )}
            className="w-full rounded-xl border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-sm text-[var(--foreground)] focus:outline-none focus:ring-1 focus:ring-[var(--primary)]"
          />
          <div className="flex justify-end">
            <button
              type="button"
              disabled={busy || !answer.trim() || !onSubmit}
              onClick={() => onSubmit?.(item.cross_id, answer)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Send className="h-3.5 w-3.5" />
              )}
              {busy ? t("Grading synthesis...") : t("Submit Synthesis Answer")}
            </button>
          </div>
        </div>
      ) : (
        <div className="mt-4 space-y-3">
          {item.answer && (
            <div className="rounded-xl bg-[var(--muted)]/50 p-3 text-xs text-[var(--foreground)]">
              <span className="font-semibold">{t("Your answer")}: </span>
              {item.answer}
            </div>
          )}

          {result.scores && (
            <div className="grid gap-2.5 sm:grid-cols-2">
              <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-3">
                <div className="text-[11px] text-[var(--muted-foreground)]">
                  {result.node_a?.kp_name ?? item.nodes[0]?.kp_name ?? t("Node A")}
                </div>
                <div className="mt-0.5 text-lg font-bold tabular-nums text-[var(--foreground)]">
                  {result.scores.a} / 100
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-3">
                <div className="text-[11px] text-[var(--muted-foreground)]">
                  {result.node_b?.kp_name ?? item.nodes[1]?.kp_name ?? t("Node B")}
                </div>
                <div className="mt-0.5 text-lg font-bold tabular-nums text-[var(--foreground)]">
                  {result.scores.b} / 100
                </div>
              </div>
            </div>
          )}

          {result.feedback && (
            <p className="text-xs leading-relaxed text-[var(--foreground)]">
              {result.feedback}
            </p>
          )}
          {result.recall && (
            <div className="rounded-xl border border-[var(--border)] bg-[var(--background)] p-3 text-xs text-[var(--muted-foreground)]">
              <span className="font-semibold text-[var(--foreground)]">
                {t("Follow-up anchor")}:{" "}
              </span>
              {result.recall}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
