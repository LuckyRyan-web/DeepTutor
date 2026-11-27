"""Async notebook / reading outline generation jobs."""

from __future__ import annotations

import json
import threading
import time
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from pathlib import Path

from deeptutor.api.routers import async_jobs as async_jobs_router
from deeptutor.api.routers import mastery_path as mastery_router
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user.models import CurrentUser
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.services.async_jobs import AsyncJobService


def _admin_user() -> CurrentUser:
    return local_admin_user()


@pytest.fixture
def client(tmp_path, monkeypatch):
    jobs_db = tmp_path / "async_jobs.sqlite3"

    def _make_store() -> LearningStore:
        return LearningStore(tmp_path / "learning")

    def _job_service() -> AsyncJobService:
        return AsyncJobService(db_path=jobs_db)

    monkeypatch.setattr(mastery_router, "LearningStore", _make_store)
    monkeypatch.setattr(mastery_router, "get_async_job_service", _job_service)
    monkeypatch.setattr(async_jobs_router, "get_async_job_service", _job_service)
    monkeypatch.setattr(async_jobs_router, "get_current_user", _admin_user)
    app = FastAPI()
    app.include_router(mastery_router.router, prefix="/api/mastery-paths")
    app.include_router(async_jobs_router.router, prefix="/api/jobs")
    with TestClient(app) as http:
        yield http, _job_service


def _poll_job(service: AsyncJobService, job_id: str, timeout: float = 6.0) -> dict:
    deadline = time.time() + timeout
    job = service.get_job(job_id)
    while job is not None and job.get("status") == "running" and time.time() < deadline:
        time.sleep(0.05)
        job = service.get_job(job_id)
    return job or {"status": "missing", "job_id": job_id}


@patch("deeptutor.services.llm.complete", new_callable=AsyncMock)
def test_generate_from_notebook_returns_job_and_replaces_modules(mock_complete, client):
    http, jobs = client
    mock_complete.return_value = json.dumps(
        {
            "modules": [
                {
                    "name": "Module",
                    "knowledge_points": [{"name": "Topic A", "type": "concept"}],
                }
            ]
        }
    )
    resp = http.post(
        "/api/mastery-paths/progress/path_nb/generate-from-notebook",
        json={
            "notebook_id": "nb",
            "records": [{"id": "r1", "type": "note", "title": "Bio", "output": "Plants"}],
        },
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job"]["job_id"]
    job = _poll_job(jobs(), job_id)
    assert job["status"] == "succeeded", job
    assert job["result"]["module_count"] == 1


@patch("deeptutor.services.llm.complete", new_callable=AsyncMock)
def test_generate_from_notebook_cancel_blocks_commit(mock_complete, client, tmp_path):
    http, jobs = client
    outline_ready = threading.Event()
    outline_continue = threading.Event()
    store_factory = mastery_router.LearningStore

    async def slow_complete(*_args, **_kwargs):
        outline_ready.set()
        if not outline_continue.wait(timeout=3):
            raise AssertionError("outline generation was not released")
        return json.dumps(
            {
                "modules": [
                    {
                        "name": "Module",
                        "knowledge_points": [{"name": "Topic A", "type": "concept"}],
                    }
                ]
            }
        )

    mock_complete.side_effect = slow_complete
    resp = http.post(
        "/api/mastery-paths/progress/path_nb_fence/generate-from-notebook",
        json={
            "notebook_id": "nb",
            "records": [{"id": "r1", "type": "note", "title": "Bio", "output": "Plants"}],
        },
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job"]["job_id"]
    assert outline_ready.wait(timeout=3)
    cancel = http.post(f"/api/jobs/{job_id}/cancel")
    assert cancel.status_code == 200, cancel.text
    outline_continue.set()
    job = _poll_job(jobs(), job_id)
    assert job.get("status") == "cancelled", job
    store = store_factory()
    progress = store.load("path_nb_fence")
    assert progress is None or len(progress.modules) == 0