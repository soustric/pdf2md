"""Tests of the replay of a conversion from the cache, without a model."""
import pathlib
import sys

import pymupdf
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bench"))
import replay  # noqa: E402


def test_the_cache_only_reads_and_never_calls_a_model(tmp_path):
    ocr = replay.CacheOnly(tmp_path / "cache", "http://server:11434")
    with pytest.raises(replay.NotCached):
        ocr("glm-ocr", b"png", True)
    assert ocr.missed == 1 and not (tmp_path / "cache").exists()
    saved = replay.pdf2md.Cached(lambda model, png: ("read", False), tmp_path / "cache", "http://server:11434")
    assert saved("glm-ocr", b"png") == ("read", False)
    assert ocr("glm-ocr", b"png") == ("read", False) and ocr.hits == 1


def test_the_text_of_each_page_comes_from_the_page_markers(tmp_path):
    (tmp_path / "1 - A.md").write_text("# A\n\n<!-- p. 3 -->\n\nthree\n\n<!-- p. 4 -->\n\nfour\n", encoding="utf-8")
    (tmp_path / "2 - B.md").write_text("# B\n\n<!-- p. 4 -->\n\nmore\n", encoding="utf-8")
    (tmp_path / "guide.md").write_text("# Contents\n", encoding="utf-8")
    assert replay.pages_of(tmp_path) == {3: "# A\n\n\nthree", 4: "four\n\n# B\n\n\nmore"}


def test_a_marker_that_ends_a_line_opens_its_page_after_it(tmp_path):
    # A sentence that runs on from one page to the next: its marker ends the line the page cuts.
    (tmp_path / "1 - A.md").write_text("# A\n\n<!-- p. 3 -->\n\nthree runs on <!-- p. 4 -->\nonto four\n",
                                       encoding="utf-8")
    assert replay.pages_of(tmp_path) == {3: "# A\n\n\nthree runs on", 4: "onto four"}


def snap(version, notes, text, readers=None, failed=()):
    return {"pdf": "a.pdf", "pages": "1-3", "version": version, "misplaced": [], "failed": list(failed),
            "readers": readers or {}, "notes": notes, "text": text}


def test_a_comparison_says_which_counts_pages_and_notes_changed():
    old = snap("0.1", {"2": ["3 PDF word(s) missing from the converted text: a b c"]},
               {"1": "same", "2": "before"}, readers={"2": "glm-ocr"})
    new = snap("0.2", {"3": ["1 PDF word(s) missing from the converted text: d"]},
               {"1": "same", "2": "after", "3": "new"})
    lines = replay.compare(old, new)
    assert lines[0] == "0.1 -> 0.2, pages 1-3"
    assert "       1 -> 1     N PDF word(s) missing from the converted text" in lines
    assert " *     1 -> 0     pages read by a model" in lines
    assert "  text changed on 2 page(s): 2-3" in lines
    assert lines[-4:] == ["  p. 2: read by glm-ocr -> pdf",
                          "    - 3 PDF word(s) missing from the converted text: a b c",
                          "  p. 3", "    + 1 PDF word(s) missing from the converted text: d"]
    assert replay.show(old, new, 2)[2:] == ["@@ -1 +1 @@", "-before", "+after"]


def test_a_comparison_names_the_pages_whose_reading_failed_and_another_pdf():
    # The audit of 20/12/2026: one page failing in place of another left the count, and the report, alike.
    old = {**snap("0.1", {}, {"1": "a", "2": "b"}, failed=[1]), "sha256": "1" * 64}
    new = {**snap("0.2", {}, {"1": "a", "2": "b"}, failed=[2]), "sha256": "2" * 64}
    lines = replay.compare(old, new)
    assert "  not the same PDF: its SHA-256 differs" in lines
    assert lines[-2:] == ["  p. 1; reading failed: yes -> no", "  p. 2; reading failed: no -> yes"]
    # A snapshot of before 0.9.41 has no SHA-256: the comparison says so rather than nothing.
    assert any("without SHA-256" in line for line in replay.compare(snap("0.1", {}, {}), new))


def test_a_replay_of_a_pdf_without_formulas_needs_no_reading(tmp_path):
    pdf = tmp_path / "a.pdf"
    doc = pymupdf.open()
    for text in ("First page of text.", "Second page of text."):
        doc.new_page().insert_text((72, 90), text, fontsize=11)
    doc.save(pdf)
    ocr = replay.CacheOnly(tmp_path / "cache", "http://server:11434")
    result = replay.snapshot(pdf, "1-2", ocr, replay.pdf2md.MODELS)
    assert result["text"] == {"1": "First page of text.", "2": "Second page of text."}
    assert result["missed"] == 0 and result["failed"] == [] and replay.compare(result, result)[-1] == \
        "  text changed on 0 page(s)"
