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
    backup = app.state.backup()
    restored_home = tmp_path / "restored-app"
    result = subprocess.run([sys.executable, "-m", "economist_vocab", "restore", "--home", str(restored_home),
                             "--library", str(library), "--backup", str(backup)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    restored = Database(restored_home / "vocab.sqlite3")
    assert restored.entries()[0]["term"] == "synthetic"
    restored_source = restored.sources()[0]
    assert Path(restored_source["pdf"]).is_file()
    assert str(restored_home) in restored_source["pdf"]
    assert (restored_home / "token").read_text() != paths.token_path.read_text()
    assert not (backup.parent / "settings.json").exists()

