import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from economist_vocab.config import Paths
from economist_vocab.db import Database
from economist_vocab.sources import import_source
from test_sources import library
from test_api import CARD


def test_restore_full_snapshot_without_credentials(library, tmp_path):
    paths = Paths(tmp_path / "original-app", library)
    paths.initialize()
    db = Database(paths.database)
    source = import_source(library, paths.sources, "2026-01-01")
    db.put_source(source)
    analysis = {"text": "synthetic", "source_id": source["id"], "card": CARD}
    db.prepare("test-operation", "test-fingerprint", analysis, {"quote": "Synthetic source.", "page_index": 0})
    db.complete("test-operation")
    from economist_vocab.app import create_app
    app = create_app(paths, object())
    from economist_vocab.explanations import explanation_key
    cache_key = explanation_key("uncollected", "An uncollected expression.")
    db.cache_explanation(cache_key, {"card": CARD, "ai_source": {"model": "synthetic"}})
    backup = app.state.backup()
    restored_home = tmp_path / "restored-app"
    result = subprocess.run([sys.executable, "-m", "economist_vocab", "restore", "--home", str(restored_home),
                             "--library", str(library), "--backup", str(backup)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    restored = Database(restored_home / "vocab.sqlite3")
    assert restored.entries()[0]["term"] == "synthetic"
    assert restored.explanation(cache_key)["card"] == CARD
    restored_source = restored.sources()[0]
    assert Path(restored_source["pdf"]).is_file()
    assert str(restored_home) in restored_source["pdf"]
    assert (restored_home / "token").read_text() != paths.token_path.read_text()
    assert not (backup.parent / "settings.json").exists()


def test_backup_sources_follow_the_frozen_database(library, tmp_path, monkeypatch):
    """A concurrent import must not make a database backup reference uncopied files."""
    import shutil
    from economist_vocab.app import create_app
    paths = Paths(tmp_path / "app", library)
    app = create_app(paths, object())
    db = app.state.db
    first = import_source(library, paths.sources, "2026-01-01")
    db.put_source(first)
    original_copy = shutil.copytree
    second_id = "b" * 32
    def concurrent_import(src, dst, **kwargs):
        # It completes after source enumeration but before publishing the bundle.
        if not db.source(second_id):
            db.put_source(dict(first, id=second_id))
        return original_copy(src, dst, **kwargs)
    monkeypatch.setattr("economist_vocab.app.shutil.copytree", concurrent_import)
    path = app.state.backup()
    assert db.source(second_id)
    with sqlite3.connect(path) as frozen:
        ids = [r[0] for r in frozen.execute("SELECT id FROM sources")]
    assert ids == [first["id"]]
    assert all((path.parent / "sources" / identity).is_dir() for identity in ids)


def test_viewing_an_uncollected_explanation_updates_an_existing_backup(library, tmp_path):
    from economist_vocab.app import create_app
    from economist_vocab.explanations import explanation_key
    paths = Paths(tmp_path / "app", library)
    app = create_app(paths, object())
    db = app.state.db
    path = app.state.backup()
    before = json.loads(path.with_suffix(".json").read_text())["revision"]
    key = explanation_key("word", "An invented word.")
    db.cache_explanation(key, {"card": CARD, "ai_source": {"model": "synthetic"}})
    assert not db.entries()
    assert app.state.backup() == path
    assert json.loads(path.with_suffix(".json").read_text())["revision"] != before
    with sqlite3.connect(path) as frozen:
        assert frozen.execute("SELECT count(*) FROM explanations WHERE id=?", (key,)).fetchone()[0] == 1

