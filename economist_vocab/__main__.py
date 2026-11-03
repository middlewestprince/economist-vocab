from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .config import PORT, Paths


def main():
    parser = argparse.ArgumentParser(description="Economist Vocab 本地服务")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "restore"])
    parser.add_argument("--home", type=Path)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    paths = Paths(**{k: v for k, v in vars(args).items() if k in {"home", "library"} and v})
    paths.initialize()
    lock = (paths.home / "service.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("服务已在运行；恢复前请先停止服务")
    if args.command == "restore":
        restore(paths, args.backup, parser)
    else:
        import uvicorn
        from .diagnostics import configure_ai_logging
        configure_ai_logging(paths.home)
        from .app import create_app
        uvicorn.run(create_app(paths), host="127.0.0.1", port=PORT, access_log=False, log_level="warning")


def restore(paths, backup, parser):
    if not backup or not backup.is_file():
        parser.error("请通过 --backup 指定备份文件")
    with sqlite3.connect(f"file:{backup}?mode=ro", uri=True) as src:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            parser.error("备份损坏")
        if src.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0] != "1":
            parser.error("备份版本不兼容")
        sources = [json.loads(r[0]) for r in src.execute("SELECT data FROM sources")]
        from .sources import sha256
        for s in sources:
            cached = backup.parent / "sources" / s["id"]
            if not cached.is_dir():
                parser.error("来源快照不齐全，请同时恢复备份旁的 sources 文件夹")
            if sha256(cached / "issue.pdf") != s["pdf_hash"] or (s.get("source_type") != "pdf" and sha256(cached / "issue.epub") != s["epub_hash"]):
                parser.error("来源快照校验失败")
        tmp = paths.home / "restore.tmp"
        with closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            for s in sources:
                target = paths.sources / s["id"]
                shutil.copytree(backup.parent / "sources" / s["id"], target, dirs_exist_ok=True)
                s.update(pdf=str(target / "issue.pdf"))
                if s.get('source_type') != 'pdf':
                    s['epub'] = str(target / 'issue.epub')
                dst.execute("UPDATE sources SET data=? WHERE id=?", (json.dumps(s, ensure_ascii=False), s["id"]))
            dst.commit()
    # Retain the old database as a recovery copy instead of deleting it.
    if paths.database.exists():
        from .db import Database
        Database(paths.database).backup(paths.home / "before-restore", force=True)
    for suffix in ("-wal", "-shm"):
        paths.database.with_name(paths.database.name + suffix).unlink(missing_ok=True)
    tmp.replace(paths.database)
    print("恢复完成。AI 密钥仍使用本机钥匙串；请重新启动服务。")


if __name__ == "__main__":
    main()

