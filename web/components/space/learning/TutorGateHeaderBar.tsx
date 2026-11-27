"use client";

import Link from "next/link";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Award,
  BookOpenText,
  GraduationCap,
  Loader2,
  Map as MapIcon,
  SlidersHorizontal,
} from "lucide-react";

import ModelSelector from "@/components/chat/home/ModelSelector";
import type { LLMSelection } from "@/features/chat/model/protocol";
import { useLLMOptions } from "@/hooks/useLLMOptions";
import type {
  MapKnowledgePoint,
  MasteryTopic,
  TutorPersonaId,
} from "@/lib/learning-api";
import type { TutorConfigPatch } from "@/lib/tutor-api";
import { scopedUrl } from "@/lib/workspace-scope";

export function TutorGateHeaderBar({
  topic,
  activePoint,
  hasOpenExam,
  examLoading,
  onStartExam,
  onOpenMap,
  onUpdateConfig,
}: {
  topic: MasteryTopic;
  activePoint: MapKnowledgePoint | null;
  hasOpenExam: boolean;
  examLoading: boolean;
  onStartExam: () => void;
  onOpenMap: () => void;
  onUpdateConfig: (patch: TutorConfigPatch) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const { options, activeDefault, loading: llmLoading, error: llmError, refresh } =
    useLLMOptions();

  const cfg = topic.tutor_config ?? {
    gate_threshold: 80,
    dim_floor: 60,
    persona: "warm" as TutorPersonaId,
    grader_llm: null,
    verify_llm: null,
    strict_dag_unlock: true,
    web_search_enabled: false,
    learner_prefs: "",
  };
  const nodeState = activePoint?.tutor_state;
  const turns = nodeState?.turns ?? 0;
  const attempts = nodeState?.attempts ?? 0;
  const score = nodeState?.latest_score;

  const savePatch = async (patch: TutorConfigPatch) => {
    setSaving(true);
    try {
      await onUpdateConfig(patch);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mb-5 rounded-xl border border-[var(--border)] bg-[var(--card)]/90 px-4 py-3 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--primary)]/10 px-2.5 py-0.5 text-[11px] font-medium text-[var(--primary)]">
            <GraduationCap className="h-3.5 w-3.5" />
            {t("Private Tutor")}
          </span>
          {activePoint && (
            <>
              <span className="truncate text-xs font-semibold text-[var(--foreground)]">
                {activePoint.name}
              </span>
              <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
                {activePoint.skill_kind === "skill"
                  ? t("Skill artifact")
                  : t("Concept")}
              </span>
            </>
          )}
          <span className="text-[11px] tabular-nums text-[var(--muted-foreground)]">
            {t("{{turns}} turns", { turns })} · {t("{{attempts}} exams", { attempts })}
            {score != null
              ? ` · ${t("Latest {{score}}/{{threshold}}", {
                  score,
                  threshold: cfg.gate_threshold,
                })}`
              : ` · ${t("Pass ≥ {{threshold}}", { threshold: cfg.gate_threshold })}`}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={onOpenMap}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)]"
          >
            <MapIcon className="h-3.5 w-3.5" />
            {t("Knowledge map")}
          </button>
          <Link
            href={scopedUrl(`/learning/mastery/${encodeURIComponent(topic.path_id)}/notes`)}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--accent)]"
          >
            <BookOpenText className="h-3.5 w-3.5" />
            {t("Notes")}
          </Link>
          <button
            type="button"
            onClick={() => setSettingsOpen((open) => !open)}
            aria-expanded={settingsOpen}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 text-xs text-[var(--muted-foreground)] transition hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            {t("Settings")}
          </button>
          <button
            type="button"
            onClick={onStartExam}
            disabled={examLoading || !activePoint}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 text-xs font-semibold text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
          >
            {examLoading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Award className="h-3.5 w-3.5" />
            )}
            {hasOpenExam ? t("Resume exam") : t("Test me")}
          </button>
        </div>
      </div>

      {activePoint?.brief && (
        <p className="mt-2 text-xs leading-5 text-[var(--muted-foreground)]">
          {activePoint.brief}
        </p>
      )}

      {settingsOpen && (
        <div className="mt-3 space-y-3 border-t border-[var(--border)] pt-3">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="block text-xs text-[var(--foreground)]">
              <span className="font-medium">{t("Gate pass threshold")}</span>
              <input
                type="number"
                min={60}
                max={95}
                disabled={saving}
                defaultValue={cfg.gate_threshold}
                onBlur={(e) => {
                  const next = Math.max(60, Math.min(95, Number(e.target.value) || 80));
                  if (next !== cfg.gate_threshold) {
                    void savePatch({ gate_threshold: next });
                  }
                }}
                className="mt-1 w-full rounded-lg border border-[var(--input)] bg-[var(--background)] px-2.5 py-1.5 text-xs outline-none focus:border-[var(--ring)]"
              />
            </label>
            <label className="block text-xs text-[var(--foreground)]">
              <span className="font-medium">{t("Dimension floor")}</span>
              <input
                type="number"
                min={40}
                max={90}
                disabled={saving}
                defaultValue={cfg.dim_floor}
                onBlur={(e) => {
                  const next = Math.max(40, Math.min(90, Number(e.target.value) || 60));
                  if (next !== cfg.dim_floor) {
                    void savePatch({ dim_floor: next });
                  }
                }}
                className="mt-1 w-full rounded-lg border border-[var(--input)] bg-[var(--background)] px-2.5 py-1.5 text-xs outline-none focus:border-[var(--ring)]"
              />
            </label>
            <label className="block text-xs text-[var(--foreground)]">
              <span className="font-medium">{t("Tutor persona")}</span>
              <select
                disabled={saving}
                value={cfg.persona}
                onChange={(e) =>
                  void savePatch({ persona: e.target.value as TutorPersonaId })
                }
                className="mt-1 w-full rounded-lg border border-[var(--input)] bg-[var(--background)] px-2.5 py-1.5 text-xs outline-none focus:border-[var(--ring)]"
              >
                <option value="warm">{t("Warm Tutor")}</option>
                <option value="strict">{t("Strict Coach")}</option>
                <option value="peer">{t("Study Peer")}</option>
                <option value="defense">{t("Defense Examiner")}</option>
              </select>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--foreground)]">
              <input
                type="checkbox"
                checked={cfg.strict_dag_unlock}
                disabled={saving}
                onChange={(e) =>
                  void savePatch({ strict_dag_unlock: e.target.checked })
                }
                className="h-3.5 w-3.5 accent-[var(--primary)]"
              />
              {t("Strict prerequisite DAG unlocking")}
            </label>
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--foreground)]">
              <input
                type="checkbox"
                checked={cfg.web_search_enabled}
                disabled={saving}
                onChange={(e) =>
                  void savePatch({ web_search_enabled: e.target.checked })
                }
                className="h-3.5 w-3.5 accent-[var(--primary)]"
              />
              {t("Allow web search during verification")}
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <div className="mb-1 text-xs font-medium text-[var(--foreground)]">
                {t("Independent examiner model (optional)")}
              </div>
              <ModelSelector
                options={options}
                activeDefault={activeDefault}
                value={(cfg.grader_llm as LLMSelection | null) ?? null}
                loading={llmLoading}
                error={llmError}
                onChange={(selection) =>
                  void savePatch(
                    selection
                      ? { grader_llm: selection as unknown as Record<string, unknown> }
                      : { clear_grader_llm: true },
                  )
                }
                onRefresh={() => void refresh({ force: true })}
                allowSystemDefault
                pinned
                placement="top"
              />
            </div>
            <div>
              <div className="mb-1 text-xs font-medium text-[var(--foreground)]">
                {t("Fact-check verifier model (optional)")}
              </div>
              <ModelSelector
                options={options}
                activeDefault={activeDefault}
                value={(cfg.verify_llm as LLMSelection | null) ?? null}
                loading={llmLoading}
                error={llmError}
                onChange={(selection) =>
                  void savePatch(
                    selection
                      ? { verify_llm: selection as unknown as Record<string, unknown> }
                      : { clear_verify_llm: true },
                  )
                }
                onRefresh={() => void refresh({ force: true })}
                allowSystemDefault
                pinned
                placement="top"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
