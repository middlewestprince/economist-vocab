from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .sources import normalized


def now():
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.backup_lock = threading.Lock()
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                INSERT OR IGNORE INTO meta VALUES('schema','1');
                INSERT OR IGNORE INTO meta VALUES('revision','0');
                CREATE TABLE IF NOT EXISTS sources(
                    id TEXT PRIMARY KEY,data TEXT NOT NULL,attachment_key TEXT,
                    import_requested INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS analyses(id TEXT PRIMARY KEY,data TEXT NOT NULL,created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS explanations(id TEXT PRIMARY KEY,data TEXT NOT NULL,created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS entries(
                    id TEXT PRIMARY KEY,term TEXT NOT NULL,term_key TEXT NOT NULL,
                    card TEXT NOT NULL,sequence INTEGER UNIQUE,archived INTEGER DEFAULT 0,
                    created TEXT NOT NULL,updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS occurrences(
                    operation_id TEXT PRIMARY KEY,fingerprint TEXT UNIQUE NOT NULL,
                    entry_id TEXT NOT NULL REFERENCES entries(id),source_id TEXT NOT NULL REFERENCES sources(id),
                    data TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS entry_term ON entries(term_key);
            """)
            self.backfill_explanations(db)

    def backfill_explanations(self, db):
        if db.execute("SELECT 1 FROM meta WHERE key='explanations_backfilled'").fetchone():
            return
        from .explanations import explanation_key
        from .models import Card
        inserted = 0
        # Prefer the last explanation the reader saw before upgrading.
        for row in db.execute("SELECT data,created FROM analyses ORDER BY created DESC,id DESC").fetchall():
            try:
                old = json.loads(row["data"])
                text, quote = old["text"], old["context"]["quote"]
                if not isinstance(text, str) or not text.strip() or not isinstance(quote, str) or not quote.strip():
                    continue
                card = Card.model_validate(old["card"]).model_dump()
                result = {"card": card, "ai_source": old["ai_source"]}
                identity = explanation_key(text, quote)
            except (ValueError, KeyError, TypeError):
                continue
            inserted += db.execute("INSERT OR IGNORE INTO explanations VALUES(?,?,?)",
                                   (identity, json.dumps(result, ensure_ascii=False), row["created"])).rowcount
        db.execute("INSERT INTO meta VALUES('explanations_backfilled','1')")
        if inserted:
            self.changed(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def changed(db):
        db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='revision'")

    def put_source(self, source):
        with self.connect() as db:
            db.execute("INSERT INTO sources(id,data) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET import_requested=1",
                       (source["id"], json.dumps(source, ensure_ascii=False)))
            self.changed(db)

    def sources(self, pending=False):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM sources" + (" WHERE import_requested=1" if pending else "") + " ORDER BY rowid DESC").fetchall()
        return [dict(json.loads(r["data"]), attachment_key=r["attachment_key"], import_requested=bool(r["import_requested"])) for r in rows]

    def source(self, source_id):
        return next((s for s in self.sources() if s["id"] == source_id), None)

    def bind(self, source_id, key):
        with self.connect() as db:
            db.execute("UPDATE sources SET attachment_key=?,import_requested=0 WHERE id=?", (key, source_id))
            self.changed(db)

    def analysis(self, identity):
        with self.connect() as db:
            row = db.execute("SELECT data FROM analyses WHERE id=?", (identity,)).fetchone()
        return json.loads(row[0]) if row else None

    def cache_analysis(self, identity, data):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO analyses VALUES(?,?,?)", (identity, json.dumps(data, ensure_ascii=False), now()))

    def explanation(self, identity):
        with self.connect() as db:
            row = db.execute("SELECT data FROM explanations WHERE id=?", (identity,)).fetchone()
        return json.loads(row[0]) if row else None

    def cache_explanation(self, identity, data):
        with self.connect() as db:
            inserted = db.execute("INSERT OR IGNORE INTO explanations VALUES(?,?,?)",
                                  (identity, json.dumps(data, ensure_ascii=False), now())).rowcount
            if inserted:
                self.changed(db)

    def duplicates(self, term):
        with self.connect() as db:
            return [{"id": r["id"], "term": r["term"], "card": json.loads(r["card"])} for r in db.execute(
                "SELECT * FROM entries WHERE term_key=? AND sequence IS NOT NULL ORDER BY sequence", (normalized(term),))]

    def prepare(self, operation_id, fingerprint, analysis, occurrence, target_entry=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM occurrences WHERE operation_id=? OR fingerprint=?", (operation_id, fingerprint)).fetchone()
            if existing:
                return dict(existing, data=json.loads(existing["data"]))
            if target_entry:
                row = db.execute("SELECT term_key FROM entries WHERE id=? AND sequence IS NOT NULL", (target_entry,)).fetchone()
                if not row or row[0] != normalized(analysis["text"]):
                    raise ValueError("请选择同一表达的已有用法")
                entry_id = target_entry
            else:
                entry_id = str(uuid4())
                db.execute("INSERT INTO entries(id,term,term_key,card,created,updated) VALUES(?,?,?,?,?,?)",
                           (entry_id, analysis["text"], normalized(analysis["text"]), json.dumps(analysis["card"], ensure_ascii=False), now(), now()))
            payload = json.dumps(occurrence, ensure_ascii=False)
            db.execute("INSERT INTO occurrences VALUES(?,?,?,?,?,'pending',?)",
                       (operation_id, fingerprint, entry_id, analysis["source_id"], payload, now()))
            self.changed(db)
            return {"operation_id": operation_id, "entry_id": entry_id, "data": occurrence, "status": "pending"}

    def complete(self, operation_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            op = db.execute("SELECT * FROM occurrences WHERE operation_id=?", (operation_id,)).fetchone()
            if not op:
                raise ValueError("收藏操作不存在")
            if op["status"] != "saved":
                db.execute("UPDATE entries SET sequence=(SELECT COALESCE(MAX(sequence),0)+1 FROM entries),updated=? WHERE id=? AND sequence IS NULL", (now(), op["entry_id"]))
                db.execute("UPDATE occurrences SET status='saved' WHERE operation_id=?", (operation_id,))
                self.changed(db)
            return {"entry_id": op["entry_id"], "status": "saved"}

    def entries(self, query="", batch=None, category=None, archived=False):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM entries WHERE sequence IS NOT NULL AND archived=? ORDER BY sequence", (int(archived),)).fetchall()
            results = []
            for r in rows:
                card = json.loads(r["card"])
                b = (r["sequence"] - 1) // 50 + 1
                if batch is not None and b != batch:
                    continue
                if category and card.get("category") != category:
                    continue
                occurrences = [dict(json.loads(o["data"]), operation_id=o["operation_id"], source_id=o["source_id"], status=o["status"]) for o in db.execute(
                    "SELECT * FROM occurrences WHERE entry_id=? AND status='saved' ORDER BY created", (r["id"],))]
                text = r["term"] + " " + json.dumps(card, ensure_ascii=False) + " " + " ".join(o["quote"] for o in occurrences)
                if normalized(query) not in normalized(text):
                    continue
                results.append({"id": r["id"], "term": r["term"], "card": card, "batch": b,
                                "sequence": r["sequence"], "archived": bool(r["archived"]), "occurrences": occurrences})
        return results

    def update_entry(self, identity, card, archived):
        with self.connect() as db:
            row = db.execute("SELECT id FROM entries WHERE id=? AND sequence IS NOT NULL", (identity,)).fetchone()
            if not row:
                raise ValueError("词条不存在")
            db.execute("UPDATE entries SET card=?,archived=?,updated=? WHERE id=?", (json.dumps(card, ensure_ascii=False), int(archived), now(), identity))
            self.changed(db)

    def pending(self):
        with self.connect() as db:
            return [{"operation_id": r["operation_id"], "entry_id": r["entry_id"], "term": r["term"], **json.loads(r["data"])} for r in db.execute(
                "SELECT o.*,e.term FROM occurrences o JOIN entries e ON e.id=o.entry_id WHERE status='pending'")]

    def backup(self, folder: Path, force=False):
        with self.backup_lock, self.connect() as db:
            revision = db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]
            folder.mkdir(parents=True, exist_ok=True)
            # UTC+8 daily name is independent of the host timezone.
            from datetime import timedelta
            day = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
            path = folder / f"vocab-{day}.sqlite3"
            meta = path.with_suffix(".json")
            if not force and path.exists() and meta.exists() and json.loads(meta.read_text()).get("revision") == revision:
                return path
            tmp = path.with_suffix(".tmp")
            with closing(sqlite3.connect(tmp)) as dest:
                db.backup(dest)
                dest.execute("PRAGMA journal_mode=DELETE")
                if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("备份完整性检查失败")
            tmp.replace(path)
            meta.write_text(json.dumps({"schema": 1, "revision": revision, "created": now()}))
            return path

