from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import shutil
import sqlite3
import threading
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__
from .ai import AIError, Tutor, save_key
from .config import PORT, Paths
from .db import Database
from .longman import Longman
from .papers import import_paper, MAX_PDF_BYTES
from .explanations import Explanations, explanation_key
from .models import Analyze, Edit, Prepare, Selection, Settings
from .sources import discover, import_source, normalized, resolve_context, sha256

STATIC = Path(__file__).parent / "static"
logger = logging.getLogger("economist_vocab")


def dictionary_url(text):
    return "http://127.0.0.1:17863/?lookup=" + quote(text)


def create_app(paths: Paths | None = None, tutor=None):
    paths = paths or Paths()
    paths.initialize()
    db = Database(paths.database)
    tutor = tutor or Tutor(paths)
    longman = Longman(paths.home / "longman.sqlite3")
    explanations = Explanations(db, tutor, paths, longman)
    token = paths.token_path.read_text().strip()
    backup_error = None
    backup_lock = threading.Lock()

    def backup():
        with backup_lock:
            return make_backup()

    def make_backup():
        nonlocal backup_error
        try:
            folder = paths.library / "vocab-backups"
            # Freeze the database before deciding which source snapshots it references.
            # An import may finish concurrently, but cannot enter this frozen bundle.
            snapshot = db.backup(paths.home / "backup-stage")
            with sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True) as frozen:
                source_records = [json.loads(row[0]) for row in frozen.execute("SELECT data FROM sources")]
            for source in source_records:
                target = folder / "sources" / source["id"]
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temp = target.with_name(target.name + ".tmp")
                    shutil.copytree(Path(source["pdf"]).parent, temp, dirs_exist_ok=True)
                    temp.rename(target)
            folder.mkdir(parents=True, exist_ok=True)
            result = folder / snapshot.name
            temp = result.with_suffix(".tmp")
            shutil.copyfile(snapshot, temp)
            temp.replace(result)
            shutil.copyfile(snapshot.with_suffix(".json"), result.with_suffix(".json"))
            backup_error = None
            return result
        except (OSError, ValueError) as exc:
            backup_error = "iCloud 备份暂时失败，本机数据已保存；请检查 iCloud 文件夹后重试。"
            logger.warning("Backup unavailable: %s", type(exc).__name__)
            return None

    async def backup_loop():
        while True:
            await asyncio.sleep(1800)
            await run_in_threadpool(backup)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(backup_loop())
        yield
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await explanations.close()

    app = FastAPI(title="Economist Vocab", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db = db
    app.state.paths = paths
    app.state.backup = backup

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = request.headers.get("host", "").split(":")[0]
        origin = request.headers.get("origin")
        if host not in {"127.0.0.1", "localhost", "testserver"}:
            return JSONResponse({"detail": "仅支持本机访问"}, status_code=403)
        if origin and origin not in {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}", "http://testserver"}:
            return JSONResponse({"detail": "跨站请求已拒绝"}, status_code=403)
        try:
            if int(request.headers.get("content-length", "0")) > (MAX_PDF_BYTES if request.url.path == "/api/papers/upload" else 128 * 1024):
                return JSONResponse({"detail": "请求过大"}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "无效请求"}, status_code=400)
        if request.url.path.startswith("/api/"):
            supplied = request.headers.get("authorization", "").removeprefix("Bearer ")
            if not secrets.compare_digest(supplied.encode(), token.encode()):
                return JSONResponse({"detail": "请从本机打开词库，或重新启动插件"}, status_code=401)
        response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"})
        return response

    @app.exception_handler(AIError)
    async def ai_failure(request, exc):
        # Keep detail compatible with installed plugins; add machine-readable diagnostics.
        return JSONResponse({"detail": str(exc), "code": exc.code,
                             "retryable": exc.retryable, "request_id": exc.request_id},
                            status_code=503 if exc.retryable else 400)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    def require_source(identity):
        source = db.source(identity)
        if not source:
            raise HTTPException(404, "期刊尚未导入，请先打开词库网页导入期刊")
        return source

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text().replace("__APP_TOKEN__", token)

    @app.get("/api/status")
    def status():
        # Opening a notebook must not trigger a Keychain permission dialog.
        configured = bool(paths.settings().get("api_key_configured"))
        return {"version": __version__, "ai_configured": configured, "key_error": None,
                "settings": paths.settings(), "backup_warning": backup_error,
                "pending": len(db.pending())}

    @app.get("/api/settings")
    def settings():
        return paths.settings()

    @app.put("/api/settings")
    def update_settings(body: Settings):
        previous = paths.settings()
        if body.api_key:
            save_key(body.api_key)
        same_provider = urlparse(previous["base_url"]).netloc == urlparse(body.base_url).netloc
        values = body.model_dump(exclude={"api_key"})
        values["api_key_configured"] = bool(body.api_key) or (same_provider and previous.get("api_key_configured", False))
        paths.save_settings(values)
        return {"ok": True}

    @app.get("/api/dictionary/status")
    def dictionary_status():
        return longman.status()

    @app.post("/api/dictionary/build")
    def dictionary_build():
        bundle = paths.library / "Apple词典分享/LDOCE5.dictionary"
        return longman.build(bundle)

    @app.get("/api/dictionary/lookup")
    def dictionary_lookup(q: str):
        if len(q) > 600:
            raise ValueError("请选择较短的表达")
        return longman.lookup(q)

    @app.get("/api/papers")
    def papers():
        return [s for s in db.sources() if s.get("collection") == "papers"]

    @app.post("/api/papers/upload")
    async def upload_paper(request: Request, tasks: BackgroundTasks, title: str = "", filename: str = "paper.pdf"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", dir=paths.home) as f:
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_PDF_BYTES:
                    raise HTTPException(413, "PDF 不能超过 100 MB")
                f.write(chunk)
            f.flush()
            source = await run_in_threadpool(import_paper, Path(f.name), paths.sources, title, filename)
        db.put_source(source)
        tasks.add_task(backup)
        return source

    @app.patch("/api/sources/{identity}")
    def rename_source(identity: str, body: dict, tasks: BackgroundTasks):
        db.rename_source(identity, body.get('title', ''))
        tasks.add_task(backup)
        return {'ok': True}

    @app.post("/api/papers/match")
    def match_paper(body: dict):
        source = require_source(body.get('source_id'))
        path = Path(body.get('pdf_path', ''))
        return {'matches': path.is_file() and sha256(path) == source['pdf_hash']}

    @app.post("/api/papers/enable")
    def enable_paper(body: dict, tasks: BackgroundTasks):
        key = body.get("attachment_key", "")
        if not re.fullmatch(r"[A-Z0-9]{8}", key):
            raise ValueError("无效附件键")
        source = import_paper(Path(body.get("pdf_path", "")), paths.sources, body.get("title", ""))
        db.put_source(source)
        db.bind(source["id"], key)
        tasks.add_task(backup)
        return source

    @app.get("/api/issues")
    def issues():
        imported = {s["id"]: s for s in db.sources()}
        return [{**s, "imported": s.get("id") in imported,
                 "attachment_key": imported.get(s.get("id"), {}).get("attachment_key")} for s in discover(paths.library)]

    @app.post("/api/import/{date}")
    def register(date: str, tasks: BackgroundTasks):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError("无效日期")
        source = import_source(paths.library, paths.sources, date)
        db.put_source(source)
        tasks.add_task(backup)
        return {"source": source, "message": "已登记，Zotero 打开后会接收固定版本（通常 10 秒内）"}

    @app.get("/api/plugin/sources")
    def pending_sources():
        return db.sources(pending=True)

    @app.post("/api/sources/{identity}/bind")
    def bind(identity: str, body: dict):
        source = require_source(identity)
        key = body.get("attachment_key", "")
        path = Path(body.get("pdf_path", ""))
        if not re.fullmatch(r"[A-Z0-9]{8}", key) or not path.is_file() or sha256(path) != source["pdf_hash"]:
            raise ValueError("Zotero 附件与原始来源版本不一致")
        db.bind(identity, key)
        return {"ok": True}

    @app.post("/api/identify")
    def identify(body: dict):
        path = Path(body.get("pdf_path", ""))
        if not path.is_file() or path.suffix.lower() != ".pdf":
            raise ValueError("无法读取当前 PDF 附件")
        fingerprint = sha256(path)
        matches = [s for s in db.sources() if s['pdf_hash'] == fingerprint]
        key = body.get('attachment_key')
        source = next((s for s in matches if key and db.bound(s['id'], key)), None)
        if source is None and len(matches) == 1:
            source = matches[0]
        if not source:
            raise ValueError("当前 PDF 尚未登记，请从词库网页导入对应期刊")
        return {"source_id": source["id"], "pdf_hash": fingerprint}

    @app.post("/api/context")
    def context(body: Selection):
        source = require_source(body.source_id)
        return resolve_context(source, body.text, body.page_index, body.rects, body.next_page_rects)

    @app.post("/api/analyze")
    async def analyze(body: Analyze, tasks: BackgroundTasks):
        source = require_source(body.source_id)
        match = await run_in_threadpool(resolve_context, source, body.text, body.page_index, body.rects, body.next_page_rects)
        candidate_id = body.candidate_id or match["candidate_id"]
        chosen = next((c for c in match["candidates"] if c["id"] == candidate_id), None)
        if not chosen:
            return match
        explanation, cache_hit = await explanations.get(body.text, chosen["quote"])
        # This snapshot still belongs to the current location, even when its card is reused.
        identity = hashlib.sha256(json.dumps([explanation_key(body.text, chosen["quote"]),
                                  body.model_dump(), chosen["id"]], sort_keys=True).encode()).hexdigest()
        result = {"status": "ready", "analysis_id": identity, "source_id": source["id"],
                  "text": body.text, "card": explanation["card"], "context": chosen,
                  "page_index": body.page_index, "rects": body.rects, "next_page_rects": body.next_page_rects,
                  "issue_date": source["date"], "dictionary_url": dictionary_url(body.text),
                  "ai_source": explanation["ai_source"], "cache_hit": cache_hit,
                  "collection": source.get("collection", "economist"), "source_title": source.get("title", ""), "duplicates": db.duplicates(body.text, source.get("collection", "economist"))}
        db.cache_analysis(identity, result)
        if not cache_hit:
            tasks.add_task(backup)
        return result

    @app.post("/api/collect/prepare")
    def prepare(body: Prepare):
        analysis = db.analysis(body.analysis_id)
        if not analysis:
            raise ValueError("讲解已失效，请重新查询")
        source = require_source(analysis["source_id"])
        if not db.bound(source["id"], body.attachment_key):
            raise ValueError("来源附件未关联或已变化，请重新导入期刊")
        if sha256(Path(source["pdf"])) != source["pdf_hash"]:
            raise ValueError("来源版本已变化")
        fingerprint = hashlib.sha256(json.dumps([analysis.get("collection", "economist"), analysis["source_id"], body.attachment_key,
                     analysis["page_index"], analysis["rects"], analysis["next_page_rects"],
                     normalized(analysis["text"])], sort_keys=True).encode()).hexdigest()
        occurrence = {"attachment_key": body.attachment_key, "annotation_key": body.annotation_key,
                      "page_index": analysis["page_index"], "rects": analysis["rects"],
                      "next_page_rects": analysis["next_page_rects"], "quote": analysis["context"]["quote"],
                      "article_title": analysis["context"]["article_title"], "article_url": analysis["context"]["article_url"],
                      "issue_date": analysis["issue_date"], "source_type": source.get("source_type", "economist"), "pdf_hash": source["pdf_hash"]}
        return db.prepare(body.operation_id, fingerprint, analysis, occurrence, body.target_entry_id)

    @app.post("/api/collect/{operation_id}/complete")
    def complete(operation_id: str, tasks: BackgroundTasks):
        result = db.complete(operation_id)
        tasks.add_task(backup)
        return result

    @app.get("/api/entries")
    def entries(q: str = "", batch: int | None = None, category: str | None = None, archived: bool = False, collection: str = "economist"):
        result = db.entries(q[:300], batch, category, archived, collection)
        for entry in result:
            entry["dictionary_url"] = dictionary_url(entry["term"])
            for o in entry["occurrences"]:
                base = f"zotero://open-pdf/library/items/{o['attachment_key']}?page={o['page_index']+1}"
                o["page_url"] = base
                o["zotero_url"] = base + f"&annotation={o['annotation_key']}"
        return result

    @app.patch("/api/entries/{identity}")
    def edit(identity: str, body: Edit, tasks: BackgroundTasks, collection: str = "economist"):
        db.update_entry(identity, body.card.model_dump(), body.archived, collection)
        tasks.add_task(backup)
        return {"ok": True}

    @app.get("/api/pending")
    def pending(collection: str = "economist"):
        return db.pending(collection)

    @app.post("/api/backup")
    def manual_backup():
        path = backup()
        if not path:
            raise ValueError(backup_error)
        return {"ok": True, "path": str(path)}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app

