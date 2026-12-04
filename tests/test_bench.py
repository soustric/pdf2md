"""Tests of the test bench: the comparison of formulas, without PDF or model."""
import json
import pathlib
import sys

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
    # A path is taken as given; a new name is seeded in references/.
    assert bench.load(str(local / "manual.json"))[1] == local / "manual.json"
    assert bench.reference_path("new", existing=False) == references / "new.json"
