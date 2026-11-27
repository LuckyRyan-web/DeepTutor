/**
 * Workspace-scoped async job REST helpers (Mastery outline, tutor roadmap, …).
 */

import { apiFetch, apiUrl } from "./api";
import { scopedUrl } from "./workspace-scope";

export type AsyncJobStatus =
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface AsyncJob {
  job_id: string;
  scope_key: string;
  kind: string;
  status: AsyncJobStatus;
  stage: string;
  progress_meta: Record<string, unknown>;
  result: unknown;
  error: string;
  owner_user_id: string;
  created_at: number;
  updated_at: number;
  finished_at: number | null;
}

async function jobsJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await apiFetch(apiUrl(scopedUrl(path)), {
    cache: "no-store",
    ...init,
  });
  if (!res.ok) {
    let detail = "";
    try {
      const payload = (await res.json()) as { detail?: string };
      detail = payload.detail ? `: ${payload.detail}` : "";
    } catch {
      // non-JSON body
    }
    throw new Error(`Async job request failed (${res.status})${detail}`);
  }
  return res.json() as Promise<T>;
}

export function listAsyncJobs(options: {
  scopeKey?: string;
  scopePrefix?: string;
  status?: AsyncJobStatus;
  limit?: number;
} = {}) {
  const params = new URLSearchParams();
  if (options.scopeKey) params.set("scope_key", options.scopeKey);
  if (options.scopePrefix) params.set("scope_prefix", options.scopePrefix);
  if (options.status) params.set("status", options.status);
  if (options.limit != null) params.set("limit", String(options.limit));
  const qs = params.toString();
  return jobsJson<{ jobs: AsyncJob[] }>(
    `/api/jobs${qs ? `?${qs}` : ""}`,
  ).then((data) => data.jobs ?? []);
}

export function fetchActiveJob(scopeKey: string) {
  return jobsJson<{ job: AsyncJob | null }>(
    `/api/jobs/active?scope_key=${encodeURIComponent(scopeKey)}`,
  ).then((data) => data.job ?? null);
}

export function fetchJob(jobId: string) {
  return jobsJson<{ job: AsyncJob }>(
    `/api/jobs/${encodeURIComponent(jobId)}`,
  ).then((data) => data.job);
}

export function cancelAsyncJob(jobId: string) {
  return jobsJson<{ job: AsyncJob }>(
    `/api/jobs/${encodeURIComponent(jobId)}/cancel`,
    { method: "POST" },
  ).then((data) => data.job);
}

export async function waitForAsyncJob(
  jobId: string,
  options: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<AsyncJob> {
  const intervalMs = options.intervalMs ?? 1500;
  const timeoutMs = options.timeoutMs ?? 120_000;
  const deadline = Date.now() + timeoutMs;
  let job = await fetchJob(jobId);
  while (job.status === "running" && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
    job = await fetchJob(jobId);
  }
  return job;
}