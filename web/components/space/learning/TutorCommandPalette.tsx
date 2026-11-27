"use client";

import { useTranslation } from "react-i18next";
import { Slash } from "lucide-react";

import { TUTOR_COMMANDS, type TutorCommandDef } from "@/lib/tutor-commands";
import Tooltip from "@/shared/ui/Tooltip";

export function TutorCommandPalette({
  inputText,
  disabled = false,
  onSelectCommand,
}: {
  inputText: string;
  disabled?: boolean;
  onSelectCommand: (cmd: TutorCommandDef) => void;
}) {
  const { t } = useTranslation();
  const trimmed = inputText.trimStart();
  const typingSlash = trimmed.startsWith("/");
  const query = typingSlash ? trimmed.slice(1).split(/\s+/)[0].toLowerCase() : "";
  const matched = typingSlash
    ? TUTOR_COMMANDS.filter((cmd) => cmd.id.startsWith(query))
    : TUTOR_COMMANDS;

  if (typingSlash && matched.length === 0) return null;

  return (
    <div className="mb-2 px-1">
      {typingSlash ? (
        <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-1.5 shadow-sm">
          {matched.map((cmd) => (
            <button
              key={cmd.id}
              type="button"
              disabled={disabled}
              onClick={() => onSelectCommand(cmd)}
              className="flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-1.5 text-left text-xs transition hover:bg-[var(--accent)] disabled:opacity-50"
            >
              <div className="flex items-center gap-2">
                <span className="font-mono font-semibold text-[var(--primary)]">
                  /{cmd.id}
                </span>
                <span className="font-medium text-[var(--foreground)]">
                  {t(cmd.titleKey)}
                </span>
              </div>
              <span className="truncate text-[11px] text-[var(--muted-foreground)]">
                {t(cmd.descKey)}
              </span>
            </button>
          ))}
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-0.5 text-[11px] text-[var(--muted-foreground)]">
            <Slash className="h-3 w-3" />
          </span>
          {TUTOR_COMMANDS.map((cmd) => (
            <Tooltip key={cmd.id} label={t(cmd.descKey)} side="top">
              <button
                type="button"
                disabled={disabled}
                onClick={() => onSelectCommand(cmd)}
                className="rounded-full border border-[var(--border)] bg-[var(--card)] px-2.5 py-0.5 text-[11px] text-[var(--muted-foreground)] transition hover:border-[var(--primary)]/50 hover:text-[var(--foreground)] disabled:opacity-45"
              >
                /{cmd.id} · {t(cmd.titleKey)}
              </button>
            </Tooltip>
          ))}
        </div>
      )}
    </div>
  );
}
