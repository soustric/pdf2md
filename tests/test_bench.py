"""Tests of the test bench: the comparison of formulas and the results table, without PDF or model."""
import argparse
import datetime
import json
import pathlib
import sys

import pymupdf
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bench"))
import bench  # noqa: E402


def test_style_spacing_and_braces_are_not_differences():
    reference = r"$$\bar{\sigma} = \sqrt{\frac{3}{2} s:s} \quad (s = \sigma - \frac{1}{3} \sigma:I)$$"
    styled = (r"$$ \overline {{\sigma}} = \sqrt {\frac {3}{2} \mathrm {s}: \mathrm {s}} \quad "
              r"\left(\mathrm {s} = \sigma - \frac {1}{3} \sigma : \mathrm {I}\right) $$")
    assert bench.similarity(reference, styled) == 1.0
    assert bench.similarity(r"\mathrm {K g}", "Kg") == 1.0
    assert bench.similarity(r"\mathbf{\mathrm{D}}_{\mathrm{e}}", "D_e") == 1.0
    assert bench.similarity(r"a \leq b, \varepsilon", r"a \le b,\, \epsilon") == 1.0
    # Qwen wraps every fraction in braces that delimit nothing.
    assert bench.similarity(r"v_0 = \frac{V_0}{M} = \frac{1}{\rho_0}",
                            r"v _ { 0 } = { \frac { V _ { 0 } } { M } } = { \frac { 1 } { \rho _ { 0 } } }") == 1.0
    assert bench.similarity(r"\int\limits_0^1 x ~ .", r"\int_{0}^{1} x.") == 1.0
    # Braces that delimit an argument do count: that is the root closed too early.
    assert bench.tokens(r"\sqrt{a b} c") != bench.tokens(r"\sqrt{a} b c")
    assert bench.tokens(r"a \\ b") == ["a", r"\\", "b"]


def test_the_ways_models_write_the_same_layout_are_not_differences():
    # Seen on 2026-12-05: eight models judged against references written in glm-ocr's way.
    system = r"\left\{ \begin{array}{l l} R_x = A_x, \\ R_y = A_y. \\ \end{array} \right."
    assert bench.similarity(system, r"\begin{cases} R_x &= A_x, \\[4pt] R_y &= A_y. \end{cases}") == 1.0
    assert bench.similarity(system, r"\left\{\begin{aligned} R_{x} &= A_{x}, \\ R_{y} &= A_{y}. \end{aligned}\right.") == 1.0
    assert bench.similarity(r"\vec{\mathbf{F}} \times \vec{\mathbf{B}} \tag{9.24}",
                            r"\overset{\rightharpoonup}{F} \times \vec{{\bf B}} \eqno (9.24)") == 1.0
    assert bench.similarity(r"F_1 + \dots + F_N, \quad r^\prime_k", r"F_1 + \cdots + F_N, r_{k}'") == 1.0
    assert bench.similarity(r"F_{kx} \hat{i} = \vec{f}_j", r"F_{kx} {\hat i} = \vec{\mathrm f}_j") == 1.0
    assert bench.similarity(r"\hat{\mathbf{k}} = \vec{\mathbf{a}}", r"\overset{\wedge}{k} = \vec{\boldmath a}") == 1.0
    assert bench.similarity(r"f^{\mathrm{ext}}", r"f^{\textup{ext}}") == 1.0
    # What a reader would see differently still counts.
    assert bench.similarity(r"x \tag{9.24}", "x") < 1.0
    assert bench.similarity(r"\int_{\theta_A}^{\theta_B}", r"\int_{\theta A}^{\theta B}") < 1.0
    assert bench.similarity(r"\hat{i} + \hat{j}", r"\hat{\imath} + \hat{\jmath}") < 1.0
    assert bench.similarity(r"\begin{pmatrix} a \\ b \end{pmatrix}", r"a \\ b") < 1.0
    assert bench.tokens(r"\frac{a}{b + c}") != bench.tokens(r"\frac{a b}{+ c}")


def test_what_a_word_count_misses_is_a_difference():
    reference = r"\bar{\sigma} = \sqrt{\frac{3}{2} s:s}"
    # The three mistakes found on 03/12/2026: root closed too early, dot added, sign lost.
    early = r"\bar{\sigma} = \sqrt{\frac{3}{2}} s:s"
    assert 0.8 < bench.similarity(reference, early) < 1.0
    assert bench.similarity(r"\frac{\partial \bar{\sigma}}{\partial \sigma}",
                            r"\frac{\partial \bar{\sigma}}{\partial \dot{\sigma}}") < 1.0
    assert bench.similarity(r"= -\frac{dv}{v}", r"= \frac{dv}{v}") < 1.0
    assert bench.differences(r"= -\frac{dv}{v}", r"= \frac{dv}{v}") == ['"-" → ""']
    assert bench.differences(r"\sigma^{\nabla}", r"\sigma^{V}") == [r'"\nabla" → "V"']
    assert bench.similarity("a = b", "") < 0.01


def test_a_whole_page_reading_is_matched_to_its_closest_formula():
    blocks = bench.BLOCK_RE.findall("Text $$a = b$$ then\n$$\\mu = \\eta - 1$$ end.")
    assert bench.best_match(r"\mu = \eta - 1", blocks).strip() == r"\mu = \eta - 1"
    assert bench.best_match("x", []) == ""


def test_a_reference_is_found_by_name_in_references_then_in_local(tmp_path, monkeypatch):
    references, local = tmp_path / "references", tmp_path / "local"
    monkeypatch.setattr(bench, "REFERENCES", references)
    monkeypatch.setattr(bench, "LOCAL", local)
    local.mkdir()
    (local / "manual.json").write_text(json.dumps({"formulas": []}), encoding="utf-8")
    assert bench.load("manual") == ({"formulas": []}, local / "manual.json")
    references.mkdir()
    (references / "manual.json").write_text(json.dumps({"formulas": [1]}), encoding="utf-8")
    assert bench.load("manual")[1] == references / "manual.json"
    # A path is taken as given; a new name is seeded in local/, which git ignores, unless it is public.
    assert bench.load(str(local / "manual.json"))[1] == local / "manual.json"
    assert bench.reference_path("new", existing=False) == local / "new.json"
    assert bench.reference_path("new", existing=False, public=True) == references / "new.json"


def test_a_public_reference_finds_its_pdf_in_local(tmp_path, monkeypatch):
    # Review of 0.9.41: seed --public records "book.pdf" for a PDF outside bench/, kept in local/.
    monkeypatch.setattr(bench, "BENCH", tmp_path)
    monkeypatch.setattr(bench, "LOCAL", tmp_path / "local")
    (tmp_path / "local").mkdir()
    doc = pymupdf.open()
    doc.new_page()
    doc.save(tmp_path / "local" / "book.pdf")
    assert bench.open_pdf(argparse.Namespace(pdf=None), {"pdf": "book.pdf"}).page_count == 1


def test_a_reference_refuses_a_pdf_that_is_not_its_own(tmp_path):
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.7 another edition")
    args = argparse.Namespace(pdf=pdf)
    with pytest.raises(SystemExit, match="is not the PDF of the reference"):
        bench.open_pdf(args, {"pdf": "book.pdf", "sha256": "0" * 64})


def test_a_measurement_is_a_row_of_the_results_table(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "BENCH", tmp_path)
    monkeypatch.setattr(bench, "REFERENCES", tmp_path / "references")
    monkeypatch.setattr(bench, "LOCAL", tmp_path / "local")
    # A reference that is not published keeps its results out of the published table.
    assert bench.results_path(tmp_path / "references" / "book.json") == tmp_path / "results.md"
    assert bench.results_path(tmp_path / "local" / "manual.json") == tmp_path / "local" / "results.md"
    assert bench.results_path(tmp_path / "elsewhere" / "manual.json") == tmp_path / "local" / "results.md"
    summary = {"reference": "book", "model": "glm-ocr", "service": "Ollama", "formulas_read": "zones",
               "pdf2md": "1.2.3", "readings": 29, "cached_readings": 0, "formulas": 29, "exact": 27,
               "mean_score": 0.9912, "reviewed_references": 29, "seconds": 87.0, "seconds_per_page": 8.7}
    table = tmp_path / "results.md"
    bench.record(summary, table, datetime.date(2026, 12, 4))
    bench.record({**summary, "cached_readings": 29, "formulas_read": "page", "lost_words": 3, "words": 900,
                  "reviewed_references": 28}, table, datetime.date(2026, 12, 5))
    bench.record({**summary, "cached_readings": 10}, table, datetime.date(2026, 12, 6))
    bench.record({**summary, "prompt": "Free OCR."}, table, datetime.date(2026, 12, 7))
    bench.record({**summary, "prompt": ""}, table, datetime.date(2026, 12, 8))
    bench.record({**summary, "think": True}, table, datetime.date(2026, 12, 9))
    lines = table.read_text(encoding="utf-8").splitlines()
    assert lines.count(bench.RESULTS_HEAD.splitlines()[-2]) == 1
    assert lines[-6:] == [
        "| 2026-12-04 | book | 1.2.3 | `glm-ocr` | Ollama | zones | 27/29 | 0.991 | 9 |  |",
        "| 2026-12-05 | book | 1.2.3 | `glm-ocr` | Ollama | page | 27/29 (1 unreviewed) | 0.991 | cache | 3/900 |",
        "| 2026-12-06 | book | 1.2.3 | `glm-ocr` | Ollama | zones | 27/29 | 0.991 | 9 (10/29 from cache) |  |",
        "| 2026-12-07 | book | 1.2.3 | `glm-ocr`, prompt `Free OCR.` | Ollama | zones | 27/29 | 0.991 | 9 |  |",
        "| 2026-12-08 | book | 1.2.3 | `glm-ocr`, image alone | Ollama | zones | 27/29 | 0.991 | 9 |  |",
        "| 2026-12-09 | book | 1.2.3 | `glm-ocr`, with reasoning | Ollama | zones | 27/29 | 0.991 | 9 |  |",
    ]
