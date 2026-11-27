"""Unit tests for adaptive diagnosis and DAG roadmap generation."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule, TopicMetadata
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.tutor_diagnose import (
    build_roadmap_from_diagnosis,
    diagnose_step,
    normalize_diag_ask,
    normalize_diag_profile,
    strip_cycles_from_dag,
)


class TestTutorDiagnoseAndDag(unittest.TestCase):
    def test_normalize_ask_and_profile(self) -> None:
        ask = normalize_diag_ask(
            [{"dim": "原理", "q": "Cache-Control max-age=0 做了什么？", "options": ["重新验证", "永不请求"]}]
        )
        self.assertEqual(len(ask), 1)
        self.assertEqual(ask[0]["options"][-1], "不太清楚")

        profile = normalize_diag_profile({"level": "初级", "suggestNodes": 99})
        self.assertEqual(profile["suggestNodes"], 16)

    def test_normalize_ask_dedupes_unsure_options(self) -> None:
        with_already_unsure = normalize_diag_ask(
            [{"dim": "架构", "q": "为什么要除以 sqrt(d_k)?", "options": ["A", "B", "C", "不太清楚"]}]
        )
        self.assertEqual(with_already_unsure[0]["options"], ["A", "B", "C", "不太清楚"])

        with_dupes = normalize_diag_ask(
            [{"dim": "架构", "q": "Q?", "options": ["A", "B", "不太清楚", "不太清楚", "不太清楚。"]}]
        )
        self.assertEqual(with_dupes[0]["options"], ["A", "B", "不太清楚"])

        en_already = normalize_diag_ask(
            [{"dim": "Arch", "q": "Why scale?", "options": ["A", "B", "Not sure"]}],
            language="en",
        )
        self.assertEqual(en_already[0]["options"], ["A", "B", "Not sure"])

        en_missing = normalize_diag_ask(
            [{"dim": "Arch", "q": "Why scale?", "options": ["A", "B"]}],
            language="en",
        )
        self.assertEqual(en_missing[0]["options"], ["A", "B", "Unsure"])

    def test_strip_cycles_breaks_back_edge(self) -> None:
        a = KnowledgePoint(id="a", name="A", type=KnowledgeType.CONCEPT, module_id="m", prerequisite_ids=["b"])
        b = KnowledgePoint(id="b", name="B", type=KnowledgeType.CONCEPT, module_id="m", prerequisite_ids=["a"])
        mod = LearningModule(id="m", name="M", order=0, knowledge_points=[a, b])
        strip_cycles_from_dag([mod])
        self.assertFalse("b" in a.prerequisite_ids and "a" in b.prerequisite_ids)

    def test_two_round_diagnosis_and_roadmap_build(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        store = LearningStore(tmp)
        svc = LearningService(store)
        svc.create_topic(
            "diag_path",
            name="Rust 所有权",
            modules=[],
            metadata=TopicMetadata(path_id="diag_path", goal="掌握 Rust 生命周期", pedagogy_mode="socratic_tutor"),
            sources=[],
            pedagogy_mode="socratic_tutor",
        )

        responses = [
            {
                "done": False,
                "ask": [
                    {"dim": "所有权", "q": "String 赋值给另一个变量后原变量还能用吗？", "options": ["不能（已 move）", "可以", "不太清楚"]},
                    {"dim": "生命周期", "q": "函数返回引用何时必须写 'a？", "options": ["多个输入引用且不明确来源时", "总是要写", "不太清楚"]},
                ],
            },
            {
                "done": True,
                "profile": {
                    "level": "掌握 move 语义，不清楚生命周期标注含义",
                    "evidence": ["自述生命周期按编译器报错乱改"],
                    "known": ["move 语义与 Copy trait"],
                    "gaps": ["生命周期标注与借用检查器"],
                    "goal": "能独立写出正确的生命周期签名",
                    "suggestNodes": 4,
                },
            },
            {
                "title": "Rust 生命周期实战",
                "goal": "独立写出正确的生命周期签名",
                "modules": [
                    {
                        "name": "核心机制",
                        "objective": "理解借用与生命周期约束",
                        "nodes": [
                            {"ref": "n0", "title": "悬垂引用与借用检查", "brief": "引用不能活得比数据源久", "prereq": [], "kind": "concept"},
                            {"ref": "n1", "title": "手写生命周期标注", "brief": "标注多个输入引用与输出引用的关系", "prereq": ["n0"], "kind": "skill"},
                        ],
                    }
                ],
            },
        ]

        async def fake_complete(*args, **kwargs):
            return responses.pop(0)

        with (
            patch("deeptutor.learning.tutor_diagnose.resolve_tutor_llm", return_value=(object(), "mock-grader")),
            patch("deeptutor.learning.tutor_diagnose.complete_tutor_json", side_effect=fake_complete),
        ):
            step1 = asyncio.run(diagnose_step(store, "diag_path"))
            self.assertEqual(step1["status"], "diagnosing")
            self.assertEqual(len(step1["pending_ask"]), 2)

            step2 = asyncio.run(
                diagnose_step(store, "diag_path", answers=["不能（已 move）", "不太清楚"])
            )
            self.assertEqual(step2["status"], "ready")
            self.assertIn("生命周期标注", step2["profile"]["gaps"][0])

            built = asyncio.run(build_roadmap_from_diagnosis(store, "diag_path"))
            self.assertEqual(len(built["modules"]), 1)
            kps = built["modules"][0]["knowledge_points"]
            self.assertEqual(len(kps), 2)
            self.assertEqual(kps[1]["skill_kind"], "skill")
            self.assertEqual(kps[1]["prerequisite_ids"], [kps[0]["id"]])

            prog = store.load("diag_path")
            assert prog is not None
            self.assertEqual(prog.tutor_nodes[kps[1]["id"]].diag_area, "gap")
            archive = store.list_archive_entries()
            self.assertTrue(any(row["type"] == "gap" for row in archive))


if __name__ == "__main__":
    unittest.main()
