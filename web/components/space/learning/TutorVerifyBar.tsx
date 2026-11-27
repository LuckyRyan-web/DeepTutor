"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  AlertOctagon,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Loader2,
  ShieldCheck,
} from "lucide-react";

import { AsyncJobView } from "@/components/shared/AsyncJobView";
import type { AsyncJob } from "@/lib/async-jobs-api";
import type { VerifyClaim, VerifyResult } from "@/lib/tutor-api";

const VERDICT_BADGE: Record<
  VerifyClaim["verdict"],
  { labelKey: string; cls: string }
> = {
  contradicted: {
    labelKey: "Conflicts with source",
    cls: "bg-red-500/15 text-red-700 dark:text-red-300",
  },
  disputed: {
    labelKey: "Disputed across sources",
    cls: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  },
  unsupported: {
    labelKey: "Supplement (not in source)",
    cls: "bg-[var(--muted)] text-[var(--muted-foreground)]",
  },
  supported: {
    labelKey: "Backed by source",
    cls: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  },
};

export function TutorVerifyBar({
  result,
  onVerify,
  busy = false,
  error = null,
  activeJob = null,
  onCancel,
  cancelling = false,
}: {
  result?: VerifyResult | null;
  onVerify: () => void;
  busy?: boolean;
  error?: string | null;
  activeJob?: AsyncJob | null;
  onCancel?: () => void;
  cancelling?: boolean;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);

  if (!result) {
    if (activeJob?.status === "running") {
      return (
        <div className="mt-2">
          <AsyncJobView
            compact
            title={t("Fact-checking reply…")}
            stage={activeJob.stage || undefined}
            startedAt={activeJob.created_at}
            onCancel={onCancel}
            cancelling={cancelling}
          />
        </div>
      );
    }
    return (
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onVerify}
          disabled={busy}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 py-1 text-[11.5px] text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] hover:text-[var(--foreground)] disabled:opacity-50"
        >
          {busy ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <ShieldCheck className="h-3 w-3" />
          )}
          {busy ? t("Verifying…") : t("Fact-check reply")}
        </button>
        {error && (
          <span className="text-[11px] text-red-600 dark:text-red-400">{error}</span>
        )}
      </div>
    );
  }

  const contradicted = result.claims.filter((c) => c.verdict === "contradicted");
  const others = result.claims.filter((c) => c.verdict !== "contradicted");

  return (
    <div className="mt-2.5 space-y-2">
      {contradicted.map((claim, idx) => (
        <div
          key={`bad-${idx}`}
          className="rounded-lg border border-red-500/35 bg-red-500/[0.06] px-3 py-2 text-xs leading-5"
        >
          <div className="flex items-center gap-1.5 font-semibold text-red-700 dark:text-red-300">
            <AlertOctagon className="h-3.5 w-3.5 shrink-0" />
            <span>{t("Conflicts with source")}</span>
          </div>
          <div className="mt-1 font-medium text-[var(--foreground)]">{claim.text}</div>
          {claim.quote && (
            <div className="mt-1 text-[11px] text-[var(--muted-foreground)]">
              {t("Source quote:")} {claim.quote}
            </div>
          )}
          {claim.fix && (
            <div className="mt-1 text-[11px] text-emerald-700 dark:text-emerald-300">
              {t("Correction:")} {claim.fix}
            </div>
          )}
        </div>
      ))}

      <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--muted-foreground)]">
        <button
          type="button"
          onClick={() => setExpanded((open) => !open)}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1 hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
        >
          <ShieldCheck className="h-3 w-3" />
          <span>
            {result.summary.level === "none"
              ? t("No factual claims to verify")
              : t("Verified ({{supported}} backed · {{unsupported}} supplement · {{contradicted}} conflict)", {
                  supported: result.summary.counts.supported ?? 0,
                  unsupported:
                    (result.summary.counts.unsupported ?? 0) +
                    (result.summary.counts.disputed ?? 0),
                  contradicted: result.summary.counts.contradicted ?? 0,
                })}
          </span>
          {others.length > 0 &&
            (expanded ? (
              <ChevronUp className="h-3 w-3" />
            ) : (
              <ChevronDown className="h-3 w-3" />
            ))}
        </button>
        {result.judge && <span className="text-[11px]">{result.judge}</span>}
      </div>

      {expanded && others.length > 0 && (
        <div className="space-y-2 rounded-lg border border-[var(--border)] bg-[var(--muted)]/35 p-3">
          {others.map((claim, idx) => {
            const meta = VERDICT_BADGE[claim.verdict] ?? VERDICT_BADGE.unsupported;
            return (
              <div key={idx} className="text-xs leading-5">
                <span
                  className={`mr-2 inline-block rounded px-1.5 py-0.5 text-[10px] font-medium ${meta.cls}`}
                >
                  {t(meta.labelKey)}
                </span>
                <span className="text-[var(--foreground)]">{claim.text}</span>
                {claim.quote && (
                  <div className="mt-0.5 text-[11px] text-[var(--muted-foreground)]">
                    “{claim.quote}”
                  </div>
                )}
                {claim.fix && (
                  <div className="mt-0.5 text-[11px] text-[var(--muted-foreground)]">
                    {claim.fix}
                  </div>
                )}
                {claim.source?.url && (
                  <a
                    href={claim.source.url}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-0.5 inline-flex items-center gap-1 text-[11px] text-[var(--primary)] hover:underline"
                  >
                    {claim.source.title || claim.source.site || claim.source.url}
                    <ExternalLink className="h-2.5 w-2.5" />
                  </a>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
