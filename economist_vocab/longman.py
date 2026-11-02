"""Read the user's LDOCE5 Apple dictionary; never execute dictionary markup."""
from __future__ import annotations

import hashlib
import json
import plistlib
import sqlite3
import struct
import unicodedata
import zlib
import threading
from contextlib import closing
from pathlib import Path

from lxml import etree

from .sources import sha256

NS = "{http://www.apple.com/DTDs/DictionaryService-1.0.rng}"


def word_key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def integer(data, offset, size=4):
    if offset < 0 or offset + size > len(data):
        raise ValueError("朗文索引越界或被截断")
    return struct.unpack_from("<I" if size == 4 else "<H", data, offset)[0]


def body_entries(data):
    end, pos = 0x40 + integer(data, 0x40), 0x60
    if end > len(data):
        raise ValueError("朗文正文长度不完整")
    while pos < end:
        length = integer(data, pos)
        if length < 8 or pos + 4 + length > end or integer(data, pos + 4) != length - 4:
            raise ValueError("朗文正文块无效")
        decoder = zlib.decompressobj()
        raw = decoder.decompress(data[pos + 12:pos + 4 + length], 64 * 1024 * 1024)
        if not decoder.eof or decoder.unused_data or len(raw) != integer(data, pos + 8):
            raise ValueError("朗文正文解压校验失败")
        cursor = 0
        while cursor < len(raw):
            n = integer(raw, cursor)
            if not n or cursor + 4 + n > len(raw):
                raise ValueError("朗文词条长度无效")
            yield pos - 0x40, cursor, raw[cursor + 4:cursor + 4 + n]
            cursor += 4 + n
        pos += length + 4
    if pos != end:
        raise ValueError("朗文正文边界不一致")


def aliases(data):
    pos = 0x60
    end = 0x40 + integer(data, 0x40)
    if end > len(data):
        raise ValueError("朗文别名索引长度不完整")
    while pos < end:
        jump = integer(data, pos)
        boundary = pos + jump + 4
        if jump < 6 or boundary > end:
            raise ValueError("朗文别名分段无效")
        count, cursor, following = integer(data, pos + 8, 2), pos + 10, None
        for _ in range(count):
            integer(data, cursor, 2)
            cursor = following if following is not None else cursor + 2
            while integer(data, cursor, 2) == 0:
                cursor += 2
            size = integer(data, cursor, 2)
            cursor += 2
            following = cursor + size
            if following > boundary or size < 10:
                raise ValueError("朗文别名记录无效")
            chunk, block = integer(data, cursor), integer(data, cursor + 4)
            cursor += 10
            fields = []
            while cursor < following:
                n = integer(data, cursor, 2)
                cursor += 2
                if n % 2 or cursor + n > following:
                    raise ValueError("朗文别名文本无效")
                fields.append(data[cursor:cursor + n].decode("utf-16-le"))
                cursor += n
            if fields and fields[0]:
                yield word_key(fields[0]), block, chunk
        pos = boundary


def entry_record(xml):
    tree = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True))
    if tree.tag != NS + "entry" or not tree.get("id"):
        raise ValueError("朗文词条 XML 无效")
    for node in tree.xpath("//*[local-name()='script' or local-name()='style' or contains(concat(' ',normalize-space(@class),' '),' suppressed ')]"):
        if node.getparent() is not None:
            node.getparent().remove(node)
    def text(node):
        return " ".join("".join(node.itertext()).split())
    title = tree.get(NS + "title", "")
    senses, seen = [], set()
    for node in tree.xpath("//*[contains(concat(' ',normalize-space(@class),' '),' Sense ') or contains(concat(' ',normalize-space(@class),' '),' Subsense ')]"):
        definitions = []
        for definition in node.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' DEF ')]"):
            owner = next((p for p in definition.iterancestors() if set(p.get('class', '').split()) & {'Sense', 'Subsense'}), None)
            if owner is node:
                definitions.append(definition)
        en = " ".join(text(d) for d in definitions if not d.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' cn_txt ')]"))
        zh = " ".join(text(d) for d in definitions if d.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' cn_txt ')]"))
        if not en or (en, zh) in seen:
            continue
        seen.add((en, zh))
        sense_id = node.get("id") or tree.getroottree().getpath(node)
        identity = hashlib.sha256((tree.get('id') + ':' + sense_id).encode()).hexdigest()[:24]
        senses.append({"id": identity, "entry_id": tree.get('id'), "headword": title,
                       "definition_en": en, "definition_zh": zh})
    return {"id": tree.get('id'), "title": title, "text": text(tree), "senses": senses}


class Longman:
    def __init__(self, index: Path):
        self.index = index
        self.build_lock = threading.Lock()

    def status(self):
        if not self.index.exists():
            return {"ready": False}
        with closing(sqlite3.connect(f"file:{self.index}?mode=ro", uri=True)) as db:
            return dict(json.loads(db.execute("SELECT data FROM metadata").fetchone()[0]), ready=True)

    def build(self, bundle: Path):
        with self.build_lock:
            return self._build(bundle)

    def _build(self, bundle: Path):
        info = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
        if info.get('CFBundleIdentifier') != 'LDOCE5':
            raise ValueError("只支持当前 LDOCE5 朗文词典包")
        resources = bundle / 'Contents/Resources'
        body, keys = resources / 'Body.data', resources / 'KeyText.data'
        version = hashlib.sha256((sha256(body) + sha256(keys)).encode()).hexdigest()
        self.index.parent.mkdir(parents=True, exist_ok=True)
        temp = self.index.with_suffix('.building')
        temp.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(temp)) as db:
                db.executescript('CREATE TABLE entries(id TEXT PRIMARY KEY,data TEXT); CREATE TABLE addresses(block INTEGER,chunk INTEGER,id TEXT,PRIMARY KEY(block,chunk)); CREATE TABLE aliases(word TEXT,id TEXT,PRIMARY KEY(word,id)); CREATE TABLE metadata(data TEXT);')
                for block, chunk, xml in body_entries(body.read_bytes()):
                    record = entry_record(xml)
                    db.execute('INSERT INTO entries VALUES(?,?)', (record['id'], json.dumps(record, ensure_ascii=False)))
                    db.execute('INSERT INTO addresses VALUES(?,?,?)', (block, chunk, record['id']))
                for word, block, chunk in aliases(keys.read_bytes()):
                    address = db.execute('SELECT id FROM addresses WHERE block=? AND chunk=?', (block, chunk)).fetchone()
                    if not address:
                        raise ValueError('朗文别名引用了不存在的词条')
                    db.execute('INSERT OR IGNORE INTO aliases VALUES(?,?)', (word, address[0]))
                counts = {'entries': db.execute('SELECT count(*) FROM entries').fetchone()[0],
                          'aliases': db.execute('SELECT count(*) FROM aliases').fetchone()[0]}
                db.execute('INSERT INTO metadata VALUES(?)', (json.dumps(dict(counts, version=version, name='朗文 LDOCE5')),))
                db.commit()
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('朗文索引完整性校验失败')
            temp.replace(self.index)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        return self.status()

    def lookup(self, word):
        status = self.status()
        if not status['ready']:
            raise ValueError('请先在服务设置建立朗文索引')
        with closing(sqlite3.connect(f'file:{self.index}?mode=ro', uri=True)) as db:
            entries = [json.loads(r[0]) for r in db.execute('SELECT e.data FROM entries e JOIN aliases a ON e.id=a.id WHERE a.word=? ORDER BY e.id', (word_key(word),))]
        return {'version': status['version'], 'entries': entries,
                'candidates': [dict(s, dictionary_version=status['version'], dictionary_name='朗文 LDOCE5') for e in entries for s in e['senses']]}
