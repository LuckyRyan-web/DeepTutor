/**
 * Client-side slash command menu, parser, exam-intent detector, and status-line stripper
 * for Socratic Private Tutor mode (mirrors deeptutor/learning/tutor_commands.py).
 */

export type TutorCommandId =
  | "explain"
  | "example"
  | "summarize"
  | "quiz"
  | "deeper"
  | "roadmap";

export interface TutorCommandDef {
  id: TutorCommandId;
  kind: "turn" | "client";
  titleKey: string;
  descKey: string;
  argKey?: string;
}

export const TUTOR_COMMANDS: readonly TutorCommandDef[] = [
  {
    id: "explain",
    kind: "turn",
    titleKey: "Explain simpler",
    descKey: "Re-explain the last point more simply without advancing",
    argKey: "Optional analogy (e.g. parcel locker)",
  },
  {
    id: "example",
    kind: "turn",
    titleKey: "Concrete example",
    descKey: "Give a concrete real-world example then ask one check question",
    argKey: "Optional scenario",
  },
  {
    id: "summarize",
    kind: "turn",
    titleKey: "Summarize dialogue",
    descKey: "Summarize covered mechanisms and open questions for this node",
  },
  {
    id: "quiz",
    kind: "turn",
    titleKey: "Self-check quiz",
    descKey: "Ask informal practice questions (does not affect gate score)",
    argKey: "Optional focus point",
  },
  {
    id: "deeper",
    kind: "turn",
    titleKey: "Go deeper",
    descKey: "Dig into underlying mechanisms, edge cases, or sources",
    argKey: "Optional aspect to explore",
  },
  {
    id: "roadmap",
    kind: "client",
    titleKey: "Knowledge map",
    descKey: "Open the DAG knowledge map and prerequisite progress",
  },
];

export interface ParsedTutorCommand {
  cmd: TutorCommandDef;
  args: string;
}

export function parseTutorCommand(text: string): ParsedTutorCommand | null {
  const m = /^\/([a-zA-Z]+)(?=$|\s)([\s\S]*)$/.exec(text.trim());
  if (!m) return null;
  const id = m[1].toLowerCase();
  const cmd = TUTOR_COMMANDS.find((item) => item.id === id);
  return cmd ? { cmd, args: m[2].trim() } : null;
}

export function wantsFormalExam(text: string): boolean {
  const s = text.trim().replace(/[\s，,。.！!？?~～]+/g, "");
  return (
    /^(?:好|好的|那|那就|行|嗯)*(?:现在)?(?:就)?(?:开考|考我|考考我|开始考试|开始考核|我要考试|可以考了)(?:吧|了|啊|呀)?$/.test(
      s,
    ) || /^(?:test me|start exam|exam now|quiz me formally)$/i.test(text.trim())
  );
}

export function stripTutorStatusLine(text: string): string {
  return text
    .replace(
      /^[ \t]*(?:`|\*\*)?\s*\[(?:节点|Node)[^\]\n]{2,120}\]\s*(?:`|\*\*)?[ \t]*\n?/m,
      "",
    )
    .replace(/^\s+/, "");
}
