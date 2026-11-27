"""Unit tests for cross-path profile archive, node notes, and cross-node synthesis review."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule, TopicMetadata
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.tutor_cross_review import (
    interleave_by_key,
    pair_key,
    pick_cross_pair,
    settle_cross_scores,
)
from deeptutor.learning.tutor_exam import extract_path_transcript
from deeptutor.learning.tutor_notes import (
    export_notes_markdown,
    generate_node_note,
    normalize_tutor_note,
)
from deeptutor.learning.tutor_profile import (
    annotate_archive_rows,
    format_archive_lines,
    recheck_kp_mistakes,
    select_archive_rows,
)


class TestTutorProfileAndNotesAndCross(unittest.TestCase):
    def test_profile_selection_and_bidirectional_kp_recheck(self) -> None:
        rows = [
            {"id": 1, "type": "level", "note": "Backend engineer", "path_id": "p2", "path_name": "HTTP", "kp_id": "", "resolved": False, "disabled": False, "created_at": 10},
            {"id": 2, "type": "gap", "note": "Other gap", "path_id": "p2", "path_name": "HTTP", "kp_id": "k9", "resolved": False, "disabled": False, "created_at": 20},
            {"id": 3, "type": "mistake", "note": "Forgot TTL", "path_id": "p2", "path_name": "HTTP", "kp_id": "k9", "resolved": False, "disabled": False, "created_at": 30},
            {"id": 4, "type": "gap", "note": "Own gap", "path_id": "p1", "path_name": "Rust", "kp_id": "k1", "resolved": False, "disabled": False, "created_at": 40},
        ]
        # During teaching on p1: p2's gap is excluded, p2's level & mistake are included with attribution
        sel = select_archive_rows(rows, path_id="p1")
        self.assertEqual([r["id"] for r in sel["own"]], [4])
        self.assertEqual({r["id"] for r in sel["others"]}, {1, 3})
        lines = format_archive_lines(rows, path_id="p1")
        self.assertTrue(any("（来自「HTTP」）" in line for line in lines))

        annotated = annotate_archive_rows(rows, path_id="p1")
        reasons = {r["id"]: r["reason"] for r in annotated}
        self.assertEqual(reasons[2], "scoped-out")

    def test_recheck_mistakes_is_kp_scoped_and_reversible(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        store = LearningStore(tmp)
        from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule, TopicMetadata
        from deeptutor.learning.service import LearningService

        svc = LearningService(store)
        kp1 = KnowledgePoint(id="kp1", name="K1", type=KnowledgeType.CONCEPT, module_id="m1")
        kp2 = KnowledgePoint(id="kp2", name="K2", type=KnowledgeType.CONCEPT, module_id="m1")
        svc.create_topic(
            "p1",
            name="P1",
            modules=[LearningModule(id="m1", name="M1", order=0, knowledge_points=[kp1, kp2])],
            metadata=TopicMetadata(path_id="p1"),
            sources=[],
        )
        store.add_archive_entry(entry_type="mistake", note="K1 err", path_id="p1", kp_id="kp1")
        store.add_archive_entry(entry_type="mistake", note="K2 err", path_id="p1", kp_id="kp2")

        recheck_kp_mistakes(store, "p1", "kp1", passed=True)
        entries = {e["kp_id"]: e for e in store.list_archive_entries()}
        self.assertTrue(entries["kp1"]["resolved"])
        self.assertFalse(entries["kp2"]["resolved"])  # passing kp1 must NOT clear kp2!

        recheck_kp_mistakes(store, "p1", "kp1", passed=False)
        entries = {e["kp_id"]: e for e in store.list_archive_entries()}
        self.assertFalse(entries["kp1"]["resolved"])  # forgetting reopens it

    def test_note_normalization_preserves_null_misconception_and_exports_md(self) -> None:
        note = normalize_tutor_note(
            {
                "headline": "CDN 按 Vary 头拆缓存键",
                "points": [{"t": "分片键", "d": "Vary: Accept-Encoding 会把 gzip 和 br 分开存。"}],
                "diagram": None,
                "misconception": None,
                "boundary": ["Vary: * 会导致缓存完全不可共享"],
                "recall": "某 API 返回 Vary: User-Agent，CDN 命中率会怎样变化？",
            }
        )
        self.assertIsNone(note["misconception"])
        md = export_notes_markdown("HTTP 缓存", [{"kp_name": "Vary 缓存分片", "note": note}])
        self.assertIn("CDN 按 Vary 头拆缓存键", md)
        self.assertNotIn("你当时卡在哪", md)

    def test_interleave_and_cross_bridge_cap(self) -> None:
        items = [
            {"course": "A", "id": 1},
            {"course": "A", "id": 2},
            {"course": "B", "id": 3},
            {"course": "C", "id": 4},
        ]
        mixed = interleave_by_key(items, lambda x: x["course"])
        self.assertEqual([x["id"] for x in mixed], [1, 3, 4, 2])

        cands = [
            {"path_id": "p1", "kp_id": "k1", "review_count": 2, "due_at": 100},
            {"path_id": "p1", "kp_id": "k2", "review_count": 2, "due_at": 110},
            {"path_id": "p2", "kp_id": "k3", "review_count": 1, "due_at": 120},
        ]
        pair = pick_cross_pair(cands, set())
        assert pair is not None
        self.assertNotEqual(pair[0]["path_id"], pair[1]["path_id"])
        done = {pair_key((pair[0]["path_id"], pair[0]["kp_id"]), (pair[1]["path_id"], pair[1]["kp_id"]))}
        pair2 = pick_cross_pair(cands, done)
        assert pair2 is not None

        # Pure hard bridge ceiling
        self.assertEqual(settle_cross_scores(94, 88, False), (70, 70))
        self.assertEqual(settle_cross_scores(94, 62, True), (94, 62))

    def test_extract_transcript_uses_latest_session_and_grounds_misconception(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        store = LearningStore(tmp)
        svc = LearningService(store)
        kp1 = KnowledgePoint(id="kp1", name="强缓存", type=KnowledgeType.CONCEPT, module_id="m1")
        mod = LearningModule(id="m1", name="HTTP", order=0, knowledge_points=[kp1])
        svc.create_topic(
            "notes_ground",
            name="缓存笔记",
            modules=[mod],
            metadata=TopicMetadata(path_id="notes_ground", pedagogy_mode="socratic_tutor"),
            sources=[],
            pedagogy_mode="socratic_tutor",
        )
        # Mark kp1 mastered without any recorded mistakes
        from deeptutor.learning.models import TutorNodeState

        def _pass_clean(tx):
            tx.progress.tutor_nodes["kp1"] = TutorNodeState(
                turns=2, attempts=1, passed=True, latest_score=95
            )
            tx.touch()

        store.mutate("notes_ground", _pass_clean)

        store.bind_session("notes_ground", "sess-oldest")
        time.sleep(0.02)
        store.bind_session("notes_ground", "sess-newest")

        class FakeSessionStore:
            async def get_session_with_messages(self, sid: str):
                if sid == "sess-newest":
                    return {"messages": [{"role": "user", "content": "这是最新一次对话中的问题"}]}
                return {"messages": [{"role": "user", "content": "这是最旧对话中的干扰内容"}]}

        captured_prompts: list[str] = []

        async def fake_complete(cfg, *, system, user_content, **kwargs):
            captured_prompts.append(str(user_content))
            return {
                "headline": "max-age 决定缓存有效期",
                "points": [{"t": "新鲜窗口", "d": "有效期内不发回源请求"}],
                "diagram": None,
                # Even if model hallucinates a misconception, server must strip it when ungrounded
                "misconception": {
                    "had": "编造一个通用误区",
                    "why": "随便解释",
                    "fix": "随便纠偏",
                },
                "boundary": ["no-store 跳过缓存"],
                "recall": "max-age=0 时会如何？",
            }

        mock_cfg = SimpleNamespace(model="mock", provider_name="mock")
        with (
            patch("deeptutor.services.session.get_session_store", return_value=FakeSessionStore()),
            patch("deeptutor.learning.tutor_notes.resolve_tutor_llm", return_value=(mock_cfg, "mock")),
            patch("deeptutor.learning.tutor_notes.complete_tutor_json", side_effect=fake_complete),
        ):
            transcript = asyncio.run(extract_path_transcript(store, "notes_ground"))
            self.assertIn("最新一次对话", transcript)
            self.assertNotIn("最旧对话", transcript)

            clean_note = asyncio.run(generate_node_note(store, "notes_ground", "kp1", force=True))
            self.assertIsNone(clean_note["note"]["misconception"])
            self.assertIn("无历史卡点", captured_prompts[-1])

            # Now record a real mistake for kp1 and verify misconception IS preserved
            store.add_archive_entry(
                entry_type="mistake",
                note="曾混淆 max-age=0 与 no-store",
                path_id="notes_ground",
                kp_id="kp1",
            )
            grounded_note = asyncio.run(generate_node_note(store, "notes_ground", "kp1", force=True))
            self.assertIsNotNone(grounded_note["note"]["misconception"])
            self.assertIn("曾混淆 max-age=0 与 no-store", captured_prompts[-1])


if __name__ == "__main__":
    unittest.main()
