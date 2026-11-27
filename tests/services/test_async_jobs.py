"""Async job service persistence, dedup, cancellation, and auth."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers.async_jobs import router as async_jobs_router
from deeptutor.multi_user.context import set_current_user
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.services.async_jobs import AsyncJobService


def _user(user_id: str, *, admin: bool = False) -> CurrentUser:
    scope = UserScope(kind="user", user_id=user_id, root=Path("/tmp"))
    return CurrentUser(
        id=user_id,
        username=user_id,
        role="admin" if admin else "user",
        scope=scope,
    )


@pytest.fixture
def job_db_a(tmp_path):
    return tmp_path / "a" / "async_jobs.sqlite3"


@pytest.fixture
def job_db_b(tmp_path):
    return tmp_path / "b" / "async_jobs.sqlite3"


@pytest.mark.asyncio
async def test_workspace_isolation(job_db_a, job_db_b):
    service_a = AsyncJobService(db_path=job_db_a)
    service_b = AsyncJobService(db_path=job_db_b)
    scope = "demo:scope"

    async def runner(_job_id: str) -> dict[str, str]:
        await asyncio.sleep(0.05)
        return {"ok": True}

    token = set_current_user(_user("alice"))
    try:
        job_a = service_a.start_job(scope, "kind", runner, owner_user_id="alice")
        job_b = service_b.start_job(scope, "kind", runner, owner_user_id="alice")
    finally:
        from deeptutor.multi_user.context import reset_current_user

        reset_current_user(token)

    assert job_a["job_id"] != job_b["job_id"]
    assert service_a.get_active_job(scope) is not None
    assert service_b.get_active_job(scope) is not None
    await asyncio.sleep(0.08)
    finished_a = service_a.get_job(job_a["job_id"])
    finished_b = service_b.get_job(job_b["job_id"])
    assert finished_a is not None and finished_a["status"] == "succeeded"
    assert finished_b is not None and finished_b["status"] == "succeeded"


@pytest.mark.asyncio
async def test_running_scope_dedup_returns_same_job(job_db_a):
    service = AsyncJobService(db_path=job_db_a)
    started = asyncio.Event()

    async def runner(_job_id: str) -> str:
        started.set()
        await asyncio.sleep(0.2)
        return "done"

    token = set_current_user(_user("alice"))
    try:
        first = service.start_job("scope:1", "kind", runner, owner_user_id="alice")
        await started.wait()
        second = service.start_job("scope:1", "kind", runner, owner_user_id="alice")
    finally:
        from deeptutor.multi_user.context import reset_current_user

        reset_current_user(token)

    assert first["job_id"] == second["job_id"]
    await asyncio.sleep(0.25)


@pytest.mark.asyncio
async def test_late_complete_wins_over_cancel(job_db_a):
    service = AsyncJobService(db_path=job_db_a)
    gate = asyncio.Event()

    async def runner(_job_id: str) -> dict[str, str]:
        await gate.wait()
        return {"committed": True}

    token = set_current_user(_user("alice"))
    try:
        job = service.start_job("scope:late", "kind", runner, owner_user_id="alice")
    finally:
        from deeptutor.multi_user.context import reset_current_user

        reset_current_user(token)

    await service.cancel_job(job["job_id"], requester_user_id="alice")
    gate.set()
    await asyncio.sleep(0.05)
    service.complete_job(job["job_id"], result={"committed": True})
    final = service.get_job(job["job_id"])
    assert final is not None
    assert final["status"] == "succeeded"
    assert final["result"] == {"committed": True}


def test_restart_reconciles_orphan_running_row(job_db_a):
    service = AsyncJobService(db_path=job_db_a)
    import sqlite3
    import time

    job_db_a.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(job_db_a) as conn:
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
            """
        )
        now = time.time()
        conn.execute(
            """
            INSERT INTO async_jobs (
                job_id, scope_key, kind, status, owner_user_id, created_at, updated_at
            ) VALUES ('job_orphan', 'scope:orphan', 'kind', 'running', 'alice', ?, ?)
            """,
            (now, now),
        )
        conn.commit()

    job = service.get_job("job_orphan")
    assert job is not None
    assert job["status"] == "interrupted"
    assert "restart" in job["error"].lower()
    assert service.get_active_job("scope:orphan") is None


def test_cancel_auth_and_list_filtering(job_db_a, monkeypatch):
    service = AsyncJobService(db_path=job_db_a)
    import time

    now = time.time()
    import sqlite3

    job_db_a.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(job_db_a) as conn:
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
            """
        )
        conn.execute(
            """
            INSERT INTO async_jobs (
                job_id, scope_key, kind, status, owner_user_id, created_at, updated_at, finished_at
            ) VALUES
                ('job_alice', 'a', 'k', 'succeeded', 'alice', ?, ?, ?),
                ('job_bob', 'b', 'k', 'succeeded', 'bob', ?, ?, ?)
            """,
            (now, now, now, now, now, now),
        )
        conn.commit()

    alice_jobs = service.list_jobs(owner_user_id="alice", is_admin=False)
    assert {row["job_id"] for row in alice_jobs} == {"job_alice"}

    with pytest.raises(PermissionError):
        asyncio.run(service.cancel_job("job_bob", requester_user_id="alice", is_admin=False))

    app = FastAPI()
    app.include_router(async_jobs_router, prefix="/api/jobs")

    monkeypatch.setattr("deeptutor.api.routers.async_jobs.get_async_job_service", lambda: service)
    monkeypatch.setattr("deeptutor.api.routers.async_jobs.get_current_user", lambda: _user("alice"))

    with TestClient(app) as client:
        listed = client.get("/api/jobs")
        assert listed.status_code == 200
        assert {row["job_id"] for row in listed.json()["jobs"]} == {"job_alice"}

        forbidden = client.get("/api/jobs/job_bob")
        assert forbidden.status_code == 403

        one = client.get("/api/jobs/job_alice")
        assert one.status_code == 200
        assert one.json()["job"]["job_id"] == "job_alice"
        assert one.json()["job"]["status"] == "succeeded"

        active = client.get("/api/jobs/active", params={"scope_key": "missing"})
        assert active.status_code == 200
        assert active.json()["job"] is None


@pytest.mark.asyncio
async def test_jobs_rest_cancel_running_job(job_db_a, monkeypatch):
    service = AsyncJobService(db_path=job_db_a)
    gate = asyncio.Event()

    async def runner(_job_id: str) -> dict[str, bool]:
        await gate.wait()
        return {"ok": True}

    token = set_current_user(_user("alice"))
    try:
        job = service.start_job("scope:rest", "kind", runner, owner_user_id="alice")
    finally:
        from deeptutor.multi_user.context import reset_current_user

        reset_current_user(token)

    app = FastAPI()
    app.include_router(async_jobs_router, prefix="/api/jobs")
    monkeypatch.setattr("deeptutor.api.routers.async_jobs.get_async_job_service", lambda: service)
    monkeypatch.setattr("deeptutor.api.routers.async_jobs.get_current_user", lambda: _user("alice"))

    with TestClient(app) as client:
        cancel = client.post(f"/api/jobs/{job['job_id']}/cancel")
        assert cancel.status_code == 200, cancel.text
        assert cancel.json()["job"]["status"] == "cancelled"
        gate.set()
    final = service.get_job(job["job_id"])
    assert final is not None
    assert final["status"] == "cancelled"