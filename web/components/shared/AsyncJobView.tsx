"use client";

import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

function formatElapsed(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function AsyncJobView({
  title,
  description,
  stage,
  startedAt,
  elapsedSec,
  onCancel,
  cancelling = false,
  cancelLabel,
  refreshHint,
  compact = false,
}: {
  title: string;
  description?: string;
  stage?: string;
  startedAt?: number;
  elapsedSec?: number;
  onCancel?: () => void;
  cancelling?: boolean;
  cancelLabel?: string;
  refreshHint?: string;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const [liveTick, setLiveTick] = useState(() => Date.now());

  const useLiveClock =
    typeof elapsedSec !== "number" && typeof startedAt === "number";

  useEffect(() => {
    if (!useLiveClock) return undefined;
    const id = window.setInterval(() => setLiveTick(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [useLiveClock, startedAt]);

  const displayElapsed =
    typeof elapsedSec === "number"
      ? elapsedSec
      : startedAt
        ? Math.max(0, Math.floor(liveTick / 1000 - startedAt))
        : 0;

  return (
    <div
      role="status"
      aria-live="polite"
      className={
        compact
          ? "flex w-full items-center gap-3 rounded-lg border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-left shadow-xs"
          : "my-6 flex min-h-[220px] w-full flex-col items-center justify-center gap-4 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-8 text-center shadow-xs"
      }
    >
      <Loader2
        className={
          compact
            ? "h-4 w-4 shrink-0 animate-spin text-[var(--primary)]"
            : "h-8 w-8 animate-spin text-[var(--primary)]"
        }
      />
      <div className="space-y-1">
        <h3 className="text-sm font-semibold text-[var(--foreground)]">{title}</h3>
        {description ? (
          <p className="max-w-md text-xs text-[var(--muted-foreground)]">{description}</p>
        ) : null}
      </div>
      {stage ? (
        <p className="text-xs font-medium text-[var(--foreground)]">{stage}</p>
      ) : null}
      <p className="font-mono text-xs text-[var(--muted-foreground)]">
        {t("Elapsed")} {formatElapsed(displayElapsed)}
      </p>
      <p className="max-w-sm text-[11px] text-[var(--muted-foreground)]">
        {refreshHint ??
          t("Running in the background — safe to refresh or leave this page.")}
      </p>
      {onCancel ? (
        <button
          type="button"
          onClick={onCancel}
          disabled={cancelling}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] px-4 py-2 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)] disabled:opacity-50"
        >
          {cancelling && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {cancelLabel ?? t("Cancel task")}
        </button>
      ) : null}
    </div>
  );
}