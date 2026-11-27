"use client";

import "@/components/space/learning/mastery-theme.css";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ArrowLeft, BookmarkPlus, Check, Copy, Loader2, Printer } from "lucide-react";

import { PageContainer } from "@/components/layout/FeaturePage";
import { MasteryPathCrumb } from "@/components/layout/instance-crumbs";
import type { NotebookSavePayload } from "@/components/notebook/SaveToNotebookModal";
import { TutorNoteCard } from "@/components/space/learning/TutorNoteCard";

const SaveToNotebookModal = dynamic(
  () => import("@/components/notebook/SaveToNotebookModal"),
  { ssr: false },
);
import {
  cancelAsyncJob,
  fetchJob,
  listAsyncJobs,
  type AsyncJob,
} from "@/lib/async-jobs-api";
import { masteryTopicRoute } from "@/lib/learning-routes";
import {
  exportTutorNotesMarkdown,
  fetchTutorNotes,
  generateTutorNote,
  type TutorNoteEntry,
} from "@/lib/tutor-api";
import { scopedUrl } from "@/lib/workspace-scope";

export default function TutorPrintableNotesPage() {
  const params = useParams<{ pathId: string }>();
  const pathId = String(params.pathId || "");
  const { t } = useTranslation();

  const [topicName, setTopicName] = useState("");
  const [notes, setNotes] = useState<TutorNoteEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyKpId, setBusyKpId] = useState<string | null>(null);
  const [activeNoteJobs, setActiveNoteJobs] = useState<Record<string, AsyncJob>>(
    {},
  );
  const [cancellingNoteKps, setCancellingNoteKps] = useState<
    Record<string, boolean>
  >({});
  const [copyBusy, setCopyBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveModalOpen, setSaveModalOpen] = useState(false);
  const [savePayload, setSavePayload] = useState<NotebookSavePayload | null>(
    null,
  );

  useEffect(() => {
    if (!pathId) return;
    let cancelled = false;
    void fetchTutorNotes(pathId)
      .then((res) => {
        if (cancelled) return;
        setTopicName(res.topic_name);
        setNotes(res.notes);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(
          reason instanceof Error
            ? reason.message
            : t("Failed to load study notes."),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [pathId, t]);

  const noteScopePrefix = `tutor:note:${pathId}:`;

  const refreshNotes = useCallback(async () => {
    const refreshed = await fetchTutorNotes(pathId);
    setTopicName(refreshed.topic_name);
    setNotes(refreshed.notes);
  }, [pathId]);

  useEffect(() => {
    if (!pathId) return;
    let cancelled = false;
    void listAsyncJobs({
      status: "running",
      scopePrefix: noteScopePrefix,
      limit: 100,
    })
      .then((jobs) => {
        if (cancelled) return;
        const next: Record<string, AsyncJob> = {};
        for (const job of jobs) {
          if (!job.scope_key.startsWith(noteScopePrefix)) continue;
          const kpId = job.scope_key.slice(noteScopePrefix.length);
          if (kpId) next[kpId] = job;
        }
        setActiveNoteJobs((prev) => ({ ...prev, ...next }));
      })
      .catch(() => {
        // Best-effort recovery after refresh
      });
    return () => {
      cancelled = true;
    };
  }, [noteScopePrefix, pathId]);

  useEffect(() => {
    const running = Object.entries(activeNoteJobs).filter(
      ([, job]) => job.status === "running",
    );
    if (running.length === 0) return undefined;

    let disposed = false;
    const poll = () => {
      void Promise.all(
        running.map(async ([kpId, job]) => {
          try {
            const updated = await fetchJob(job.job_id);
            return { kpId, job: updated };
          } catch {
            return null;
          }
        }),
      ).then((results) => {
        if (disposed) return;
        let refresh = false;
        setActiveNoteJobs((prev) => {
          const next = { ...prev };
          for (const row of results) {
            if (!row) continue;
            const { kpId, job } = row;
            if (job.status === "succeeded") {
              delete next[kpId];
              refresh = true;
            } else if (job.status === "cancelled") {
              delete next[kpId];
            } else if (job.status === "failed" || job.status === "interrupted") {
              delete next[kpId];
              setError(job.error || t("Failed to generate study note."));
            } else {
              next[kpId] = job;
            }
          }
          return next;
        });
        if (refresh) void refreshNotes();
      });
    };

    poll();
    const id = window.setInterval(poll, 1500);
    return () => {
      disposed = true;
      window.clearInterval(id);
    };
  }, [activeNoteJobs, refreshNotes, t]);

  const handleGenerate = async (kpId: string, force: boolean) => {
    setBusyKpId(kpId);
    setError(null);
    try {
      const { job } = await generateTutorNote(pathId, kpId, force);
      setActiveNoteJobs((prev) => ({ ...prev, [kpId]: job }));
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to generate study note."),
      );
    } finally {
      setBusyKpId((curr) => (curr === kpId ? null : curr));
    }
  };

  const handleCancelNote = async (kpId: string) => {
    const job = activeNoteJobs[kpId];
    if (!job?.job_id) return;
    setCancellingNoteKps((prev) => ({ ...prev, [kpId]: true }));
    try {
      const updated = await cancelAsyncJob(job.job_id);
      if (updated.status === "cancelled") {
        setActiveNoteJobs((prev) => {
          const next = { ...prev };
          delete next[kpId];
          return next;
        });
      } else {
        setActiveNoteJobs((prev) => ({ ...prev, [kpId]: updated }));
      }
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to generate study note."),
      );
    } finally {
      setCancellingNoteKps((prev) => {
        const next = { ...prev };
        delete next[kpId];
        return next;
      });
    }
  };

  const handleCopyMarkdown = async () => {
    setCopyBusy(true);
    setError(null);
    try {
      const res = await exportTutorNotesMarkdown(pathId);
      await navigator.clipboard.writeText(res.markdown);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to export Markdown notes."),
      );
    } finally {
      setCopyBusy(false);
    }
  };

  const handleOpenSaveNotebook = async () => {
    setSaveBusy(true);
    setError(null);
    try {
      const res = await exportTutorNotesMarkdown(pathId);
      setSavePayload({
        recordType: "tutorbot",
        title: res.topic_name || topicName || pathId,
        userQuery: t("Personalized Study Notes"),
        output: res.markdown,
        metadata: {
          source: "mastery_tutor_notes",
          path_id: pathId,
        },
      });
      setSaveModalOpen(true);
    } catch (reason: unknown) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("Failed to prepare notebook export."),
      );
    } finally {
      setSaveBusy(false);
    }
  };

  return (
    <main className="mastery-shell flex h-full flex-col overflow-y-auto [scrollbar-gutter:stable]">
      <PageContainer className="pb-16">
        <div className="tutor-no-print mb-5 flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <MasteryPathCrumb
              id={pathId}
              label={topicName || t("Study Notes")}
            />
            <Link
              href={scopedUrl(masteryTopicRoute(pathId))}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              {t("Back to topic")}
            </Link>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={saveBusy || !notes || notes.length === 0}
              onClick={() => void handleOpenSaveNotebook()}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--card)] px-3.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)] disabled:opacity-50"
            >
              {saveBusy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <BookmarkPlus className="h-3.5 w-3.5" />
              )}
              {t("Save to Notebook")}
            </button>
            <button
              type="button"
              disabled={copyBusy || !notes || notes.length === 0}
              onClick={() => void handleCopyMarkdown()}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--card)] px-3.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)] disabled:opacity-50"
            >
              {copied ? (
                <Check className="h-3.5 w-3.5 text-emerald-500" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              {copied ? t("Copied Markdown") : t("Copy Markdown")}
            </button>
            <button
              type="button"
              onClick={() => window.print()}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90"
            >
              <Printer className="h-3.5 w-3.5" />
              {t("Print / Save PDF")}
            </button>
          </div>
        </div>

        <div className="tutor-printable-notes space-y-6">
          <header className="border-b border-[var(--border)] pb-4">
            <div className="text-xs font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
              {t("Personalized Study Notes")}
            </div>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-[var(--foreground)]">
              {topicName || pathId}
            </h1>
          </header>

          {error && (
            <div className="tutor-no-print rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-xs text-red-700 dark:text-red-300">
              {error}
            </div>
          )}

          {!notes && !error ? (
            <div className="flex min-h-48 items-center justify-center">
              <Loader2 className="h-6 w-6 animate-spin text-[var(--muted-foreground)]" />
            </div>
          ) : notes && notes.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--card)] p-8 text-center text-sm text-[var(--muted-foreground)]">
              {t(
                "Pass at least one knowledge node gate exam to generate personalized study notes.",
              )}
            </div>
          ) : (
            <div className="space-y-5">
              {notes?.map((entry) => (
                <TutorNoteCard
                  key={entry.kp_id}
                  entry={entry}
                  busy={busyKpId === entry.kp_id}
                  activeJob={activeNoteJobs[entry.kp_id] ?? null}
                  onCancel={() => void handleCancelNote(entry.kp_id)}
                  cancelling={Boolean(cancellingNoteKps[entry.kp_id])}
                  onGenerate={(kpId, force) => void handleGenerate(kpId, force)}
                />
              ))}
            </div>
          )}
        </div>
      </PageContainer>
      {saveModalOpen && (
        <SaveToNotebookModal
          open={saveModalOpen}
          payload={savePayload}
          onClose={() => setSaveModalOpen(false)}
        />
      )}
    </main>
  );
}
