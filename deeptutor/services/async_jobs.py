"""Workspace-scoped durable async jobs for long-running LLM work."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
import json
import logging
import sqlite3
import threading
import time
from typing import Any
import uuid

from pathlib import Path

from deeptutor.multi_user.context import get_current_user

logger = logging.getLogger(__name__)

JobRunner = Callable[[str], Awaitable[Any]]
OnCancel = Callable[[str], Awaitable[None] | None]

_STATUSES = frozenset({"running", "succeeded", "failed", "cancelled", "interrupted"})
_REGISTRY_LOCK = threading.Lock()
_ACTIVE: dict[tuple[str, str], "_ActiveJob"] = {}


class AsyncJobError(RuntimeError):
    """Raised when a job cannot be started or resolved."""


class AsyncJobConflictError(AsyncJobError):
    """Raised when a payload-bearing request hits an already-running scope job."""


def _escape_like_prefix(prefix: str) -> str:
    """Escape ``%``, ``_``, and ``\\`` for SQL ``LIKE ... ESCAPE '\\'``."""
    return (
        str(prefix or "")
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


@contextlib.contextmanager
def _connect(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
    finally:
        conn.close()


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS async_jobs (
            job_id TEXT PRIMARY KEY,
            scope_key TEXT NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT '',
            progress_meta_json TEXT NOT NULL DEFAULT '{}',
            result_json TEXT,
            error TEXT NOT NULL DEFAULT '',
            owner_user_id TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            finished_at REAL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_async_jobs_active_scope
            ON async_jobs(scope_key) WHERE status = 'running';
        """
    )


def _row_to_job(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result_raw = row["result_json"]
    result: Any = None
    if result_raw is not None and str(result_raw).strip():
        try:
            result = json.loads(result_raw)
        except json.JSONDecodeError:
            result = result_raw
    progress_meta: dict[str, Any] = {}
    try:
        parsed = json.loads(row["progress_meta_json"] or "{}")
        if isinstance(parsed, dict):
            progress_meta = parsed
    except json.JSONDecodeError:
        progress_meta = {}
    finished = row["finished_at"]
    return {
        "job_id": str(row["job_id"]),
        "scope_key": str(row["scope_key"]),
        "kind": str(row["kind"]),
        "status": str(row["status"]),
        "stage": str(row["stage"] or ""),
        "progress_meta": progress_meta,
        "result": result,
        "error": str(row["error"] or ""),
        "owner_user_id": str(row["owner_user_id"] or ""),
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
        "finished_at": float(finished) if finished is not None else None,
    }


def _encode_result(result: Any) -> str | None:
    if result is None:
        return None
    return json.dumps(result, ensure_ascii=False)


class _ActiveJob:
    __slots__ = ("task", "on_cancel")

    def __init__(self, task: asyncio.Task[Any], on_cancel: OnCancel | None) -> None:
        self.task = task
        self.on_cancel = on_cancel


class AsyncJobService:
    """Durable job ledger plus process-local task handles."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path_override = Path(db_path).resolve() if db_path is not None else None

    @property
    def db_path(self) -> Path:
        if self._db_path_override is not None:
            return self._db_path_override
        from deeptutor.services.path_service import get_path_service

        return get_path_service().get_workspace_dir() / "async_jobs.sqlite3"

    def _registry_key(self, job_id: str) -> tuple[str, str]:
        return (str(self.db_path.resolve()), job_id)

    def _task_alive(self, job_id: str) -> bool:
        key = self._registry_key(job_id)
        with _REGISTRY_LOCK:
            active = _ACTIVE.get(key)
        if active is None:
            return False
        return not active.task.done()

    def _reconcile_row(self, row: sqlite3.Row) -> sqlite3.Row:
        job_id = str(row["job_id"])
        if str(row["status"]) != "running" or self._task_alive(job_id):
            return row
        now = time.time()
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                current = conn.execute(
                    "SELECT * FROM async_jobs WHERE job_id = ?", (job_id,)
                ).fetchone()
                if current is None or str(current["status"]) != "running":
                    return current or row
                if self._task_alive(job_id):
                    return current
                conn.execute(
                    """
                    UPDATE async_jobs
                    SET status = 'interrupted',
                        error = 'Interrupted by server restart',
                        finished_at = ?,
                        updated_at = ?
                    WHERE job_id = ? AND status = 'running'
                    """,
                    (now, now, job_id),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM async_jobs WHERE job_id = ?", (job_id,)).fetchone()
                return row or current
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _fetch_job(self, conn: sqlite3.Connection, job_id: str) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM async_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        row = self._reconcile_row(row)
        return _row_to_job(row)

    def start_job(
        self,
        scope_key: str,
        kind: str,
        runner: JobRunner,
        *,
        stage: str = "",
        owner_user_id: str = "",
        on_cancel: OnCancel | None = None,
        conflict_if_running: bool = False,
        progress_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        scope_key = str(scope_key or "").strip()
        kind = str(kind or "").strip()
        if not scope_key or not kind:
            raise AsyncJobError("scope_key and kind are required")
        if not owner_user_id:
            owner_user_id = get_current_user().id

        meta_json = json.dumps(progress_meta or {}, ensure_ascii=False)

        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM async_jobs WHERE scope_key = ? AND status = 'running'",
                    (scope_key,),
                ).fetchone()
                if row is not None:
                    job_id = str(row["job_id"])
                    if self._task_alive(job_id):
                        if conflict_if_running:
                            conn.execute("ROLLBACK")
                            raise AsyncJobConflictError(
                                f"Active job already exists for scope {scope_key!r}"
                            )
                        conn.commit()
                        job = self._fetch_job(conn, job_id)
                        if job is not None:
                            return job
                    now = time.time()
                    conn.execute(
                        """
                        UPDATE async_jobs
                        SET status = 'interrupted',
                            error = 'Interrupted by server restart',
                            finished_at = ?,
                            updated_at = ?
                        WHERE job_id = ? AND status = 'running'
                        """,
                        (now, now, job_id),
                    )

                now = time.time()
                job_id = f"job_{uuid.uuid4().hex}"
                conn.execute(
                    """
                    INSERT INTO async_jobs (
                        job_id, scope_key, kind, status, stage,
                        progress_meta_json, result_json, error,
                        owner_user_id, created_at, updated_at, finished_at
                    ) VALUES (?, ?, ?, 'running', ?, ?, NULL, '', ?, ?, ?, NULL)
                    """,
                    (job_id, scope_key, kind, stage, meta_json, owner_user_id, now, now),
                )
                conn.commit()
            except AsyncJobConflictError:
                raise
            except sqlite3.IntegrityError as exc:
                conn.execute("ROLLBACK")
                row = conn.execute(
                    "SELECT * FROM async_jobs WHERE scope_key = ? AND status = 'running'",
                    (scope_key,),
                ).fetchone()
                if row is not None and self._task_alive(str(row["job_id"])):
                    if conflict_if_running:
                        raise AsyncJobConflictError(
                            f"Active job already exists for scope {scope_key!r}"
                        ) from exc
                    job = _row_to_job(self._reconcile_row(row))
                    if job is not None:
                        return job
                raise AsyncJobError(
                    f"Active job already exists for scope {scope_key!r}"
                ) from exc
            except Exception:
                conn.execute("ROLLBACK")
                raise

        service = self

        async def _wrapped() -> Any:
            try:
                result = await runner(job_id)
                service.complete_job(job_id, result=result)
                return result
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                service.fail_job(job_id, str(exc))
                raise

        task = asyncio.create_task(_wrapped())

        def _done(_done_task: asyncio.Task[Any]) -> None:
            key = service._registry_key(job_id)
            with _REGISTRY_LOCK:
                _ACTIVE.pop(key, None)

        task.add_done_callback(_done)
        with _REGISTRY_LOCK:
            _ACTIVE[self._registry_key(job_id)] = _ActiveJob(task, on_cancel)

        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            job = self._fetch_job(conn, job_id)
        if job is None:
            raise AsyncJobError(f"Job {job_id!r} was not persisted")
        return job

    def update_stage(
        self,
        job_id: str,
        stage: str,
        progress_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            if progress_meta is None:
                conn.execute(
                    """
                    UPDATE async_jobs
                    SET stage = ?, updated_at = ?
                    WHERE job_id = ? AND status = 'running'
                    """,
                    (stage, now, job_id),
                )
            else:
                meta_json = json.dumps(progress_meta, ensure_ascii=False)
                conn.execute(
                    """
                    UPDATE async_jobs
                    SET stage = ?, progress_meta_json = ?, updated_at = ?
                    WHERE job_id = ? AND status = 'running'
                    """,
                    (stage, meta_json, now, job_id),
                )
            conn.commit()
            return self._fetch_job(conn, job_id)

    def complete_job(self, job_id: str, result: Any = None) -> dict[str, Any] | None:
        now = time.time()
        encoded = _encode_result(result)
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            conn.execute(
                """
                UPDATE async_jobs
                SET status = 'succeeded',
                    result_json = ?,
                    error = '',
                    finished_at = ?,
                    updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """,
                (encoded, now, now, job_id),
            )
            conn.commit()
            return self._fetch_job(conn, job_id)

    def fail_job(self, job_id: str, error: str) -> dict[str, Any] | None:
        now = time.time()
        message = str(error or "Job failed")[:4000]
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            conn.execute(
                """
                UPDATE async_jobs
                SET status = 'failed',
                    error = ?,
                    finished_at = ?,
                    updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """,
                (message, now, now, job_id),
            )
            conn.commit()
            return self._fetch_job(conn, job_id)

    async def cancel_job(
        self,
        job_id: str,
        *,
        requester_user_id: str = "",
        is_admin: bool = False,
    ) -> dict[str, Any] | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if not self._can_access(job, requester_user_id=requester_user_id, is_admin=is_admin):
            raise PermissionError("Not allowed to cancel this job")

        key = self._registry_key(job_id)
        with _REGISTRY_LOCK:
            active = _ACTIVE.get(key)
        if active is not None and active.on_cancel is not None:
            maybe = active.on_cancel(job_id)
            if asyncio.iscoroutine(maybe):
                await maybe

        now = time.time()
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            conn.execute(
                """
                UPDATE async_jobs
                SET status = 'cancelled',
                    finished_at = ?,
                    updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """,
                (now, now, job_id),
            )
            conn.commit()

        if active is not None and not active.task.done():
            active.task.cancel()

        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            return self._fetch_job(conn, job_id)

    def get_active_job(self, scope_key: str) -> dict[str, Any] | None:
        scope_key = str(scope_key or "").strip()
        if not scope_key:
            return None
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            row = conn.execute(
                "SELECT * FROM async_jobs WHERE scope_key = ? AND status = 'running' ORDER BY created_at DESC LIMIT 1",
                (scope_key,),
            ).fetchone()
            if row is None:
                return None
            job = self._fetch_job(conn, str(row["job_id"]))
            if job is None or job.get("status") != "running":
                return None
            return job

    def list_jobs(
        self,
        *,
        scope_key: str | None = None,
        scope_prefix: str | None = None,
        status: str | None = None,
        limit: int = 20,
        owner_user_id: str | None = None,
        is_admin: bool = False,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        clauses: list[str] = []
        params: list[Any] = []
        if scope_key and scope_prefix:
            raise ValueError("scope_key and scope_prefix are mutually exclusive")
        if scope_key:
            clauses.append("scope_key = ?")
            params.append(scope_key)
        elif scope_prefix:
            escaped = _escape_like_prefix(scope_prefix)
            clauses.append(r"scope_key LIKE ? ESCAPE '\'")
            params.append(f"{escaped}%")
        if status:
            if status not in _STATUSES:
                raise ValueError(f"Unknown job status: {status!r}")
            clauses.append("status = ?")
            params.append(status)
        if not is_admin and owner_user_id is not None:
            clauses.append("(owner_user_id = '' OR owner_user_id = ?)")
            params.append(owner_user_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM async_jobs {where} ORDER BY created_at DESC LIMIT ?"
        )
        params.append(limit)
        with _connect(self.db_path) as conn:
            _ensure_schema(conn)
            rows = conn.execute(sql, params).fetchall()
        jobs: list[dict[str, Any]] = []
        for row in rows:
            reconciled = self._reconcile_row(row)
            job = _row_to_job(reconciled)
            if job is not None:
                jobs.append(job)
        return jobs

    @staticmethod
    def _can_access(
        job: dict[str, Any],
        *,
        requester_user_id: str,
        is_admin: bool,
    ) -> bool:
        if is_admin:
            return True
        owner = str(job.get("owner_user_id") or "")
        if not owner:
            return True
        return owner == requester_user_id


def get_async_job_service(db_path: Path | None = None) -> AsyncJobService:
    return AsyncJobService(db_path=db_path)


__all__ = [
    "AsyncJobConflictError",
    "AsyncJobError",
    "AsyncJobService",
    "get_async_job_service",
]