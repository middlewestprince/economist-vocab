from __future__ import annotations

import hashlib
import json
import re
import shutil
import unicodedata
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import pymupdf as fitz
from lxml import etree, html


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def normalized(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'}))
    return " ".join(text.casefold().split())


def sentence_parts(text: str) -> list[str]:
    # Do not let a small set of common abbreviations split a sentence.
    text = " ".join(text.split())
    protected = re.sub(r"\b(?:Mr|Mrs|Ms|Dr|Prof|St|vs|etc)\.", lambda m: m[0][:-1] + "\u2024", text)
    return [p.replace("\u2024", ".") for p in re.split(r"(?<=[.!?])\s+(?=[\"'“‘(A-Z0-9])", protected) if p]


@dataclass
class Article:
    path: str
    title: str
    url: str
    paragraphs: list[str]


def read_epub(path: Path) -> list[Article]:
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    result = []
    with zipfile.ZipFile(path) as z:
        container = etree.fromstring(z.read("META-INF/container.xml"), parser)
        opf_path = container.xpath("//*[local-name()='rootfile']/@full-path")[0]
        root = etree.fromstring(z.read(opf_path), parser)
        manifest = {i.get("id"): i.get("href") for i in root.xpath("//*[local-name()='manifest']/*")}
        for ref in root.xpath("//*[local-name()='spine']/*"):
            href = manifest.get(ref.get("idref"))
            if not href:
                continue
            internal = str(PurePosixPath(opf_path).parent / href.split("#")[0])
            if internal not in z.namelist():
                continue
            tree = html.fromstring(z.read(internal), parser=html.HTMLParser(no_network=True))
            links = tree.xpath("//a[contains(concat(' ',normalize-space(@class),' '),' origin_link ')]/@href")
            url = next((u for u in links if urlparse(u).scheme == "https" and (urlparse(u).hostname or "").endswith("economist.com")), "")
            if not url:
                continue
            title = " ".join(tree.xpath("//h1[1]//text()")) or " ".join(tree.xpath("//title/text()"))
            paragraphs = []
            for element in tree.xpath("//h1|//h2|//h3|//p|//li|//figcaption"):
                if element.xpath(".//a[contains(@class,'origin_link')]"):
                    continue
                text = " ".join(element.text_content().split())
                if len(text) >= 12 and text not in paragraphs:
                    paragraphs.append(text)
            result.append(Article(internal, title.strip(), url, paragraphs))
    if not result:
        raise ValueError("EPUB 中未找到带原文链接的文章")
    return result


def discover(library: Path) -> list[dict]:
    state_path = library / ".economist/state.json"
    if not state_path.exists():
        return []
    state = json.loads(state_path.read_text())
    result = []
    for date, issue in sorted(state.get("issues", {}).items(), reverse=True):
        row = {"date": date, "available": False, "reason": "期刊尚未完成处理"}
        if issue.get("status") == "complete":
            epub = Path(issue.get("original") or "/missing")
            pdf = Path(issue.get("deliveries", {}).get("icloud") or issue.get("output") or "/missing")
            if issue.get("source", {}).get("format") != "epub" or not epub.is_file() or not pdf.is_file():
                row["reason"] = "缺少配套 EPUB 或 PDF，暂未接入词库"
            else:
                pdf_hash, epub_hash = sha256(pdf), sha256(epub)
                if pdf_hash != issue.get("output_sha256") or epub_hash != issue.get("original_sha256"):
                    row["reason"] = "文件版本已变化，请先完成期刊交付校验"
                else:
                    row.update(available=True, reason="", pdf=str(pdf), epub=str(epub),
                               pdf_hash=pdf_hash, epub_hash=epub_hash,
                               id=hashlib.sha256((pdf_hash + epub_hash).encode()).hexdigest()[:32])
        result.append(row)
    return result


def import_source(library: Path, storage: Path, date: str) -> dict:
    source = next((s for s in discover(library) if s["date"] == date), None)
    if not source or not source["available"]:
        raise ValueError(source["reason"] if source else "未找到期刊")
    dest = storage / source["id"]
    dest.mkdir(parents=True, exist_ok=True)
    # Every version has its own snapshot, so later delivery cannot move old annotations.
    for kind in ("pdf", "epub"):
        target = dest / f"issue.{kind}"
        if not target.exists():
            tmp = target.with_suffix(".tmp")
            shutil.copyfile(source[kind], tmp)
            if sha256(tmp) != source[f"{kind}_hash"]:
                tmp.unlink()
                raise ValueError("复制期间源文件发生变化，请重试")
            tmp.replace(target)
        elif sha256(target) != source[f"{kind}_hash"]:
            raise ValueError("已保存的来源版本损坏，请恢复备份")
        source[kind] = str(target)
    articles = [asdict(a) for a in read_epub(Path(source["epub"]))]
    (dest / "articles.json").write_text(json.dumps(articles, ensure_ascii=False))
    source.pop("available", None)
    source.pop("reason", None)
    (dest / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2))
    return source


def _tokens(s):
    return Counter(re.findall(r"[a-z0-9']+", normalized(s)))


def resolve_context(source: dict, text: str, page_index: int, rects: list,
                    next_page_rects: list | None = None) -> dict:
    if source.get('source_type') == 'pdf':
        from .papers import resolve_paper
        return resolve_paper(source, text, page_index, rects, next_page_rects)
    pdf = Path(source["pdf"])
    if not pdf.is_file() or sha256(pdf) != source["pdf_hash"]:
        raise ValueError("PDF 来源版本失效，请重新关联或恢复原版本")
    if not Path(source["epub"]).is_file() or sha256(Path(source["epub"])) != source["epub_hash"]:
        raise ValueError("EPUB 来源版本失效，请恢复原版本")
    selected = normalized(text)
    if not selected or len(selected) > 600:
        raise ValueError("请选择单词或短语（不超过 600 字符）")
    with fitz.open(pdf) as doc:
        if not 0 <= page_index < len(doc):
            raise ValueError("页码超出来源范围")
        # Zotero's rects use PDF coordinates. PyMuPDF uses a top-left origin;
        # the page transformation handles the media/crop box and rotation.
        selected_words, nearby_words = [], []
        for index, rectangles in [(page_index, rects), (page_index + 1, next_page_rects or [])]:
            if not rectangles:
                continue
            if index >= len(doc):
                raise ValueError("跨页选区超出来源范围")
            page = doc[index]
            words = page.get_text("words", sort=True)
            boxes = [fitz.Rect(r) * page.transformation_matrix for r in rectangles]
            hit_indexes = [i for i, w in enumerate(words) if any((fitz.Rect(w[:4]) & b).get_area() > 0.25 * fitz.Rect(w[:4]).get_area() for b in boxes)]
            if hit_indexes:
                selected_words.extend(words[i][4] for i in hit_indexes)
                nearby_words.extend(w[4] for w in words[max(0, min(hit_indexes)-45):max(hit_indexes)+46])
        if not selected_words:
            raise ValueError("选区坐标没有匹配到正文，请重新选择（或选择完整原句）")
        coordinate_text = normalized(" ".join(selected_words))
        if selected not in coordinate_text and coordinate_text not in selected:
            # Line-end hyphens are discretionary in the PDF, not in the EPUB.
            if selected.replace("-", "") not in coordinate_text.replace("-", ""):
                raise ValueError("选中文字与页内位置不一致，请重新选择")
        local = " ".join(nearby_words)
        full_page = " ".join(doc[i].get_text(sort=True) for i in range(max(0, page_index-1), min(len(doc), page_index+2)))
    articles = json.loads((pdf.parent / "articles.json").read_text())
    local_tokens = _tokens(local)
    page_tokens = _tokens(full_page)
    candidates = []
    for article in articles:
        for paragraph in article["paragraphs"]:
            for sentence in sentence_parts(paragraph):
                clean = normalized(sentence)
                if not re.search(r"(?<!\w)" + re.escape(selected) + r"(?!\w)", clean):
                    continue
                tokens = _tokens(sentence)
                if not tokens:
                    continue
                local_score = sum((tokens & local_tokens).values()) / sum(tokens.values())
                page_score = sum((tokens & page_tokens).values()) / sum(tokens.values())
                # Context relevance ranks occurrences, not the model's guess about meaning.
                score = 0.8 * local_score + 0.2 * page_score
                candidate_id = hashlib.sha256((article["path"] + sentence).encode()).hexdigest()[:24]
                if not any(c["id"] == candidate_id for c in candidates):
                    candidates.append({"id": candidate_id, "quote": sentence, "article_title": article["title"],
                                       "article_url": article["url"], "article_path": article["path"],
                                       "score": round(score, 4)})
    candidates.sort(key=lambda c: c["score"], reverse=True)
    top = candidates[:6]
    confirmed = bool(top and top[0]["score"] >= 0.88 and (len(top) == 1 or top[0]["score"] - top[1]["score"] >= 0.08))
    return {"status": "matched" if confirmed else "needs_confirmation", "candidates": top,
            "candidate_id": top[0]["id"] if confirmed else None,
            "message": "" if confirmed else "请选择真实原句；没有正确候选时，请连同完整原句重新选择。"}

