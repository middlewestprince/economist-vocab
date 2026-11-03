import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from economist_vocab.app import create_app
from economist_vocab.config import Paths
from test_sources import library, select

CARD = {"dictionary_evidence": [], "source_kind": "legacy_ai", "part_of_speech": "noun", "definition_en": "A powerful force in this invented example.",
        "definition_zh": "在这个虚构例句中指强大的力量。", "example_en": "The little team became a juggernaut.",
        "example_zh": "这支小队成了一股强大的力量。", "mini_note": "这里强调影响力。此为测试内容。", "category": "陌生词"}


class FakeTutor:
    calls = 0

    async def explain(self, text, quote):
        self.calls += 1
        assert "juggernaut" in quote
        return CARD


@pytest.fixture
def setup(library, tmp_path, monkeypatch):
    paths = Paths(tmp_path / "app", library)
    tutor = FakeTutor()
    app = create_app(paths, tutor)
    client = TestClient(app)
    headers = {"Authorization": "Bearer " + paths.token_path.read_text()}
    source = client.post("/api/import/2026-01-01", headers=headers).json()["source"]
    assert client.post("/api/sources/"+source["id"]+"/bind", headers=headers,
                       json={"attachment_key": "ABCD2345", "pdf_path": source["pdf"]}).status_code == 200
    selection = {"source_id": source["id"], "text": "juggernaut", "page_index": 0,
                 "rects": select(source, "juggernaut")}
    return app, client, headers, source, selection, tutor


def test_local_auth_and_cross_origin(setup):
    app, client, headers, *_ = setup
    assert client.get("/api/entries").status_code == 401
    assert client.get("/api/entries", headers={**headers, "Origin": "https://example.com"}).status_code == 403
    assert client.get("/api/entries", headers={**headers, "Host": "evil.example"}).status_code == 403
    assert client.get("/", headers=headers).status_code == 200
    assert "frame-ancestors 'none'" in client.get("/").headers["Content-Security-Policy"]


def test_view_analyze_save_retry_and_links(setup):
    app, client, headers, source, selection, tutor = setup
    context = client.post("/api/context", headers=headers, json=selection).json()
    assert context["status"] == "matched"
    analysis = client.post("/api/analyze", headers=headers, json=selection).json()
    assert analysis["status"] == "ready"
    assert not client.get("/api/entries", headers=headers).json()
    assert client.post("/api/analyze", headers=headers, json=selection).json()["analysis_id"] == analysis["analysis_id"]
    assert tutor.calls == 1
    payload = {"operation_id": "operation-test-0001", "analysis_id": analysis["analysis_id"],
               "attachment_key": "ABCD2345", "annotation_key": "BCDE3456"}
    first = client.post("/api/collect/prepare", headers=headers, json=payload).json()
    assert first["status"] == "pending"
    assert not client.get("/api/entries", headers=headers).json()
    # Even a new operation ID from a reopened popup resumes the same annotation.
    payload.update(operation_id="operation-test-0002", annotation_key="CDEF4567")
    retry = client.post("/api/collect/prepare", headers=headers, json=payload).json()
    assert retry["operation_id"] == first["operation_id"]
    assert retry["data"]["annotation_key"] == "BCDE3456"
    assert client.post("/api/collect/"+first["operation_id"]+"/complete", headers=headers).status_code == 200
    client.post("/api/collect/"+first["operation_id"]+"/complete", headers=headers)
    entries = client.get("/api/entries", headers=headers).json()
    assert len(entries) == 1 and len(entries[0]["occurrences"]) == 1
    assert entries[0]["occurrences"][0]["zotero_url"].endswith("?page=1&annotation=BCDE3456")
    assert entries[0]["batch"] == 1
    updated = dict(CARD, definition_zh="人工校对的释义")
    assert client.patch("/api/entries/"+entries[0]["id"], headers=headers, json={"card": updated, "archived": True}).status_code == 200
    assert not client.get("/api/entries", headers=headers).json()
    assert client.get("/api/entries?archived=true", headers=headers).json()[0]["card"]["definition_zh"] == "人工校对的释义"
    backup = client.post("/api/backup", headers=headers).json()
    assert backup["ok"]
    with sqlite3.connect(backup["path"]) as saved:
        assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert saved.execute("SELECT count(*) FROM occurrences WHERE status='saved'").fetchone()[0] == 1
    assert (Path(backup["path"]).parent / "sources" / source["id"] / "issue.epub").exists()
    assert not (Path(backup["path"]).parent / "token").exists()


def test_ai_failure_preserves_source_without_saving(setup):
    app, client, headers, source, selection, tutor = setup
    async def failed(*args):
        raise ValueError("测试模拟网络超时")
    tutor.explain = failed
    response = client.post("/api/analyze", headers=headers, json=selection)
    assert response.status_code == 400
    assert client.get("/api/entries", headers=headers).json() == []
    assert client.post("/api/context", headers=headers, json=selection).json()["status"] == "matched"


def test_invalid_coords_and_ai_endpoint(setup):
    _, client, headers, _, selection, _ = setup
    assert client.post("/api/context", headers=headers, json=dict(selection, rects=[[0, 0, 1]])).status_code == 422
    assert client.put("/api/settings", headers=headers, json={"base_url": "http://example.com", "model": "test"}).status_code == 422
    assert client.put("/api/settings", headers=headers, json={"base_url": "https://api.example.com", "model": "test"}).status_code == 200


def test_batch_51_and_supplement_not_counted(setup):
    app, *_ = setup
    db = app.state.db
    source = db.sources()[0]
    for index in range(51):
        analysis = {"text": f"expression {index}", "source_id": source["id"], "card": CARD}
        op = f"operation-{index:08}"
        db.prepare(op, op, analysis, {"quote": "Invented example."})
        db.complete(op)
    assert len(db.entries(batch=1)) == 50
    assert len(db.entries(batch=2)) == 1
    first = db.entries()[0]
    db.prepare("supplement-op", "new-quote", {"text": "expression 0", "source_id": source["id"], "card": CARD},
               {"quote": "Another invented example."}, first["id"])
    db.complete("supplement-op")
    assert len(db.entries()) == 51
    assert len(db.entries()[0]["occurrences"]) == 2



def test_ai_error_is_actionable_and_keeps_existing_plugin_detail(setup):
    from economist_vocab.ai import AIError
    _, client, headers, _, selection, tutor = setup
    async def busy(*args):
        error = AIError('provider_unavailable', 'AI 服务暂时繁忙（HTTP 503）', retryable=True, http_status=503)
        error.request_id = 'synthetic-request'
        raise error
    tutor.explain = busy
    r = client.post('/api/analyze', headers=headers, json=selection)
    assert r.status_code == 503
    assert r.json() == {'detail': 'AI 服务暂时繁忙（HTTP 503）', 'code': 'provider_unavailable', 'retryable': True, 'request_id': 'synthetic-request'}
    assert client.get('/api/entries', headers=headers).json() == []
