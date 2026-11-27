"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Check, Edit3, Eye, EyeOff, RotateCcw } from "lucide-react";

import type { LearnerArchiveEntry } from "@/lib/tutor-api";

const REASON_CLS: Record<LearnerArchiveEntry["reason"], string> = {
  own: "bg-[var(--primary)]/15 text-[var(--primary)]",
  cross: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  resolved: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  disabled: "bg-[var(--muted)] text-[var(--muted-foreground)]",
  "scoped-out": "bg-[var(--muted)] text-[var(--muted-foreground)]",
  capped: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
};

const ARCHIVE_TYPE_LABELS: Array<{ value: string; labelKey: string }> = [
  { value: "all", labelKey: "All" },
  { value: "mistake", labelKey: "Mistakes" },
  { value: "gap", labelKey: "Gaps" },
  { value: "strength", labelKey: "Strengths" },
  { value: "level", labelKey: "Level" },
  { value: "background", labelKey: "Background" },
  { value: "preference", labelKey: "Preferences" },
];

export function LearnerArchivePanel({
  entries,
  onUpdateEntry,
}: {
  entries: LearnerArchiveEntry[];
  onUpdateEntry: (
    entryId: number,
    patch: { note?: string; disabled?: boolean; resolved?: boolean },
  ) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [filterType, setFilterType] = useState<string>("all");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draftNote, setDraftNote] = useState("");
  const [savingId, setSavingId] = useState<number | null>(null);

  const filtered =
    filterType === "all"
      ? entries
      : entries.filter((e) => e.type === filterType);

  const handleSaveNote = async (entryId: number) => {
    if (!draftNote.trim()) return;
    setSavingId(entryId);
    try {
      await onUpdateEntry(entryId, { note: draftNote.trim() });
      setEditingId(null);
    } finally {
      setSavingId(null);
    }
  };

  const handleToggle = async (
    entryId: number,
    patch: { disabled?: boolean; resolved?: boolean },
  ) => {
    setSavingId(entryId);
    try {
      await onUpdateEntry(entryId, patch);
    } finally {
      setSavingId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-1.5">
        {ARCHIVE_TYPE_LABELS.map((item) => (
          <button
            key={item.value}
            type="button"
            onClick={() => setFilterType(item.value)}
            className={`rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
              filterType === item.value
                ? "border-[var(--primary)] bg-[var(--primary)]/10 text-[var(--primary)]"
                : "border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
            }`}
          >
            {t(item.labelKey)}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--card)] p-8 text-center text-xs text-[var(--muted-foreground)]">
          {t("No learner archive entries recorded yet.")}
        </div>
      ) : (
        <div className="space-y-2.5">
          {filtered.map((entry) => {
            const isEditing = editingId === entry.id;
            const busy = savingId === entry.id;
            return (
              <div
                key={entry.id}
                className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 font-semibold uppercase text-[var(--foreground)]">
                      {entry.type}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 font-medium ${REASON_CLS[entry.reason]}`}
                    >
                      {entry.reason}
                    </span>
                    {entry.path_name && (
                      <span className="text-[var(--muted-foreground)]">
                        {entry.path_name}
                        {entry.kp_id ? ` · ${entry.kp_id}` : ""}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1">
                    {entry.type === "mistake" && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void handleToggle(entry.id, {
                            resolved: !entry.resolved,
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
                      >
                        {entry.resolved ? (
                          <RotateCcw className="h-3 w-3" />
                        ) : (
                          <Check className="h-3 w-3" />
                        )}
                        {entry.resolved ? t("Reopen") : t("Mark Resolved")}
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void handleToggle(entry.id, {
                          disabled: !entry.disabled,
                        })
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
                    >
                      {entry.disabled ? (
                        <Eye className="h-3 w-3" />
                      ) : (
                        <EyeOff className="h-3 w-3" />
                      )}
                      {entry.disabled ? t("Enable") : t("Disable")}
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setEditingId(isEditing ? null : entry.id);
                        setDraftNote(entry.note);
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)] hover:bg-[var(--accent)]"
                    >
                      <Edit3 className="h-3 w-3" />
                      {t("Edit")}
                    </button>
                  </div>
                </div>

                {isEditing ? (
                  <div className="mt-2.5 flex gap-2">
                    <input
                      type="text"
                      value={draftNote}
                      onChange={(e) => setDraftNote(e.target.value)}
                      className="flex-1 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-xs text-[var(--foreground)]"
                    />
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleSaveNote(entry.id)}
                      className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-xs font-medium text-[var(--primary-foreground)]"
                    >
                      {t("Save")}
                    </button>
                  </div>
                ) : (
                  <p
                    className={`mt-2 text-xs leading-relaxed ${
                      entry.disabled || entry.resolved
                        ? "text-[var(--muted-foreground)] line-through"
                        : "text-[var(--foreground)]"
                    }`}
                  >
                    {entry.note}
                  </p>
                )}

                {entry.evidence && (
                  <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                    {t("Evidence")}: {entry.evidence}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
