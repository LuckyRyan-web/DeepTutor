"""Phase 2A Tutor async job fences, dedup, and idempotency."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import async_jobs as async_jobs_router
from deeptutor.api.routers import mastery_path as mastery_router
from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    TopicMetadata,
    TopicSource,
    TopicSourceKind,
    TutorNodeState,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.services.async_jobs import AsyncJobService

_MOCK_CFG = SimpleNamespace(model="mock-model", provider_name="mock-provider")
_MOCK_LLM = (_MOCK_CFG, "mock-provider")


def _poll_job(service: AsyncJobService, job_id: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    job = service.get_job(job_id)
    while job is not None and job.get("status") == "running" and time.time() < deadline:
        time.sleep(0.05)
        job = service.get_job(job_id)
    return job or {"status": "missing", "job_id": job_id}


def _seed_socratic_topic(
    store: LearningStore,
    path_id: str = "tutor_async",
    *,
    with_excerpt: bool = False,
) -> str:
    kp = KnowledgePoint(id="kp1", name="缓存机制", type=KnowledgeType.CONCEPT, module_id="m1")
    mod = LearningModule(id="m1", name="模块", order=0, knowledge_points=[kp])
    sources: list[TopicSource] = []
    if with_excerpt:
        sources.append(
            TopicSource(
                id="src1",
                kind=TopicSourceKind.FILE,
                label="RFC",
                excerpt="no-store 禁止存储任何响应副本。",
            )
        )
    LearningService(store).create_topic(
        path_id,
        name="HTTP 缓存",
        modules=[mod],
        metadata=TopicMetadata(path_id=path_id, pedagogy_mode="socratic_tutor"),
        sources=sources,
        pedagogy_mode="socratic_tutor",
    )
    return "kp1"


def _seed_two_kp_topic(store: LearningStore, path_id: str = "tutor_cross") -> tuple[str, str]:
    kp1 = KnowledgePoint(id="kp1", name="强缓存", type=KnowledgeType.CONCEPT, module_id="m1")
    kp2 = KnowledgePoint(id="kp2", name="协商缓存", type=KnowledgeType.CONCEPT, module_id="m1", prerequisite_ids=["kp1"])
    mod = LearningModule(id="m1", name="模块", order=0, knowledge_points=[kp1, kp2])
    LearningService(store).create_topic(
        path_id,
        name="HTTP 缓存",
        modules=[mod],
        metadata=TopicMetadata(path_id=path_id, pedagogy_mode="socratic_tutor"),
        sources=[],
        pedagogy_mode="socratic_tutor",
    )
    return "kp1", "kp2"


def _mark_mastered(store: LearningStore, path_id: str, kp_id: str) -> None:
    def _mut(tx: Any) -> None:
        tx.progress.tutor_nodes[kp_id] = TutorNodeState(passed=True, attempts=1, latest_score=90)
        tx.touch()

    store.mutate(path_id, _mut)


def _patch_tutor_llm(monkeypatch: pytest.MonkeyPatch, complete: Callable[..., Any]) -> None:
    for mod in (
        "tutor_llm",
        "tutor_diagnose",
        "tutor_exam",
        "tutor_verify",
        "tutor_notes",
        "tutor_cross_review",
    ):
        monkeypatch.setattr(f"deeptutor.learning.{mod}.resolve_tutor_llm", lambda *a, **k: _MOCK_LLM)
        monkeypatch.setattr(f"deeptutor.learning.{mod}.complete_tutor_json", complete)


@pytest.fixture
def tutor_env(tmp_path, monkeypatch):
    learning_root = tmp_path / "learning"
    jobs_db = tmp_path / "async_jobs.sqlite3"
    admin = local_admin_user()

    def _make_store() -> LearningStore:
        return LearningStore(learning_root)

    def _job_service() -> AsyncJobService:
        return AsyncJobService(db_path=jobs_db)

    monkeypatch.setattr(mastery_router, "LearningStore", _make_store)
    monkeypatch.setattr(mastery_router, "get_async_job_service", _job_service)
    monkeypatch.setattr(mastery_router, "get_current_user", lambda: admin)
    monkeypatch.setattr(async_jobs_router, "get_async_job_service", _job_service)
    monkeypatch.setattr(async_jobs_router, "get_current_user", lambda: admin)

    app = FastAPI()
    app.include_router(mastery_router.router, prefix="/api/mastery-paths")
    app.include_router(async_jobs_router.router, prefix="/api/jobs")

    with TestClient(app) as client:
        yield {
            "client": client,
            "jobs": _job_service,
            "store": _make_store,
        }


def _default_complete(
    gate: threading.Event | None = None,
    release: threading.Event | None = None,
) -> Callable[..., Any]:
    async def _complete(config, *, system, user_content, **kwargs):
        if gate is not None:
            gate.set()
        if release is not None:
            deadline = time.monotonic() + 5.0
            while not release.is_set():
                if time.monotonic() > deadline:
                    raise AssertionError("mock LLM release gate timed out")
                await asyncio.sleep(0.01)

        if "入学摸底" in system:
            return {
                "done": False,
                "ask": [{"dim": "缓存", "q": "Q?", "options": ["A", "B", "不太清楚"]}],
            }
        if "独立考官，负责判分" in system:
            return {
                "dims": {"accuracy": 90, "depth": 85, "transfer": 84, "discrimination": 82},
                "gaps": [],
                "strengths": ["ok"],
                "evidence": "graded ok",
            }
        if "独立考官" in system:
            return {
                "questions": [
                    {"type": "复述", "q": "Q1"},
                    {"type": "迁移", "q": "Q2"},
                    {"type": "辨析", "q": "Q3"},
                ]
            }
        if "事实核查" in system:
            return {
                "claims": [
                    {"text": "claim", "verdict": "supported", "quote": "no-store", "fix": ""},
                ]
            }
        if "专属笔记" in system:
            return {
                "headline": "笔记标题",
                "points": [{"t": "点", "d": "描述"}],
                "diagram": "",
                "misconception": {},
                "boundary": [],
                "recall": " recall?",
            }
        if "遗忘曲线复习点" in system:
            return {"q": "复习题?"}
        if "判一道复习题" in system:
            return {"score": 86, "feedback": "好", "recall": "r", "evidence": "e"}
        if "综合题" in system and "两个机制分开打" not in system:
            return {"q": "cross Q?", "bridge": "hint"}
        if "判一道跨节点综合题" in system:
            return {
                "scores": {"a": 92, "b": 88},
                "bridged": True,
                "feedback": "ok",
                "recall": "r",
            }
        raise AssertionError(f"Unexpected tutor prompt: {system[:120]}")

    return _complete


def test_diagnose_step_cancel_preserves_pending_ask(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "diag_fence"
    _seed_socratic_topic(store, path_id)
    pending = [
        {"dim": "缓存头", "q": "max-age 作用?", "options": ["本地", "回源", "不太清楚"]},
    ]
    store.save_tutor_diagnosis(
        path_id,
        diag_id="diag_1",
        status="diagnosing",
        rounds=[],
        pending_ask=pending,
        profile={},
    )

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    jobs = tutor_env["jobs"]
    resp = client.post(
        f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step",
        json={"answers": ["本地", "不太清楚"]},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job"]["job_id"]
    assert gate.wait(timeout=3)
    cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancel.status_code == 200, cancel.text
    release.set()
    job = _poll_job(jobs(), job_id)
    assert job["status"] == "cancelled", job

    diag = store.get_latest_tutor_diagnosis(path_id)
    assert diag is not None
    assert diag["pending_ask"] == pending


def test_diagnose_step_concurrent_returns_409(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "diag_409"
    _seed_socratic_topic(store, path_id)

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    first = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step", json={})
    assert first.status_code == 202, first.text
    assert gate.wait(timeout=3)
    second = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step", json={})
    assert second.status_code == 409, second.text
  # release first job
    release.set()
    _poll_job(tutor_env["jobs"](), first.json()["job"]["job_id"])


def test_exam_create_dedupes_resolved_kp_scope(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "exam_dedup"
    kp_id = _seed_socratic_topic(store, path_id)

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    a = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/exam", json={})
    assert a.status_code == 202, a.text
    assert gate.wait(timeout=3)
    b = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/exam", json={"kp_id": kp_id})
    assert b.status_code == 202, b.text
    assert a.json()["job"]["job_id"] == b.json()["job"]["job_id"]
    release.set()
    _poll_job(tutor_env["jobs"](), a.json()["job"]["job_id"])


def test_exam_create_cancel_blocks_open_exam_persistence(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "exam_cancel"
    kp_id = _seed_socratic_topic(store, path_id)

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    resp = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/exam", json={})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job"]["job_id"]
    assert gate.wait(timeout=3)
    cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancel.status_code == 200, cancel.text
    release.set()
    job = _poll_job(tutor_env["jobs"](), job_id)
    assert job["status"] == "cancelled", job
    assert store.get_open_tutor_exam(path_id, kp_id) is None


def test_exam_grade_concurrent_returns_409(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "grade_409"
    kp_id = _seed_socratic_topic(store, path_id)
    exam = store.create_tutor_exam(
        path_id,
        kp_id,
        [
            {"type": "复述", "q": "Q1"},
            {"type": "迁移", "q": "Q2"},
            {"type": "辨析", "q": "Q3"},
        ],
    )
    exam_id = exam["exam_id"]

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    url = f"/api/mastery-paths/topics/{path_id}/tutor/exam/{exam_id}/grade"
    first = client.post(url, json={"answers": ["a1", "a2", "a3"]})
    assert first.status_code == 202, first.text
    assert gate.wait(timeout=3)
    second = client.post(url, json={"answers": ["b1", "b2", "b3"]})
    assert second.status_code == 409, second.text
    release.set()
    _poll_job(tutor_env["jobs"](), first.json()["job"]["job_id"])


def test_exam_grade_cancel_blocks_progress_and_exam_writes(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "grade_cancel"
    kp_id = _seed_socratic_topic(store, path_id)
    exam = store.create_tutor_exam(
        path_id,
        kp_id,
        [
            {"type": "复述", "q": "Q1"},
            {"type": "迁移", "q": "Q2"},
            {"type": "辨析", "q": "Q3"},
        ],
    )
    exam_id = exam["exam_id"]
    before_ev = len(store.load(path_id).learning_evidence)

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    resp = client.post(
        f"/api/mastery-paths/topics/{path_id}/tutor/exam/{exam_id}/grade",
        json={"answers": ["a1", "a2", "a3"]},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job"]["job_id"]
    assert gate.wait(timeout=3)
    cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancel.status_code == 200, cancel.text
    release.set()
    job = _poll_job(tutor_env["jobs"](), job_id)
    assert job["status"] == "cancelled", job

    graded = store.get_tutor_exam(exam_id)
    assert graded is not None
    assert graded["status"] == "open"
    progress = store.load(path_id)
    assert progress is not None
    assert len(progress.learning_evidence) == before_ev
    assert not any(ev.evidence_id == f"ev_{exam_id}" for ev in progress.learning_evidence)


def test_exam_grade_happy_path_commits_evidence_and_exam(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "grade_ok"
    kp_id = _seed_socratic_topic(store, path_id)
    exam = store.create_tutor_exam(
        path_id,
        kp_id,
        [
            {"type": "复述", "q": "Q1"},
            {"type": "迁移", "q": "Q2"},
            {"type": "辨析", "q": "Q3"},
        ],
    )
    exam_id = exam["exam_id"]

    _patch_tutor_llm(monkeypatch, _default_complete())

    client = tutor_env["client"]
    resp = client.post(
        f"/api/mastery-paths/topics/{path_id}/tutor/exam/{exam_id}/grade",
        json={"answers": ["a1", "a2", "a3"]},
    )
    assert resp.status_code == 202, resp.text
    job = _poll_job(tutor_env["jobs"](), resp.json()["job"]["job_id"])
    assert job["status"] == "succeeded", job

    progress = store.load(path_id)
    assert progress is not None
    assert any(ev.evidence_id == f"ev_{exam_id}" for ev in progress.learning_evidence)
    graded = store.get_tutor_exam(exam_id)
    assert graded is not None
    assert graded["status"] == "graded"
    assert graded["score"] is not None


def test_verify_note_review_routes_and_running_list(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "routes_bundle"
    kp_id = _seed_socratic_topic(store, path_id, with_excerpt=True)
    _mark_mastered(store, path_id, kp_id)

    gate = threading.Event()
    release = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate, release=release))

    client = tutor_env["client"]
    jobs = tutor_env["jobs"]

    verify = client.post(
        f"/api/mastery-paths/topics/{path_id}/tutor/verify",
        json={"session_id": "s1", "message_key": "m1", "text": "no-store 禁止本地缓存"},
    )
    assert verify.status_code == 202, verify.text
    verify_job = verify.json()["job"]
    assert verify_job["job_id"]
    _poll_job(jobs(), verify_job["job_id"])

    note_resp = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/notes/{kp_id}", json={})
    assert note_resp.status_code == 202, note_resp.text
    note_job_id = note_resp.json()["job"]["job_id"]
    assert gate.wait(timeout=3)
    listed = client.get(
        "/api/jobs",
        params={"status": "running", "scope_prefix": f"tutor:note:{path_id}:"},
    )
    assert listed.status_code == 200, listed.text
    listed_ids = {row["job_id"] for row in listed.json()["jobs"]}
    assert note_job_id in listed_ids

    cancel = client.post(f"/api/jobs/{note_job_id}/cancel")
    assert cancel.status_code == 200, cancel.text
    release.set()
    assert _poll_job(jobs(), note_job_id)["status"] == "cancelled"
    assert store.get_tutor_note(path_id, kp_id) is None

    rev_start = client.post(
        "/api/mastery-paths/tutor/reviews/item/start",
        json={"path_id": path_id, "kp_id": kp_id},
    )
    assert rev_start.status_code == 202, rev_start.text
    q_payload = _poll_job(jobs(), rev_start.json()["job"]["job_id"])
    assert q_payload["status"] == "succeeded"
    question = q_payload["result"]["q"]

    before_ev = len(store.load(path_id).learning_evidence)
    gate2 = threading.Event()
    release2 = threading.Event()
    _patch_tutor_llm(monkeypatch, _default_complete(gate=gate2, release=release2))
    sub = client.post(
        "/api/mastery-paths/tutor/reviews/item/submit",
        json={
            "path_id": path_id,
            "kp_id": kp_id,
            "question": question,
            "answer": "超过 max-age 后条件请求",
        },
    )
    assert sub.status_code == 202, sub.text
    assert gate2.wait(timeout=3)
    client.post(f"/api/jobs/{sub.json()['job']['job_id']}/cancel")
    release2.set()
    _poll_job(jobs(), sub.json()["job"]["job_id"])
    progress = store.load(path_id)
    assert len(progress.learning_evidence) == before_ev


def test_cross_submit_idempotent_on_path_evidence(tutor_env, monkeypatch):
    store = tutor_env["store"]()
    path_id = "cross_idem"
    kp1, kp2 = _seed_two_kp_topic(store, path_id)
    _mark_mastered(store, path_id, kp1)
    _mark_mastered(store, path_id, kp2)

    _patch_tutor_llm(monkeypatch, _default_complete())

    client = tutor_env["client"]
    jobs = tutor_env["jobs"]

    start = client.post("/api/mastery-paths/tutor/reviews/cross", json={"allow_unreviewed": True})
    assert start.status_code == 202, start.text
    cross_payload = _poll_job(jobs(), start.json()["job"]["job_id"])
    assert cross_payload["status"] == "succeeded"
    cross_id = cross_payload["result"]["cross_id"]

    answer = "分别说明 max-age 与 ETag"
    first = client.post(
        f"/api/mastery-paths/tutor/reviews/cross/{cross_id}/submit",
        json={"answer": answer},
    )
    assert first.status_code == 202, first.text
    _poll_job(jobs(), first.json()["job"]["job_id"])

    progress = store.load(path_id)
    assert progress is not None
    xrev_ids = [
        ev.evidence_id
        for ev in progress.learning_evidence
        if ev.evidence_id.startswith(f"xrev_{cross_id}_")
    ]
    assert len(xrev_ids) == 2 and len(set(xrev_ids)) == 2

    second = client.post(
        f"/api/mastery-paths/tutor/reviews/cross/{cross_id}/submit",
        json={"answer": answer},
    )
    assert second.status_code == 202, second.text
    _poll_job(jobs(), second.json()["job"]["job_id"])

    progress_after = store.load(path_id)
    assert progress_after is not None
    xrev_after = [
        ev.evidence_id
        for ev in progress_after.learning_evidence
        if ev.evidence_id.startswith(f"xrev_{cross_id}_")
    ]
    assert xrev_after == xrev_ids