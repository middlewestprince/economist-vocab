"""Immutable PDF-only sources and geometry-bound context extraction."""
import hashlib
import json
import shutil
from pathlib import Path

import pymupdf as fitz

from .sources import normalized, sentence_parts, sha256

MAX_PDF_BYTES = 100 * 1024 * 1024


def import_paper(path: Path, storage: Path, title="", filename=None):
    if not path.is_file() or path.stat().st_size > MAX_PDF_BYTES:
        raise ValueError("请选择不超过 100 MB 的 PDF")
    try:
        with fitz.open(path) as doc:
            if not doc.is_pdf or doc.needs_pass or not len(doc):
                raise ValueError("PDF 已加密或不可读")
            if not any(page.get_text().strip() for page in doc):
                raise ValueError("未找到文字层，首版不支持扫描 PDF 或 OCR")
            name = title.strip() or (doc.metadata.get('title') or '').strip() or Path(filename or path).stem
    except (RuntimeError, fitz.FileDataError) as exc:
        raise ValueError("PDF 文件损坏或不可读") from exc
    fingerprint = sha256(path)
    identity = hashlib.sha256(('papers:' + fingerprint).encode()).hexdigest()[:32]
    dest = storage / identity
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / 'issue.pdf'
    if not target.exists():
        temp = dest / 'copy.tmp'
        shutil.copyfile(path, temp)
        if sha256(temp) != fingerprint:
            temp.unlink()
            raise ValueError("复制期间文件变化，请重试")
        temp.replace(target)
    elif sha256(target) != fingerprint:
        raise ValueError("来源快照已损坏，请恢复备份")
    source = {'id': identity, 'source_type': 'pdf', 'collection': 'papers', 'title': name[:500],
              'pdf': str(target), 'pdf_hash': fingerprint, 'date': '', 'article_url': ''}
    (dest / 'source.json').write_text(json.dumps(source, ensure_ascii=False))
    return source


def resolve_paper(source, text, page_index, rects, next_page_rects=None):
    path = Path(source['pdf'])
    if not path.is_file() or sha256(path) != source['pdf_hash']:
        raise ValueError("PDF 来源版本失效，请恢复快照")
    candidates, selected, pieces = [], [], []
    with fitz.open(path) as doc:
        for index, rectangles in [(page_index, rects), (page_index + 1, next_page_rects or [])]:
            if not rectangles:
                continue
            if not 0 <= index < len(doc):
                raise ValueError("页码超出范围")
            page = doc[index]
            boxes = [fitz.Rect(r) * page.transformation_matrix for r in rectangles]
            # Text blocks preserve columns; do not concatenate globally sorted page words.
            for block in page.get_text('dict')['blocks']:
                if block.get('type') != 0:
                    continue
                lines = block['lines']
                hit = [i for i, line in enumerate(lines) if any((fitz.Rect(line['bbox']) & box).get_area() > 0 for box in boxes)]
                if not hit:
                    continue
                words = page.get_text('words', clip=fitz.Rect(block['bbox']))
                selected.extend(w[4] for w in words if any((fitz.Rect(w[:4]) & b).get_area() > .25 * fitz.Rect(w[:4]).get_area() for b in boxes))
                content = '\n'.join(''.join(s['text'] for s in line['spans']) for line in lines)
                pieces.append(content)
                for sentence in sentence_parts(content):
                    if normalized(text) in normalized(sentence):
                        candidates.append(sentence)
        if not selected or normalized(text).replace('-', '') not in normalized(' '.join(selected)).replace('-', ''):
            raise ValueError("选中文字与位置不一致，请重新选择")
    if next_page_rects:
        candidates = [s for s in sentence_parts(' '.join(pieces)) if normalized(text) in normalized(s)]
    unique = list(dict.fromkeys(candidates))
    result = [{'id': hashlib.sha256(s.encode()).hexdigest()[:24], 'quote': s,
               'article_title': source['title'], 'article_url': '', 'article_path': '', 'score': 1} for s in unique]
    confirmed = len(result) == 1 and (result[0]['quote'].endswith(('.', '?', '!')) or normalized(text) == normalized(result[0]['quote']))
    return {'status': 'matched' if confirmed else 'needs_confirmation', 'candidates': result,
            'candidate_id': result[0]['id'] if confirmed else None,
            'message': '' if confirmed else '请确认原句；若没有完整候选，请选中完整原句重新查询。'}
