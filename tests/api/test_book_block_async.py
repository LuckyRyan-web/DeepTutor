"""HTTP coverage for async page-scoped book block operations (202 + cancel + reconcile)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import book as book_router
from deeptutor.book.blocks.quiz import QuizGenerator
from deeptutor.book.engine import BookEngine
from deeptutor.book.models import (
    Block,
    BlockStatus,
    BlockType,
    Book,
    BookStatus,
    Chapter,
    Page,
    PageStatus,
    Spine,
)
import deeptutor.book.blocks._llm_writer as llm_writer
import deeptutor.book.blocks.callout as callout_block
import deeptutor.book.blocks.text as text_block
import deeptutor.book.storage as storage_module
from deeptutor.multi_user.book_access import ResolvedBook
from deeptutor.services.path_service import PathService


def _engine(tmp_path, monkeypatch) -> tuple[BookEngine, storage_module.BookStorage]:
    service = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr(storage_module, "get_path_service", lambda: service)
    storage_module._storages.clear()
    storage = storage_module.get_book_storage()
    return BookEngine(storage=storage), storage


def _resolved(engine: BookEngine) -> ResolvedBook:
    return ResolvedBook(
        engine=engine,
        source="own",
        permission="edit",
        can_edit=True,
        can_delete=True,
        learning=engine.storage,
    )


def _seed_ready_page(
    storage: storage_module.BookStorage,
    *,
    book_id: str = "bk_async",
    page_id: str = "pg_main",
    block_id: str = "blk_text",
) -> tuple[str, str, str]:
    book = Book(id=book_id, title="Async blocks", status=BookStatus.READY, page_count=1)
    chapter = Chapter(
        id="ch_1",
        title="Chapter",
        summary="Summary",
        learning_objectives=["Learn"],
        order=0,
        page_ids=[page_id],
    )
    spine = Spine(book_id=book_id, chapters=[chapter])
    block = Block(
        id=block_id,
        type=BlockType.TEXT,
        status=BlockStatus.READY,
        payload={"format": "markdown", "body": "Original body", "role": "explanation"},
        params={"role": "explanation"},
    )
    page = Page(
        id=page_id,
        book_id=book_id,
        chapter_id=chapter.id,
        title="Main page",
        status=PageStatus.READY,
        blocks=[block],
    )
    storage.save_book(book)
    storage.save_spine(spine)
    storage.save_page(page)
    return book_id, page_id, block_id


def _client(engine: BookEngine, monkeypatch) -> TestClient:
    monkeypatch.setattr(book_router, "get_book_engine", lambda: engine)
    monkeypatch.setattr(
        book_router,
        "_resolve_book_or_404",
        lambda book_id, edit=False: _resolved(engine),  # noqa: ARG005
    )
    app = FastAPI()
    app.include_router(book_router.router, prefix="/api")
    return TestClient(app)


async def _wait_block_tasks(engine: BookEngine, book_id: str, timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        live = any(
            key[0] == book_id and not entry.task.done()
            for key, entry in engine._block_tasks.items()
        )
        if not live:
            return
        await asyncio.sleep(0.05)
    raise TimeoutError(f"block tasks for {book_id} did not finish")


def _install_llm_gate(monkeypatch: pytest.MonkeyPatch, release: asyncio.Event) -> None:
    async def gated_llm_text(**_kwargs: Any) -> str:
        while not release.is_set():
            await asyncio.sleep(0.01)
        return "Regenerated markdown body"

    monkeypatch.setattr(llm_writer, "llm_text", gated_llm_text)
    monkeypatch.setattr(text_block, "llm_text", gated_llm_text)
    monkeypatch.setattr(callout_block, "llm_text", gated_llm_text)

    async def fake_quiz(
        self: QuizGenerator, ctx
    ) -> tuple[dict[str, Any], list[Any], dict[str, Any]]:
        while not release.is_set():
            await asyncio.sleep(0.01)
        return (
            {"questions": [{"question_id": "q1", "prompt": "What?", "question_type": "open"}]},
            [],
            {},
        )

    monkeypatch.setattr(QuizGenerator, "_generate", fake_quiz)


@pytest.mark.asyncio
async def test_regenerate_block_202_cancel_and_complete(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book_id, page_id, block_id = _seed_ready_page(storage)
    release = asyncio.Event()
    _install_llm_gate(monkeypatch, release)

    with _client(engine, monkeypatch) as client:
        started = client.post(
            "/api/books/regenerate-block",
            json={"book_id": book_id, "page_id": page_id, "block_id": block_id},
        )
        assert started.status_code == 202, started.text
        assert started.json()["block"]["status"] == "generating"

        cancelled = client.post(f"/api/books/{book_id}/pages/{page_id}/cancel-op", json={})
        assert cancelled.status_code == 200
        restored = cancelled.json()["page"]["blocks"][0]
        assert restored["status"] == "ready"
        assert restored["payload"]["body"] == "Original body"

        regen2 = client.post(
            "/api/books/regenerate-block",
            json={"book_id": book_id, "page_id": page_id, "block_id": block_id},
        )
        assert regen2.status_code == 202
        release.set()
        await _wait_block_tasks(engine, book_id)
        done = client.get(f"/api/books/{book_id}/pages/{page_id}")
        block = done.json()["page"]["blocks"][0]
        assert block["status"] == "ready"
        assert block["payload"]["body"] == "Regenerated markdown body"

        release.clear()
        release.set()
        noop_cancel = client.post(
            f"/api/books/{book_id}/pages/{page_id}/cancel-op",
            json={"block_id": block_id},
        )
        assert noop_cancel.status_code == 200
        assert noop_cancel.json()["page"]["blocks"][0]["payload"]["body"] == "Regenerated markdown body"


@pytest.mark.asyncio
async def test_change_block_type_cancel_restores_original(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book_id, page_id, block_id = _seed_ready_page(storage)
    release = asyncio.Event()
    _install_llm_gate(monkeypatch, release)

    with _client(engine, monkeypatch) as client:
        resp = client.post(
            "/api/books/change-block-type",
            json={
                "book_id": book_id,
                "page_id": page_id,
                "block_id": block_id,
                "new_type": "callout",
            },
        )
        assert resp.status_code == 202
        assert resp.json()["block"]["status"] == "generating"
        assert resp.json()["block"]["type"] == "callout"

        cancelled = client.post(
            f"/api/books/{book_id}/pages/{page_id}/cancel-op",
            json={"block_id": block_id},
        )
        assert cancelled.status_code == 200
        block = cancelled.json()["page"]["blocks"][0]
        assert block["type"] == "text"
        assert block["payload"]["body"] == "Original body"


@pytest.mark.asyncio
async def test_supplement_202_idempotent_and_cancel(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book_id, page_id, _ = _seed_ready_page(storage)
    release = asyncio.Event()
    _install_llm_gate(monkeypatch, release)

    with _client(engine, monkeypatch) as client:
        first = client.post(
            "/api/books/supplement",
            json={"book_id": book_id, "page_id": page_id, "topic": "limits"},
        )
        assert first.status_code == 202
        page = storage.load_page(book_id, page_id)
        assert page is not None
        groups = {
            b.metadata.get("supplement_group_id")
            for b in page.blocks
            if b.metadata.get("supplement_group_id")
        }
        assert len(groups) == 1
        generating = [b for b in page.blocks if b.status == BlockStatus.GENERATING]
        assert len(generating) == 3

        again = client.post(
            "/api/books/supplement",
            json={"book_id": book_id, "page_id": page_id, "topic": "limits"},
        )
        assert again.status_code == 202
        page2 = storage.load_page(book_id, page_id)
        assert page2 is not None
        assert len(page2.blocks) == len(page.blocks)

        cancelled = client.post(f"/api/books/{book_id}/pages/{page_id}/cancel-op", json={})
        assert cancelled.status_code == 200
        remaining_groups = [
            b
            for b in cancelled.json()["page"]["blocks"]
            if b.get("metadata", {}).get("supplement_group_id")
        ]
        assert remaining_groups == []


@pytest.mark.asyncio
async def test_deep_dive_202_cancel_marks_error(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book_id, page_id, _ = _seed_ready_page(storage)
    dive_release = asyncio.Event()

    async def slow_compile(self, *, book_id, page_id, force=False, stream=None):  # noqa: ANN001
        while not dive_release.is_set():
            await asyncio.sleep(0.01)
        page = self.storage.load_page(book_id, page_id)
        if page is None:
            raise ValueError("missing page")
        page.status = PageStatus.READY
        self.storage.save_page(page)
        return page

    monkeypatch.setattr(BookEngine, "compile_page", slow_compile)

    with _client(engine, monkeypatch) as client:
        before = storage.load_book(book_id)
        assert before is not None
        before_status = before.status

        resp = client.post(
            "/api/books/deep-dive",
            json={
                "book_id": book_id,
                "parent_page_id": page_id,
                "topic": "epsilon-delta",
            },
        )
        assert resp.status_code == 202
        sub = resp.json()["page"]
        assert sub["status"] == "generating"
        sub_id = sub["id"]

        after_book = storage.load_book(book_id)
        assert after_book is not None
        assert after_book.status == before_status

        cancelled = client.post(f"/api/books/{book_id}/pages/{sub_id}/cancel-op", json={})
        assert cancelled.status_code == 200
        assert cancelled.json()["page"]["status"] == "error"
        assert storage.load_page(book_id, sub_id) is not None


@pytest.mark.asyncio
async def test_get_page_reconciles_stale_generating_block(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book_id, page_id, block_id = _seed_ready_page(storage)
    page = storage.load_page(book_id, page_id)
    assert page is not None
    block = page.block_by_id(block_id)
    assert block is not None
    block.status = BlockStatus.GENERATING
    block.error = ""
    storage.save_page(page)

    with _client(engine, monkeypatch) as client:
        resp = client.get(f"/api/books/{book_id}/pages/{page_id}")
        assert resp.status_code == 200
        body = resp.json()["page"]["blocks"][0]
        assert body["status"] == "error"
        assert "Interrupted" in (body.get("error") or "")