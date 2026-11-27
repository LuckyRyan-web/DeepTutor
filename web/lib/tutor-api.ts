/**
 * REST client helpers for Private Tutor ("socratic_tutor") endpoints (M1–M4).
 */

import type { AsyncJob } from "./async-jobs-api";
import { apiFetch, apiUrl } from "./api";
import type {
  MasteryTopic,
  PedagogyMode,
  TutorConfig,
} from "./learning-api";

async function tutorJson<T>(
  path: string,
  init?: RequestInit,
  action = "run tutor action",
): Promise<T> {
  const res = await apiFetch(apiUrl(path), init);
  if (!res.ok) {
    let detail = "";
    try {
      const payload = (await res.json()) as { detail?: string };
      detail = payload.detail ? `: ${payload.detail}` : "";
    } catch {
      // ignore non-JSON proxy error pages
    }
    throw new Error(`Failed to ${action} (${res.status})${detail}`);
  }
  return res.json() as Promise<T>;
}

export interface TutorExamQuestion {
  type: string;
  q: string;
}

export interface TutorExamAttachment {
  filename: string;
  mime_type?: string;
  base64?: string;
  text?: string;
}

export interface TutorExam {
  exam_id: string;
  path_id: string;
  kp_id: string;
  kp_name?: string;
  skill_kind?: "concept" | "skill";
  session_id: string;
  status: "open" | "graded";
  questions: TutorExamQuestion[];
  answers: string[];
  attachments: TutorExamAttachment[];
  dims: Record<string, number>;
  score: number | null;
  passed: boolean | null;
  gaps: string[];
  strengths: string[];
  evidence: string;
  weakest?: { key?: string; label?: string; value?: number };
  reason: string;
  judge_label: string;
  threshold?: number;
  floor?: number;
  attempts?: number;
  escalate?: boolean;
  next?: MasteryTopic["next"] | null;
  created_at: number;
  graded_at: number | null;
}

export type VerifyVerdict = "supported" | "unsupported" | "contradicted" | "disputed";

export interface VerifyClaim {
  text: string;
  verdict: VerifyVerdict;
  quote: string;
  fix: string;
  by?: "material" | "search";
  source?: {
    url: string;
    title: string;
    site: string;
    publishedAt?: string;
  };
  query?: string;
}

export interface VerifyResult {
  claims: VerifyClaim[];
  summary: {
    counts: Record<VerifyVerdict, number>;
    level: "none" | "ok" | "warn" | "bad";
  };
  judge: string;
  message_key: string;
}

export interface DiagAskItem {
  dim: string;
  q: string;
  options: string[];
}

export interface DiagProfile {
  level: string;
  evidence: string[];
  known: string[];
  gaps: string[];
  goal: string;
  suggestNodes: number;
}

export interface TutorDiagnosis {
  diag_id: string;
  path_id: string;
  status: "diagnosing" | "ready" | "applied";
  rounds: Array<{ items: Array<DiagAskItem & { a: string }> }>;
  pending_ask: DiagAskItem[];
  profile: DiagProfile;
  created_at: number;
  updated_at: number;
}

export interface TutorNoteContent {
  headline: string;
  points: Array<{ t: string; d: string }>;
  diagram: string | null;
  misconception: { had: string; why: string; fix: string } | null;
  boundary: string[];
  recall: string;
}

export interface TutorNoteEntry {
  kp_id: string;
  kp_name: string;
  module_name: string;
  brief: string;
  score: number | null;
  note: TutorNoteContent | null;
  updated_at: number | null;
}

export interface LearnerArchiveEntry {
  id: number;
  type: "level" | "background" | "preference" | "strength" | "gap" | "mistake";
  note: string;
  evidence: string;
  path_id: string | null;
  path_name: string;
  kp_id: string;
  resolved: boolean;
  disabled: boolean;
  origin_note: string | null;
  checked_at: number | null;
  created_at: number;
  updated_at: number;
  used: boolean;
  reason: "own" | "cross" | "capped" | "scoped-out" | "resolved" | "disabled";
}

export interface InterleavedDueItem {
  path_id: string;
  path_name: string;
  kp_id: string;
  kp_name: string;
  kp_brief: string;
  kp_type: string;
  due_at: number;
  forgetting_risk: number;
  review_count: number;
  reason: string;
}

export interface CrossReviewItem {
  cross_id: string;
  question: string;
  status: "open" | "done";
  answer: string;
  nodes: Array<{ path_id: string; path_name: string; kp_id: string; kp_name: string }>;
  result: {
    scores?: { a: number; b: number };
    bridged?: boolean;
    feedback?: string;
    recall?: string;
    node_a?: { path_id: string; kp_id: string; kp_name: string; score: number; next_review_at?: number };
    node_b?: { path_id: string; kp_id: string; kp_name: string; score: number; next_review_at?: number };
  };
  created_at: number;
  graded_at: number | null;
}

export interface TutorConfigPatch extends Partial<TutorConfig> {
  pedagogy_mode?: PedagogyMode;
  clear_grader_llm?: boolean;
  clear_verify_llm?: boolean;
}

export function updateTutorConfig(pathId: string, patch: TutorConfigPatch) {
  return tutorJson<MasteryTopic>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor-config`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
    "update tutor config",
  );
}

export function focusTutorKp(pathId: string, kpId: string) {
  return tutorJson<MasteryTopic>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/focus/${encodeURIComponent(kpId)}`,
    { method: "POST" },
    "focus knowledge point",
  );
}

export function fetchCurrentTutorExam(pathId: string, kpId?: string) {
  const qs = kpId ? `?kp_id=${encodeURIComponent(kpId)}` : "";
  return tutorJson<{ open_exam: TutorExam | null; latest_graded: TutorExam | null }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/exam/current${qs}`,
    { cache: "no-store" },
    "load current tutor exam",
  );
}

export function createTutorExam(
  pathId: string,
  payload: { kp_id?: string; session_id?: string } = {},
) {
  return tutorJson<TutorExam>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/exam`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "generate independent exam",
  );
}

export function discardTutorExam(pathId: string, examId: string) {
  return tutorJson<{ status: string; exam_id: string }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/exam/${encodeURIComponent(examId)}`,
    { method: "DELETE" },
    "discard open exam",
  );
}

export function gradeTutorExam(
  pathId: string,
  examId: string,
  payload: {
    answers: string[];
    attachments?: TutorExamAttachment[];
    session_id?: string;
  },
) {
  return tutorJson<{ exam: TutorExam; topic: MasteryTopic }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/exam/${encodeURIComponent(examId)}/grade`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "grade exam submission",
  );
}

export function verifyTutorReply(
  pathId: string,
  payload: { session_id: string; message_key: string; text: string; web_search?: boolean },
) {
  return tutorJson<VerifyResult>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/verify`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "verify reply against sources",
  );
}

export function fetchTutorVerifications(pathId: string, sessionId: string) {
  return tutorJson<{ verifications: Record<string, VerifyResult> }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/verify?session_id=${encodeURIComponent(sessionId)}`,
    { cache: "no-store" },
    "fetch cached verifications",
  );
}

export function fetchTutorDiagnosis(pathId: string) {
  return tutorJson<{
    diagnosis: TutorDiagnosis | null;
    active_job?: AsyncJob | null;
  }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/diagnose`,
    { cache: "no-store" },
    "load diagnosis",
  );
}

export function stepTutorDiagnosis(
  pathId: string,
  payload: { answers?: string[]; finish?: boolean; restart?: boolean } = {},
) {
  return tutorJson<{ diagnosis: TutorDiagnosis }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/diagnose/step`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "advance diagnosis",
  );
}

export function buildTutorRoadmap(pathId: string, diagId?: string) {
  return tutorJson<{ job: AsyncJob }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/diagnose/build`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(diagId ? { diag_id: diagId } : {}),
    },
    "build DAG roadmap",
  );
}

export function fetchTutorNotes(pathId: string) {
  return tutorJson<{ path_id: string; topic_name: string; notes: TutorNoteEntry[] }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/notes`,
    { cache: "no-store" },
    "load tutor notes",
  );
}

export function generateTutorNote(pathId: string, kpId: string, force = false) {
  return tutorJson<{ path_id: string; kp_id: string; note: TutorNoteContent; updated_at: number }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/notes/${encodeURIComponent(kpId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    },
    "generate node note",
  );
}

export function exportTutorNotesMarkdown(pathId: string) {
  return tutorJson<{ markdown: string; topic_name: string }>(
    `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/tutor/notes/export`,
    { cache: "no-store" },
    "export notes markdown",
  );
}

export function fetchTutorProfile(pathId?: string) {
  const qs = pathId ? `?path_id=${encodeURIComponent(pathId)}` : "";
  return tutorJson<{ entries: LearnerArchiveEntry[]; total: number }>(
    `/api/mastery-paths/tutor/profile${qs}`,
    { cache: "no-store" },
    "load learner archive",
  );
}

export function updateTutorProfileEntry(
  entryId: number,
  patch: { note?: string; disabled?: boolean; resolved?: boolean },
) {
  return tutorJson<{ entry: LearnerArchiveEntry }>(
    `/api/mastery-paths/tutor/profile/${entryId}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
    "update archive entry",
  );
}

export function fetchTutorReviewQueue() {
  return tutorJson<{
    due_items: InterleavedDueItem[];
    due_count: number;
    open_cross: CrossReviewItem | null;
    cross_ready: boolean;
    cross_fallback_ready: boolean;
    mastered_count: number;
  }>("/api/mastery-paths/tutor/reviews/queue", { cache: "no-store" }, "load review queue");
}

export function startSingleTutorReview(pathId: string, kpId: string) {
  return tutorJson<{
    path_id: string;
    path_name: string;
    kp_id: string;
    kp_name: string;
    q: string;
  }>(
    "/api/mastery-paths/tutor/reviews/item/start",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path_id: pathId, kp_id: kpId }),
    },
    "start transfer review",
  );
}

export function submitSingleTutorReview(payload: {
  path_id: string;
  kp_id: string;
  question: string;
  answer: string;
}) {
  return tutorJson<{
    path_id: string;
    kp_id: string;
    kp_name: string;
    score: number;
    passed: boolean;
    feedback: string;
    recall: string;
    evidence: string;
    next_review_at: number;
  }>(
    "/api/mastery-paths/tutor/reviews/item/submit",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    "grade transfer review",
  );
}

export function startCrossReview(allowUnreviewed = true) {
  return tutorJson<CrossReviewItem>(
    "/api/mastery-paths/tutor/reviews/cross",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ allow_unreviewed: allowUnreviewed }),
    },
    "start cross-node review",
  );
}

export function submitCrossReview(crossId: string, answer: string) {
  return tutorJson<CrossReviewItem>(
    `/api/mastery-paths/tutor/reviews/cross/${encodeURIComponent(crossId)}/submit`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer }),
    },
    "submit cross-node review",
  );
}

export function fetchCrossReviewHistory() {
  return tutorJson<{ history: CrossReviewItem[] }>(
    "/api/mastery-paths/tutor/reviews/cross/history",
    { cache: "no-store" },
    "load cross-review history",
  );
}
