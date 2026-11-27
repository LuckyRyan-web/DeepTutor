"""End-to-end API integration test for Private Tutor (M1–M4) via FastAPI TestClient."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import async_jobs as async_jobs_router
from deeptutor.api.routers import mastery_path as mastery_router
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user.paths import local_admin_user
from deeptutor.services.async_jobs import AsyncJobService


def _poll_job(job_service: AsyncJobService, job_id: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    job = job_service.get_job(job_id)
    while job is not None and job.get("status") == "running" and time.time() < deadline:
        time.sleep(0.05)
        job = job_service.get_job(job_id)
    return job or {"status": "missing", "job_id": job_id}


def _post_tutor_job(client: TestClient, job_service: AsyncJobService, url: str, payload: dict | None = None) -> dict:
    resp = client.post(url, json=payload if payload is not None else {})
    if resp.status_code != 202:
        raise AssertionError(f"expected 202 from {url}, got {resp.status_code}: {resp.text}")
    job_id = resp.json()["job"]["job_id"]
    job = _poll_job(job_service, job_id)
    if job.get("status") != "succeeded":
        raise AssertionError(f"job {job_id} ended as {job.get('status')!r}: {job}")
    result = job.get("result")
    if not isinstance(result, dict):
        raise AssertionError(f"job {job_id} missing result dict: {job}")
    return result


class TestTutorApiEndToEnd(unittest.TestCase):
    def test_full_private_tutor_lifecycle_via_rest_api(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        jobs_db = tmp / "async_jobs.sqlite3"

        def _make_store() -> LearningStore:
            return LearningStore(tmp)

        def _job_service() -> AsyncJobService:
            return AsyncJobService(db_path=jobs_db)

        app = FastAPI()
        app.include_router(mastery_router.router, prefix="/api/mastery-paths")

        # Mocked LLM JSON responses across diagnose -> build -> exam1(fail) -> exam2(pass) -> verify -> cross
        async def fake_complete_json(config, *, system, user_content, **kwargs):
            if "入学摸底" in system:
                if "第 1 轮摸底问答" not in str(user_content):
                    return {
                        "done": False,
                        "ask": [
                            {"dim": "缓存头", "q": "max-age=60 后第 30 秒请求去哪？", "options": ["本地缓存", "回源", "不太清楚"]},
                            {"dim": "协商", "q": "ETag 用于什么？", "options": ["304 校验", "加密", "不太清楚"]},
                        ],
                    }
                return {
                    "done": True,
                    "profile": {
                        "level": "知道 max-age 基本含义，不清楚协商缓存",
                        "evidence": ["答对了 max-age=60，对 ETag 选了不太清楚"],
                        "known": ["max-age 强缓存"],
                        "gaps": ["ETag 协商缓存"],
                        "goal": "掌握 HTTP 缓存全流程",
                        "suggestNodes": 4,
                    },
                }
            if "课程路线图" in system:
                return {
                    "title": "HTTP 缓存机制",
                    "goal": "独立分析并发起正确的缓存头配置",
                    "modules": [
                        {
                            "name": "核心机制",
                            "objective": "掌握强缓存与协商缓存",
                            "nodes": [
                                {"ref": "n0", "title": "强缓存与过期判断", "brief": "Cache-Control 如何决定是否回源", "prereq": [], "kind": "concept"},
                                {"ref": "n1", "title": "ETag 协商缓存配置", "brief": "304 校验流程与配置产出", "prereq": ["n0"], "kind": "skill"},
                            ],
                        }
                    ],
                }
            if "独立考官，负责判分" in system:
                if "不知道" in str(user_content):
                    return {
                        "dims": {"accuracy": 90, "depth": 88, "transfer": 90, "discrimination": 55},
                        "gaps": ["没说清过期后必须发请求重新校验而非永久本地命中"],
                        "strengths": ["能复述 max-age 定义"],
                        "evidence": "学习者写了不知道",
                    }
                return {
                    "dims": {"accuracy": 90, "depth": 85, "transfer": 84, "discrimination": 82},
                    "gaps": [],
                    "strengths": ["准确区分强缓存与过期回源校验"],
                    "evidence": "第 70 秒超过 60 秒窗口会发起验证请求",
                }
            if "独立考官" in system:
                return {
                    "questions": [
                        {"type": "复述", "q": "说明 Cache-Control max-age 的作用"},
                        {"type": "迁移", "q": "接口设 max-age=60，第 70 秒收到请求发生什么？"},
                        {"type": "辨析", "q": "说法 A 总是回源，说法 B 过期前命中本地缓存，哪个错？"},
                    ]
                }
            if "结构化摘要" in system:
                return {
                    "taught": ["max-age 过期窗口"],
                    "questions": ["第 70 秒是否回源"],
                    "mistakes": [{"point": "误以为缓存过期后仍直接返回本地", "fix": "画出第 60 秒边界时间轴后改口"}],
                    "strengths": ["分清强缓存阶段"],
                    "notes": ["用时间轴画法"],
                }
            if "专属笔记" in system:
                return {
                    "headline": "max-age 决定的是本地新鲜度窗口长度",
                    "points": [{"t": "新鲜窗口", "d": "在有效期内直接从本地缓存返回 200。"}],
                    "diagram": "flowchart TD\nA[\"请求\"] --> B[\"检查 max-age\"]",
                    "misconception": {"had": "以为过期了也永远读本地", "why": "忽略了过期后需回源校验", "fix": "对比 30s 与 70s 的时序图"},
                    "boundary": ["no-store 会彻底跳过本地缓存"],
                    "recall": "若响应同时含 Expires 与 Cache-Control: max-age=120，浏览器按谁算？",
                }
            if "事实核查" in system:
                return {
                    "claims": [
                        {"text": "no-store 禁止本地落盘缓存", "verdict": "supported", "quote": "no-store 禁止存储任何响应副本", "fix": ""},
                        {"text": "max-age 默认值为 3600 秒", "verdict": "contradicted", "quote": "RFC 9111 未规定默认 3600 秒", "fix": "应说明无固定默认值，依赖启发式计算"},
                    ]
                }
            if "遗忘曲线复习点" in system:
                return {"q": "若服务端设置 Cache-Control: max-age=120，第 150 秒浏览器再次请求时会怎么走？"}
            if "判一道复习题" in system:
                return {
                    "score": 86,
                    "feedback": "能指出超过 120 秒后需向服务端重新校验。",
                    "recall": "超过 max-age 后进入 stale 状态，带条件头验证。",
                    "evidence": "第 150 秒触发条件请求",
                }
            if "综合题" in system and "两个机制分开打" not in system:
                return {"q": "静态资源设 max-age=300 同时配置 ETag，第 400 秒再次请求会怎样？", "bridge": "过期后触发 ETag 条件请求"}
            if "判一道跨节点综合题" in system:
                return {
                    "scores": {"a": 92, "b": 88},
                    "bridged": False,
                    "feedback": "分别讲对了两个概念，但没把过期触发条件请求那一步接上",
                    "recall": "max-age 过期后带着 If-None-Match 发起协商，命中则返回 304",
                }
            raise AssertionError(f"Unexpected prompt in test: {system[:80]}")

        mock_cfg = SimpleNamespace(model="mock-model", provider_name="mock-provider")
        with (
            patch.object(mastery_router, "LearningStore", _make_store),
            patch("deeptutor.learning.tutor_llm.resolve_tutor_llm", return_value=(mock_cfg, "mock-provider · strong")),
            patch("deeptutor.learning.tutor_verify.resolve_tutor_llm", return_value=(mock_cfg, "mock-provider · verifier")),
            patch("deeptutor.learning.tutor_exam.resolve_tutor_llm", return_value=(mock_cfg, "mock-provider · examiner")),
            patch("deeptutor.learning.tutor_notes.resolve_tutor_llm", return_value=(mock_cfg, "mock-provider · notes")),
            patch("deeptutor.learning.tutor_diagnose.resolve_tutor_llm", return_value=(mock_cfg, "mock-provider · diag")),
            patch("deeptutor.learning.tutor_cross_review.resolve_tutor_llm", return_value=(mock_cfg, "mock-provider · cross")),
            patch("deeptutor.learning.tutor_llm.complete_tutor_json", side_effect=fake_complete_json),
            patch("deeptutor.learning.tutor_verify.complete_tutor_json", side_effect=fake_complete_json),
            patch("deeptutor.learning.tutor_exam.complete_tutor_json", side_effect=fake_complete_json),
            patch("deeptutor.learning.tutor_notes.complete_tutor_json", side_effect=fake_complete_json),
            patch("deeptutor.learning.tutor_diagnose.complete_tutor_json", side_effect=fake_complete_json),
            patch("deeptutor.learning.tutor_cross_review.complete_tutor_json", side_effect=fake_complete_json),
            patch.object(mastery_router, "get_async_job_service", _job_service),
        ):
            with TestClient(app) as client:
                # 1. Create socratic_tutor topic with excerpt material (so verify has ground truth)
                create_res = client.post(
                "/api/mastery-paths/topics",
                json={
                    "goal": "掌握 HTTP 缓存机制",
                    "pedagogy_mode": "socratic_tutor",
                    "tutor_config": {"gate_threshold": 80, "dim_floor": 60, "persona": "strict"},
                    "sources": [
                        {"kind": "file", "label": "RFC9111.txt", "excerpt": "no-store 禁止存储任何响应副本。RFC 9111 未规定默认 3600 秒。"}
                    ],
                },
                )
                self.assertEqual(create_res.status_code, 200, create_res.text)
                path_id = create_res.json()["path_id"]
                self.assertEqual(create_res.json()["pedagogy_mode"], "socratic_tutor")

                # 2. Diagnosis 2 rounds -> Build DAG
                d1 = _post_tutor_job(client, _job_service(), f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step")
                self.assertEqual(d1["diagnosis"]["status"], "diagnosing")

                d2 = _post_tutor_job(
                    client,
                    _job_service(),
                    f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step",
                    {"answers": ["本地缓存", "不太清楚"]},
                )
                self.assertEqual(d2["diagnosis"]["status"], "ready")

                built = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/build", json={})
                self.assertEqual(built.status_code, 202, built.text)
                job_payload = built.json()["job"]
                job = _poll_job(_job_service(), job_payload["job_id"])
                self.assertEqual(job.get("status"), "succeeded", job)
                kps = job["result"]["topic"]["map"]["modules"][0]["knowledge_points"]
                kp1_id, kp2_id = kps[0]["id"], kps[1]["id"]
                self.assertTrue(kps[0]["unlocked"])
                self.assertFalse(kps[1]["unlocked"])  # locked until kp1 passes!

                # 3. Attempting to focus locked kp2 fails with 400; manual override on kp1 fails with 400
                focus_fail = client.post(f"/api/mastery-paths/topics/{path_id}/tutor/focus/{kp2_id}")
                self.assertEqual(focus_fail.status_code, 400)
                override_fail = client.post(
                f"/api/mastery-paths/topics/{path_id}/objectives/{kp1_id}/override",
                json={"mastered": True, "note": "skip gate"},
                )
                self.assertEqual(override_fail.status_code, 400)
                self.assertIn("私教", override_fail.json()["detail"])

                # 4. Generate exam -> check current(open_exam) -> grade fail -> check current(latest_graded)
                ex1 = _post_tutor_job(client, _job_service(), f"/api/mastery-paths/topics/{path_id}/tutor/exam")
                exam1_id = ex1["exam_id"]
                self.assertEqual(len(ex1["questions"]), 3)

                curr_open = client.get(
                f"/api/mastery-paths/topics/{path_id}/tutor/exam/current",
                params={"kp_id": kp1_id},
                )
                self.assertEqual(curr_open.status_code, 200, curr_open.text)
                self.assertEqual(curr_open.json()["open_exam"]["exam_id"], exam1_id)
                self.assertIsNone(curr_open.json()["latest_graded"])

                g1 = _post_tutor_job(
                    client,
                    _job_service(),
                    f"/api/mastery-paths/topics/{path_id}/tutor/exam/{exam1_id}/grade",
                    {"answers": ["max-age 控制本地缓存", "第 70 秒过期", "不知道"]},
                )
                self.assertFalse(g1["exam"]["passed"])
                self.assertEqual(g1["exam"]["score"], 81)
                self.assertEqual(g1["exam"]["weakest"]["key"], "discrimination")
                self.assertFalse(g1["topic"]["map"]["modules"][0]["knowledge_points"][1]["unlocked"])

                curr_graded = client.get(
                f"/api/mastery-paths/topics/{path_id}/tutor/exam/current",
                params={"kp_id": kp1_id},
                )
                self.assertEqual(curr_graded.status_code, 200, curr_graded.text)
                self.assertIsNone(curr_graded.json()["open_exam"])
                self.assertEqual(curr_graded.json()["latest_graded"]["exam_id"], exam1_id)
                self.assertEqual(curr_graded.json()["latest_graded"]["score"], 81)
                self.assertFalse(curr_graded.json()["latest_graded"]["passed"])

                # 5. Re-exam & pass -> unlocks kp2, generates note, resolves kp1 mistake
                ex2 = _post_tutor_job(client, _job_service(), f"/api/mastery-paths/topics/{path_id}/tutor/exam")
                exam2_id = ex2["exam_id"]
                g2 = _post_tutor_job(
                    client,
                    _job_service(),
                    f"/api/mastery-paths/topics/{path_id}/tutor/exam/{exam2_id}/grade",
                    {
                        "answers": [
                            "max-age 控制本地新鲜期",
                            "第 70 秒超过 60 秒窗口会发起验证请求",
                            "A 错，过期前命中本地",
                        ]
                    },
                )
                self.assertTrue(g2["exam"]["passed"])
                self.assertEqual(g2["topic"]["next"]["knowledge_point_id"], kp2_id)
                self.assertTrue(g2["topic"]["map"]["modules"][0]["knowledge_points"][1]["unlocked"])

                # 6. Verify cached note + Markdown export
                notes_res = client.get(f"/api/mastery-paths/topics/{path_id}/tutor/notes")
                self.assertEqual(notes_res.status_code, 200)
                self.assertEqual(len(notes_res.json()["notes"]), 1)
                self.assertIsNotNone(notes_res.json()["notes"][0]["note"]["misconception"])

                export_res = client.get(f"/api/mastery-paths/topics/{path_id}/tutor/notes/export")
                self.assertEqual(export_res.status_code, 200)
                self.assertIn("你当时卡在哪", export_res.json()["markdown"])

                # 7. On-demand fact verification sorts contradicted first & caches
                ver_payload = _post_tutor_job(
                    client,
                    _job_service(),
                    f"/api/mastery-paths/topics/{path_id}/tutor/verify",
                    {
                        "session_id": "s1",
                        "message_key": "m1",
                        "text": "no-store 禁止本地落盘缓存，而 max-age 默认值为 3600 秒。",
                    },
                )
                self.assertEqual(ver_payload["summary"]["level"], "bad")
                self.assertEqual(ver_payload["claims"][0]["verdict"], "contradicted")

                # 8. Test discarding an open exam vs failing to delete a graded exam, then pass kp2 & cross-review
                ex_open = _post_tutor_job(client, _job_service(), f"/api/mastery-paths/topics/{path_id}/tutor/exam")
                open_id = ex_open["exam_id"]
                del_open = client.delete(f"/api/mastery-paths/topics/{path_id}/tutor/exam/{open_id}")
                self.assertEqual(del_open.status_code, 200)
                del_graded = client.delete(f"/api/mastery-paths/topics/{path_id}/tutor/exam/{exam2_id}")
                self.assertEqual(del_graded.status_code, 404)

                ex3 = _post_tutor_job(client, _job_service(), f"/api/mastery-paths/topics/{path_id}/tutor/exam")
                g3 = _post_tutor_job(
                    client,
                    _job_service(),
                    f"/api/mastery-paths/topics/{path_id}/tutor/exam/{ex3['exam_id']}/grade",
                    {"answers": ["ETag 用于协商", "Cache-Control: no-cache + ETag", "B 错"]},
                )
                self.assertTrue(g3["exam"]["passed"])

                cross_start = _post_tutor_job(
                    client, _job_service(), "/api/mastery-paths/tutor/reviews/cross", {"allow_unreviewed": True}
                )
                cross_id = cross_start["cross_id"]
                self.assertEqual(cross_start["nodes"], [])  # node titles hidden during exam

                cross_sub = _post_tutor_job(
                    client,
                    _job_service(),
                    f"/api/mastery-paths/tutor/reviews/cross/{cross_id}/submit",
                    {"answer": "分别写了 max-age 和 ETag 的定义，没写过期后发条件请求"},
                )
                res = cross_sub["result"]
                self.assertFalse(res["bridged"])
                # Hard code cap at 70 when unbridged despite raw scores (92, 88)!
                self.assertEqual(res["scores"], {"a": 70, "b": 70})

                # 9. Verify metadata menus, config patch, exam history, profile CRUD, review queue & single transfer review
                personas_res = client.get("/api/mastery-paths/tutor/personas")
                self.assertEqual(personas_res.status_code, 200)
                self.assertGreaterEqual(len(personas_res.json()["personas"]), 4)

                commands_res = client.get("/api/mastery-paths/tutor/commands")
                self.assertEqual(commands_res.status_code, 200)
                self.assertGreaterEqual(len(commands_res.json()["commands"]), 6)

                cfg_res = client.patch(
                f"/api/mastery-paths/topics/{path_id}/tutor-config",
                json={"dim_floor": 65, "web_search_enabled": False},
                )
                self.assertEqual(cfg_res.status_code, 200, cfg_res.text)
                self.assertEqual(cfg_res.json()["tutor_config"]["dim_floor"], 65)

                diag_get = client.get(f"/api/mastery-paths/topics/{path_id}/tutor/diagnose")
                self.assertEqual(diag_get.status_code, 200)
                self.assertEqual(diag_get.json()["diagnosis"]["status"], "applied")
                self.assertIsNone(diag_get.json().get("active_job"))

                ver_get = client.get(
                f"/api/mastery-paths/topics/{path_id}/tutor/verify",
                params={"session_id": "s1"},
                )
                self.assertEqual(ver_get.status_code, 200)
                self.assertIn("m1", ver_get.json()["verifications"])

                hist_res = client.get(
                f"/api/mastery-paths/topics/{path_id}/tutor/exam/history",
                params={"kp_id": kp1_id},
                )
                self.assertEqual(hist_res.status_code, 200)
                self.assertEqual(len(hist_res.json()["exams"]), 2)

                prof_res = client.get("/api/mastery-paths/tutor/profile", params={"path_id": path_id})
                self.assertEqual(prof_res.status_code, 200)
                entries = prof_res.json()["entries"]
                self.assertGreaterEqual(len(entries), 1)
                entry_id = entries[0]["id"]
                prof_patch = client.patch(
                f"/api/mastery-paths/tutor/profile/{entry_id}",
                json={"note": "已更新错因备注", "disabled": True},
                )
                self.assertEqual(prof_patch.status_code, 200, prof_patch.text)
                self.assertTrue(prof_patch.json()["entry"]["disabled"])

                queue_res = client.get("/api/mastery-paths/tutor/reviews/queue")
                self.assertEqual(queue_res.status_code, 200)
                self.assertEqual(queue_res.json()["mastered_count"], 2)

                rev_start = _post_tutor_job(
                    client,
                    _job_service(),
                    "/api/mastery-paths/tutor/reviews/item/start",
                    {"path_id": path_id, "kp_id": kp1_id},
                )
                self.assertIn("q", rev_start)

                rev_sub = _post_tutor_job(
                    client,
                    _job_service(),
                    "/api/mastery-paths/tutor/reviews/item/submit",
                    {
                        "path_id": path_id,
                        "kp_id": kp1_id,
                        "question": rev_start["q"],
                        "answer": "超过 120 秒后触发条件请求验证",
                    },
                )
                self.assertEqual(rev_sub["score"], 86)
                self.assertTrue(rev_sub["passed"])

                cross_hist = client.get("/api/mastery-paths/tutor/reviews/cross/history")
                self.assertEqual(cross_hist.status_code, 200)
                self.assertEqual(len(cross_hist.json()["history"]), 1)

    def test_exam_enforces_exactly_three_questions_with_retry(self) -> None:
        from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule, TopicMetadata
        from deeptutor.learning.service import LearningService
        from deeptutor.learning.tutor_exam import generate_exam

        tmp = Path(tempfile.mkdtemp())
        store = LearningStore(tmp)
        svc = LearningService(store)
        kp1 = KnowledgePoint(id="kp1", name="概念1", type=KnowledgeType.CONCEPT, module_id="m1")
        svc.create_topic(
            "ex_three",
            name="三题约束",
            modules=[LearningModule(id="m1", name="M1", order=0, knowledge_points=[kp1])],
            metadata=TopicMetadata(path_id="ex_three", pedagogy_mode="socratic_tutor"),
            sources=[],
            pedagogy_mode="socratic_tutor",
        )

        calls = 0

        async def two_then_three(cfg, *, system, user_content, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return {"questions": [{"type": "复述", "q": "Q1"}]}
            return {
                "questions": [
                    {"type": "复述", "q": "Q1"},
                    {"type": "迁移", "q": "Q2"},
                    {"type": "辨析", "q": "Q3"},
                ]
            }

        import asyncio

        mock_cfg = SimpleNamespace(model="mock", provider_name="mock")
        with (
            patch("deeptutor.learning.tutor_exam.resolve_tutor_llm", return_value=(mock_cfg, "mock")),
            patch("deeptutor.learning.tutor_exam.complete_tutor_json", side_effect=two_then_three),
        ):
            exam = asyncio.run(generate_exam(store, "ex_three", kp_id="kp1"))
            self.assertEqual(calls, 2)
            self.assertEqual(len(exam["questions"]), 3)

    def test_diagnose_build_job_cancel_fence_blocks_commit(self) -> None:
        import threading

        tmp = Path(tempfile.mkdtemp())
        jobs_db = tmp / "async_jobs.sqlite3"
        roadmap_ready = threading.Event()
        roadmap_continue = threading.Event()

        def _make_store() -> LearningStore:
            return LearningStore(tmp)

        def _job_service() -> AsyncJobService:
            return AsyncJobService(db_path=jobs_db)

        async def fake_complete_json(config, *, system, user_content, **kwargs):
            if "课程路线图" in system:
                roadmap_ready.set()
                if not roadmap_continue.wait(timeout=3):
                    raise AssertionError("roadmap generation was not released")
                return {
                    "title": "HTTP 缓存机制",
                    "modules": [
                        {
                            "name": "核心机制",
                            "nodes": [
                                {"ref": "n0", "title": "强缓存与过期判断", "brief": "", "prereq": []},
                            ],
                        }
                    ],
                }
            raise AssertionError(f"Unexpected prompt: {system[:80]}")

        mock_cfg = __import__("types").SimpleNamespace(model="mock-model", provider_name="mock")
        app = FastAPI()
        app.include_router(mastery_router.router, prefix="/api/mastery-paths")
        app.include_router(async_jobs_router.router, prefix="/api/jobs")
        admin = local_admin_user()
        with (
            patch.object(mastery_router, "LearningStore", _make_store),
            patch.object(mastery_router, "get_async_job_service", _job_service),
            patch.object(async_jobs_router, "get_async_job_service", _job_service),
            patch.object(async_jobs_router, "get_current_user", lambda: admin),
            patch("deeptutor.learning.tutor_diagnose.resolve_tutor_llm", return_value=(mock_cfg, "mock")),
            patch("deeptutor.learning.tutor_diagnose.complete_tutor_json", side_effect=fake_complete_json),
        ):
            with TestClient(app) as client:
                create_res = client.post(
                    "/api/mastery-paths/topics",
                    json={
                        "goal": "掌握 HTTP 缓存机制",
                        "pedagogy_mode": "socratic_tutor",
                        "sources": [],
                    },
                )
                self.assertEqual(create_res.status_code, 200, create_res.text)
                path_id = create_res.json()["path_id"]
                client.post(f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step", json={})
                client.post(
                    f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/step",
                    json={"answers": ["本地缓存", "不太清楚"], "finish": True},
                )
                build = client.post(
                    f"/api/mastery-paths/topics/{path_id}/tutor/diagnose/build",
                    json={},
                )
                self.assertEqual(build.status_code, 202, build.text)
                job_id = build.json()["job"]["job_id"]
                self.assertTrue(roadmap_ready.wait(timeout=3))
                cancel = client.post(f"/api/jobs/{job_id}/cancel")
                self.assertEqual(cancel.status_code, 200, cancel.text)
                roadmap_continue.set()
                job = _poll_job(_job_service(), job_id)
                self.assertEqual(job.get("status"), "cancelled", job)
                store = LearningStore(tmp)
                progress = store.load(path_id)
                self.assertIsNotNone(progress)
                assert progress is not None
                self.assertEqual(len(progress.modules), 0)

    def test_get_diagnosis_route_deduplicates_legacy_unsure_options(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from deeptutor.api.routers import mastery_path
        from deeptutor.learning.models import TopicMetadata
        from deeptutor.learning.service import LearningService

        tmp = Path(tempfile.mkdtemp())
        app = FastAPI()
        app.include_router(mastery_path.router, prefix="/api/mastery-paths")

        store = LearningStore(tmp)
        svc = LearningService(store)
        svc.create_topic(
            "legacy_diag",
            name="Transformer",
            modules=[],
            metadata=TopicMetadata(path_id="legacy_diag", pedagogy_mode="socratic_tutor"),
            sources=[],
            pedagogy_mode="socratic_tutor",
        )
        store.save_tutor_diagnosis(
            "legacy_diag",
            diag_id="diag_legacy",
            status="diagnosing",
            rounds=[],
            pending_ask=[
                {
                    "dim": "架构",
                    "q": "为什么要除以 sqrt(d_k)?",
                    "options": ["选项 A", "选项 B", "选项 C", "不太清楚", "不太清楚"],
                }
            ],
            profile={},
        )

        with patch.object(mastery_path, "LearningStore", side_effect=lambda *a, **kw: LearningStore(tmp)):
            client = TestClient(app)
            res = client.get("/api/mastery-paths/topics/legacy_diag/tutor/diagnose")
            self.assertEqual(res.status_code, 200, res.text)
            opts = res.json()["diagnosis"]["pending_ask"][0]["options"]
            self.assertEqual(opts, ["选项 A", "选项 B", "选项 C", "不太清楚"])


if __name__ == "__main__":
    unittest.main()
