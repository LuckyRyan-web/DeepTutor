"use client";

import "@/components/space/learning/mastery-theme.css";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  ArrowLeft,
  Clock,
  GitMerge,
  Loader2,
  Sparkles,
  UserCheck,
} from "lucide-react";

import { LearningShell } from "@/components/learning/LearningShell";
import { CrossReviewCard } from "@/components/space/learning/CrossReviewCard";
import { InterleavedReviewPanel } from "@/components/space/learning/InterleavedReviewPanel";
import { LearnerArchivePanel } from "@/components/space/learning/LearnerArchivePanel";
import { MASTERY_HOME } from "@/lib/learning-routes";
import {
  fetchCrossReviewHistory,
  fetchTutorProfile,
  fetchTutorReviewQueue,
  startCrossReview,
  submitCrossReview,
  updateTutorProfileEntry,
  type CrossReviewItem,
  type InterleavedDueItem,
  type LearnerArchiveEntry,
} from "@/lib/tutor-api";
import { scopedUrl } from "@/lib/workspace-scope";

type CenterTab = "due" | "cross" | "archive";

export default function TutorReviewCenterPage() {
  const { t } = useTranslation();
  const [tab, setTab] = useState<CenterTab>("due");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [dueItems, setDueItems] = useState<InterleavedDueItem[]>([]);
  const [openCross, setOpenCross] = useState<CrossReviewItem | null>(null);
  const [crossHistory, setCrossHistory] = useState<CrossReviewItem[]>([]);
  const [masteredCount, setMasteredCount] = useState(0);
  const [crossBusy, setCrossBusy] = useState(false);

  const [archiveEntries, setArchiveEntries] = useState<LearnerArchiveEntry[]>(
    [],
  );

  const loadAll = useCallback(async () => {
    setError(null);
    try {
      const [queueRes, historyRes, profileRes] = await Promise.all([
        fetchTutorReviewQueue(),
        fetchCrossReviewHistory(),
        fetchTutorProfile(),
      ]);
      setDueItems(queueRes.due_items);
      setOpenCross(queueRes.open_cross);
      setMasteredCount(queueRes.mastered_count);
      setCrossHistory(historyRes.history);
      setArchiveEntries(profileRes.entries);
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to load review & archive center."),
      );
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleStartCross = async () => {
    setCrossBusy(true);
    setError(null);
    try {
      const created = await startCrossReview(true);
      setOpenCross(created);
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to start cross-node synthesis review."),
      );
    } finally {
      setCrossBusy(false);
    }
  };

  const handleSubmitCross = async (crossId: string, answer: string) => {
    setCrossBusy(true);
    setError(null);
    try {
      await submitCrossReview(crossId, answer);
      await loadAll();
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to grade cross-node synthesis review."),
      );
    } finally {
      setCrossBusy(false);
    }
  };

  const handleUpdateArchive = async (
    entryId: number,
    patch: { note?: string; disabled?: boolean; resolved?: boolean },
  ) => {
    const res = await updateTutorProfileEntry(entryId, patch);
    setArchiveEntries((prev) =>
      prev.map((item) => (item.id === entryId ? res.entry : item)),
    );
  };

  const tabsNode = (
    <div className="mt-5 flex flex-wrap items-center gap-2 border-b border-[var(--border)] pb-3">
      {(
        [
          ["due", Clock, t("Due Reviews ({{count}})", { count: dueItems.length })],
          ["cross", GitMerge, t("Cross-Node Synthesis")],
          [
            "archive",
            UserCheck,
            t("Learner Archive ({{count}})", { count: archiveEntries.length }),
          ],
        ] as const
      ).map(([id, Icon, label]) => (
        <button
          key={id}
          type="button"
          onClick={() => setTab(id)}
          className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-medium transition ${
            tab === id
              ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
              : "border border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
          }`}
        >
          <Icon className="h-3.5 w-3.5" />
          {label}
        </button>
      ))}
    </div>
  );

  return (
    <LearningShell
      className="mastery-shell"
      back={false}
      title={t("Review & Archive Center")}
      subtitle={t(
        "Interleaved spaced reviews, cross-node synthesis challenges, and your persistent learner archive across paths.",
      )}
      action={
        <Link
          href={scopedUrl(MASTERY_HOME)}
          className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--card)] px-3.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          {t("Back to Mastery Paths")}
        </Link>
      }
      tabs={tabsNode}
    >
      {error && (
        <div className="mb-4 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs text-red-700 dark:text-red-300">
          {error}
        </div>
      )}

      {loading ? (
        <div className="flex min-h-48 items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin text-[var(--muted-foreground)]" />
        </div>
      ) : tab === "due" ? (
        <InterleavedReviewPanel
          dueItems={dueItems}
          onCompleted={() => void loadAll()}
        />
      ) : tab === "cross" ? (
        <div className="space-y-5">
          {!openCross && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5">
              <div>
                <h3 className="text-sm font-semibold text-[var(--foreground)]">
                  {t("Synthesize Two Mastered Concepts")}
                </h3>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  {t(
                    "Tests whether you can connect two mastered nodes cleanly. Unbridged answers are capped at 70.",
                  )}
                </p>
              </div>
              <button
                type="button"
                disabled={crossBusy || masteredCount < 2}
                onClick={() => void handleStartCross()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
              >
                {crossBusy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" />
                )}
                {masteredCount < 2
                  ? t("Master at least 2 nodes first")
                  : t("Start New Synthesis Challenge")}
              </button>
            </div>
          )}

          {openCross && (
            <CrossReviewCard
              item={openCross}
              busy={crossBusy}
              onSubmit={(id, ans) => void handleSubmitCross(id, ans)}
            />
          )}

          {crossHistory.length > 0 && (
            <section className="space-y-3">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-[var(--muted-foreground)]">
                {t("Past Synthesis Challenges")}
              </h3>
              {crossHistory.map((item) => (
                <CrossReviewCard key={item.cross_id} item={item} />
              ))}
            </section>
          )}
        </div>
      ) : (
        <LearnerArchivePanel
          entries={archiveEntries}
          onUpdateEntry={handleUpdateArchive}
        />
      )}
    </LearningShell>
  );
}
