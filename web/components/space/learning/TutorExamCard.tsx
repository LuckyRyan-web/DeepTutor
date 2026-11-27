"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Check, Loader2, Paperclip, Send, X } from "lucide-react";

import type { TutorExam, TutorExamAttachment } from "@/lib/tutor-api";
import { browserStorage } from "@/shared/storage";

export function TutorExamCard({
  exam,
  busy = false,
  onSubmit,
  onDismiss,
  onDiscard,
}: {
  exam: TutorExam;
  busy?: boolean;
  onSubmit?: (answers: string[], attachments: TutorExamAttachment[]) => void;
  onDismiss?: () => void;
  onDiscard?: () => void;
}) {
  const { t } = useTranslation();
  const locked = exam.status === "graded" || !onSubmit;
  const isSkill = exam.skill_kind === "skill";
  const draftKey = `dt.tutor.exam-draft:${exam.exam_id}`;

  const loadSavedDraft = (): string[] => {
    if (locked) {
      return exam.questions.map((_, i) => exam.answers?.[i] ?? "");
    }
    try {
      const raw = browserStorage.readRaw("local", draftKey);
      const saved = raw ? (JSON.parse(raw) as unknown) : null;
      if (Array.isArray(saved)) {
        return exam.questions.map((_, i) => String(saved[i] ?? ""));
      }
    } catch {
      // ignore storage quota/privacy restrictions
    }
    return exam.questions.map(() => "");
  };

  const [tab, setTab] = useState(0);
  const [draftByExam, setDraftByExam] = useState<{
    examId: string;
    values: string[];
  }>(() => ({
    examId: exam.exam_id,
    values: loadSavedDraft(),
  }));

  const draft =
    draftByExam.examId === exam.exam_id ? draftByExam.values : loadSavedDraft();

  const updateAnswer = (index: number, value: string) => {
    const next = draft.map((d, i) => (i === index ? value : d));
    setDraftByExam({ examId: exam.exam_id, values: next });
    if (!locked) {
      browserStorage.writeRaw("local", draftKey, JSON.stringify(next));
    }
  };

  const [attachments, setAttachments] = useState<TutorExamAttachment[]>([]);

  const handleFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    if (!files.length) return;
    const loaded: TutorExamAttachment[] = [];
    for (const file of files.slice(0, 4)) {
      if (file.type.startsWith("image/")) {
        const base64 = await new Promise<string>((resolve) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result ?? ""));
          reader.readAsDataURL(file);
        });
        loaded.push({
          filename: file.name,
          mime_type: file.type,
          base64,
        });
      } else {
        const text = await file.text();
        loaded.push({
          filename: file.name,
          mime_type: file.type || "text/plain",
          text: text.slice(0, 20_000),
        });
      }
    }
    setAttachments((prev) => [...prev, ...loaded].slice(0, 6));
    event.target.value = "";
  };

  const shown = locked
    ? exam.questions.map((_, i) => exam.answers?.[i] ?? "")
    : draft;
  const isDone = (i: number) =>
    Boolean(shown[i]?.trim()) || (!locked && isSkill && i === 1 && attachments.length > 0);
  const allReady = exam.questions.length > 0 && exam.questions.every((_, i) => isDone(i));
  const currentQ = exam.questions[tab] ?? exam.questions[0];

  const handleSubmit = () => {
    if (locked || !allReady || busy || !onSubmit) return;
    onSubmit(
      draft.map((item) => item.trim()),
      attachments,
    );
    browserStorage.removeRaw("local", draftKey);
  };

  return (
    <div className="my-5 rounded-xl border border-amber-500/35 bg-[var(--card)] p-5 shadow-xs">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-2.5">
        <div className="flex flex-wrap items-center gap-1">
          {exam.questions.map((q, idx) => (
            <button
              key={idx}
              type="button"
              onClick={() => setTab(idx)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition ${
                idx === tab
                  ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                  : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60"
              }`}
            >
              <span>
                Q{idx + 1} {q.type}
              </span>
              {isDone(idx) && <Check className="h-3 w-3 text-emerald-600 dark:text-emerald-400" />}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-[11px] font-medium text-amber-700 dark:text-amber-300">
            {locked
              ? t("Independent examiner · Submitted")
              : t("Independent examiner · Complete all 3")}
          </span>
          {!locked && onDiscard && (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                browserStorage.removeRaw("local", draftKey);
                onDiscard();
              }}
              className="rounded-md border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)] transition hover:bg-red-500/10 hover:text-red-600 dark:hover:text-red-400 disabled:opacity-50"
            >
              {t("Discard exam")}
            </button>
          )}
          {!locked && onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              aria-label={t("Collapse exam")}
              className="rounded-md p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {isSkill && !locked && tab === 1 && (
        <div className="mb-3 rounded-lg border border-amber-500/25 bg-amber-500/10 px-3 py-2 text-xs leading-5 text-amber-800 dark:text-amber-200">
          {t(
            "This is a skill artifact task: submit working code, calculation, diagram, or attach files. Describing an approach without real output caps transfer at 50.",
          )}
        </div>
      )}

      {currentQ && (
        <p className="mb-4 whitespace-pre-wrap text-sm leading-6 text-[var(--foreground)]">
          {currentQ.q}
        </p>
      )}

      {locked ? (
        <div className="rounded-lg bg-[var(--muted)]/50 px-3.5 py-3 text-xs leading-6 text-[var(--foreground)]">
          <div className="mb-1 text-[11px] font-medium text-[var(--muted-foreground)]">
            {t("Your answer")}
          </div>
          <div className="whitespace-pre-wrap">
            {shown[tab]?.trim() || (
              <span className="text-[var(--muted-foreground)]">{t("Not answered")}</span>
            )}
          </div>
        </div>
      ) : (
        <>
          <textarea
            value={draft[tab] ?? ""}
            onChange={(e) => updateAnswer(tab, e.target.value)}
            disabled={busy}
            rows={4}
            placeholder={t(
              "Write in your own words. If you get stuck, explain exactly where it breaks down.",
            )}
            className="w-full resize-y rounded-lg border border-[var(--input)] bg-[var(--background)] px-3.5 py-2.5 text-sm leading-6 outline-none transition focus:border-[var(--ring)] focus:ring-2 focus:ring-[var(--ring)]/15 disabled:opacity-60"
          />

          {isSkill && tab === 1 && (
            <div className="mt-2.5 flex flex-wrap items-center gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 py-1 text-xs text-[var(--foreground)] hover:bg-[var(--accent)]">
                <Paperclip className="h-3.5 w-3.5" />
                {t("Attach artifact")}
                <input
                  type="file"
                  multiple
                  onChange={(e) => void handleFileChange(e)}
                  className="hidden"
                />
              </label>
              {attachments.map((att, idx) => (
                <span
                  key={`${att.filename}-${idx}`}
                  className="inline-flex items-center gap-1 rounded-md bg-[var(--muted)] px-2 py-0.5 text-[11px] text-[var(--foreground)]"
                >
                  {att.filename}
                  <button
                    type="button"
                    aria-label={t("Remove attachment")}
                    onClick={() =>
                      setAttachments((prev) => prev.filter((_, itemIdx) => itemIdx !== idx))
                    }
                    className="text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}

          <div className="mt-4 flex items-center justify-between gap-2">
            <span className="text-[11px] text-[var(--muted-foreground)]">
              {t("You can keep asking your tutor below while drafting your exam.")}
            </span>
            <button
              type="button"
              onClick={handleSubmit}
              disabled={!allReady || busy}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[var(--primary)] px-4 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Send className="h-3.5 w-3.5" />
              )}
              {busy ? t("Grading…") : t("Submit exam")}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
