"""Book background proposal / spine generation lifecycle."""

from __future__ import annotations

import asyncio
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import book as book_router
from deeptutor.book.agents.ideation_agent import IdeationAgent
from deeptutor.book.agents.source_explorer import SourceExplorer
from deeptutor.book.agents.spine_synthesizer import SpineSynthesizer
from deeptutor.book.engine import BookEngine
from deeptutor.book.models import (
    Book,
    BookProposal,
    BookStatus,
    Chapter,
    ConceptEdge,
    ConceptGraph,
    ConceptNode,
    ExplorationReport,
    Spine,
)
import deeptutor.book.storage as storage_module
from deeptutor.multi_user.book_access import ResolvedBook
from deeptutor.services.path_service import PathService


def _engine(tmp_path, monkeypatch) -> tuple[BookEngine, storage_module.BookStorage]:
    service = PathService(workspace_root=tmp_path / "data")
    monkeypatch.setattr(storage_module, "get_path_service", lambda: service)
    storage_module._storages.clear()
    storage = storage_module.get_book_storage()
    return BookEngine(storage=storage), storage


def test_reconcile_stale_generating_proposal(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book = Book(id="bk_stale", title="Stale", status=BookStatus.GENERATING_PROPOSAL)
    storage.save_book(book)
    reconciled = engine.reconcile_stale_generation(book)
    assert reconciled.status == BookStatus.PROPOSAL_CANCELLED
    assert reconciled.metadata.get("proposal_interrupted") is True


@pytest.mark.asyncio
async def test_cancel_generation_keeps_saved_inputs(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    started = asyncio.Event()

    async def _slow_ideation(_self, *, ideation_context=None):
        started.set()
        await asyncio.sleep(30)
        return BookProposal(title="Finished")

    from deeptutor.book.agents import ideation_agent

    monkeypatch.setattr(ideation_agent.IdeationAgent, "process", _slow_ideation)
    book = await engine.start_create_book(user_intent="Build a short primer")
    assert book.status == BookStatus.GENERATING_PROPOSAL
    assert storage.load_inputs(book.id) is not None
    await started.wait()
    cancelled = await engine.cancel_generation(book.id)
    assert cancelled.status == BookStatus.PROPOSAL_CANCELLED
    assert cancelled.metadata.get("proposal_cancelled") is True
    assert storage.load_inputs(book.id) is not None


@pytest.mark.asyncio
async def test_save_book_if_active_blocks_after_cancel(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    book = Book(id="bk_guard", title="Guard", status=BookStatus.BUILDING_SPINE)
    storage.save_book(book)
    stale = Book(id="bk_guard", title="Guard", status=BookStatus.BUILDING_SPINE)
    cancelled = storage.load_book("bk_guard")
    assert cancelled is not None
    cancelled.status = BookStatus.DRAFT
    storage.save_book(cancelled)
    with pytest.raises(asyncio.CancelledError):
        engine._save_book_if_active(stale, BookStatus.BUILDING_SPINE)
    on_disk = storage.load_book("bk_guard")
    assert on_disk is not None
    assert on_disk.status == BookStatus.DRAFT


def _proposal() -> BookProposal:
    return BookProposal(
        title="Signals Primer",
        description="Short book",
        estimated_chapters=2,
    )


def _spine(book_id: str) -> Spine:
    chapters = [
        Chapter(id="ch_a", title="Intro", order=0),
        Chapter(id="ch_b", title="Deep", order=1),
    ]
    graph = ConceptGraph(
        nodes=[ConceptNode(id="a", label="A", chapter_id="ch_a")],
        edges=[ConceptEdge(src="a", dst="a")],
    )
    return Spine(book_id=book_id, chapters=chapters, concept_graph=graph)


def _wire_spine_pipeline(monkeypatch) -> None:
    async def fake_ideation(_self, ideation_context):  # noqa: ANN001
        return _proposal()

    async def fake_explore(self, *, book_id, proposal, inputs, stream=None):  # noqa: ANN001
        return ExplorationReport(book_id=book_id, queries=["q"], coverage={}, candidate_concepts=[])

    async def fake_synthesize(self, *, book_id, proposal, exploration, on_round=None):  # noqa: ANN001
        return _spine(book_id)

    monkeypatch.setattr(IdeationAgent, "process", fake_ideation)
    monkeypatch.setattr(SourceExplorer, "explore", fake_explore)
    monkeypatch.setattr(SpineSynthesizer, "synthesize", fake_synthesize)


async def _wait_generation(engine: BookEngine, book_id: str, timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = engine._generation_tasks.get(book_id)
        if task is None or task.done():
            return
        await asyncio.sleep(0.05)
    raise TimeoutError(f"background task for {book_id} did not finish")


def _resolved(engine: BookEngine) -> ResolvedBook:
    return ResolvedBook(
        engine=engine,
        source="own",
        permission="edit",
        can_edit=True,
        can_delete=True,
        learning=engine.storage,
    )


@pytest.mark.asyncio
async def test_start_confirm_proposal_persists_spine_and_status(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    _wire_spine_pipeline(monkeypatch)
    book = Book(id="bk_spine", title="Draft", status=BookStatus.DRAFT, proposal=_proposal())
    storage.save_book(book)
    await engine.start_confirm_proposal(book_id=book.id)
    await _wait_generation(engine, book.id)
    on_disk = storage.load_book(book.id)
    assert on_disk is not None
    assert on_disk.status == BookStatus.SPINE_READY
    spine = storage.load_spine(book.id)
    assert spine is not None
    assert len(spine.chapters) == 2


@pytest.mark.asyncio
async def test_retry_proposal_after_cancel_restores_draft(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    _wire_spine_pipeline(monkeypatch)
    book = await engine.start_create_book(user_intent="Retry me")
    await engine.cancel_generation(book.id)
    assert storage.load_book(book.id).status == BookStatus.PROPOSAL_CANCELLED
    await engine.retry_proposal(book.id)
    await _wait_generation(engine, book.id)
    restored = storage.load_book(book.id)
    assert restored is not None
    assert restored.status == BookStatus.DRAFT
    assert restored.proposal is not None
    assert restored.proposal.title == "Signals Primer"


@pytest.mark.asyncio
async def test_book_async_routes_via_http(tmp_path, monkeypatch) -> None:
    engine, storage = _engine(tmp_path, monkeypatch)
    _wire_spine_pipeline(monkeypatch)
    monkeypatch.setattr(book_router, "get_book_engine", lambda: engine)
    monkeypatch.setattr(book_router, "can_create_book", lambda: True)
    monkeypatch.setattr(book_router, "resolve_book", lambda _bid: _resolved(engine))
    monkeypatch.setattr(
        book_router,
        "_resolve_book_or_404",
        lambda book_id, edit=False: _resolved(engine),  # noqa: ARG005
    )

    app = FastAPI()
    app.include_router(book_router.router, prefix="/api")
    with TestClient(app) as client:
        started = client.post("/api/books/start", json={"user_intent": "HTTP book"})
        assert started.status_code == 202, started.text
        book_id = started.json()["book"]["id"]
        await _wait_generation(engine, book_id)
        draft = storage.load_book(book_id)
        assert draft is not None
        assert draft.status == BookStatus.DRAFT
        assert draft.proposal is not None

        cancelled = storage.load_book(book_id)
        assert cancelled is not None
        cancelled.status = BookStatus.PROPOSAL_CANCELLED
        storage.save_book(cancelled)
        retry = client.post(f"/api/books/{book_id}/retry-proposal")
        assert retry.status_code == 202, retry.text
        await _wait_generation(engine, book_id)

        confirm = client.post(
            f"/api/books/{book_id}/confirm-proposal/start",
            json={"book_id": book_id, "proposal": draft.proposal.model_dump()},
        )
        assert confirm.status_code == 202, confirm.text
        await _wait_generation(engine, book_id)
        assert storage.load_book(book_id).status == BookStatus.SPINE_READY

        spine_book = Book(
            id="bk_cancel_spine",
            title="Spine",
            status=BookStatus.DRAFT,
            proposal=_proposal(),
        )
        storage.save_book(spine_book)
        started_spine = await engine.start_confirm_proposal(book_id=spine_book.id)
        assert started_spine.status == BookStatus.BUILDING_SPINE
        cancel = client.post(f"/api/books/{spine_book.id}/cancel-generation")
        assert cancel.status_code == 200, cancel.text
        cancelled_spine = storage.load_book(spine_book.id)
        assert cancelled_spine is not None
        assert cancelled_spine.status == BookStatus.DRAFT
        assert cancelled_spine.proposal is not None