import hashlib
import json
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest

from economist_vocab.sources import discover, import_source, normalized, resolve_context, sha256


@pytest.fixture
def library(tmp_path):
    """Small invented reading material only; no Economist text is committed."""
    lib = tmp_path / "library"
    (lib / ".economist").mkdir(parents=True)
    epub, pdf = lib / "sample.epub", lib / "sample.pdf"
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="EPUB/content.opf"/></rootfiles></container>')
        z.writestr("EPUB/content.opf", '<package><manifest><item id="a" href="article.html"/></manifest><spine><itemref idref="a"/></spine></package>')
        z.writestr("EPUB/article.html", '<html><h1>A synthetic reading test</h1><p><a class="origin_link" href="https://www.economist.com/synthetic-test">Original</a></p><p>The team became a juggernaut in the tiny robot market. Small firms endure through careful planning.</p><p>Critics savage the poorly designed robot.</p><p>They are not any more than useful examples.</p></html>')
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((60, 80), "The team became a juggernaut in the tiny robot market.")
    page.insert_text((60, 105), "Small firms endure through careful planning.")
    page.insert_text((60, 130), "Critics savage the poorly designed robot.")
    page.insert_text((60, 155), "They are not any more than useful examples.")
    doc.save(pdf)
    doc.close()
    state = {"issues": {"2026-01-01": {"status": "complete", "source": {"format": "epub"},
             "original": str(epub), "original_sha256": sha256(epub),
             "deliveries": {"icloud": str(pdf)}, "output_sha256": sha256(pdf)}}}
    (lib / ".economist/state.json").write_text(json.dumps(state))
    return lib


def select(source, text):
    with fitz.open(source["pdf"]) as doc:
        rects = doc[0].search_for(text)
        return [list(rect * ~doc[0].transformation_matrix) for rect in rects]


@pytest.mark.parametrize("text", ["juggernaut", "endure", "savage", "any more than"])
def test_true_context_and_pdf_coordinates(library, tmp_path, text):
    source = import_source(library, tmp_path / "snapshots", "2026-01-01")
    result = resolve_context(source, text, 0, select(source, text))
    assert result["status"] == "matched"
    assert text in result["candidates"][0]["quote"]
    assert result["candidates"][0]["article_title"] == "A synthetic reading test"


def test_source_change_does_not_move_old_snapshot(library, tmp_path):
    source = import_source(library, tmp_path / "snapshots", "2026-01-01")
    (library / "sample.pdf").write_bytes(b"changed")
    assert not discover(library)[0]["available"]
    assert resolve_context(source, "juggernaut", 0, select(source, "juggernaut"))["status"] == "matched"
    Path(source["pdf"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="来源版本失效"):
        resolve_context(source, "juggernaut", 0, [[0, 0, 100, 100]])


def test_wrong_selection_is_rejected(library, tmp_path):
    source = import_source(library, tmp_path / "snapshots", "2026-01-01")
    with pytest.raises(ValueError, match="不一致"):
        resolve_context(source, "unrelated", 0, select(source, "juggernaut"))


def test_normalize_line_hyphenation():
    assert normalized("jugger-\nnaut") == "juggernaut"
    assert normalized("  ANY  more than ") == "any more than"


def replace_pdf(library, doc):
    pdf = library / "sample.pdf"
    doc.save(pdf, incremental=False)
    doc.close()
    p = library / ".economist/state.json"
    state = json.loads(p.read_text())
    state["issues"]["2026-01-01"]["output_sha256"] = sha256(pdf)
    p.write_text(json.dumps(state))


def test_cross_page_selection(library, tmp_path):
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((60, 80), "The team became a")
    p = doc.new_page()
    p.insert_text((60, 80), "juggernaut in the tiny robot market.")
    replace_pdf(library, doc)
    source = import_source(library, tmp_path / "snapshots", "2026-01-01")
    with fitz.open(source["pdf"]) as doc:
        first = [list(r * ~doc[0].transformation_matrix) for r in doc[0].search_for("a", quads=False)][-1:]
        following = [list(r * ~doc[1].transformation_matrix) for r in doc[1].search_for("juggernaut")]
    result = resolve_context(source, "a juggernaut", 0, first, following)
    assert result["status"] == "matched"
    assert "a juggernaut" in result["candidates"][0]["quote"]


def test_rotated_page_coordinates(library, tmp_path):
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((60, 80), "The team became a juggernaut in the tiny robot market.")
    p.set_rotation(90)
    replace_pdf(library, doc)
    source = import_source(library, tmp_path / "snapshots", "2026-01-01")
    assert resolve_context(source, "juggernaut", 0, select(source, "juggernaut"))["status"] == "matched"


def test_repeated_word_needs_confirmation(library, tmp_path):
    epub = library / "sample.epub"
    with zipfile.ZipFile(epub) as z:
        contents = {n: z.read(n) for n in z.namelist()}
    contents['EPUB/article.html'] = contents['EPUB/article.html'].replace(b'</html>', b'<p>A juggernaut can be hard to challenge.</p></html>')
    with zipfile.ZipFile(epub, 'w') as z:
        for n, data in contents.items():
            z.writestr(n, data)
    p = library / '.economist/state.json'
    state = json.loads(p.read_text());state['issues']['2026-01-01']['original_sha256'] = sha256(epub);p.write_text(json.dumps(state))
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((60, 80), "The team became a juggernaut in the tiny robot market.")
    p.insert_text((60, 105), "A juggernaut can be hard to challenge.")
    replace_pdf(library, doc)
    source = import_source(library, tmp_path / "snapshots", "2026-01-01")
    result = resolve_context(source, "juggernaut", 0, select(source, "juggernaut")[:1])
    assert result['status'] == 'needs_confirmation'
    assert len(result['candidates']) == 2

