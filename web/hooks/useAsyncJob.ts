"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  cancelAsyncJob,
  fetchActiveJob,
  fetchJob,
  type AsyncJob,
} from "@/lib/async-jobs-api";

const POLL_MS = 1500;

const TERMINAL_STATUSES = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "interrupted",
]);

export interface UseAsyncJobOptions {
  onSucceeded?: (job: AsyncJob) => void;
  onFailed?: (job: AsyncJob) => void;
  onCancelled?: (job: AsyncJob) => void;
}

export function useAsyncJob(
  scopeKey: string | null | undefined,
  options?: UseAsyncJobOptions,
) {
  const [job, setJob] = useState<AsyncJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const callbackKeyRef = useRef<string | null>(null);
  const optionsRef = useRef(options);
  optionsRef.current = options;

  const isRunning = job?.status === "running";

  const attachJob = useCallback((next: AsyncJob) => {
    setJob(next);
    setError(null);
    callbackKeyRef.current = null;
  }, []);

  const clearError = useCallback(() => setError(null), []);

  const reset = useCallback(() => {
    setJob(null);
    setError(null);
    callbackKeyRef.current = null;
    setElapsedSec(0);
  }, []);

  const cancel = useCallback(async () => {
    if (!job?.job_id) return;
    setIsCancelling(true);
    setError(null);
    try {
      const updated = await cancelAsyncJob(job.job_id);
      setJob(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to cancel task");
    } finally {
      setIsCancelling(false);
    }
  }, [job?.job_id]);

  useEffect(() => {
    if (!scopeKey) return undefined;
    let disposed = false;
    void fetchActiveJob(scopeKey)
      .then((active) => {
        if (!disposed && active) attachJob(active);
      })
      .catch((err) => {
        if (!disposed) {
          setError(err instanceof Error ? err.message : "Failed to load active job");
        }
      });
    return () => {
      disposed = true;
    };
  }, [attachJob, scopeKey]);

  useEffect(() => {
    if (!job?.job_id || job.status !== "running") return undefined;
    let disposed = false;
    const poll = () => {
      void fetchJob(job.job_id)
        .then((next) => {
          if (!disposed) setJob(next);
        })
        .catch((err) => {
          if (!disposed) {
            setError(err instanceof Error ? err.message : "Failed to refresh job");
          }
        });
    };
    const id = window.setInterval(poll, POLL_MS);
    return () => {
      disposed = true;
      window.clearInterval(id);
    };
  }, [job?.job_id, job?.status]);

  useEffect(() => {
    if (!job) return;
    const key = `${job.job_id}:${job.status}`;
    if (!TERMINAL_STATUSES.has(job.status)) return;
    if (callbackKeyRef.current === key) return;
    callbackKeyRef.current = key;
    if (job.status === "succeeded") {
      optionsRef.current?.onSucceeded?.(job);
    } else if (job.status === "cancelled") {
      optionsRef.current?.onCancelled?.(job);
    } else {
      optionsRef.current?.onFailed?.(job);
    }
  }, [job]);

  useEffect(() => {
    if (!job) {
      setElapsedSec(0);
      return undefined;
    }
    if (job.status !== "running") {
      const end = job.finished_at ?? job.updated_at;
      setElapsedSec(Math.max(0, Math.floor(end - job.created_at)));
      return undefined;
    }
    const tick = () =>
      setElapsedSec(Math.max(0, Math.floor(Date.now() / 1000 - job.created_at)));
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [job]);

  return {
    job,
    isRunning,
    isCancelling,
    elapsedSec,
    error,
    attachJob,
    cancel,
    clearError,
    reset,
  };
}