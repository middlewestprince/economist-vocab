from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LIBRARY = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/economist"
DEFAULT_HOME = Path.home() / "Library/Application Support/EconomistVocab"
PORT = 17863


@dataclass
class Paths:
    home: Path = DEFAULT_HOME
    library: Path = DEFAULT_LIBRARY

    def initialize(self):
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.home, 0o700)
        self.sources.mkdir(exist_ok=True)
        if not self.token_path.exists():
            fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_urlsafe(32))

    @property
    def sources(self):
        return self.home / "sources"

    @property
    def token_path(self):
        return self.home / "token"

    @property
    def database(self):
        return self.home / "vocab.sqlite3"

    def settings(self):
        defaults = {"base_url": "https://api.deepseek.com", "model": "deepseek-flash", "api_key_configured": False}
        p = self.home / "settings.json"
        if p.exists():
            defaults.update(json.loads(p.read_text()))
        return defaults

    def save_settings(self, values):
        p = self.home / "settings.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(values, ensure_ascii=False, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(p)

