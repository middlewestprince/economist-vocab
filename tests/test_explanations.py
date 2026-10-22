import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from economist_vocab.app import create_app
from economist_vocab.config import Paths
from economist_vocab.db import Database
from economist_vocab.explanations import Explanations, explanation_key
from test_api import CARD, setup
from test_sources import library, select


def test_key_ignores_whitespace_and_line_hyphens_but_preserves_meaning():
    key = explanation_key("juggernaut", "A juggernaut grew.")
    assert explanation_key(" jugger-\nnaut ", " A  juggernaut\ngrew. ") == key
    assert explanation_key("Juggernaut", "A juggernaut grew.") != key
    assert explanation_key("juggernaut", "A juggernaut fell.") != key
    assert explanation_key("juggernaut", "A juggernaut grew?") != key
    assert explanation_key("us", "US and us.") != explanation_key("US", "US and us.")


def test_reselection_uses_current_geometry_and_keeps_uncollected_explanation(setup):
    app, client, headers, source, selection, tutor = setup
    first = client.post("/api/analyze", headers=headers, json=selection).json()
    assert first["cache_hit"] is False
    moved = dict(selection, text=" juggernaut ", rects=[[v + 0.01 for v in r] for r in selection["rects"]])
    second = client.post("/api/analyze", headers=headers, json=moved).json()
    assert second["cache_hit"] is True and tutor.calls == 1
    assert second["card"] == first["card"]
    assert second["rects"] == moved["rects"]
    assert second["analysis_id"] != first["analysis_id"]
    assert client.get("/api/entries", headers=headers).json() == []
    prepared = client.post("/api/collect/prepare", headers=headers, json={
        "operation_id": "current-geometry-1", "analysis_id": second["analysis_id"],
        "attachment_key": "ABCD2345", "annotation_key": "BCDE3456"}).json()
    assert prepared["data"]["rects"] == moved["rects"]
    client.post("/api/collect/current-geometry-1/complete", headers=headers)
    saved = client.get("/api/entries", headers=headers).json()[0]
    assert saved["occurrences"][0]["rects"] == moved["rects"]
    assert saved["occurrences"][0]["zotero_url"].endswith("?page=1&annotation=BCDE3456")


def test_restart_and_provider_change_do_not_regenerate(setup):
    app, client, headers, source, selection, tutor = setup
    first = client.post("/api/analyze", headers=headers, json=selection).json()
    paths = app.state.paths
    paths.save_settings({"base_url": "https://another.example", "model": "different", "api_key_configured": False})
    class OfflineTutor:
        async def explain(self, *args):
            pytest.fail("A cached explanation must not access the provider or Keychain")
    restarted = TestClient(create_app(paths, OfflineTutor()))
    second = restarted.post("/api/analyze", headers=headers, json=selection).json()
    assert second["cache_hit"] and second["card"] == first["card"]
    assert second["ai_source"] == first["ai_source"]
    assert tutor.calls == 1


def test_same_sentence_different_expression_generates_a_separate_card(setup):
    _, client, headers, source, selection, tutor = setup
    first = client.post("/api/analyze", headers=headers, json=selection).json()
    other = dict(selection, text="market", rects=select(source, "market"))
    second = client.post("/api/analyze", headers=headers, json=other).json()
    assert second["context"]["quote"] == first["context"]["quote"]
    assert second["cache_hit"] is False and tutor.calls == 2


def test_new_sentence_and_source_keep_current_provenance(setup, monkeypatch):
    app, client, headers, source, selection, tutor = setup
    first = client.post("/api/analyze", headers=headers, json=selection).json()
    quote = "A different juggernaut prospered."
    def context(*args):
        return {"candidate_id": "another-sentence", "candidates": [{"id": "another-sentence",
            "quote": quote, "article_title": "Another synthetic article", "article_url": "https://example.com/another"}]}
    monkeypatch.setattr("economist_vocab.app.resolve_context", context)
    second = client.post("/api/analyze", headers=headers, json=selection).json()
    assert second["cache_hit"] is False and tutor.calls == 2
    other_source = dict(source, id="another-source", date="2026-01-08")
    app.state.db.put_source(other_source)
    current = dict(selection, source_id=other_source["id"], page_index=3, rects=[[1, 2, 3, 4]])
    third = client.post("/api/analyze", headers=headers, json=current).json()
    assert third["cache_hit"] and tutor.calls == 2
    assert third["source_id"] == other_source["id"] and third["issue_date"] == "2026-01-08"
    assert third["page_index"] == 3 and third["rects"] == current["rects"]
    assert third["context"]["article_title"] == "Another synthetic article"


def test_legacy_backfill_is_idempotent_and_preserves_edited_entries(setup):
    app, client, headers, _, selection, _ = setup
    old = client.post("/api/analyze", headers=headers, json=selection).json()
    db = app.state.db
    db.prepare("legacy-operation", "legacy-fingerprint", old, {"quote": old["context"]["quote"]})
    entry = db.complete("legacy-operation")["entry_id"]
    edited = dict(CARD, definition_zh="人工修改内容")
    db.update_entry(entry, edited, False)
    with db.connect() as conn:
        # Recreate the additive schema upgrade from a v0.4.1 database.
        conn.execute("DROP TABLE explanations")
        conn.execute("DELETE FROM meta WHERE key='explanations_backfilled'")
        conn.execute("INSERT INTO analyses VALUES('invalid-old-record','{}','2000')")
    upgraded = Database(db.path)
    key = explanation_key(selection["text"], old["context"]["quote"])
    assert upgraded.explanation(key)["card"] == old["card"]
    assert upgraded.entries()[0]["card"] == edited
    assert upgraded.analysis(old["analysis_id"]) == old
    Database(db.path)
    with upgraded.connect() as conn:
        assert conn.execute("SELECT count(*) FROM explanations").fetchone()[0] == 1


def test_concurrent_api_requests_only_generate_once(setup):
    app, _, headers, _, selection, tutor = setup
    async def scenario():
        original = tutor.explain
        async def slow(*args):
            await asyncio.sleep(0.03)
            return await original(*args)
        tutor.explain = slow
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            responses = await asyncio.gather(*[client.post("/api/analyze", headers=headers,
                json=dict(selection, rects=[[v + delta for v in r] for r in selection["rects"]])) for delta in [0, .01, .02]])
        assert all(r.status_code == 200 for r in responses)
        assert sum(not r.json()["cache_hit"] for r in responses) == 1
        assert tutor.calls == 1
    asyncio.run(scenario())


def test_failure_is_shared_then_a_retry_can_generate(tmp_path):
    async def scenario():
        paths = Paths(tmp_path / "app", tmp_path / "library")
        paths.initialize()
        db = Database(paths.database)
        class Tutor:
            calls = 0
            async def explain(self, *args):
                self.calls += 1
                await asyncio.sleep(0.01)
                if self.calls == 1:
                    raise ValueError("synthetic timeout")
                return CARD
        tutor = Tutor()
        cache = Explanations(db, tutor, paths)
        results = await asyncio.gather(cache.get("word", "A word."), cache.get("word", "A word."), return_exceptions=True)
        assert all(isinstance(r, ValueError) for r in results)
        assert tutor.calls == 1 and not cache.inflight
        assert db.explanation(explanation_key("word", "A word.")) is None
        result, hit = await cache.get("word", "A word.")
        assert result["card"] == CARD and not hit and tutor.calls == 2
    asyncio.run(scenario())


def test_closing_one_popup_does_not_cancel_shared_generation(tmp_path):
    async def scenario():
        paths = Paths(tmp_path / "app", tmp_path / "library")
        paths.initialize()
        started, release = asyncio.Event(), asyncio.Event()
        class Tutor:
            calls = 0
            async def explain(self, *args):
                self.calls += 1
                started.set()
                await release.wait()
                return CARD
        tutor = Tutor()
        cache = Explanations(Database(paths.database), tutor, paths)
        obsolete = asyncio.create_task(cache.get("word", "A word."))
        await started.wait()
        obsolete.cancel()
        with pytest.raises(asyncio.CancelledError):
            await obsolete
        fresh = asyncio.create_task(cache.get("word", "A word."))
        await asyncio.sleep(0)
        release.set()
        _, hit = await fresh
        assert hit and tutor.calls == 1
        assert not cache.inflight
    asyncio.run(scenario())
