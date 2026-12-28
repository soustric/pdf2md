"""Tests of pdf2md. The test PDF is made here: no real document is needed."""
import collections
import json
import os
import pathlib
import re
import sys
import types
import urllib.error
from unittest.mock import ANY

import pymupdf
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pdf2md  # noqa: E402

BODY = "Le texte du chapitre parle de conduction et de convection dans un disque."


def make_pdf(path, toc=True):
    """Three pages: two chapters with text and figure, then an image page without text."""
    doc = pymupdf.open()
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), False)
    picture.set_rect(picture.irect, (200, 60, 60))

    page = doc.new_page()
    page.insert_text((72, 90), "Chapter 1: Alpha", fontsize=20)
    page.insert_text((72, 130), BODY, fontsize=11)
    page.insert_text((72, 300), "1.1. Detail: sub/part", fontsize=14)
    page.insert_text((72, 330), "Un second paragraphe, sous le titre de detail.", fontsize=11)

    page = doc.new_page()
    page.insert_text((72, 90), "Chapter 2: Beta", fontsize=20)
    page.insert_text((72, 130), "Figure 2.1: Un rectangle rouge", fontsize=11)
    page.insert_image(pymupdf.Rect(72, 150, 272, 270), pixmap=picture)
    page.insert_text((72, 320), "Le texte qui suit la figure du chapitre deux.", fontsize=11)

    page = doc.new_page()
    page.insert_image(page.rect, pixmap=picture)

    if toc:
        doc.set_toc([[1, "Chapter 1: Alpha", 1], [2, "1.1. Detail: sub/part", 1],
                     [1, "Chapter 2: Beta", 2], [1, "Chapter 3: Gamma", 3]])
    doc.save(path)


def read(folder):
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))}


def raw_span(text, font="TeXGyrePagellaMath-Regul", x=None, y=100, block=0, line=0, flags=0, gap=0):
    """A span description for `RawPage`; no font file is needed by these tests."""
    return {"text": text, "font": font, "x": x, "y": y, "block": block, "line": line,
            "flags": flags, "gap": gap}


class RawPage:
    """A page double whose words, text and rawdict share characters and spans."""

    def __init__(self, spans):
        self.number = 0
        self.parent = types.SimpleNamespace()
        self.rect = pymupdf.Rect(0, 0, 600, 800)
        self.rawdict_calls = 0
        grouped, next_x = {}, {}
        for spec in spans:
            key = spec["block"], spec["line"]
            x = spec["x"] if spec["x"] is not None else next_x.get(key, 72)
            y = spec["y"]
            chars = []
            for i, char in enumerate(spec["text"]):
                x0 = x + 6 * i
                chars.append({"c": char, "bbox": (x0, y - 10, x0 + 6, y + 2), "origin": (x0, y)})
            span = {"font": spec["font"], "flags": spec["flags"], "size": 10, "char_flags": 0,
                    "chars": chars, "origin": (x, y),
                    "bbox": (x, y - 10, x + 6 * len(chars), y + 2)}
            grouped.setdefault(key, []).append(span)
            next_x[key] = x + 6 * len(chars) + spec["gap"]
        block_numbers = sorted({block for block, _ in grouped})
        self.blocks = []
        for block in block_numbers:
            lines = []
            for line in sorted(line for b, line in grouped if b == block):
                spans = grouped[block, line]
                lines.append({"dir": (1, 0), "spans": spans,
                              "bbox": (min(s["bbox"][0] for s in spans), min(s["bbox"][1] for s in spans),
                                       max(s["bbox"][2] for s in spans), max(s["bbox"][3] for s in spans))})
            self.blocks.append({"type": 0, "lines": lines,
                                "bbox": (min(line["bbox"][0] for line in lines), min(line["bbox"][1] for line in lines),
                                         max(line["bbox"][2] for line in lines), max(line["bbox"][3] for line in lines))})
        self.words = []
        for b, block in enumerate(self.blocks):
            for l, line in enumerate(block["lines"]):
                chars = [(char, span) for span in line["spans"] for char in span["chars"]]
                words, current = [], []
                for char, span in chars + [({"c": " "}, None)]:
                    if char["c"].isspace():
                        if current:
                            words.append(current)
                        current = []
                    else:
                        current.append((char, span))
                for number, word in enumerate(words):
                    box = (min(char["bbox"][0] for char, _ in word), min(char["bbox"][1] for char, _ in word),
                           max(char["bbox"][2] for char, _ in word), max(char["bbox"][3] for char, _ in word))
                    self.words.append((*box, "".join(char["c"] for char, _ in word), b, l, number))

    def get_text(self, kind="text", flags=None, clip=None):
        if kind == "rawdict":
            self.rawdict_calls += 1
            return {"blocks": self.blocks}
        if kind == "words":
            if clip is None:
                return self.words
            return [word for word in self.words if pdf2md.in_boxes(word, [tuple(clip)])]
        if kind == "blocks":
            return [(*block["bbox"],
                     "\n".join("".join(char["c"] for span in line["spans"] for char in span["chars"])
                               for line in block["lines"]), b, 0)
                    for b, block in enumerate(self.blocks)]
        if kind == "text":
            return "\n".join("".join(char["c"] for span in line["spans"] for char in span["chars"])
                             for block in self.blocks for line in block["lines"])
        raise ValueError(kind)

    def get_drawings(self):
        return []


class RawDoc(list):
    def get_toc(self):
        return []


def raw_doc(*pages):
    """Attach fake pages to their document, as PyMuPDF does, with unique page numbers."""
    doc = RawDoc()
    for number, page in enumerate(pages):
        page.number = number
        page.parent = doc
        doc.append(page)
    return doc


# --- pure functions ----------------------------------------------------------------

def test_lost_prose_counts_whole_words_or_runs_made_only_of_the_zone_words():
    def at_size(text):
        return [(0, 0, 10, 12, word) for word in text.split()]

    # The audit of 20/12/2026: found as parts of other words, these three were never lost.
    assert pdf2md.lost_prose(at_size("the cat dog"), "other concatenate hotdog", 12) == ["the", "cat", "dog"]
    # Math mode prints a sentence's letters one by one, or glued: the zone's words still make it up.
    sentence = at_size("where it has the value")
    assert pdf2md.lost_prose(sentence, r"\mathrm {w h e r e i t h a s} t h e value", 12) == []
    assert pdf2md.lost_prose(sentence, r"\text{whereithas the value}", 12) == []
    assert pdf2md.lost_prose(sentence, r"\theta = v", 12) == ["where", "has", "the", "value"]
    # The PDF glues an index to its symbol, LaTeX sets it apart (LS-DYNA, Vol. II, p. 69, 196, 375).
    symbols = at_size("sij seff pcomp for IFLG2")
    latex = (r"s _ {i j} = s _ {\mathrm {e f f}} p _ {\mathrm {c o m p}}, \varepsilon _ {x y} ^ {p} "
             r"\mathrm {f o r}\ \mathrm {I F L G 2}")
    assert pdf2md.lost_prose(symbols, latex, 12) == []
    # Only across the writing of an index: an operator keeps the words apart (review of 0.9.41).
    assert pdf2md.lost_prose(at_size("sij"), "s + i + j", 12) == ["sij"]


def test_the_versions_of_pymupdf_are_pinned_the_same_in_both_places():
    # pymupdf4llm 2.3 changed the text of OpenStax ch. 2-3 the day after its release (99 lines,
    # 24 more words lost): a new version comes in by decision, after bench/replay.py.
    root = pathlib.Path(__file__).resolve().parent.parent
    header = re.search(r"^# dependencies = \[(.*)\]$", (root / "pdf2md.py").read_text(encoding="utf-8"), re.M)
    pinned = sorted(re.findall(r'"([^"]+)"', header.group(1)))
    assert pinned == sorted((root / "requirements.txt").read_text(encoding="utf-8").split())
    assert all(re.fullmatch(r"[a-z0-9_]+==\d+(\.\d+)*", spec) for spec in pinned), pinned


def test_the_installed_command_takes_its_version_and_pins_from_the_same_files():
    # pyproject.toml only makes the one file installable: a version or a pin written there too
    # would be a third place to keep in step.
    import tomllib

    root = pathlib.Path(__file__).resolve().parent.parent
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert sorted(project["project"]["dynamic"]) == ["dependencies", "version"]
    assert "dependencies" not in project["project"] and "version" not in project["project"]
    dynamic = project["tool"]["setuptools"]["dynamic"]
    assert dynamic == {"version": {"attr": "pdf2md.__version__"}, "dependencies": {"file": ["requirements.txt"]}}
    assert project["project"]["scripts"] == {"pdf2md": "pdf2md:main"}
    assert project["tool"]["setuptools"]["py-modules"] == ["pdf2md"]
    header = re.search(r'^# requires-python = "(.*)"$', (root / "pdf2md.py").read_text(encoding="utf-8"), re.M)
    assert project["project"]["requires-python"] == header.group(1)



def test_safe_name_removes_what_windows_and_obsidian_refuse():
    assert pdf2md.safe_name('Chapter 2: A/B "x" [y] #z.') == "Chapter 2 A B x y z"
    assert pdf2md.safe_name(" ... ") == "Untitled"


def test_safe_name_stays_under_the_name_limit_in_bytes():
    # Linux refuses a name over 255 bytes: 120 accented or CJK characters went past it.
    for letter in ("e", "é", "漢", "😀"):
        name = pdf2md.safe_name(letter * 300)
        assert len(f"0001 - {name} (section).md".encode()) <= 255
        assert name and set(name) == {letter}  # no character cut in two
    assert pdf2md.safe_name("e" * 300) == "e" * 120


def test_a_long_bookmark_in_cjk_gives_a_file_the_system_accepts(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_simple_pdf(pdf, [["First page of text, long enough to be read."]], toc=[[1, "漢" * 150, 1]])
    pdf2md.convert(pdf, tmp_path / "out", log=lambda message: None)
    assert any(name.startswith("1 - 漢") for name in read(tmp_path / "out"))


def test_parse_pages():
    assert pdf2md.parse_pages("3,1-2,9-12", 10) == [1, 2, 3, 9, 10]
    assert pdf2md.parse_pages("9-12", 3) == []
    with pytest.raises(ValueError, match='reversed page range: "40-1", write "1-40"'):
        pdf2md.parse_pages("1,40-1", 100)
    assert pdf2md.parse_pages("1-1000000000", 3) == [1, 2, 3]
    # The audit of 20/12/2026: "1--2" suggested writing "-2-1", "1-0" writing "0-1".
    for spec, said in (("1--2", 'invalid page range: "1--2", write "7" or "7-12"'),
                       ("0-1", 'invalid page range: "0-1", pages are counted from 1'),
                       ("1-0", 'invalid page range: "1-0", pages are counted from 1'),
                       ("-3", 'invalid page range: "-3", write "7" or "7-12"')):
        with pytest.raises(ValueError) as raised:
            pdf2md.parse_pages(spec, 10)
        assert str(raised.value) == said, spec


def test_mark_headings_finds_demotes_and_inserts():
    text = "\n".join([
        "fin du paragraphe précédent",
        "## **2.1. Loads**",
        "texte",
        "### Note:",
        "# A very long title that the layout",
        "# cut in two lines",
        "| Loads | x |",
    ])
    lines, missing = pdf2md.mark_headings(
        text, [(4, "2.1. Loads"), (5, "A very long title that the layout cut in two lines"), (6, "Absent")])
    assert lines == ["fin du paragraphe précédent", 4, "texte", "**Note:**", 5, 6, "| Loads | x |"]
    assert missing == [6]


def test_a_bookmark_never_takes_the_place_of_a_heading_with_other_numbers():
    # The audit of 20/12/2026: "Chapter 2" was replaced by the bookmark "Chapter 1", unreported.
    # Nor one with the same numbers in another order (review of 0.9.41).
    for bookmark, printed in (("Chapter 1", "Chapter 2"), ("Chapter 10", "## Chapter 11"),
                              ("Chapter 1.2", "Chapter 2.1")):
        lines, missing = pdf2md.mark_headings(f"intro\n{printed}\ntexte", [(0, bookmark)])
        assert printed in lines or pdf2md.demote(printed) in lines
        assert missing == [0]


def test_a_bookmark_spelt_differently_keeps_the_words_of_its_heading():
    # A bookmark that holds every word of the heading takes its place, as an identical one would,
    # its number included: Adams prints the title of its chapter without "Chapter 1.".
    lines, missing = pdf2md.mark_headings("## Heat Transfer Basics\ntexte", [(0, "The Heat Transfer Basics")])
    assert lines == [0, "texte"] and missing == []
    lines, missing = pdf2md.mark_headings("**_Vibration Concepts and Methods_**\ntexte",
                                          [(0, "Chapter 1. Vibration Concepts and Methods")])
    assert lines == [0, "texte"] and missing == []
    # Otherwise it goes above the heading, which stays, as bold, with the word the bookmark lacks.
    lines, missing = pdf2md.mark_headings("## Heat Transfer Basics\ntexte", [(0, "Heat Transfert Basics")])
    assert lines == [0, "**Heat Transfer Basics**", "texte"] and missing == []


def test_mark_headings_prefers_the_heading_over_an_identical_text_line():
    lines, _ = pdf2md.mark_headings("Loads\n\n## Loads\n\nsuite", [(0, "Loads")])
    assert lines == ["Loads", "", 0, "", "suite"]


def test_mark_headings_finds_a_keyword_by_one_of_its_names():
    # LS-DYNA names a bookmark "*MAT_006/*MAT_VISCOELASTIC" and its heading "*MAT_VISCOELASTIC";
    # the heading of a keyword adds its options: "*MAT_ADD_FATIGUE_{OPTION}".
    text = "**\\*MAT**\n\n**\\*MAT_VISCOELASTIC**\n\ntexte\n\n## *MAT_ADD_FATIGUE_{OPTION}\n\nsuite"
    lines, missing = pdf2md.mark_headings(text, [(3, "*MAT_006/*MAT_VISCOELASTIC"), (4, "*MAT_ADD_FATIGUE")])
    assert lines == ["**\\*MAT**", "", 3, "", "texte", "", 4, "", "suite"] and missing == []
    text = "## *MAT_CONSTRAINED_OPTION\n\n**\\*MAT_SIMPLIFIED_RUBBER/FOAM_{OPTION}**"
    lines, missing = pdf2md.mark_headings(text, [(1, "*MAT_265/*MAT_CONSTRAINED"),
                                                 (2, "*MAT_181/*MAT_SIMPLIFIED_RUBBER/FOAM")])
    assert lines == [1, "", 2] and missing == []
    # The whole title wins over one of its names, wherever it is on the page.
    lines, _ = pdf2md.mark_headings("## Input\n\n## Input/Output", [(0, "Input/Output")])
    assert lines == ["**Input**", "", 0]
    # Its two names, one per line, are the whole title.
    lines, missing = pdf2md.mark_headings("# *MAT_003\n\n## *MAT_PLASTIC_KINEMATIC\n\ntexte",
                                          [(0, "*MAT_003/*MAT_PLASTIC_KINEMATIC")])
    assert lines == [0, "", "texte"] and missing == []
    # Options only make a heading: a line of running text must say the name itself.
    assert pdf2md.mark_headings("*MAT_ADD_FATIGUE_{OPTION} is read.", [(0, "*MAT_ADD_FATIGUE")])[1] == [0]


def test_mark_headings_leaves_code_blocks_alone():
    text = "```\n# comment in code\n## Loads\n```\n\n## Loads\n\n### Note:"
    lines, missing = pdf2md.mark_headings(text, [(0, "Loads")])
    assert lines == ["```", "# comment in code", "## Loads", "```", "", 0, "", "**Note:**"] and missing == []


def test_render_uses_levels_relative_to_the_section():
    toc = [[2, "2.1. Loads", 5], [3, "2.1.1. Heat  flow", 6]]
    section = pdf2md.Section(0, 5, [(5, 0), (5, "texte"), (6, 1), (6, "suite")])
    assert pdf2md.render(section, toc) == (
        "# 2.1. Loads\n\n<!-- p. 5 -->\n\ntexte\n\n## 2.1.1. Heat flow\n\n<!-- p. 6 -->\n\nsuite\n")


def test_a_table_of_the_direct_reading_is_mended_against_the_words_of_the_pdf():
    words = ("D0 Material constant; see Material Formulation. Card 2. This card is required. "
             "MID Material identification. A unique number must be speci- fied (see *PART). "
             "Card 5. RHOCPR TEMPRF into in to").split()
    known = pdf2md.Glossary(words, pdf2md.all_words(" ".join(words).replace("speci- fied", "specified")))
    table = "\n".join([
        "|D0|Material constant; seeMaterial Formulation.|",
        "|---|---|",
        "|Card 2.T|his card is r|equired.|",
        "|MID|Material identification.  A unique number must be speci-<br>fied (see *PART).|",
        "|Card 5.T<br>RHOCPR|his card is r<br>TEMPRF|",
        "|into|in to|",
    ])
    assert pdf2md.mend_table(table, known).split("\n") == [
        "|D0|Material constant; see Material Formulation.|",
        "|---|---|",
        # A line of text the columns cut mid-word goes whole into the first cell.
        "|Card 2. This card is required.|||",
        "|MID|Material identification.  A unique number must be specified (see *PART).|",
        # Which line of a cell goes with which line of the next is not in the text.
        "|Card 5.T<br>RHOCPR|his card is r<br>TEMPRF|",
        # A word the PDF gives is never cut.
        "|into|in to|",
    ]


def test_a_table_row_of_several_lines_cut_mid_word_is_rebuilt_from_the_lines_of_the_pdf():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Card 5. This card is required.", fontsize=10)
    for x, word in ((72, "RHOCPR"), (150, "TEMPRF"), (230, "ALPHA"), (310, "EPS0")):
        page.insert_text((x, 114), word, fontsize=10)
    page.insert_text((72, 140), "Card 10. This card is read if IFLAG = 2 and if Card 9 is", fontsize=10)
    page.insert_text((72, 154), "included.", fontsize=10)
    page.insert_text((72, 210), "Card 6 for SHELL Keyword Option.", fontsize=10)
    for x, word in ((72, "Card"), (96, "5a.2"), (150, "1"), (230, "2"), (310, "6")):
        page.insert_text((x, 224), word, fontsize=10)
    page.insert_text((72, 250), "SOFT", fontsize=10)
    page.insert_text((150, 250), "Softening factor in crashfront ele-", fontsize=10)
    page.insert_text((150, 264), "ments.", fontsize=10)
    page.insert_text((72, 290), "It can be read, and must fail be-", fontsize=10)
    page.insert_text((72, 304), "fore the end.", fontsize=10)
    page.insert_text((72, 180), "HEAT", fontsize=10)
    page.insert_text((150, 180), "Switch to activate the heating", fontsize=10)
    page.insert_text((150, 194), "algorithms.", fontsize=10)
    words = page.get_text("words")
    known = pdf2md.Glossary([w[4] for w in words], pdf2md.box_words(page, page.rect), pdf2md.text_lines(words))
    table = "\n".join([
        "|Card 5.T<br>RHOCPR|his card is r<br>TEMPRF|equired.<br>ALPHA|EPS0|",
        "|Card 10. <br>included.|This card is|read if IF|LAG = 2 and if Card 9 is|",
        "|HEAT|Switch t<br>algorithms.|o activate the heating||",
        # Two words run together at a boundary ("ZSURF", "Globalz") are no word cut in two.
        "|HEAT|Switchto activate the heating algorithms.|||",
        "|Card 6 for S<br>Card 5a.2|HELL<br>1|Keyword O<br>2|ption.<br>6|",
        "|SOFT||Softening<br>ments.|fac|tor in crashfront ele-|",
        "|before|be fore|",
    ])
    assert pdf2md.mend_table(table, known).split("\n") == [
        "|Card 5. This card is required.||||",
        "|RHOCPR|TEMPRF|ALPHA|EPS0|",
        # A word alone on its line ends the sentence the line above left unfinished.
        "|Card 10. This card is read if IFLAG = 2 and if Card 9 is included.||||",
        # A name set apart keeps its cell.
        "|HEAT|Switch to activate the heating algorithms.|||",
        "|HEAT|Switch to activate the heating algorithms.|||",
        # A value goes in its own cell, left to right, though an earlier cell holds it too.
        "|Card 6 for SHELL Keyword Option.||||",
        "|Card 5a.2|1|2|6|",
        # The text of a name goes where the direct reading started it.
        "|SOFT||Softening factor in crashfront elements.|||",
        # A word the PDF hyphenates at the end of a line is not cut back at the hyphen.
        "|before|be fore|",
    ]


def test_lost_words_ignores_markup_and_picture_text():
    native = ("The _Peclet_ number **MP**\n![](images/d-p0001-03.png)\n"
              "<!-- Start of picture text -->\nSURF151<br><!-- End of picture text -->\nvalue 42")
    missing, total = pdf2md.lost_words(native, "The Peclet number $Pe$ MP")
    assert (missing, total) == (["42", "value"], 6)


def test_anchor_images_follows_the_preceding_line_and_drops_formulas():
    native = "\n".join([
        "Premier paragraphe du texte.",
        "![](images/d-p0001-02.png)",
        "",
        "<!-- Start of picture text -->",
        "(4.1)<br><!-- End of picture text -->",
        "**Figure 1: Le schéma**",
        "",
        "![](images/d-p0001-05.png)",
        "Dernier paragraphe.",
    ])
    model = "Premier paragraphe du texte.\n$$a=b$$\nFigure 1: Le schéma\nDernier paragraphe."
    text, orphans = pdf2md.anchor_images(model, native, dropped={2})
    assert orphans == 0
    assert text.split("\n") == [
        "Premier paragraphe du texte.", "$$a=b$$", "Figure 1: Le schéma",
        "", "![](images/d-p0001-05.png)", "", "Dernier paragraphe."]


def test_clean_model_output():
    assert pdf2md.clean_model_output("<|im_end|>```markdown\n# a\ntexte\n```") == "# a\ntexte"
    # mistral-small-3.2 fences a formula as code: the fence would end up in the note.
    assert pdf2md.block_formula("```latex\n\\frac{a}{b}\n```") == r"$$\frac{a}{b}$$"
    assert pdf2md.clean_model_output("```tex\na = b\n```") == "a = b"


def test_all_words_cuts_indices_the_same_way_whatever_their_form():
    assert pdf2md.all_words("12 ft<sup>2</sup> ![](images/d-p0001-03.png) H<sub>2</sub>O") == [
        "12", "ft", "2", "h", "2", "o"]
    assert pdf2md.all_words("ft2 H2O") == pdf2md.all_words("ft 2 H 2 O") == pdf2md.all_words("ft$^2$ H$_2$O")
    assert pdf2md.all_words("3.5 l'énergie steady-state") == ["3", "5", "l", "énergie", "steady", "state"]


def test_indices_do_not_count_as_lost_words():
    assert pdf2md.lost_words("H<sub>2</sub>O et ft<sup>2</sup>", "H$_2$O et ft$^2$") == ([], 6)


def test_render_keeps_blank_lines_inside_code_blocks():
    section = pdf2md.Section(None, 1, [(1, "```"), (1, "a"), (1, ""), (1, ""), (1, "b"), (1, "```"), (1, ""), (1, ""),
                                       (1, "suite")])
    assert pdf2md.render(section, []) == "<!-- p. 1 -->\n\n```\na\n\n\nb\n```\n\nsuite\n"


def test_leaders_of_a_printed_table_of_contents_are_collapsed():
    assert pdf2md.LEADERS_RE.sub(" … ", "|1.1. Convection ......... 1|") == "|1.1. Convection … 1|"
    assert pdf2md.LEADERS_RE.sub(" … ", "Version 2.5.1. Etc... fin") == "Version 2.5.1. Etc... fin"


def test_what_precedes_the_first_title_on_its_page_is_folded_under_it():
    cover = pdf2md.Section(None, 1, [(1, "![](images/d-p0001-00.png)")])
    first = pdf2md.Section(0, 1, [(1, 0), (1, "texte")])
    assert pdf2md.fold_preamble([cover, first]) == [first]
    assert first.items == [(1, 0), (1, "![](images/d-p0001-00.png)"), (1, "texte")]
    earlier = pdf2md.Section(None, 1, [(1, "avant-propos")])
    later = pdf2md.Section(0, 2, [(2, 0)])
    assert pdf2md.fold_preamble([earlier, later]) == [earlier, later]


# --- full conversion ---------------------------------------------------------------


@pytest.fixture(scope="module")
def converted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pdf")
    pdf = folder / "Mon guide (essai).pdf"
    make_pdf(pdf)
    calls = []

    def ocr(model, png):
        calls.append(model)
        return "```markdown\n## Chapter 3: Gamma\n\nTexte lu sur l'image.\n```", False

    report = pdf2md.convert(pdf, ocr=ocr, log=lambda message: None)
    return pdf, report, calls


def test_output_sits_next_to_the_pdf_with_one_file_per_chapter(converted):
    pdf, report, _ = converted
    out = pdf.with_suffix("")
    assert report.out == out
    assert sorted(read(out)) == [
        "1 - Chapter 1 Alpha.md", "2 - Chapter 2 Beta.md", "3 - Chapter 3 Gamma.md", "Mon guide (essai).md"]


def test_bookmarks_give_the_headings(converted):
    pdf, report, _ = converted
    notes = read(pdf.with_suffix(""))
    first = notes["1 - Chapter 1 Alpha.md"]
    assert first.startswith("# Chapter 1: Alpha\n\n<!-- p. 1 -->")
    assert "\n## 1.1. Detail: sub/part\n" in first
    assert "conduction et de convection" in first
    assert re.findall(r"^#+ .*$", first, re.M) == ["# Chapter 1: Alpha", "## 1.1. Detail: sub/part"]
    assert report.bookmarks == 4 and report.misplaced == []
    assert report.notes == []  # no PDF word is missing


def test_every_image_link_points_to_a_file(converted):
    pdf, report, _ = converted
    out = pdf.with_suffix("")
    names = [name for text in read(out).values() for name in pdf2md.IMAGE_RE.findall(text)]
    assert len(names) == report.images
    assert sorted(names) == sorted(p.name for p in (out / "images").glob("*"))
    assert all((out / "images" / name).stat().st_size > 0 for name in names)


def test_page_without_text_goes_to_the_scan_model(converted):
    pdf, report, calls = converted
    third = read(pdf.with_suffix(""))["3 - Chapter 3 Gamma.md"]
    assert calls == ["qwen3.6:35b"]
    assert third.startswith("# Chapter 3: Gamma") and "Texte lu sur l'image." in third
    assert report.by_model == [(3, "qwen3.6:35b", "page without text")] and report.unread == []


def test_a_truncated_scan_reading_is_kept_but_counts_as_failed(tmp_path):
    # Nothing to measure a scan's reading against: exiting 0 would pass a page cut in half for read.
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    report = pdf2md.convert(pdf, ocr=lambda model, png: ("Début de la page lue.", True), log=lambda message: None)
    assert report.failed == [3] and report.code == 3 and report.unread == []
    assert "Début de la page lue." in read(pdf.with_suffix(""))["3 - Chapter 3 Gamma.md"]
    assert (3, "answer from qwen3.6:35b truncated: the end of the page is missing, only another model "
               "(--scan-model) may read it whole") in report.notes


def test_a_heading_with_another_number_than_its_bookmark_stays_in_the_notes(tmp_path):
    pdf = tmp_path / "guide.pdf"
    doc = pymupdf.open()
    for size in (11, 20):
        page = doc.new_page()
        page.insert_text((72, 90), "Chapter 2", fontsize=size)
        page.insert_text((72, 130), BODY, fontsize=11)
    doc.set_toc([[1, "Chapter 1", 1], [1, "Chapter 3", 2]])
    doc.save(pdf)
    report = pdf2md.convert(pdf, ocr=None, log=lambda message: None)
    notes = "\n".join(read(pdf.with_suffix("")).values())
    assert notes.count("Chapter 2") == 2
    assert report.misplaced == [("Chapter 1", 1), ("Chapter 3", 2)]


def test_index_links_every_file_and_reports_the_conversion(converted):
    pdf, _, _ = converted
    index = read(pdf.with_suffix(""))["Mon guide (essai).md"]
    assert "- [Chapter 1: Alpha](1%20-%20Chapter%201%20Alpha.md) — p. 1" in index
    assert "  - 1.1. Detail: sub/part — p. 1" in index
    assert "qwen3.6:35b (page without text) p. 3" in index


def test_existing_folder_is_refused_without_overwrite(converted):
    pdf, _, _ = converted
    with pytest.raises(FileExistsError):
        pdf2md.convert(pdf, log=lambda message: None)


def test_finer_split_and_page_left_unread_without_model(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    report = pdf2md.convert(pdf, tmp_path / "sortie", level=2, log=lambda message: None)
    notes = read(tmp_path / "sortie")
    assert "2 - 1.1. Detail sub part.md" in notes
    assert notes["2 - 1.1. Detail sub part.md"].startswith("# 1.1. Detail: sub/part")
    assert "1.1. Detail" not in notes["1 - Chapter 1 Alpha.md"]
    assert report.unread == [3]
    assert "image without text, not converted" in notes["4 - Chapter 3 Gamma.md"]


def test_model_reading_that_loses_text_is_rejected(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr_pages="1", pages="1-2",
                            ocr=lambda model, png: ("Chapter 1: Alpha", False), log=lambda message: None)
    assert report.by_model == []
    assert any("rejected" in note for _, note in report.notes)
    assert "conduction" in read(tmp_path / "sortie")["1 - Chapter 1 Alpha.md"]


def test_a_word_lost_on_the_way_is_reported(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    reading = "\n\n".join(["## Chapter 1: Alpha", BODY.replace("convection", "$c$"),
                           "## 1.1. Detail: sub/part", "Un second paragraphe, sous le titre de detail."])
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr_pages="1", pages="1-2",
                            ocr=lambda model, png: (reading, False), log=lambda message: None)
    assert report.by_model == [(1, "glm-ocr", "reading requested")]
    assert report.notes == [(1, "1 PDF word(s) missing from the converted text: convection")]
    assert "- p. 1: 1 PDF word(s) missing" in read(tmp_path / "sortie")["sortie.md"]


def test_pdf_without_bookmarks_gives_one_file(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf, toc=False)
    report = pdf2md.convert(pdf, tmp_path / "sortie", pages="1-2", log=lambda message: None)
    assert sorted(read(tmp_path / "sortie")) == ["0 - guide.md", "sortie.md"]
    assert report.bookmarks == 0


def test_the_contents_start_at_the_shallowest_bookmark_and_go_down_one_step_at_a_time(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_simple_pdf(pdf, [[LINE], [LINE], ["Heading 2", *PARAGRAPH], ["Heading 3", *PARAGRAPH]],
                    toc=[[1, "Part", 1], [2, "Chapter", 1], [3, "Heading 2", 3], [3, "Heading 3", 4]])
    pdf2md.convert(pdf, tmp_path / "out", pages="3-4", level=3, log=lambda message: None)
    # Four spaces after the blank line made a code block, whose links were no longer links.
    assert ("## Contents\n\n- [Heading 2](1%20-%20Heading%202.md) — p. 3\n"
            "- [Heading 3](2%20-%20Heading%203.md) — p. 4\n") in read(tmp_path / "out")["out.md"]
    # A bookmark three levels below the one above, its parents on a page left out: six spaces
    # under an item are a code block too.
    pdf = tmp_path / "jump.pdf"
    make_simple_pdf(pdf, [["Part", *PARAGRAPH], ["Deep", *PARAGRAPH], [LINE]],
                    toc=[[1, "Part", 1], [2, "Mid", 3], [3, "Low", 3], [4, "Deep", 2]])
    pdf2md.convert(pdf, tmp_path / "out2", pages="1-2", log=lambda message: None)
    assert "\n- [Part](1%20-%20Part.md) — p. 1\n  - Deep — p. 2\n" in read(tmp_path / "out2")["out2.md"]


# --- short pages, blank pages, and unexpected model outputs -------------------------


LINE = "A single line of text that is longer than twenty characters."
PARAGRAPH = [f"Paragraph line number {i} with enough words to be ordinary text." for i in range(12)]


def make_simple_pdf(path, pages, toc=None):
    """A PDF whose every page is a list of lines; an empty list makes a blank page."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        for i, line in enumerate(lines):
            page.insert_text((72, 90 + 16 * i), line, fontsize=11)
    if toc:
        doc.set_toc(toc)
    doc.save(path)


def make_margin_pdf(path, pages, margin=1, y=800, size=9, x=72):
    """A PDF with ordinary body lines and one or more lines in the physical bottom margin."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        split = len(lines) - margin
        for i, line in enumerate(lines[:split]):
            page.insert_text((72, 90 + 16 * i), line, fontsize=11)
        for i, line in enumerate(lines[split:]):
            page.insert_text((x, y + 20 * i), line, fontsize=size)
    doc.save(path)


def text_of(folder):
    return "\n".join(read(folder).values())


def body_text(folder):
    """The converted notes, without the entry note that quotes the conversion report."""
    return "\n".join(text for name, text in read(folder).items() if name != f"{folder.name}.md")


def never_called(model, png):
    raise AssertionError(f"the model {model} was not to be called")


def test_a_lone_line_is_kept(tmp_path):
    pdf = tmp_path / "une-ligne.pdf"
    make_simple_pdf(pdf, [[LINE]])
    pdf2md.convert(pdf, tmp_path / "seule", log=lambda message: None)
    assert LINE in text_of(tmp_path / "seule")
    make_simple_pdf(pdf, [PARAGRAPH, [LINE], PARAGRAPH])
    report = pdf2md.convert(pdf, tmp_path / "milieu", log=lambda message: None)
    assert LINE in text_of(tmp_path / "milieu")
    assert any(page == 2 and "text taken back as is" in note for page, note in report.notes)


def test_a_repeated_footer_is_not_brought_back(tmp_path):
    footer = "Release 2024 - All rights reserved - proprietary information"
    pdf = tmp_path / "pied.pdf"
    # Exact recurrence keeps the baseline behavior; no new geometric threshold applies here.
    make_margin_pdf(pdf, [PARAGRAPH + [footer, "1"], [footer, "2"], PARAGRAPH + [footer, "3"],
                          PARAGRAPH + [footer, "4"]], margin=2)
    out = tmp_path / "sortie"
    report = pdf2md.convert(pdf, out, log=lambda message: None)
    # Page 2 has only the footer and its number: nothing to take back.
    assert not any("text taken back" in note for _, note in report.notes)
    assert footer not in body_text(out)
    assert any(line["text"] == footer and line["action"] == "dropped" for line in report.margin_lines)


def test_exact_recurrence_needs_neither_a_share_nor_a_fixed_position(tmp_path):
    pdf = tmp_path / "exact.pdf"
    footer = "Exact footer despite alternating positions"
    doc = pymupdf.open()
    for number in range(1, 7):
        page = doc.new_page()
        for i, line in enumerate(PARAGRAPH):
            page.insert_text((72, 90 + 16 * i), line, fontsize=11)
        if number % 2 == 0:  # three occurrences out of six pages: below the rejected 60 % threshold
            page.insert_text((72 if number % 4 == 0 else 400, 800 if number % 4 == 0 else 760),
                             footer, fontsize=9)
    doc.save(pdf)
    doc.close()
    doc = pymupdf.open(pdf)
    repeated = pdf2md.repeated_lines(doc)
    doc.close()
    assert pdf2md.line_key(footer) in repeated
    assert repeated.reasons[pdf2md.line_key(footer)] == "exactly repeated line"
    report = pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    dropped = [line for line in report.margin_lines if line["text"] == footer]
    assert len(dropped) == 3 and all(line["action"] == "dropped" for line in dropped)


def test_a_short_page_keeps_its_text_and_is_not_sent_to_a_model(tmp_path):
    pdf = tmp_path / "court.pdf"
    make_simple_pdf(pdf, [PARAGRAPH, ["Part II"], PARAGRAPH])
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=never_called, log=lambda message: None)
    assert "Part II" in text_of(tmp_path / "sortie")
    assert report.unread == [] and report.by_model == []


def test_a_blank_page_is_neither_sent_to_a_model_nor_unread(tmp_path):
    pdf = tmp_path / "blanche.pdf"
    make_simple_pdf(pdf, [PARAGRAPH, []])
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=never_called, log=lambda message: None)
    assert report.unread == [] and (2, "blank page") in report.notes


def test_pages_that_select_nothing_give_a_clear_error(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    with pytest.raises(ValueError, match="no page"):
        pdf2md.convert(pdf, tmp_path / "sortie", pages="9-12", log=lambda message: None)


def test_a_figure_invented_by_a_model_is_dropped(tmp_path):
    pdf = tmp_path / "texte.pdf"
    make_simple_pdf(pdf, [PARAGRAPH, PARAGRAPH])
    reading = "\n\n".join(PARAGRAPH) + "\n\n![](images/inexistant.png)\n"
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr_pages="1",
                            ocr=lambda model, png: (reading, False), log=lambda message: None)
    assert "images/inexistant" not in text_of(tmp_path / "sortie")
    assert report.images == 0
    assert any("missing figure" in note for _, note in report.notes)


def test_a_figure_takes_the_place_of_the_link_a_model_wrote_for_it():
    # OpenStax p. 154: glm-ocr writes "![Figure 3.30](image)" where the figure stands. In the PDF the
    # figure follows a formula, which the model writes in LaTeX: anchored on it, the figure went astray.
    native = ("d. This occurs at t = 6.3 s. Therefore, the displacement is\n\n"
              "x(6.3) = 5.0(6.3 s ) − 1\n24(6.3 s )3 = 21.1 m.\n\n![](images/g-p0001-03.png)\n\n"
              "Figure 3.30 (a) Velocity of the motorboat as a function of time.\n\nSignificance")
    reading = ("d. This occurs at $t = 6.3$ s. Therefore, the displacement is\n\n"
               "$$x(6.3) = 5.0(6.3 \\text{ s}) - \\frac{1}{24}(6.3 \\text{ s})^3 = 21.1 \\text{ m}.$$\n\n"
               "![Figure 3.30](image)\n\n(a) Velocity of the motorboat as a function of time.\n\nSignificance")
    text, orphans = pdf2md.anchor_images(reading, native, {})
    # Blank lines aside: the notes are written paragraph by paragraph.
    lines = [line for line in text.split("\n") if line]
    assert orphans == 0 and lines[1].startswith("$$x(6.3)")
    assert lines[2:4] == ["![](images/g-p0001-03.png)", "![Figure 3.30](image)"]
    # The link leads nowhere: it gives way to its text, the number of the figure read on the page.
    page = pdf2md.Page(1, text, reader="glm-ocr")
    pdf2md.drop_unknown_images(page, {"g-p0001-03.png"})
    assert [line for line in page.text.split("\n") if line][2:5] == [lines[2], "Figure 3.30", lines[4]]
    assert page.notes == ["link to a missing figure removed: image; its text kept: Figure 3.30"]
    # Not as many links as figures: each figure goes after the line that preceded it in the PDF.
    text, _ = pdf2md.anchor_images(reading.replace("![Figure 3.30](image)", "![a](image) ![b](image)"), native, {})
    assert [line for line in text.split("\n") if line][-2:] == ["Significance", "![](images/g-p0001-03.png)"]


def test_the_pdf_text_keeps_its_links_to_elsewhere():
    # A guide to Markdown writes links as its examples: only a model's reading loses those that lead nowhere.
    page = pdf2md.Page(1, "Write ![a cat](cat) for a picture.")
    pdf2md.drop_unknown_images(page, set())
    assert page.text == "Write ![a cat](cat) for a picture." and page.notes == []


def test_a_model_that_returns_nothing_does_not_stop_the_conversion(tmp_path):
    pdf = tmp_path / "texte.pdf"
    make_simple_pdf(pdf, [PARAGRAPH])
    pdf2md.convert(pdf, tmp_path / "sortie", ocr_pages="1", ocr=lambda model, png: (None, False),
                   log=lambda message: None)
    assert "Paragraph line number 3" in text_of(tmp_path / "sortie")


def test_an_extract_without_bookmarks_does_not_say_the_pdf_has_none(tmp_path):
    pdf = tmp_path / "signets.pdf"
    make_simple_pdf(pdf, [PARAGRAPH, PARAGRAPH, PARAGRAPH], toc=[[1, "Un", 1], [1, "Trois", 3]])
    report = pdf2md.convert(pdf, tmp_path / "sortie", pages="2", log=lambda message: None)
    assert "the PDF has no bookmarks" not in " ".join(report.lines())
    assert "none of the PDF's 2 bookmarks" in " ".join(report.lines())
    assert "0 - Start of the extract.md" in read(tmp_path / "sortie")


def test_an_extract_without_bookmarks_keeps_the_headings_of_the_layout(tmp_path):
    pdf = tmp_path / "signets.pdf"
    doc = pymupdf.open()
    for title in ("First part", "Second part"):
        page = doc.new_page()
        page.insert_text((72, 90), title, fontsize=20)
        page.insert_text((72, 130), BODY, fontsize=11)
    doc.set_toc([[1, "First part", 1]])
    doc.save(pdf)
    pdf2md.convert(pdf, tmp_path / "sortie", pages="2", log=lambda message: None)
    assert re.search(r"^#+ .*Second part", text_of(tmp_path / "sortie"), re.M)


def test_main_return_codes(tmp_path, capsys):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "a"), "--pages", "1-2", "--ocr", "no"]) == 0
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "b"), "--ocr", "no"]) == 2
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "c"), "--pages", "9"]) == 1
    assert "Error: no page" in capsys.readouterr().err


def test_failed_readings_exit_three_unless_pages_are_unread(tmp_path, monkeypatch):
    assert pdf2md.Report(tmp_path).code == 0
    assert pdf2md.Report(tmp_path, failed=[1]).code == 3
    # A scan the model failed to read is also unread: the missing page is the graver news.
    assert pdf2md.Report(tmp_path, unread=[1], failed=[1]).code == 2
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    monkeypatch.setattr(pdf2md, "convert", lambda *args, **kwargs: pdf2md.Report(tmp_path, failed=[2]))
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "a"), "--ocr", "no"]) == 3


def test_french_options_of_versions_up_to_0_8_are_no_longer_accepted(tmp_path, capsys):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    for argv, said in ((["--sortie", str(tmp_path / "a")], "unrecognized arguments: --sortie"),
                       (["--ocr", "non"], "invalid choice: 'non'")):
        with pytest.raises(SystemExit) as stopped:
            pdf2md.main([str(pdf), *argv])
        assert stopped.value.code == 1 and said in capsys.readouterr().err
    assert not (tmp_path / "a").exists() and not (tmp_path / "guide").exists()


def test_spans_and_report_lines_group_pages():
    assert pdf2md.spans([9, 3, 4, 5, 11]) == "3-5, 9, 11"
    report = pdf2md.Report(pathlib.Path("x"), by_model=[(3, "m", "scan"), (4, "m", "scan"), (7, "g", "formulas")],
                           unread=[1, 2])
    lines = report.lines()
    assert "Pages read by a model, to review first: m (scan) p. 3-4; g (formulas) p. 7" in lines
    assert "Unread pages: p. 1-2" in lines


def test_changing_numbers_need_folio_evidence_not_just_a_page_offset(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_simple_pdf(pdf, [[f"Page {n} of 3", "Release 2024 confidential", f"Step {step} completed", f"Run {n}"]
                          for n, step in ((1, 4), (2, 7), (3, 9))])
    doc = pymupdf.open(pdf)
    repeated = pdf2md.repeated_lines(doc)
    doc.close()
    # Exact recurrence and an explicit page label are enough here; an arbitrary changing number is not.
    assert {"pageof", "releaseconfidential"} <= repeated and "stepcompleted" not in repeated
    # The page-offset rule is restored without a keyword blacklist: Run follows the
    # page and is dropped, but flagged for review like any other numbered line.
    assert "run" in repeated and repeated.reasons["run"] == "page-following number"
    assert pdf2md.margin_decision("Run 1", repeated) == (True, "page-following number", True)


def test_a_caption_never_counts_as_a_running_line():
    repeated = {pdf2md.line_key("Figure 1 caption"), pdf2md.line_key("Page 1")}
    assert not pdf2md.running_line("Figure 2 caption", repeated) and pdf2md.running_line("Page 2", repeated)
    for caption in ("FIGURE 1.3 Initial growth", "Fig. 2 Shaft", "Table IV Loads", "Tableau 3 : Charges"):
        assert pdf2md.CAPTION_RE.match(caption), caption
    for line in ("Table of Contents", "Figures and tables", "Table civil works"):
        assert not pdf2md.CAPTION_RE.match(line), line


def test_numbered_captions_at_the_foot_of_their_pages_are_kept(tmp_path):
    # The audit of 20/12/2026: "Figure 1 caption" to "Figure 3 caption" shared a key without their
    # numbers, recurred on three pages, and all three were dropped as a footer, without a note.
    pdf = tmp_path / "guide.pdf"
    doc = pymupdf.open()
    for n in (1, 2, 3):
        page = doc.new_page()
        for i, line in enumerate(PARAGRAPH):
            page.insert_text((72, 90 + 16 * i), line, fontsize=11)
        page.insert_text((72, 800), f"Figure {n} caption", fontsize=9)
    doc.save(pdf)
    pdf2md.convert(pdf, ocr=None, log=lambda message: None)
    text = text_of(pdf.with_suffix(""))
    assert all(f"Figure {n} caption" in text for n in (1, 2, 3))


def test_non_linear_explicit_folios_are_dropped_and_audited_without_note_flood(tmp_path):
    pdf = tmp_path / "folios.pdf"
    labels = [f"Page {n}" for n in (1, 2, 1, 2)]
    doc = pymupdf.open()
    for label, x, y in zip(labels, (72, 400, 72, 400), (800, 780, 800, 780)):
        page = doc.new_page()
        for i, line in enumerate(PARAGRAPH):
            page.insert_text((72, 90 + 16 * i), line, fontsize=11)
        page.insert_text((x, y), label, fontsize=9)  # alternating positions remain valid margin evidence
    doc.save(pdf)
    doc.close()
    out, review = tmp_path / "out", tmp_path / "review"
    report = pdf2md.convert(pdf, out, ocr=None, review=review, log=lambda message: None)
    text = body_text(out)
    assert all(label not in text for label in labels)
    dropped = [line for line in report.margin_lines if line["action"] == "dropped"]
    assert [line["text"] for line in dropped] == labels
    assert not any("ambiguous margin line" in note for _, note in report.notes)
    # One grouped report line represents all four folios; report.json still has every occurrence.
    assert len([line for line in report.lines() if line.startswith("Margin lines dropped")]) == 1
    data = json.loads((review / "report.json").read_text(encoding="utf-8"))
    assert len(data["margin_lines"]) == 4
    assert "Margin lines dropped" in (review / "review.html").read_text(encoding="utf-8")


def test_page_following_lines_are_dropped_and_flagged_without_keyword_special_cases(tmp_path):
    for word in ("Run", "Caption", "Schematic"):
        pdf = tmp_path / f"{word.lower()}.pdf"
        labels = [f"{word} {n}" + (" caption" if word == "Run" else "") for n in (1, 2, 3)]
        make_margin_pdf(pdf, [PARAGRAPH + [label] for label in labels])
        out = tmp_path / f"{word.lower()}-out"
        report = pdf2md.convert(pdf, out, ocr=None, log=lambda message: None)
        text = body_text(out)
        assert all(label not in text for label in labels)
        assert len(report.margin_lines) == 3
        assert all(line["action"] == "dropped" and line["ambiguous"] for line in report.margin_lines)
        assert all(line["reason"] == "page-following number" for line in report.margin_lines)
        assert not any("ambiguous margin line kept" in note for _, note in report.notes)
        assert len([line for line in report.lines() if line.startswith("Margin lines dropped")]) == 1


def test_page_following_offset_rule_is_restored_for_real_footers(tmp_path):
    families = (
        [f"Rotor Guide 2-{n}" for n in range(5, 10)],
        [f"Release 2024 R1 - All rights reserved. {n}" for n in range(41, 46)],
    )
    for index, labels in enumerate(families):
        pdf = tmp_path / f"footer-{index}.pdf"
        make_margin_pdf(pdf, [PARAGRAPH + [label] for label in labels], y=810)
        doc = pymupdf.open(pdf)
        repeated = pdf2md.repeated_lines(doc)
        doc.close()
        assert all(pdf2md.running_line(label, repeated) for label in labels)
        out = tmp_path / f"out-{index}"
        review = tmp_path / f"review-{index}"
        report = pdf2md.convert(pdf, out, ocr=None, review=review, log=lambda message: None)
        assert all(label not in body_text(out) for label in labels)
        assert all(line["action"] == "dropped" and line["ambiguous"] for line in report.margin_lines)
        data = json.loads((review / "report.json").read_text(encoding="utf-8"))
        assert len(data["margin_lines"]) == 5
        assert set(data["flagged_pages"]) == {1, 2, 3, 4, 5}


def test_short_documents_keep_repeated_and_unique_ambiguous_margin_lines(tmp_path):
    pdf = tmp_path / "short.pdf"
    make_margin_pdf(pdf, [PARAGRAPH + ["Confidential"], PARAGRAPH + ["Confidential"]])
    out = tmp_path / "short-out"
    report = pdf2md.convert(pdf, out, ocr=None, log=lambda message: None)
    assert "Confidential" in body_text(out)
    assert len(report.margin_lines) == 2
    assert all(line["action"] == "kept" and line["ambiguous"] for line in report.margin_lines)
    assert not any("ambiguous margin line kept" in note for _, note in report.notes)
    assert len([line for line in report.lines() if line.startswith("Ambiguous margin lines kept")]) == 1

    unique = tmp_path / "unique.pdf"
    make_margin_pdf(unique, [PARAGRAPH + ["A unique draft note"]])
    unique_out, unique_review = tmp_path / "unique-out", tmp_path / "unique-review"
    unique_report = pdf2md.convert(unique, unique_out, ocr=None, review=unique_review, log=lambda message: None)
    assert "A unique draft note" in body_text(unique_out)
    assert unique_report.margin_lines[0]["ambiguous"]
    assert not any("ambiguous margin line kept" in note for _, note in unique_report.notes)
    data = json.loads((unique_review / "report.json").read_text(encoding="utf-8"))
    assert data["flagged_pages"] == [1]
    assert data["margin_lines"][0]["action"] == "kept"
    review = (unique_review / "review.html").read_text(encoding="utf-8")
    assert "margin kept" in review and "A unique draft note" in review


def test_bare_page_numbers_keep_baseline_behavior_and_are_grouped(tmp_path):
    pdf = tmp_path / "numbers.pdf"
    make_margin_pdf(pdf, [PARAGRAPH + [str(n)] for n in (1, 2, 1, 2)])
    out = tmp_path / "out"
    report = pdf2md.convert(pdf, out, ocr=None, log=lambda message: None)
    # As in 0.9.42, a bare folio does not need a new geometric proof. The audit is grouped.
    assert [line["action"] for line in report.margin_lines] == ["dropped"] * 4
    assert all(line["reason"] == "page number" for line in report.margin_lines)
    assert not any("ambiguous margin line kept" in note for _, note in report.notes)
    assert len([line for line in report.lines() if line.startswith("Margin lines dropped (page number)")]) == 1


def test_page_offset_rule_does_not_require_identical_coordinates(tmp_path):
    pdf = tmp_path / "geometry.pdf"
    doc = pymupdf.open()
    for n, y in ((1, 800), (2, 400), (3, 800)):
        page = doc.new_page()
        for i, line in enumerate(PARAGRAPH):
            page.insert_text((72, 90 + 16 * i), line, fontsize=11)
        page.insert_text((72, y), f"Page {n}", fontsize=9)
    doc.save(pdf)
    doc.close()
    doc = pymupdf.open(pdf)
    repeated = pdf2md.repeated_lines(doc)
    doc.close()
    assert "page" in repeated and repeated.reasons["page"] == "page-following number"
    assert all(pdf2md.running_line(f"Page {n}", repeated) for n in (1, 2, 3))
    out = tmp_path / "out"
    report = pdf2md.convert(pdf, out, ocr=None, log=lambda message: None)
    assert all(f"Page {n}" not in body_text(out) for n in (1, 2, 3))
    # Only occurrences handled as layout margins are audited; the body occurrence
    # follows the same running rule but is not a margin decision.
    assert report.margin_lines
    assert all(line["action"] == "dropped" and line["reason"] == "page-following number"
               and not line["ambiguous"] for line in report.margin_lines)
    assert not any("ambiguous margin line kept" in note for _, note in report.notes)


def test_footers_of_one_pdf_do_not_follow_into_the_next(tmp_path):
    footer = "Release 2024 - All rights reserved - proprietary information"
    first, second = tmp_path / "premier.pdf", tmp_path / "second.pdf"
    # Keep the true-footer fixture in its physical zone; exact recurrence itself needs no geometry.
    make_margin_pdf(first, [PARAGRAPH + [footer], PARAGRAPH + [footer], PARAGRAPH + [footer], [footer]])
    make_simple_pdf(second, [PARAGRAPH, [footer], PARAGRAPH])
    # Directly: a closed document often leaves its address to the next one.
    doc = pymupdf.open(first)
    assert pdf2md.line_key(footer) in pdf2md.repeated_lines(doc)
    doc.close()
    del doc
    doc = pymupdf.open(second)
    assert pdf2md.line_key(footer) not in pdf2md.repeated_lines(doc)
    doc.close()
    # Through two conversions in a row: the lone line of the second PDF is its content.
    pdf2md.convert(first, tmp_path / "a", log=lambda message: None)
    pdf2md.convert(second, tmp_path / "b", log=lambda message: None)
    assert footer in text_of(tmp_path / "b")


def test_a_blank_page_asked_for_is_still_not_sent_to_a_model(tmp_path):
    pdf = tmp_path / "blanche.pdf"
    make_simple_pdf(pdf, [PARAGRAPH, []])
    calls = []  # never_called is not enough: its error would pass for a model failure
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr_pages="2", ocr=lambda model, png: calls.append(model),
                            log=lambda message: None)
    assert calls == [] and report.by_model == [] and (2, "blank page") in report.notes


def test_a_model_that_times_out_is_not_asked_again(tmp_path):
    pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False))
    doc.save(pdf)
    calls = []

    def stuck(model, png):
        calls.append(model)
        raise TimeoutError("timed out")

    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=stuck, log=lambda message: None)
    assert len(calls) == 1 and report.unread == [1, 2, 3]


def test_an_output_under_a_file_is_refused_before_any_model_reads(tmp_path):
    # The audit of 20/12/2026: the model was called, then the notes could not be written.
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    (tmp_path / "fichier").write_text("x")
    (tmp_path / "pris").mkdir()
    (tmp_path / "pris" / "images").write_text("x")
    # Below the folder too: its images, the review's pages (review of 0.9.41).
    for out, review in ((tmp_path / "fichier" / "sortie", None), (tmp_path / "sortie", tmp_path / "fichier" / "r"),
                        (tmp_path / "pris", None)):
        with pytest.raises(NotADirectoryError, match="is a file"):
            pdf2md.convert(pdf, out, ocr=never_called, review=review, log=lambda message: None)
    assert not (tmp_path / "sortie").exists()


def test_a_file_written_whole_replaces_the_old_one_only_once_complete(tmp_path, monkeypatch):
    note = tmp_path / "note.md"
    note.write_text("ancienne version")

    def full_disk(self, *args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pathlib.Path, "write_text", full_disk)
    with pytest.raises(OSError):
        pdf2md.write_whole(note, "nouvelle version")
    monkeypatch.undo()
    assert note.read_text() == "ancienne version" and [p.name for p in tmp_path.iterdir()] == ["note.md"]
    pdf2md.write_whole(note, "nouvelle version")
    assert note.read_text() == "nouvelle version" and [p.name for p in tmp_path.iterdir()] == ["note.md"]


@pytest.mark.skipif(os.name == "nt", reason="modes and owners of POSIX")
def test_a_file_written_whole_keeps_the_mode_and_owner_of_the_one_it_replaces(tmp_path):
    # Review of 0.9.41: a note of a shared vault became root's, 0644, after --overwrite.
    note = tmp_path / "note.md"
    note.write_text("ancienne version")
    os.chmod(note, 0o660)
    if os.geteuid() == 0:
        os.chown(note, 99, 100)
    pdf2md.write_whole(note, "nouvelle version")
    assert note.stat().st_mode & 0o7777 == 0o660
    if os.geteuid() == 0:
        assert (note.stat().st_uid, note.stat().st_gid) == (99, 100)


def test_main_gives_clear_messages(tmp_path, capsys, monkeypatch):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    assert pdf2md.main([str(pdf), "--pages", "2-abc", "--ocr", "no"]) == 1
    assert 'invalid page range: "2-abc", write "7" or "7-12"' in capsys.readouterr().err
    (tmp_path / "fichier.txt").write_text("x")
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "fichier.txt"), "--ocr", "no"]) == 1
    assert "is a file" in capsys.readouterr().err

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(pdf2md, "convert", interrupted)
    assert pdf2md.main([str(pdf), "--ocr", "no"]) == 130
    assert "Conversion interrupted" in capsys.readouterr().err


def test_argument_errors_exit_one_not_two(capsys):
    # Code 2 belongs to "unread pages": a command-line error must not carry
    # this code, otherwise it is mistaken for an incomplete conversion by whoever
    # reads the return code.
    with pytest.raises(SystemExit) as excinfo:
        pdf2md.main(["guide.pdf", "--level", "0", "--ocr", "no"])
    assert excinfo.value.code == 1
    with pytest.raises(SystemExit) as exit_info:
        pdf2md.main(["--ocr", "no"])
    assert exit_info.value.code == 1
    assert "Error: the following arguments are required: pdf" in capsys.readouterr().err


def test_a_section_named_like_the_folder_is_not_overwritten_by_the_index(tmp_path):
    pdf = tmp_path / "1 - Chapter 1.pdf"
    make_simple_pdf(pdf, [["Chapter 1"] + PARAGRAPH, ["Chapter 2"] + PARAGRAPH],
                    toc=[[1, "Chapter 1", 1], [1, "Chapter 2", 2]])
    report = pdf2md.convert(pdf, log=lambda message: None)
    files = read(tmp_path / "1 - Chapter 1")
    assert report.files == len(files) == 3
    assert "Paragraph line number 3" in files["1 - Chapter 1 (section).md"]
    assert "## Contents" in files["1 - Chapter 1.md"]


def test_pages_ocr_that_selects_no_converted_page_is_an_error(tmp_path):
    pdf = tmp_path / "texte.pdf"
    make_simple_pdf(pdf, [PARAGRAPH, PARAGRAPH, PARAGRAPH])
    with pytest.raises(ValueError, match="selects no converted page"):
        pdf2md.convert(pdf, tmp_path / "a", ocr_pages="999", log=lambda message: None)
    with pytest.raises(ValueError, match="selects no converted page"):
        pdf2md.convert(pdf, tmp_path / "b", pages="1", ocr_pages="3", log=lambda message: None)


def test_a_lone_bracket_in_a_bookmark_does_not_break_its_link(tmp_path):
    pdf = tmp_path / "crochet.pdf"
    make_simple_pdf(pdf, [["Note] fin"] + PARAGRAPH], toc=[[1, "Note] fin", 1]])
    pdf2md.convert(pdf, tmp_path / "sortie", log=lambda message: None)
    assert "- [Note\\] fin](1%20-%20Note%20fin.md) — p. 1" in read(tmp_path / "sortie")["sortie.md"]


def test_dpi_is_bounded_and_lack_of_memory_is_reported(tmp_path, capsys, monkeypatch):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    with pytest.raises(SystemExit) as exit_info:
        pdf2md.main([str(pdf), "--dpi", "601", "--ocr", "no"])
    assert exit_info.value.code == 1 and "at most 600 dpi" in capsys.readouterr().err

    def no_memory(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(pdf2md, "convert", no_memory)
    assert pdf2md.main([str(pdf), "--ocr", "no"]) == 1
    assert "not enough memory" in capsys.readouterr().err


def test_image_names_carry_the_index_of_their_box(tmp_path):
    # Removing figures from a model's reading relies on this naming internal to
    # pymupdf4llm (document_layout.py): if it changes, this test must say so.
    import pymupdf4llm

    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    doc = pymupdf.open(pdf)
    chunks = pymupdf4llm.to_markdown(doc, page_chunks=True, write_images=True, image_path=str(tmp_path),
                                     image_format="png", header=False, footer=False, use_ocr=False)
    checked = 0
    for chunk in chunks:
        boxes = {box["index"]: box["class"] for box in chunk["page_boxes"]}
        for name in pdf2md.IMAGE_RE.findall(pdf2md.relink_images(chunk["text"], "guide", {})):
            assert boxes.get(pdf2md.image_index(name)) == "picture", name
            checked += 1
    assert checked >= 2


def test_overwrite_deletes_nothing(tmp_path):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    out = tmp_path / "sortie"
    pdf2md.convert(pdf, out, ocr=None, log=lambda message: None)
    (out / "mes notes.md").write_text("à garder")
    (out / "images" / "ancienne.png").write_bytes(b"png")
    before = set(read(out))
    pdf2md.convert(pdf, out, ocr=None, overwrite=True, log=lambda message: None)
    assert (out / "mes notes.md").read_text() == "à garder"
    assert (out / "images" / "ancienne.png").read_bytes() == b"png"
    assert set(read(out)) == before


def test_ask_ollama_retries_without_think_and_reports_truncation():
    import http.server
    import json
    import threading

    received = []

    class Ollama(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, body))
            if "think" in body:  # a model without reasoning refuses this field
                self.send_response(400)
                self.end_headers()
                return
            reply = json.dumps({"message": {"content": "Texte lu."}, "done_reason": "length"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        assert pdf2md.ask_ollama(url, "glm-ocr", b"png", timeout=10) == ("Texte lu.", True)
    finally:
        server.shutdown()
    assert [path for path, _ in received] == ["/api/chat", "/api/chat"]
    first, second = received[0][1], received[1][1]
    assert "think" in first and "think" not in second
    assert second["model"] == "glm-ocr" and second["messages"][0]["images"] == ["cG5n"]


def test_remaining_time_is_estimated_from_pages_already_read():
    assert pdf2md.duration(30) == "less than a minute"
    assert pdf2md.duration(14 * 60) == "14 min"
    assert pdf2md.duration(170 * 60) == "2 h 50"
    # The first call, which loads the model, is set aside as soon as other measurements exist.
    durations = {"glm-ocr": [120, 60, 60], "qwen3.6:35b": []}
    assert pdf2md.remaining(durations, ["glm-ocr", "glm-ocr", "qwen3.6:35b"]) == (
        "remaining ≈ 2 min (3 p.), including 1 p. for qwen3.6:35b, not measured yet")


def test_model_reading_announces_its_pages_and_what_remains(tmp_path):
    pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False))
    doc.save(pdf)
    messages = []
    pdf2md.convert(pdf, tmp_path / "sortie", ocr=lambda model, png: ("Texte lu.", False), log=messages.append)
    assert "  3 pages to read by a model: 3 by qwen3.6:35b" in messages
    read = [message for message in messages if " read in " in message]
    assert len(read) == 3
    assert all("remaining ≈" in message for message in read[:2]) and "remaining" not in read[2]


def test_repair_math_restores_symbols_cut_by_pymupdf():
    cut = "".join(chr(ord(c) - 0x10000) for c in "𝑝𝜎𝜀")
    math = {"font": "STIXGeneral-Italic", "flags": pymupdf.TEXT_FONT_ITALIC}
    assert pdf2md.repair_math(f"triaxiality {cut[0]}/{cut[1]}vm, strain {cut[2]}", math) == (
        "triaxiality p/σvm, strain ε")
    assert pdf2md.repair_math("𝑇𝑅") == "TR"


def test_repair_math_leaves_korean_text_alone():
    korean = "한국어 " + chr(0xD45D)
    assert pdf2md.repair_math(korean) == korean


def test_repair_math_leaves_high_hangul_alone_without_positive_math_context():
    for char in (chr(0xD400), chr(0xD45D), chr(0xD7A3)):
        ambiguous = []
        assert pdf2md.repair_math(char, ambiguous=ambiguous) == char
        assert ambiguous == [char]


def test_document_context_repairs_only_compatible_codepoints():
    cut = chr(0xD45D)
    math_page = RawPage([raw_span(cut)])
    math_doc = raw_doc(math_page)
    assert pdf2md.page_math_context(math_page).decisions[cut] is True
    assert pdf2md.repair_page_text(math_page, cut) == "p"
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, math_page)
    assert converted.notes == []

    korean_page = RawPage([raw_span(cut, font="NotoSansCJK")])
    korean_doc = raw_doc(korean_page)
    assert pdf2md.page_math_context(korean_page).decisions[cut] is False
    assert pdf2md.repair_page_text(korean_page, cut) == cut
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, korean_page)
    assert converted.notes == []

    unknown_page = RawPage([raw_span(cut, font="UnknownFont")])
    unknown_doc = raw_doc(unknown_page)
    assert pdf2md.page_math_context(unknown_page).decisions[cut] is None
    assert pdf2md.repair_page_text(unknown_page, cut) == cut
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, unknown_page)
    assert len(converted.notes) == 1 and "ambiguous" in converted.notes[0]

    conflict_page = RawPage([raw_span(cut), raw_span(cut, font="NotoSansCJK", gap=10)])
    conflict_doc = raw_doc(conflict_page)
    assert pdf2md.page_math_context(conflict_page).decisions[cut] is None
    assert pdf2md.repair_page_text(conflict_page, cut) == cut
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, conflict_page)
    pdf2md.report_ambiguity(converted, conflict_page)
    assert len(converted.notes) == 1 and "ambiguous" in converted.notes[0]


def test_document_context_rejects_order_and_provenance_guesses():
    cut = chr(0xD45D)
    # Raw extraction and geometric order disagree. No ordered-span guess is allowed:
    # the shared codepoint has conflicting contexts and both occurrences stay intact.
    page = RawPage([raw_span(cut, x=90, font="STIXGeneral"),
                    raw_span(cut, x=72, font="NotoSansCJK")])
    doc = raw_doc(page)
    chunk = {"text": cut * 2, "page_boxes": []}
    chunk["text"] = pdf2md.repair_page_text(page, chunk["text"], cut_only=True)
    assert chunk["text"] == cut * 2
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, page)
    assert len(converted.notes) == 1 and "ambiguous" in converted.notes[0]

    # A math glyph in a box does not prove that flattened text came from that glyph.
    # With no exact word match and conflicting document contexts, the table is ambiguous.
    page = RawPage([raw_span(cut, font="NotoSansCJK", y=500), raw_span(cut, font="STIXGeneral")])
    doc = raw_doc(page)
    page.words = []  # the layout omitted the words: no exact raw-word provenance remains
    assert pdf2md.table_math_evidence(page, cut, (70, 88, 100, 104)) is None
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, page)
    assert len(converted.notes) == 1 and "ambiguous" in converted.notes[0]


def test_table_global_ambiguity_overrides_an_exact_local_math_match():
    cut = chr(0xD45D)
    page = RawPage([
        raw_span(cut, font="NotoSansCJK", x=300, block=0),
        raw_span("H " + cut, font="STIXGeneral", x=72, block=1),
    ])
    doc = raw_doc(page)
    bbox = (70, 88, 110, 104)
    assert pdf2md.page_math_context(page).decisions[cut] is None
    assert pdf2md.table_math_evidence(page, cut, bbox) is None
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, page)
    assert len(converted.notes) == 1 and "ambiguous" in converted.notes[0]


def test_table_existing_math_does_not_hide_an_ambiguous_cut_character():
    resolved = chr(0xD45D + 0x10000)
    ambiguous = chr(0xD44E)
    page = RawPage([raw_span(resolved), raw_span(ambiguous, font="UnknownFont")])
    doc = raw_doc(page)
    raw = f"|{resolved}{ambiguous}|"
    assert pdf2md.MATH_RE.search(raw) and pdf2md.CUT_MATH_RE.search(raw)
    assert pdf2md.table_math_evidence(page, raw, (70, 88, 300, 104)) is None


def test_ambiguity_report_and_exact_word_repairs_are_lazy():
    page = RawPage([raw_span("ordinary prose")])
    doc = raw_doc(page)
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, page)
    assert converted.notes == [] and page.rawdict_calls == 0
    assert "_pdf2md_page_math_context" not in doc.__dict__

    cut = chr(0xD45D)
    page = RawPage([raw_span(cut)])
    doc = raw_doc(page)
    repaired = pdf2md.repair_words(page, page.words)
    assert repaired[0][4] == "p"
    assert page.rawdict_calls == 1
    assert "_pdf2md_page_math_context" not in doc.__dict__


def test_glyph_context_preserves_unknown_and_korean_priority():
    cut = chr(0xD45D)

    def glyph(font):
        return pdf2md.Glyph({"c": cut, "bbox": (0, 0, 1, 1), "origin": (0, 1)},
                            {"size": 10, "font": font, "flags": 0}, (0, 0, 0, 0))

    unknown = glyph("UnknownCustom")
    assert pdf2md._math_context(unknown) is None
    ambiguous = []
    assert pdf2md.plain_letter(cut, unknown, ambiguous) == (cut, None, False)
    assert ambiguous == [cut]

    both = glyph("NotoSansCJK Math")
    assert pdf2md._math_context(both) is False
    assert pdf2md._math_context({"font": "NotoSansCJK Math", "flags": 0}) is False
    assert pdf2md.plain_letter(cut, both) == (cut, None, False)


def test_production_word_checks_use_document_context():
    cut = chr(0xD45D)
    page = RawPage([raw_span(cut)])
    doc = raw_doc(page)
    bbox = (70, 88, 100, 104)
    assert pdf2md.box_words(page, bbox) == collections.Counter({"p": 1})
    assert pdf2md.carried_words(page)["p"] == 1

    cut_xi = chr(ord("𝜉") - 0x10000)
    page = RawPage([raw_span(f"G∗= {cut_xi}G 1")])
    doc = raw_doc(page)
    words, digits, total, symbols = pdf2md.formula_losses(page, (70, 88, 300, 104), r"G ^ {*} = 1")
    assert words == [] and digits == {} and total == 1
    assert symbols == {"ξ": 1}


def test_production_chunk_and_table_use_document_context():
    cut = chr(0xD45D)
    page = RawPage([raw_span(cut)])
    doc = raw_doc(page)
    chunk = {"text": f"|{cut}|", "page_boxes": []}
    chunk["text"] = pdf2md.repair_page_text(page, chunk["text"], cut_only=True)
    assert pdf2md.repair_math(chunk["text"]) == "|p|"
    assert pdf2md.table_math_evidence(page, f"|{cut}|", (70, 88, 100, 104)) is True

    korean_page = RawPage([raw_span(cut, font="NotoSansCJK")])
    raw_doc(korean_page)
    assert pdf2md.table_math_evidence(korean_page, f"|{cut}|", (70, 88, 100, 104)) is False

    unknown_page = RawPage([raw_span(cut, font="UnknownFont")])
    raw_doc(unknown_page)
    assert pdf2md.table_math_evidence(unknown_page, f"|{cut}|", (70, 88, 100, 104)) is None
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, unknown_page)
    assert len(converted.notes) == 1 and "ambiguous" in converted.notes[0]


def test_marked_words_cache_is_kept_and_reporting_is_deduplicated():
    cut = chr(0xD45D)
    page = RawPage([raw_span(cut, font="UnknownFont")])
    doc = raw_doc(page)
    first = pdf2md.marked_words(page)
    second = pdf2md.marked_words(page)
    assert first == second
    assert page.rawdict_calls == 2  # marked_words and glued_tokens, once each; the second call is cached
    converted = pdf2md.Page(1)
    pdf2md.report_ambiguity(converted, page)
    pdf2md.report_ambiguity(converted, page)
    assert len(converted.notes) == 1


def test_all_words_matches_ligatures_and_math_letters():
    assert pdf2md.all_words("deﬁned oﬀ 𝑝") == ["defined", "off", "p"]


def serve_api(replies):
    """A fake OpenAI-compatible service, which returns `replies` in order: (code, headers, body)."""
    import http.server
    import json
    import threading

    received = []

    class Api(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, dict(self.headers), body))
            code, headers, payload = replies[min(len(received), len(replies)) - 1]
            reply = json.dumps(payload).encode()
            self.send_response(code)
            for name, value in {"Content-Length": str(len(reply)), **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/v1/", received


def api_reply(text, finish="stop"):
    return 200, {}, {"choices": [{"message": {"content": text}, "finish_reason": finish}]}


def test_ask_api_sends_the_page_as_an_openai_request():
    server, url, received = serve_api([api_reply("Texte lu.", "length")])
    try:
        assert pdf2md.ask_api(url, "secret", "z-ai/glm-ocr", b"png", timeout=10) == ("Texte lu.", True)
    finally:
        server.shutdown()
    path, headers, body = received[0]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == "Bearer secret" and headers["User-Agent"].startswith("pdf2md/")
    text, image = body["messages"][0]["content"]
    # A service's model keeps the prompt its name calls for at Ollama.
    assert body["model"] == "z-ai/glm-ocr" and text == {"type": "text", "text": "Text Recognition:"}
    assert image == {"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}}
    assert body["temperature"] == 0 and body["max_tokens"] == pdf2md.NUM_PREDICT
    assert body["reasoning_effort"] == "none"  # otherwise a reasoning model returns an empty page


def test_ask_api_drops_the_fields_a_model_refuses():
    refused = (400, {}, {"error": {"message": 'field "max_completion_tokens" is not supported'}})
    vague = (400, {}, {"error": {"message": "invalid request"}})
    server, url, received = serve_api([refused, vague, api_reply("Lu.")])
    try:
        assert pdf2md.ask_api(url, "secret", "modele", b"png", timeout=10) == ("Lu.", False)
    finally:
        server.shutdown()
    sent = [sorted(set(body) & {"max_tokens", "reasoning_effort"}) for _, _, body in received]
    # The named field goes alone; failing a name, all those the tool can do without.
    assert sent == [["max_tokens", "reasoning_effort"], ["reasoning_effort"], []]
    # A refusal that persists with no field left to remove is passed on as is.
    server, url, received = serve_api([vague])
    try:
        with pytest.raises(RuntimeError, match="HTTP 400: invalid request"):
            pdf2md.ask_api(url, "secret", "modele", b"png", timeout=10)
    finally:
        server.shutdown()
    assert len(received) == 2


def test_ask_api_asks_again_when_the_service_is_busy(monkeypatch):
    waits = []
    monkeypatch.setattr(pdf2md.time, "sleep", waits.append)
    busy = {"error": {"message": "rate limited"}}
    server, url, received = serve_api([(429, {"Retry-After": "7"}, busy), (503, {}, busy), api_reply("Lu.")])
    try:
        assert pdf2md.ask_api(url, "", "modele", b"png", timeout=10) == ("Lu.", False)
    finally:
        server.shutdown()
    assert len(received) == 3 and waits == [7, 10]
    assert "Authorization" not in received[0][1]  # without a key, no empty header


def test_ask_api_does_not_follow_a_redirect_with_the_key():
    # urllib would follow a 302 to another host with the "Authorization" header: the key would go there.
    elsewhere, target, reached = serve_api([api_reply("Lu.")])
    moved = (302, {"Location": target.replace("127.0.0.1", "localhost") + "chat/completions?token=abc"}, {})
    server, url, received = serve_api([moved])
    try:
        with pytest.raises(PermissionError) as raised:
            pdf2md.ask_api(url, "secret", "modele", b"png", timeout=10)
    finally:
        server.shutdown()
        elsewhere.shutdown()
    assert len(received) == 1 and reached == []
    said = str(raised.value)
    assert said.startswith("HTTP 302: the service redirects to http://localhost:")
    assert "/v1/chat/completions;" in said and "token" not in said and "secret" not in said


def test_ask_api_gives_up_and_says_why(monkeypatch):
    monkeypatch.setattr(pdf2md.time, "sleep", lambda seconds: None)
    for replies, kind, said, calls in [
        ([(401, {}, {"error": {"message": "No auth\n credentials"}})], PermissionError,
         "HTTP 401: No auth credentials", 1),
        ([(404, {}, {"error": "model not found"})], RuntimeError, "HTTP 404: model not found", 1),
        ([(500, {}, {})], RuntimeError, "HTTP 500", pdf2md.API_TRIES),
        # An exhausted quota is not asked again; a lasting 429 is, then stops the reading.
        ([(429, {}, {"error": {"type": "FreeUsageLimitError", "message": "Free usage limit reached."}})],
         PermissionError, "HTTP 429: Free usage limit reached.", 1),
        ([(429, {}, {"error": {"message": "Provider returned error"}})], PermissionError,
         "HTTP 429: Provider returned error", pdf2md.API_TRIES),
        ([(200, {}, {"error": {"message": "provider down"}})], RuntimeError, "provider down", 1),
    ]:
        server, url, received = serve_api(replies)
        try:
            with pytest.raises(kind) as raised:
                pdf2md.ask_api(url, "secret", "modele", b"png", timeout=10)
        finally:
            server.shutdown()
        assert str(raised.value) == said and len(received) == calls
    # A refused key stops the reading; an unknown model only applies to its page.
    assert issubclass(PermissionError, OSError) and not issubclass(RuntimeError, OSError)


def test_a_refused_key_stops_the_reading_after_one_page(tmp_path):
    pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False))
    doc.save(pdf)
    calls = []

    def refused(model, png):
        calls.append(model)
        raise PermissionError("HTTP 401: key refused")

    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=refused, log=lambda message: None)
    assert len(calls) == 1 and report.unread == [1, 2, 3]
    assert any("HTTP 401" in note for _, note in report.notes)


def reader_for(*argv, environ=None):
    import argparse

    args = argparse.Namespace(api=None, ocr="auto", ollama="hote:11434", formula_model=None, scan_model=None)
    for name, value in zip(argv[::2], argv[1::2]):
        setattr(args, name, value)
    return pdf2md.reader(args, environ or {})


def test_reader_keeps_ollama_and_its_models_by_default():
    ocr, models, notice = reader_for()
    assert ocr and models == pdf2md.MODELS and notice == ""
    assert reader_for("scan_model", "inkling-2-mini")[1] == {"formulas": "glm-ocr", "scan": "inkling-2-mini"}
    assert reader_for("ocr", "no")[0] is None


def test_reader_uses_a_service_with_its_key_and_named_models():
    key = {"OPENROUTER_API_KEY": "secret"}
    ocr, models, notice = reader_for("api", "OpenRouter", "formula_model", "a/b", environ=key)
    assert ocr and models == {"formulas": "a/b", "scan": "a/b"}
    assert "openrouter.ai" in notice and "secret" not in notice
    models = reader_for("api", "scaleway", "formula_model", "f", "scan_model", "s",
                        environ={"SCW_SECRET_KEY": "secret"})[1]
    assert models == {"formulas": "f", "scan": "s"}
    # An address given in full (a local server) needs no key.
    assert reader_for("api", "http://hote:8000/v1", "scan_model", "m")[0]
    for argv, said in [
        (("api", "openrouter"), "name the model"),
        (("api", "openrouter", "scan_model", "m"), "OPENROUTER_API_KEY"),
        (("api", "inconnu", "scan_model", "m"), "neither an address nor a known service"),
    ]:
        with pytest.raises(ValueError, match=said):
            reader_for(*argv)
    # With no model to ask, neither key nor model is required.
    assert reader_for("api", "openrouter", "ocr", "no")[0] is None


def test_api_without_key_is_a_command_line_error(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    with pytest.raises(SystemExit) as stopped:
        pdf2md.main([str(pdf), "--api", "scaleway", "--scan-model", "m"])
    assert stopped.value.code == 1 and "SCW_SECRET_KEY" in capsys.readouterr().err
    assert not (tmp_path / "guide").exists()


def test_all_words_matches_greek_letters_written_in_latex():
    pdf = "density ρref and ρ0, strain εmax, stress Σ"
    latex = r"density $\rho_{ref}$ and $\rho_0$, strain $\varepsilon_{max}$, stress $\Sigma$"
    assert pdf2md.all_words(pdf) == pdf2md.all_words(latex) == [
        "density", "ρ", "ref", "and", "ρ", "0", "strain", "ε", "max", "stress", "σ"]
    # A command that starts like a Greek letter is not one.
    assert pdf2md.all_words(r"\etalon \pim") == ["etalon", "pim"]


def test_a_page_of_greek_symbols_read_in_latex_is_not_rejected():
    native = "The parameters ρ η μ ρ η μ ρ0 relate the volume."
    model = r"The parameters $\rho$ $\eta$ $\mu$ $\rho$ $\eta$ $\mu$ $\rho_0$ relate the volume."
    assert pdf2md.lost_words(native, model) == ([], 13)
    # A symbol really lost is still counted.
    assert pdf2md.lost_words(native, model.replace(r"$\mu$", ""))[0] == ["μ", "μ"]


def test_model_output_uses_the_math_delimiters_obsidian_renders():
    clean = pdf2md.clean_model_output
    assert clean(r"Thus \( \mu \) and \(\eta\) are") == r"Thus $\mu$ and $\eta$ are"
    assert clean("\\[\n v_0 = \\frac{V_0}{M} \n\\]") == r"$$v_0 = \frac{V_0}{M}$$"
    assert clean(r"| \(v_r = \left(\frac{v}{v_0}\right)\) | < 1 |") == r"| $v_r = \left(\frac{v}{v_0}\right)$ | < 1 |"
    # A LaTeX line break followed by spacing is not a formula; dollars stay as they are.
    kept = r"$$a = b \\[2pt] c = d$$ and $x$ [1] (see 2)"
    assert clean(kept) == kept


def test_cache_keeps_each_successful_reading(tmp_path):
    calls = []

    def ocr(model, png):
        calls.append((model, png))
        if png == b"panne":
            raise TimeoutError("serveur figé")
        return f"lu par {model}", model == "court"

    cached = pdf2md.Cached(ocr, tmp_path / "cache", "http://hote:11434")
    assert cached("glm-ocr", b"page") == ("lu par glm-ocr", False)
    assert cached("glm-ocr", b"page") == ("lu par glm-ocr", False)
    assert len(calls) == 1 and cached.hits == 1
    # Another page, another model or another address read again.
    cached("glm-ocr", b"autre page")
    cached("qwen", b"page")
    pdf2md.Cached(ocr, tmp_path / "cache", "https://service")("glm-ocr", b"page")
    assert len(calls) == 4
    # A truncated answer is kept as is; a failure is not.
    assert cached("court", b"page") == cached("court", b"page") == ("lu par court", True)
    for _ in range(2):
        with pytest.raises(TimeoutError):
            cached("glm-ocr", b"panne")
    assert len(calls) == 7
    assert not list((tmp_path / "cache").rglob("*.tmp"))


def test_cache_out_of_reach_does_not_stop_the_reading(tmp_path):
    (tmp_path / "fichier").write_text("pas un dossier")
    cached = pdf2md.Cached(lambda model, png: ("lu", False), tmp_path / "fichier", "hote")
    assert cached("m", b"page") == cached("m", b"page") == ("lu", False)
    assert cached.hits == 0
    # An unreadable kept reading is read again, not returned.
    folder = tmp_path / "cache"
    cached = pdf2md.Cached(lambda model, png: ("relu", False), folder, "hote")
    path = cached.path("m", b"page")
    path.parent.mkdir(parents=True)
    path.write_text("{tronqué")
    assert cached("m", b"page") == ("relu", False) and cached.hits == 0


def test_an_interrupted_conversion_resumes_from_kept_readings(tmp_path):
    pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    for shade in (40, 120, 200):  # three different images: three distinct readings
        page = doc.new_page()
        picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        picture.set_rect(picture.irect, (shade, 60, 60))
        page.insert_image(page.rect, pixmap=picture)
    doc.save(pdf)
    calls = []

    def stops_at_the_third(model, png):
        calls.append(png)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return f"Texte {len(calls)}.", False

    cached = pdf2md.Cached(stops_at_the_third, tmp_path / "cache", "hote")
    with pytest.raises(KeyboardInterrupt):
        pdf2md.convert(pdf, tmp_path / "sortie", ocr=cached, log=lambda message: None)
    assert not (tmp_path / "sortie").exists()

    messages = []
    cached = pdf2md.Cached(lambda model, png: ("Texte 3.", False), tmp_path / "cache", "hote")
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=cached, log=messages.append)
    assert cached.hits == 2 and report.unread == []
    assert sum("taken from an earlier reading" in message for message in messages) == 2
    assert sum(" read in " in message for message in messages) == 1
    assert "  2 page(s) taken from earlier readings, without calling the model" in messages
    text = "\n".join(read(tmp_path / "sortie").values())
    assert all(f"Texte {n}." in text for n in (1, 2, 3))


def test_cache_folder_never_defaults_to_the_output(tmp_path):
    assert pdf2md.cache_folder({"PDF2MD_CACHE": str(tmp_path)}) == tmp_path
    assert pdf2md.cache_folder({"XDG_CACHE_HOME": "/cache"}) == pathlib.Path("/cache/pdf2md")
    assert pdf2md.cache_folder({}).parts[-2:] == (".cache", "pdf2md")


def test_command_line_keeps_readings_unless_told_not_to(tmp_path, monkeypatch):
    pdf = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False))
    doc.save(pdf)
    calls = []
    monkeypatch.setattr(pdf2md, "ask_ollama",
                        lambda url, model, png, formula=False: calls.append(model) or ("Lu.", False))
    monkeypatch.setenv("PDF2MD_CACHE", str(tmp_path / "cache"))
    for out in ("a", "b"):
        assert pdf2md.main([str(pdf), "-o", str(tmp_path / out)]) == 0
    assert len(calls) == 1
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "c"), "--no-cache"]) == 0
    assert len(calls) == 2


def test_the_cache_keeps_no_token_of_the_address_and_only_for_its_owner(tmp_path):
    cached = pdf2md.Cached(lambda model, png: ("lu", False), tmp_path / "cache", "https://h/v1?key=SECRET#frag")
    cached("glm-ocr", b"page")
    [path] = (tmp_path / "cache").glob("*/*.json")
    assert "SECRET" not in path.read_text(encoding="utf-8") and json.loads(path.read_text())["origin"] == "https://h/v1"
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
    # The key still tells two addresses apart, the case of a path included.
    other = pdf2md.Cached(lambda model, png: ("lu", False), tmp_path / "cache", "https://h/v1?key=OTHER")
    assert other.path("glm-ocr", b"page") != cached.path("glm-ocr", b"page")
    assert pdf2md.cache_origin("HTTPS://Host.example/V1") == "https://host.example/V1"
    assert pdf2md.cache_origin("Scaleway") == "scaleway"
    # An address without its scheme keeps no token nor password either (review of 0.9.41).
    bare = pdf2md.Cached(lambda model, png: ("lu", False), tmp_path / "bare", "user:pw@localhost:11434?key=SECRET#f")
    bare("glm-ocr", b"page")
    [saved] = (tmp_path / "bare").glob("*/*.json")
    assert json.loads(saved.read_text())["origin"] == "localhost:11434"


def test_the_cache_keeps_no_password_of_the_address(tmp_path):
    assert pdf2md.without_credentials("https://user:secret@host:8080/v1") == "https://host:8080/v1"
    assert pdf2md.without_credentials("http://localhost:11434") == "http://localhost:11434"
    assert pdf2md.without_credentials("openrouter") == "openrouter"
    cached = pdf2md.Cached(lambda model, png: ("Lu.", False), tmp_path, "https://user:secret@host/v1")
    cached("m", b"png")
    [saved] = tmp_path.glob("*/*.json")
    assert "secret" not in saved.read_text(encoding="utf-8")


FORMULA_PAGE = "\n".join([
    "Relative volume: ", "", "![](images/g-p0001-03.png)", "", "",
    "<!-- Start of picture text -->", "vr = V = v<br>V0 v0<br><!-- End of picture text -->", "",
    "A figure: ", "", "![](images/g-p0001-05.png)", "", "The end."])


def formula_page():
    doc = pymupdf.open()
    pdf_page = doc.new_page()
    # The page carries the words of its text, away from the formula's zone: a whole reading
    # that gives them back adds nothing.
    for top, line in ((80, "Relative volume:"), (200, "A figure:"), (300, "The end.")):
        pdf_page.insert_text((72, top), line, fontsize=11)
    page = pdf2md.Page(1, FORMULA_PAGE, reason="formulas", formula_boxes={3: (100.0, 100.0, 300.0, 140.0)})
    return doc, page


def test_formulas_are_read_one_by_one_and_put_back_in_the_pdf_text():
    doc, page = formula_page()
    calls, messages = [], []

    def ocr(model, png, formula=False):
        calls.append(formula)
        return "$$ v_r = \\frac{V}{V_0}\n= \\frac{v}{v_0} $$", False

    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, messages.append)
    assert calls == [True]
    # The PDF's text and the figure stay; the formula's image and its broken text go.
    assert page.text == "\n".join([
        "Relative volume: ", "", r"$$v_r = \frac{V}{V_0} = \frac{v}{v_0}$$", "",
        "A figure: ", "", "![](images/g-p0001-05.png)", "", "The end."])
    assert (page.reader, page.reason, page.notes) == ("glm-ocr", "formulas, read one by one", [])
    assert any("reading 1 formula(s) on p. 1" in message for message in messages)


def test_an_unusable_formula_sends_the_whole_page_to_the_model():
    for answer in (("", False), ("$$ a $$", True), ("$a$ and $b$", False)):
        doc, page = formula_page()
        calls = []

        def ocr(model, png, formula=False):
            calls.append(formula)
            return answer if formula else ("Relative volume:\n\n$$v_r$$\n\nA figure:\n\nThe end.", False)

        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, lambda message: None)
        assert calls == [True, False] and page.reason == "formulas" and page.reader == "glm-ocr"
        assert "$$v_r$$" in page.text and "images/g-p0001-05.png" in page.text
        assert page.notes == ["a formula read alone is unusable: whole page sent to the model"]


def test_formulas_can_still_be_read_with_their_whole_page():
    doc, page = formula_page()
    calls = []
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png: calls.append(1) or (FORMULA_PAGE, False),
                            150, lambda message: None, zones=False)
    assert calls == [1] and page.reason == "formulas"


def test_place_formulas_gives_up_when_a_formula_has_no_place():
    assert pdf2md.place_formulas(FORMULA_PAGE, {3: "$$a$$", 9: "$$b$$"}) is None
    assert pdf2md.place_formulas("Sans image.", {}) == "Sans image."


def test_the_review_comment_of_a_formula_stays_off_a_line_it_would_cut():
    flagged = "<!-- pdf2md: formula read by glm-ocr may have lost terms; check it against the PDF -->\n\n$$a$$"
    alone = pdf2md.place_formulas("Before:\n\n![](images/g-p0001-03.png)\n\nAfter.", {3: flagged})
    assert alone == "Before:\n\n" + flagged + "\n\nAfter."
    in_row = pdf2md.place_formulas("|TSCL|Scale: ![](images/g-p0001-03.png)|", {3: flagged})
    assert in_row == "|TSCL|Scale: $$a$$|"


def test_block_formula_keeps_one_formula_between_double_dollars():
    assert pdf2md.block_formula("$$ a = b $$") == pdf2md.block_formula("$a = b$") == "$$a = b$$"
    assert pdf2md.block_formula(r"\[ a = b \]") == pdf2md.block_formula("a = b") == "$$a = b$$"
    assert pdf2md.block_formula("") == pdf2md.block_formula("$a$ . $b$") == ""
    # Two equations of the same box, returned as two blocks, stay two blocks.
    assert pdf2md.block_formula("$$c_0 = 1$$\n\n$$ s =\n2 $$") == "$$c_0 = 1$$\n\n$$s = 2$$"
    assert pdf2md.block_formula("$$a$$ puis $$b$$") == ""


def test_an_equation_number_written_beside_the_block_goes_into_it():
    # ocria-1, deepseek-ocr and olmocr2 write the number outside the $$: the reading was thrown away.
    assert pdf2md.block_formula("$$a = b$$ (2.25)") == r"$$a = b \tag{2.25}$$"
    assert pdf2md.block_formula("(10.28)\n$$\nd W = c\n$$") == r"$$d W = c \tag{10.28}$$"
    assert pdf2md.block_formula("```markdown\n$$x = 1$$\n(12.7)\n```<|endoftext|>") == r"$$x = 1 \tag{12.7}$$"
    # A number already tagged is not doubled; anything else beside the block still voids it.
    assert pdf2md.block_formula(r"$$a \tag{3} $$ (3)") == ""
    assert pdf2md.block_formula("$$a$$ (see below)") == pdf2md.block_formula("$$a$$ (2.5) $$b$$") == ""


def test_words_in_a_formula_get_back_the_spaces_math_mode_swallows():
    space = pdf2md.space_words
    # As glm-ocr writes it: left alone, the formula displays "ifV" and "0(Arrhenius)".
    assert space(r"\mathrm {S H K C 1} & \mathrm {i f} V _ {\mathrm {u}} \geq 1") == (
        r"\mathrm {S H K C 1} & \mathrm {i f}\  V _ {\mathrm {u}} \geq 1")
    assert space(r"x \mathrm{otherwise} y") == r"x \ \mathrm{otherwise}\  y"
    assert space(r"\mathrm {i f} B _ {*} = 0 (\mathrm {A r r h e n i u s}) \\ e") == (
        r"\mathrm {i f}\  B _ {*} = 0\ (\mathrm {A r r h e n i u s}) \\ e")
    # A subscript, a superscript, an argument, a unit, a function name are not words to space.
    for kept in (r"\sigma_ {\mathrm {m a j o r}}", r"x ^ {\mathrm {i g n i t i o n}}", r"\frac {m}{\mathrm {K g}}",
                 r"\mathrm {m a x} (a, b)", r"f (\mathrm {x})", r"g (\mathrm {S H K V B})", r"(\mathrm {i f})", r"\mathrm {a n d}."):
        assert space(kept) == kept
    assert pdf2md.block_formula(r"$$ a & \mathrm {i f} b $$") == r"$$a & \mathrm {i f}\  b$$"


def test_formula_zone_grows_without_reaching_into_its_neighbours():
    page = pymupdf.Rect(0, 0, 600, 800)
    box = {"bbox": (270, 124, 340, 150)}
    above, below = {"bbox": (70, 74, 540, 117)}, {"bbox": (70, 158, 110, 168)}
    aside = {"bbox": (500, 130, 540, 145)}  # an equation number, on the right: it bounds nothing
    margin = pdf2md.ZONE_MARGIN
    assert pdf2md.formula_zone(box, [box, below, aside], page) == (270 - margin, 124 - margin, 340 + margin, 150 + margin)
    wide_below = {"bbox": (70, 158, 540, 168)}
    assert pdf2md.formula_zone(box, [above, box, wide_below], page) == (270 - margin, 117, 340 + margin, 158)
    assert pdf2md.formula_zone({"bbox": (2, 3, 50, 20)}, [], page)[:2] == (0, 0)


def test_a_formula_is_sent_surrounded_by_white():
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 100, 172, 136), color=(0, 0, 0), fill=(0, 0, 0))
    image = pymupdf.Pixmap(pdf2md.formula_png(page, (100, 100, 172, 136)))
    pad = round(pdf2md.ZONE_PAD * pdf2md.ZONE_DPI / 72)
    # To within a pixel: rendering rounds the edges of the zone.
    assert abs(image.width - 300 - 2 * pad) <= 1 and abs(image.height - 150 - 2 * pad) <= 1
    assert image.pixel(2, 2) == (255, 255, 255) and image.pixel(image.width // 2, image.height // 2) == (0, 0, 0)


def test_a_formula_has_its_own_prompt_and_its_own_kept_reading(tmp_path):
    assert pdf2md.prompt_for("z-ai/glm-ocr", True) == "Formula Recognition:"
    assert pdf2md.prompt_for("autre", True) == pdf2md.DEFAULT_FORMULA_PROMPT != pdf2md.prompt_for("autre")
    calls = []
    cached = pdf2md.Cached(lambda model, png, formula=False: calls.append(formula) or ("lu", False),
                           tmp_path, "hote")
    cached("glm-ocr", b"image")
    cached("glm-ocr", b"image", True)
    cached("glm-ocr", b"image", True)
    assert calls == [False, True] and cached.hits == 1


def test_a_requested_page_is_read_whole_even_with_formulas(tmp_path, monkeypatch):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    native = pdf2md.read_native

    def with_a_formula(*args, **kwargs):
        pages, sources = native(*args, **kwargs)
        for page in pages.values():
            page.formula_boxes = {99: (10.0, 10.0, 60.0, 30.0)}
        return pages, sources

    monkeypatch.setattr(pdf2md, "read_native", with_a_formula)
    calls = []

    def ocr(model, png, formula=False):
        calls.append(formula)
        return ("$$x$$", False) if formula else ("", False)

    pdf2md.convert(pdf, tmp_path / "sortie", pages="1-2", ocr_pages="1", ocr=ocr, log=lambda message: None)
    # Page 1 requested: whole. Page 2: its formula alone, then whole for want of an image to put it in.
    assert calls == [False, True, False]


def test_review_tells_a_program_and_shows_an_eye_the_flagged_pages(tmp_path):
    import json

    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    out, review = tmp_path / "sortie", tmp_path / "revue"

    def ocr(model, png):
        return "Texte <lu> par le modèle : $$a < b$$", False

    report = pdf2md.convert(pdf, out, ocr=ocr, review=review, log=lambda message: None)
    data = json.loads((review / "report.json").read_text(encoding="utf-8"))
    assert data["pdf2md"] == pdf2md.__version__ and data["code"] == 0 and data["pages"] == 3
    assert data["files"] == sorted(name for name in read(out)) and data["unread_pages"] == []
    assert data["flagged_pages"] == [3]
    third = data["details"][2]
    assert (third["page"], third["reader"], third["reason"]) == (3, "qwen3.6:35b", "page without text")
    assert third["files"] == ["3 - Chapter 3 Gamma.md"] and data["details"][0]["reader"] == "pdf"
    # A scan carries no words: a reading of it adds none.
    assert third["added_words"] == []
    page = (review / "review.html").read_text(encoding="utf-8")
    assert 'id="p3"' in page and 'id="p1"' not in page and "1 page(s) to review out of 3" in page
    # The converted text is shown as is, without becoming HTML.
    assert "Texte &lt;lu&gt; par le modèle : $$a &lt; b$$" in page
    assert [path.name for path in (review / "pages").iterdir()] == ["p0003.jpg"]
    assert pymupdf.Pixmap(str(review / "pages" / "p0003.jpg")).width > 100
    # Nothing of the review goes into the output folder.
    assert not any("review" in name or "report" in name or name.endswith(".jpg") for name in read(out))
    assert report.unread == []


def test_review_reports_unread_pages_and_missing_words(tmp_path):
    import json

    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    pdf2md.convert(pdf, tmp_path / "sortie", ocr=None, review=tmp_path / "revue", log=lambda message: None)
    data = json.loads((tmp_path / "revue" / "report.json").read_text(encoding="utf-8"))
    assert data["code"] == 2 and data["unread_pages"] == [3] and data["details"][2]["reader"] == pdf2md.UNREAD
    assert all(isinstance(entry["missing_words"], list) for entry in data["details"])


def test_command_line_writes_the_review_where_asked(tmp_path, capsys):
    pdf = tmp_path / "guide.pdf"
    make_pdf(pdf)
    assert pdf2md.main([str(pdf), "-o", str(tmp_path / "sortie"), "--ocr", "no", "--review", str(tmp_path / "r")]) == 2
    assert (tmp_path / "r" / "review.html").exists() and "report.json" in capsys.readouterr().out


NATIVE_TABLE = "\n".join([
    "|VARIABLES|COMPRESSION|NO LOAD|", "|---|---|---|",
    "|υr= <sup>υ</sup><br>υ0<br>=<sup>ρ0</sup><br>ρ|< 1|1|", "|μ= <sup>1</sup><br>υr<br>−1|> 0|0|"])
READ_TABLE = "\n".join([
    "| VARIABLES | COMPRESSION | NO LOAD |", "|---|---|---|",
    r"| $v_r = \frac{v}{v_0} = \frac{\rho_0}{\rho}$ | < 1 | 1 |", r"| $\mu = \frac{1}{v_r} - 1$ | > 0 | 0 |"])


def table_page(reason="tables with formulas", formulas=None):
    doc = pymupdf.open()
    doc.new_page()
    page = pdf2md.Page(1, f"Avant le tableau.\n\n{NATIVE_TABLE}\n\nAprès.", reason=reason,
                       formula_boxes=formulas or {}, table_boxes={7: ((50.0, 100.0, 400.0, 200.0), NATIVE_TABLE, None)})
    return doc, page


def test_a_table_with_formulas_is_read_alone_and_replaces_the_flattened_one():
    doc, page = table_page()
    calls, messages = [], []

    def ocr(model, png, kind=False):
        calls.append(kind)
        return READ_TABLE, False

    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, messages.append)
    assert calls == [pdf2md.TABLE]
    assert page.text == f"Avant le tableau.\n\n{READ_TABLE}\n\nAprès."
    assert (page.reader, page.reason, page.notes) == ("glm-ocr", "tables with formulas, read one by one", [])
    assert any("reading 1 table(s) on p. 1" in message for message in messages)


def test_a_table_reading_that_changes_shape_or_loses_words_is_refused():
    shifted = READ_TABLE.replace("| VARIABLES | COMPRESSION | NO LOAD |", "| | COMPRESSION | NO LOAD |\n| VARIABLES | | |")
    for answer, why in ((shifted, "of a different shape (4 rows × 3 columns instead of 3 × 3)"),
                        (READ_TABLE.replace("COMPRESSION", "").replace("NO LOAD", ""), "incomplete, it lacks 3 words out of"),
                        ("Je ne vois pas de tableau.", "unusable")):
        doc, page = table_page()
        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png, kind=False: (answer, False),
                                150, lambda message: None)
        # The page stays the PDF's, and the report says why.
        assert NATIVE_TABLE in page.text and page.reader == "pdf"
        assert len(page.notes) == 1 and why in page.notes[0], page.notes
    assert pdf2md.table_refusal(NATIVE_TABLE, READ_TABLE) == ""


def test_a_table_reading_that_adds_a_number_is_refused():
    # Review of 0.9.41: a value the PDF does not print changes the table as surely as a lost one.
    added = READ_TABLE.replace("| > 0 | 0 |", "| > 0 | 0 999 |")
    assert pdf2md.table_refusal(NATIVE_TABLE, added) == "unfaithful, it adds the number 999"


def test_a_table_reading_with_a_row_a_cell_short_is_refused():
    # The shape counts the columns of the head: a cell run into its neighbour further down kept it.
    short = READ_TABLE.replace("| > 0 | 0 |", "> 0 | 0 |")
    assert pdf2md.table_shape(short) == pdf2md.table_shape(NATIVE_TABLE)
    assert pdf2md.table_refusal(NATIVE_TABLE, short) == "with rows of different lengths"


def test_a_table_reading_that_fails_leaves_the_page_as_it_was():
    # The audit of 20/12/2026: the first table's rows were taken, the second call failed, and the page
    # kept the PDF text while the words its LaTeX spelt (Ea, β) were no longer expected nor checked.
    native = "\n".join(["|VARIABLE|DESCRIPTION|", "|---|---|", "|EA|Young’s Modulus Ea|",
                         "|BETA|β, decay constant|", "|TR|Constraint code:|", "||EQ.0: Free|"])
    # Refused whole, as it runs "EQ.0: Free" into the row above: its rows with formulas are taken.
    read = "\n".join(["| VARIABLE | DESCRIPTION |", "|---|---|", r"| EA | Young’s Modulus $E_a$ |",
                       r"| BETA | $\beta$, decay constant |", "| TR | Constraint code: EQ.0: Free |"])
    doc, page = table_page()
    page.text = f"Avant.\n\n{native}\n\n{NATIVE_TABLE}\n\nAprès."
    page.table_boxes = {7: ((50.0, 100.0, 400.0, 200.0), native, None),
                        8: ((50.0, 300.0, 400.0, 400.0), NATIVE_TABLE, None)}
    page.expected = collections.Counter(pdf2md.all_words(page.text))
    expected, text = page.expected.copy(), page.text
    answers = iter([(read, False)])

    def ocr(model, png, kind=False):
        try:
            return next(answers)
        except StopIteration:
            raise TimeoutError("the model stopped answering") from None

    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, lambda message: None)
    assert page.failed and page.text == text and page.expected == expected
    assert not any("reread" in note for note in page.notes), page.notes


def test_the_rows_with_formulas_of_a_refused_table_reading_are_taken_one_by_one():
    native = "\n".join(["|VARIABLE|DESCRIPTION|", "|---|---|", "|EA|Young’s Modulus Ea|",
                         "|BETA|β, decay constant|", "|TR|Constraint code:|", "||EQ.0: Free|",
                         "|PR|Poisson’s ratio, ν|", "|K|Bulk modulus|"])
    # The reading runs "EQ.0: Free" into the row above, loses a word of the row PR, and writes a
    # full-width comma, which comes back as a Latin one.
    read = "\n".join(["| VARIABLE | DESCRIPTION |", "|---|---|", r"| EA | Young’s Modulus $E_a$ |",
                       r"| BETA | $\beta$，decay constant |", "| TR | Constraint code: EQ.0: Free |",
                       r"| PR | ratio, $\nu$ |", "| K | Bulk modulus |"])
    doc, page = table_page()
    page.text = f"Avant.\n\n{native}\n\nAprès."
    page.table_boxes = {7: ((50.0, 100.0, 400.0, 200.0), native, None)}
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png, kind=False: (read, False),
                            150, lambda message: None)
    assert page.text.split("\n")[2:10] == [
        "|VARIABLE|DESCRIPTION|", "|---|---|", r"| EA | Young’s Modulus $E_a$ |",
        r"| BETA | $\beta$, decay constant |", "|TR|Constraint code:|", "||EQ.0: Free|",
        "|PR|Poisson’s ratio, ν|", "|K|Bulk modulus|"]
    assert page.reader == "glm-ocr" and len(page.notes) == 1 and "2 row(s) with formulas" in page.notes[0]
    assert "of a different shape" in page.notes[0]


def test_tables_follow_the_formulas_of_their_page_and_can_be_left_alone():
    doc, page = table_page("formulas", {3: (10.0, 10.0, 60.0, 30.0)})
    page.text = "![](images/g-p0001-03.png)\n\n" + page.text
    calls = []

    def ocr(model, png, kind=False):
        calls.append(kind)
        return (READ_TABLE if kind == pdf2md.TABLE else "$$a = b$$"), False

    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, lambda message: None)
    assert calls == [True, pdf2md.TABLE] and page.reason == "formulas, read one by one"
    assert page.text.startswith("$$a = b$$") and READ_TABLE in page.text
    doc, page = table_page("formulas", {3: (10.0, 10.0, 60.0, 30.0)})
    page.text = "![](images/g-p0001-03.png)\n\n" + page.text
    calls.clear()
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, lambda message: None, tables=False)
    assert calls == [True] and NATIVE_TABLE in page.text


def test_table_markdown_reads_html_and_markdown_answers():
    html_table = ('<table border="1"><tr><td>VARIABLES</td><td>NO LOAD</td></tr>'
                  r'<tr><td>$v_{r}=\frac{v}{v_{0}}$</td><td>&lt;1</td></tr><tr><td>a|b</td><td>x<br>y</td></tr></table>')
    assert pdf2md.table_markdown(html_table) == "\n".join([
        "|VARIABLES|NO LOAD|", "|---|---|", r"|$v_{r}=\frac{v}{v_{0}}$|<1|", r"|a\|b|x y|"])
    assert pdf2md.table_markdown("Voici :\n\n" + READ_TABLE + "\n\nFin.") == READ_TABLE
    # Merged cell, uneven rows, table without a body: nothing safe to draw from it.
    assert pdf2md.table_markdown('<table><tr><td colspan="2">a</td></tr><tr><td>b</td><td>c</td></tr></table>') == ""
    assert pdf2md.table_markdown("<table><tr><td>a</td><td>b</td></tr><tr><td>c</td></tr></table>") == ""
    assert pdf2md.table_markdown("| a | b |\n|---|---|") == ""
    # Without its rule, or with a second one, Markdown does not draw the table as read.
    assert pdf2md.table_markdown("| a | b |\n| c | d |\n| e | f |") == ""
    assert pdf2md.table_markdown("| a | b |\n|---|---|\n| c | d |\n|---|---|\n| e | f |") == ""
    # Set lower, it is kept for the rows with formulas, but never replaces the whole table.
    low = "| a | b |\n| c | d |\n|---|---|\n| e | f |"
    assert pdf2md.table_markdown(low) == low
    assert pdf2md.table_refusal("| a | b |\n|---|---|\n| c | d |\n| e | f |", low) == "without its rule under the head"
    assert pdf2md.table_shape(NATIVE_TABLE) == pdf2md.table_shape(READ_TABLE) == (3, 3)
    assert pdf2md.table_shape(r"| a \| b | c |") == (1, 2)


def test_a_table_has_its_own_prompt_and_upsilon_reads_as_v():
    assert pdf2md.prompt_for("glm-ocr", pdf2md.TABLE) == "Table Recognition:"
    assert pdf2md.prompt_for("autre", pdf2md.TABLE) == pdf2md.DEFAULT_TABLE_PROMPT
    # The LS-DYNA manuals encode their italic "v" as upsilon: every model reads a "v" there.
    assert pdf2md.all_words("υr = υ / υ0") == pdf2md.all_words(r"$v_r = v / v_0$") == ["v", "r", "v", "v", "0"]
    assert pdf2md.all_words(r"\upsilon") == ["v"]


def test_a_table_is_measured_against_the_words_of_the_pdf_not_its_flattened_reading(tmp_path):
    import collections

    # The direct reading sticks "ParameterZin" together and splits "com- plete": the model reads right.
    native = "|VARIABLE|DESCRIPTION|\n|---|---|\n|Z|ParameterZin the fraction (see Remarks)|\n|RMAX|The reaction is com-<br>plete.|"
    table = "| VARIABLE | DESCRIPTION |\n|---|---|\n| Z | Parameter $Z$ in the fraction (see Remarks) |\n| RMAX | The reaction is complete. |"
    expected = collections.Counter(pdf2md.all_words(
        "VARIABLE DESCRIPTION Z Parameter Z in the fraction (see Remarks) RMAX The reaction is complete."))
    assert "incomplete" in pdf2md.table_refusal(native, table)
    assert pdf2md.table_refusal(native, table, expected) == ""
    # box_words joins back a word hyphenated at the end of a line and only takes the box.
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "The reaction is com-", fontsize=11)
    page.insert_text((72, 114), "plete for densities.", fontsize=11)
    page.insert_text((72, 300), "Hors de la boîte.", fontsize=11)
    assert sorted(pdf2md.box_words(page, (60, 80, 400, 130)).elements()) == [
        "complete", "densities", "for", "is", "reaction", "the"]


def test_a_table_reading_that_changes_a_number_is_refused():
    native = "|Name|TATB|PETN|\n|---|---|---|\n|A3 (Mbar)|.42788|4.4774|\n|R1|16.688|44.169|"
    assert pdf2md.table_refusal(native, native.replace(".42788", "4.2788")) == "unfaithful, it lacks the number 42788"
    assert pdf2md.table_refusal(native, native.replace("A3 (Mbar)", "$A_3$ (Mbar)")) == ""


def test_a_table_reading_that_permutates_rows_or_cells_is_refused():
    for rows in (["NAME", "NOTE"], ["A", "alpha"], ["B", "beta"]), (["NAME", "VALUE"], ["A", "1"], ["B", "2"]):
        header, first, second = rows
        native = pdf2md.markdown_table(rows)
        readings = [
            pdf2md.markdown_table([header, second, first]),
            pdf2md.markdown_table([header, [first[1], first[0]], second]),
            pdf2md.markdown_table([[header[1], header[0]], [first[1], first[0]], [second[1], second[0]]]),
        ]
        for reading in readings:
            assert collections.Counter(pdf2md.all_words(native)) == collections.Counter(pdf2md.all_words(reading))
            assert "permuted" in pdf2md.table_refusal(native, reading)


def test_a_table_reading_with_duplicate_or_empty_rows_and_keys_is_aligned_conservatively():
    for key in ("A", ""):
        rows = [["KEY", "VALUE"], [key, "x"], [key, "y"]]
        native = pdf2md.markdown_table(rows)
        swapped = pdf2md.markdown_table([rows[0], rows[2], rows[1]])
        assert "permuted" in pdf2md.table_refusal(native, swapped)
        assert pdf2md.table_refusal(native, native) == ""
    rows = [["KEY", "VALUE"], ["", ""], ["A", "x"]]
    native = pdf2md.markdown_table(rows)
    swapped = pdf2md.markdown_table([rows[0], rows[2], rows[1]])
    assert "permuted" in pdf2md.table_refusal(native, swapped)
    duplicate = pdf2md.markdown_table([["KEY", "VALUE"], ["A", "x"], ["A", "x"]])
    assert pdf2md.table_refusal(duplicate, duplicate) == ""
    assert pdf2md.table_cells("||x|") == ["", "x"]
    assert pdf2md.table_cells("|A|x||") == ["A", "x", ""]


def test_a_table_alignment_preserves_formula_and_number_notation_changes():
    native = pdf2md.markdown_table([["NAME", "FORMULA", "VALUE"], ["A", "x<sup>2</sup>", "16.688"],
                                    ["B", "y", "4.4774"]])
    read = pdf2md.markdown_table([["NAME", "FORMULA", "VALUE"], ["A", "$x^2$", "$16.688$"],
                                  ["B", "y", "4.4774"]])
    assert pdf2md.table_refusal(native, read) == ""
    duplicate_native = pdf2md.markdown_table([["K", "V1", "V2"], ["A", "x", "x"], ["A", "y", "y"]])
    duplicate_read = pdf2md.markdown_table([["K", "V1", "V2"], ["A", "$x$", "$x$"], ["A", "$y$", "$y$"]])
    assert pdf2md.table_refusal(duplicate_native, duplicate_read) == ""
    lines = READ_TABLE.splitlines()
    permuted = "\n".join([lines[0], lines[1], lines[3], lines[2]])
    assert "permuted" in pdf2md.table_refusal(NATIVE_TABLE, permuted)


def test_a_table_reading_rejects_added_prose_and_unsupported_commands():
    def refusal(native_cell, read_cell):
        native = pdf2md.markdown_table([["K", "V"], ["A", native_cell]])
        read = pdf2md.markdown_table([["K", "V"], ["A", read_cell]])
        return pdf2md.table_refusal(native, read)

    for word in ("hallucinated", "invented"):
        assert "incompatible cell content or notation" in refusal("$x$", f"$x$ {word}")
    for native_cell, read_cell in (("$x$", r"$\mathrm{x}$"), ("α", r"$\alpha$"),
                                   ("a<br>b", r"$\frac{a}{b}$"), ("A3", "$A_3$"),
                                   ("√x", r"$\sqrt{x}$")):
        assert refusal(native_cell, read_cell) == "", (native_cell, read_cell)
    for read_cell in (r"$\unknown{x}$", r"$\sqrt{x}$", r"$\operatorname{x}$"):
        assert "incompatible cell content or notation" in refusal("$x$", read_cell)


def test_a_table_reading_that_changes_operators_is_refused():
    for native_cell, read_cell in (("$x+1$", "$x-1$"), ("$x=1$", r"$x\neq1$"),
                                   ("$x<1$", r"$x\leq1$"), ("x+1", "x-1"), ("x=1", "x≠1")):
        native = pdf2md.markdown_table([["K", "V"], ["A", native_cell]])
        read = pdf2md.markdown_table([["K", "V"], ["A", read_cell]])
        assert "incompatible cell content or notation" in pdf2md.table_refusal(native, read)
    for native_cell, read_cell in (("$x-1$", "$x−1$"), ("$x=1$", r"$x\eq1$"),
                                   (r"$x\neq1$", "$x≠1$"), (r"$x\leq1$", r"$x\le1$")):
        native = pdf2md.markdown_table([["K", "V"], ["A", native_cell]])
        read = pdf2md.markdown_table([["K", "V"], ["A", read_cell]])
        assert pdf2md.table_refusal(native, read) == ""


def test_table_cells_allow_only_demonstrated_notation_repairs():
    # Invented cells, each with a spelling glm-ocr gave to a real one: spaces lost around a sign or
    # a full stop, full-width signs, a word cut at the end of a line, indices, accents, dots.
    pairs = [
        ("a space lost before a bracket", "Kirby’s stiffness (used for thin rings and pads only)",
         "Kirby's stiffness(used for thin rings and pads only)"),
        ("a full-width greater-than", "Highest density of the fresh oil.  The film is full for densities > RTOP.",
         "Highest density of the fresh oil.The film is full for densities＞RTOP."),
        ("a full-width less-than", "Lowest density of the fresh oil.  The film is full for densities < RLOW.",
         "Lowest density of the fresh oil.The film is full for densities＜RLOW."),
        ("a power and a range", "Wear parameterD(10<sup>−20 </sup>< D≤1)",
         "Wear parameter $ D $ ($ 10^{-20}＜D≤1 $)"),
        ("a prime", "Groove parameter, 0 < β′ < 1", "Groove parameter,0＜β'＜1"),
        ("a word cut before a letter set as a formula", "Table number of the swelling of a brush in its own bris-<br>tle b-direction against the oil heat.  If zero, the<br>swelling in the bristle b-direction stays the same<br>and is SWELB. If SWELB = 0.0 as well, TABA and SWELA<br>give the swelling in the bristle b-direction.",
         "Table number of the swelling of a brush in its own bristle $b$-direction against the oil heat. If zero, the swelling in the bristle $b$-direction stays the same and is SWELB. If SWELB=0.0 as well, TABA and SWELA give the swelling in the bristle $b$-direction."),
        ("a comma lost after an index", "Table for γa, factor of oil loss in the a-direc-<br>tion.  Enter γa against the state of wear β.",
         r"Table for $\gamma_{a}$ factor of oil loss in the a-direction. Enter $\gamma_{a}$ against the state of wear $\beta$"),
        ("a comma lost before a cut word", "Table number for the slow film sag.  If TABK is given, num-<br>bers Ki, and βki come from a least squares fit.  See Figure<br>B76-1 for a sag curve.",
         r"Table number for the slow film sag. If TABK is given numbers $K_{i}$, and $\beta_{ki}$ come from a least squares fit. See Figure B76-1 for a sag curve."),
        ("a long cell without its spaces", "Table number of the side sag curve, without<br>the last side load.  If TAB2 is given, numbers Gi<br>and βi come from a least squares fit.  See Fig-<br>ure B76-1 for a sag curve.  The height of the<br>curve is the side load divided by 2 times the<br>held side travel, or, for a ring,<br>the mean load divided by 3 times the mean travel.",
         r"Table number of the side sag curve, without the last side load.If TAB2 is given,numbers $ G_{i} $ and $\beta_{i}$ come from a least squares fit.See Figure B76-1 for a sag curve.The height of the curve is the side load divided by2 times the held side travel,or,for a ring,the mean load divided by3 times the mean travel."),
        ("a hat and degrees", "σ̂εso, highest film load at 0<sup>o</sup>K (force/area)",
         r"$\hat{\sigma}_{\varepsilon\mathrm{so}}$ ，highest film load at $0^{\circ}\mathrm{K}$ （force/area）"),
        ("a list with dots", "εv1, εv2, …, εvN", r"$\varepsilon_{v1},\varepsilon_{v2},\dots,\varepsilon_{vN}$"),
        ("a logarithm and underscores", "Film travel, ln(V). The first travel entry, EV1, must be<br>0.0 or positive when the table reaches the suction side with<br>the next entries_shrinking_all_along.",
         r"Film travel, $\ln(V)$. The first travel entry, EV1, must be 0.0 or positive when the table reaches the suction side with the next entries shrinking all along."),
        ("three dots for an ellipsis", "Pad numbers i= 1, … ,NPD.", "Pad numbersi=1,...,NPD."),
    ]
    for case, native, read in pairs:
        assert pdf2md.table_cell_compatible(native, read), case

    # A real hyphen at a line break is not a dehyphenation licence.
    assert pdf2md.table_cell_compatible("bc-<br>plane", "bc-plane")

    # The prose apostrophe repair is local to its word: a real prime elsewhere in the
    # same cell remains visible, whether it is kept or lost.
    native = r"Young’s modulus and $x^{\prime}$"
    assert pdf2md.table_cell_compatible(native, r"Young's modulus and $x'$")
    assert not pdf2md.table_cell_compatible(native, r"Young's modulus and $x$")

    # OpenStax p. 533: the rendered table prints bars over omega and v. The native
    # superscript en dash is their flattened writing, not a minus to discard.
    assert pdf2md.table_cell_compatible(
        "_θ_f =_θ_0+ _ω_<sup>–</sup> _t_", r"$\theta_{\mathrm{f}}=\theta_{0}+\bar{\omega}t$")
    assert pdf2md.table_cell_compatible(
        "_x_= _x_0+ _v_<sup>–</sup> _t_", r"$x=x_{0}+\bar{v}t$")
    assert not pdf2md.table_cell_compatible("x<sup>–</sup>", "$x$")
    assert not pdf2md.table_cell_compatible("x<sup>−</sup>", r"$\bar{x}$")
    assert not pdf2md.table_cell_compatible("x<sup>-</sup>", r"$\bar{x}$")


def test_content_alterations_of_a_table_cell_remain_incompatible():
    # Invented cells with alterations glm-ocr made: words in another language, a Greek nu read as a "v".
    pairs = [
        ("words in another language", "Film travel, ln(V), where V is the relative gap.  The first<br>travel entry, EV1, must be 0.0 or positive when the table reaches<br>the suction side with the next entries_shrinking_all_along.",
         "Film travel，ln(V)，where V是相对 gap.The first travel entry，EV1，must be0.0orpositivewhen the table reaches the suction side with the next entries shrinking all along."),
        ("a conjunction in another language", "Lean in degrees of a probe around the c-axis, read<br>in MODE = 0 (rings only) and MODE = 3 (every probe).<br>A probe line may bring its own lean; see *PRO-",
         "Lean in degrees of a probe around the c-axis, read in MODE=0(rings only)和MODE=3(every probe).A probe line may bring its own lean;see*PRO-"),
        ("nu glued to its comma", "Kirby’s ratio,ν", "Kirby's ratio,v"),
        ("nu before a full stop", "Kirby’s ratio, ν.", "Kirby's ratio,v"),
        ("nu after a straight apostrophe", "Kirby's ratio, ν", "Kirby's ratio,v"),
    ]
    for case, native_cell, read_cell in pairs:
        native = pdf2md.markdown_table([["KEY", "DESCRIPTION"], ["A", native_cell]])
        read = pdf2md.markdown_table([["KEY", "DESCRIPTION"], ["A", read_cell]])
        expected = collections.Counter(pdf2md.all_words("KEY DESCRIPTION A " + native_cell))
        assert not pdf2md.table_cell_compatible(native_cell, read_cell), case
        assert pdf2md.table_structure_refusal(native, read, expected) == (
            "with incompatible cell content or notation"), case
        assert pdf2md.table_refusal(native, read, expected), case


def test_clipped_headers_need_pdf_evidence_through_read_tables():
    cases = [
        ("ARIABLE", "C3", "Number for oil inertia losses", "Number for oil inertia losses"),
        ("RIABLE", "C3", "Number for oil inertia losses", "Number for oil inertia losses"),
        ("ARIABLE", "PR", "Kirby’s ratio, ν", "Kirby's ratio，ν"),
    ]
    for clipped, key, native_cell, read_cell in cases:
        native = "\n".join([f"|{clipped}|DESCRIPTION|", "|---|---|", f"|{key}|{native_cell}|"])
        read = "\n".join(["|VARIABLE|DESCRIPTION|", "|---|---|", f"|{key}|{read_cell}|"])
        # This counter is deliberately built from the printed PDF words, not from the
        # clipped native Markdown: VARIABLE is present, ARIABLE/RIABLE is absent.
        pdf_words = f"VARIABLE DESCRIPTION {key} {native_cell}"
        expected = collections.Counter(pdf2md.all_words(pdf_words))
        assert pdf2md.table_refusal(native, read, expected) == ""

        doc = pymupdf.open()
        doc.new_page()
        page = pdf2md.Page(1, f"Avant.\n\n{native}\n\nAprès.", reason="tables with formulas",
                           table_boxes={7: ((50.0, 100.0, 400.0, 200.0), native, expected)},
                           expected=expected.copy())
        text, calls, replaced = pdf2md.read_tables(
            doc[0], page, page.text, "glm-ocr", lambda model, png, kind=False: (read, False))
        assert (calls, replaced) == (1, 1)
        assert pdf2md.halfwidth(read) in text and page.notes == []

        # Without the PDF counter, the same formal suffix match is not enough evidence.
        assert pdf2md.table_structure_refusal(native, read) == "with incompatible cell content or notation"

    body = "\n".join(["|C3|Number for oil inertia losses|",
                      "|STF|k, stiffness number if a pad touches its stop|"])
    native = "\n".join(["|ARIABLE|DESCRIPTION|", "|---|---|", body])
    expected = collections.Counter(pdf2md.all_words(
        "ARIABLE DESCRIPTION C3 Number for oil inertia losses "
        "STF k, stiffness number if a pad touches its stop"))
    for heading in ("XVARIABLE", "VARIABLES", "VARIABLE"):
        read = "\n".join([f"|{heading}|DESCRIPTION|", "|---|---|", body])
        assert pdf2md.table_structure_refusal(native, read, expected) == (
            "with incompatible cell content or notation")
        assert pdf2md.table_refusal(native, read, expected) == "with incompatible cell content or notation"

    # The same completion outside the header is never licensed by the header rule.
    native_body = pdf2md.markdown_table([["KEY", "DESCRIPTION"], ["ARIABLE", "x"]])
    read_body = pdf2md.markdown_table([["KEY", "DESCRIPTION"], ["VARIABLE", "x"]])
    expected_body = collections.Counter(pdf2md.all_words("KEY DESCRIPTION ARIABLE x"))
    assert pdf2md.table_structure_refusal(native_body, read_body, expected_body) == (
        "with incompatible cell content or notation")


def test_rows_with_formulas_refuses_permutations_but_keeps_safe_rows():
    rows = [["KEY", "DESCRIPTION", "VALUE"], ["EA", "Young’s Modulus Ea", "1"],
            ["BETA", "β, decay constant", "2"]]
    native = pdf2md.markdown_table(rows)
    read_rows = [["KEY", "DESCRIPTION", "VALUE"], ["EA", "Young’s Modulus $E_a$", "1"],
                 ["BETA", "$\\beta$, decay constant", "2"]]
    read = pdf2md.markdown_table(read_rows)
    assert pdf2md.rows_with_formulas(native, read)[1] == 2
    swapped = pdf2md.markdown_table([read_rows[0], read_rows[2], read_rows[1]])
    assert pdf2md.rows_with_formulas(native, swapped) == (native, 0, collections.Counter())
    cell_swapped = pdf2md.markdown_table([read_rows[0], ["EA", "1", "Young’s Modulus $E_a$"], read_rows[2]])
    assert pdf2md.rows_with_formulas(native, cell_swapped) == (native, 0, collections.Counter())
    for key in ("A", ""):
        duplicate_native = pdf2md.markdown_table([["KEY", "DESCRIPTION"], [key, "x"], [key, "y"], ["B", "z"]])
        duplicate_read = pdf2md.markdown_table([["KEY", "DESCRIPTION"], [key, "$y$"], [key, "$x$"], ["B", "$z$"]])
        assert pdf2md.rows_with_formulas(duplicate_native, duplicate_read) == (
            duplicate_native, 0, collections.Counter())


def test_rows_with_formulas_recovers_a_row_when_merged_rows_leave_one_common_key():
    native = "\n".join(["| | DESCRIPTION |", "|---|---|", "| EA | Young’s Modulus Ea |",
                        "| TR | Constraint code: |", "| | EQ.0: Free |"])
    read = "\n".join(["| | DESCRIPTION |", "|---|---|", r"| EA | Young’s Modulus $E_a$ |",
                      "| | Constraint code: EQ.0: Free |"])
    assert not pdf2md.table_row_permutation(native, read)
    merged, taken, _ = pdf2md.rows_with_formulas(native, read)
    assert taken == 1
    assert r"| EA | Young’s Modulus $E_a$ |" in merged
    assert "| TR | Constraint code: |" in merged and "| | EQ.0: Free |" in merged


def test_rows_with_formulas_rejects_bad_cells_but_recovers_other_rows():
    native = pdf2md.markdown_table([["K", "V"], ["A", "$x+1$"], ["B", "$y$"], ["", "merged"]])
    for bad_cell in ("$x-1$", "$x+1$ hallucinated"):
        read = pdf2md.markdown_table([["K", "V"], ["A", bad_cell], ["B", "$y$"]])
        merged, taken, _ = pdf2md.rows_with_formulas(native, read)
        assert taken == 1
        assert native.splitlines()[2] in merged and bad_cell not in merged
        assert native.splitlines()[3] in merged and "|B|$y$|" in merged


def test_a_permuted_table_reading_leaves_the_page_with_a_note():
    doc, page = table_page()
    lines = READ_TABLE.splitlines()
    answer = "\n".join([lines[0], lines[1], lines[3], lines[2]])
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png, kind=False: (answer, False),
                            150, lambda message: None)
    assert page.reader == "pdf" and NATIVE_TABLE in page.text
    assert len(page.notes) == 1 and "permuted" in page.notes[0]


def test_an_ambiguous_table_alignment_keeps_the_pdf_with_a_note():
    # Repeated keys and cells become formulas in another order: no unique alignment remains.
    rows = [["K", "V"], ["A", "x"], ["A", "y"], ["A", "x"], ["A", "y"]]
    native = pdf2md.markdown_table(rows)
    read = pdf2md.markdown_table([["K", "V"], ["A", "$y$"], ["A", "$x$"],
                                  ["A", "$y$"], ["A", "$x$"]])
    assert pdf2md.table_refusal(native, read) == "with an ambiguous row/column alignment"
    doc, page = table_page()
    page.text = f"Avant.\n\n{native}\n\nAprès."
    page.table_boxes = {7: ((50.0, 100.0, 400.0, 200.0), native, None)}
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png, kind=False: (read, False),
                            150, lambda message: None)
    assert page.reader == "pdf" and native in page.text
    assert len(page.notes) == 1 and "ambiguous" in page.notes[0]


def test_a_cell_read_without_its_scripts_is_given_those_of_the_pdf():
    # The cell of the PDF, that of the model, and what is kept, as in the LS-DYNA manuals and Xie 2023.
    cells = [("5.1 × 10<sup>7</sup>[2]", "5.1×107[2]", "5.1×10<sup>7</sup>[2]"),
             ("in N.m<sup>-2</sup>K<sup>-1</sup>", "in N.m-2K-1", "in N.m<sup>-2</sup>K<sup>-1</sup>"),
             ("_A_ 1(mm<sup>2</sup>)", "A1(mm2)", "A1(mm<sup>2</sup>)"),
             ("**Rate (ms**<sup>_−_1</sup>**)**", "Rate (ms-1)", "Rate (ms<sup>-1</sup>)"),
             ("T<sub>ref</sub>of the bath", "Tref of the bath", "T<sub>ref</sub> of the bath"),
             # The line of the PDF breaks, its space is lost after the exponent, and a model types its signs.
             ("The plate’s ﬁrst and<br>3<sup>rd</sup>layers", "The plate's first and 3rd layers",
              "The plate's first and 3<sup>rd</sup> layers"),
             ("Scale, 10<sup>−6</sup>.", "Scale,<br>10-6", "Scale,<br>10<sup>-6</sup>"),
             # Nothing to add to the scripts of a model, whatever it writes them with, nor to other signs.
             ("A1(mm<sup>2</sup>)", "A<sub>1</sub>(mm<sup>2</sup>)", "A<sub>1</sub>(mm<sup>2</sup>)"),
             ("5 mm<sup>2</sup>", "5 mm²", "5 mm²"), ("2<sup>1</sup>⁄<sub>2</sub> in", "2½ in", "2½ in"),
             ("7 mm<sup>2</sup>", "7 mm3", "7 mm3")]
    native, read, kept = ("\n".join(f"|{i}|{cell}|" + "\n|---|---|" * (i == 0) for i, cell in enumerate(column))
                          for column in zip(*cells))
    assert pdf2md.scripts_kept(native, read).split("\n") == kept.split("\n")
    # In a table of another shape, nothing says which cell is which.
    for other in (read.replace("|0|", "|"), read + "\n|11|a|"):
        assert pdf2md.scripts_kept(native, other) == other
    # So in the page, beside a formula.
    native, read, kept = (f"|{head}|\n|---|---|\n|3845|536|" for head in (
        "A (mm<sup>2</sup>)|_σ̄_ h(MPa)", "A (mm2)|$\\bar{\\sigma}_{h}$(MPa)", "A (mm<sup>2</sup>)|$\\bar{\\sigma}_{h}$(MPa)"))
    doc = pymupdf.open()
    doc.new_page()
    page = pdf2md.Page(1, f"Before.\n\n{native}\n\nAfter.", reason="tables with formulas",
                       table_boxes={7: ((50.0, 100.0, 400.0, 200.0), native, None)})
    text, *_ = pdf2md.read_tables(doc[0], page, page.text, "glm-ocr", lambda model, png, kind=False: (read, False))
    assert text == f"Before.\n\n{kept}\n\nAfter." and page.notes == []


def test_a_page_reading_that_loses_a_number_is_rejected():
    words = " ".join(f"mot{chr(97 + i)}" for i in range(26))
    for answer, kept in ((f"{words} vaut 16.688 Mbar", True), (f"{words} vaut 1.6688 Mbar", False)):
        doc = pymupdf.open()
        doc.new_page()
        page = pdf2md.Page(1, f"{words} vaut 16.688 Mbar", reason="reading requested")
        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png: (answer + " $x$", False), 150,
                                lambda message: None)
        assert (page.reader == "glm-ocr") is kept
        assert kept or page.notes == ["reading by glm-ocr rejected, it lacks the numbers 16 688: PDF text kept"]


def test_a_whole_page_reading_is_judged_on_the_words_the_pdf_carries():
    # OpenStax p. 140: the direct reading writes v0 squared as "v 20", a number the PDF does not
    # carry as a word. Judged on it, an excellent reading was rejected for "the number 20".
    words = " ".join(f"mot{chr(97 + i)}" for i in range(26))
    expected = collections.Counter(pdf2md.all_words(f"{words} the speed is at 16.688 m/s"))
    for answer, kept in ((f"{words} the speed $v^2 = v_0^2 + 2a(x - x_0)$ is at 16.688 m/s", True),
                         (f"{words} the speed $v^2 = v_0^2 + 2a(x - x_0)$ is at 1.6688 m/s", False)):
        doc = pymupdf.open()
        doc.new_page()
        page = pdf2md.Page(1, f"{words} the speed _v_ 20 is at 16.688 m/s", reason="reading requested",
                           expected=expected)
        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png: (answer, False), 150,
                                lambda message: None)
        assert (page.reader == "glm-ocr") is kept, page.notes
    # A number the PDF carries is still not to be lost.
    assert page.notes == ["reading by glm-ocr rejected, it lacks the numbers 16 688: PDF text kept"]


def test_a_sentence_written_inside_a_displayed_formula_goes_back_to_the_text():
    out = pdf2md.prose_out_of_displays
    # OpenStax p. 60, read whole by glm-ocr: the sentence after the equation, inside it.
    reading = (r"$$\vec{D}_{AB} = \vec{D}_{AD} + \vec{D}_{DB} \text{ (see Figure 2.6(c)). This means his "
               r"displacement vector $\vec{D}_{DB}$ is the difference of two vectors:}$$")
    assert out(reading) == (r"$$\vec{D}_{AB} = \vec{D}_{AD} + \vec{D}_{DB}$$" "\n"
                            r"(see Figure 2.6(c)). This means his displacement vector $\vec{D}_{DB}$ is the "
                            r"difference of two vectors:", 0)
    # The number of the equation stays with it; a sentence alone is no formula at all.
    assert out(r"$$a = b \text{ so $x$ holds} \tag{3}$$") == ("$$a = b \\tag{3}$$\nso $x$ holds", 0)
    assert out(r"$$\text{where $x$ is a length}$$") == ("where $x$ is a length", 0)
    # A word in a formula is its own: "if" stays. A dollar no rule takes apart is counted.
    assert out(r"$$a \text{ if } b$$") == (r"$$a \text{ if } b$$", 0)
    assert out(r"$$a = b$ and $c = d$$") == (r"$$a = b$ and $c = d$$", 1)
    # Through a whole reading: the sentence is text again, and a stray dollar goes to the report.
    native = ("D AB = D AD + D DB (see Figure 2.6(c)). This means his displacement vector D DB "
              "is the difference of two vectors:")
    for answer, text, notes in (
            (reading, "\n(see Figure 2.6(c)). This means", []),
            (r"$$a = b$ and $c = d$$", "$$a = b$ and $c = d$$",
             ['1 formula(s) of the reading by glm-ocr hold a stray "$": check how they display'])):
        doc = pymupdf.open()
        words = native if answer == reading else "a = b and c = d"
        doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 520, 300), words, fontsize=11)
        page = pdf2md.Page(1, words, reason="reading requested", expected=collections.Counter(pdf2md.all_words(words)))
        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png: (answer, False), 150,
                                lambda message: None)
        assert page.reader == "glm-ocr" and page.notes == notes and text in page.text, (page.notes, page.text)


def test_the_words_a_whole_reading_adds_are_reported_and_the_reading_kept(tmp_path):
    import json

    # The word check counted only what a reading loses: a sentence the model wrote on its own
    # passed without a word, and so would a paragraph read twice.
    pdf = tmp_path / "guide.pdf"
    make_simple_pdf(pdf, [PARAGRAPH])
    invented = "A fisherman measured displacements using a laser rangefinder."
    for number, (answer, added) in enumerate((
            ("\n".join(PARAGRAPH + [invented]),
             ["displacements", "fisherman", "laser", "measured", "rangefinder", "using"]),
            ("\n".join(PARAGRAPH + PARAGRAPH[:1]),
             ["enough", "line", "number", "ordinary", "paragraph", "text", "with", "words"]))):
        out, review = tmp_path / f"sortie{number}", tmp_path / f"revue{number}"
        report = pdf2md.convert(pdf, out, ocr_pages="1", ocr=lambda model, png: (answer, False), review=review,
                                log=lambda message: None)
        detail = json.loads((review / "report.json").read_text(encoding="utf-8"))["details"][0]
        # Flagged, not refused: a model may rightly read the text of a figure the PDF holds as an image.
        assert detail["reader"] == "glm-ocr" and detail["added_words"] == added
        assert (1, f"{len(added)} word(s) of the reading by glm-ocr that the PDF does not carry: "
                + " ".join(added)) in report.notes
        assert answer.splitlines()[-1] in text_of(out)
        assert (f'<p class="added">Words the PDF does not carry: {" ".join(added)}</p>'
                in (review / "review.html").read_text(encoding="utf-8"))


def test_a_whole_reading_adds_no_word_by_writing_the_pdf_words_its_own_way():
    doc = pymupdf.open()
    pdf_page = doc.new_page()
    # The running head, which the text leaves out: the measure is every word of the page.
    pdf_page.insert_text((72, 50), "CHAPTER 2 VECTORS", fontsize=9)
    # As an OCR layer gives it (Den Hartog, Mechanical Vibrations): a letter misread, a word cut in two.
    pdf_page.insert_text((72, 100), "See Kqs. 4 and 5: the induct ance of the coil.", fontsize=11)
    reading = ("CHAPTER 2 VECTORS\n\nSee Eqs. 4 and 5: the inductance of the coil.\n\n"
               # Markup: a link's target, an HTML tag, an environment and the columns of an array.
               '<span style="color:red">![](image)</span>\n\n$$\\begin{array}{rcl} a &=& b \\end{array}$$')
    assert pdf2md.added_words(reading, pdf_page) == []
    # Letters of a formula run together: measured against a PDF's text, not against an OCR
    # layer, which reads formulas as letters.
    reading += "\n\n$$dPot = \\frac{M^2dx}{2GI_p}$$"
    assert pdf2md.added_words(reading, pdf_page) == ["dpot"]
    assert pdf2md.added_words(reading, pdf_page, ocr_layer=True) == []


def fused_page():
    """Two cards drawn with rules, then a "name, description" list without rules."""
    doc = pymupdf.open()
    page = doc.new_page()
    for top, name, values in ((100, "Card 1", ("EOSID", "A1")), (200, "Card 2", ("ADIAB", ""))):
        for x in (70, 130, 190, 250):
            page.draw_line((x, top), (x, top + 60))
        for y in (top, top + 60):
            page.draw_line((70, y), (250, y))
        for column, texts in enumerate(((name, "Variable", "Type"), ("1", values[0], "F"), ("2", values[1], ""))):
            for row, text in enumerate(texts):
                page.insert_text((76 + 60 * column, top + 14 + 20 * row), text, fontsize=9)
    page.draw_line((70, 302), (130, 302))  # the underline of a header is not a table
    for y, name, lines in ((300, "VARIABLE", ["DESCRIPTION"]), (320, "EOSID", ["Equation of state ID. A unique num-", "ber must be specified."]),
                           (350, "V0", ["Initial relative volume"])):
        page.insert_text((76, y), name, fontsize=9)
        for k, line in enumerate(lines):
            page.insert_text((200, y + 12 * k), line, fontsize=9)
    return doc, page


def test_tables_merged_by_the_layout_are_separated_along_the_ruled_lines():
    doc, page = fused_page()
    parts = pdf2md.split_table(page, {"bbox": (72, 100, 400, 360)})
    assert [markdown for _, markdown in parts] == [
        "|Card 1|1|2|\n|---|---|---|\n|Variable|EOSID|A1|\n|Type|F||",
        "|Card 2|1|2|\n|---|---|---|\n|Variable|ADIAB||\n|Type|F||",
        "|VARIABLE|DESCRIPTION|\n|---|---|\n|EOSID|Equation of state ID. A unique number must be specified.|\n"
        "|V0|Initial relative volume|"]
    # A lone table, or one without rules, stays with the direct reading.
    assert pdf2md.split_table(page, {"bbox": (72, 100, 400, 165)}) is None
    assert pdf2md.split_table(page, {"bbox": (72, 290, 400, 360)}) is None


def test_a_separation_is_kept_only_if_it_gives_back_the_words_of_the_pdf():
    doc, page = fused_page()
    hashed = "|Card 1 1 2|Card 2|\n|---|---|\n|Variable EOSID A1|Equati on of sta te|\n\n\n"
    chunk = {"text": "Avant.\n\n" + hashed + "Après.", "page_boxes": [
        {"index": 0, "class": "text", "bbox": (72, 60, 400, 80), "pos": (0, 8)},
        {"index": 1, "class": "table", "bbox": (72, 100, 400, 360), "pos": (8, 8 + len(hashed))}]}
    text, tables = pdf2md.separate_tables(page, chunk)
    assert text.startswith("Avant.\n\n|Card 1|1|2|") and text.endswith("|V0|Initial relative volume|\n\nAprès.")
    assert len(tables) == 3 and "Equati on" not in text
    # If the merged table already gave back all the words, it stays as is.
    whole = " ".join(word[4] for word in page.get_text("words")) + "\n\n"
    chunk = {"text": whole, "page_boxes": [{"index": 0, "class": "table", "bbox": (72, 100, 400, 360),
                                            "pos": (0, len(whole))}]}
    monkey = pdf2md.split_table, pdf2md.ruled_parts
    try:
        pdf2md.split_table = lambda page, box: [(pymupdf.Rect(box["bbox"]), "|un|tableau|\n|---|---|\n|sans|mots|")]
        pdf2md.ruled_parts = lambda page, rect, drawings, theirs: [(rect, "|un|tableau|\n|---|---|", True), (rect, "Sans mots.", False)]
        assert pdf2md.separate_tables(page, chunk)[0] == whole
    finally:
        pdf2md.split_table, pdf2md.ruled_parts = monkey


def test_a_name_on_two_lines_stays_in_one_row_of_the_list():
    doc = pymupdf.open()
    page = doc.new_page()
    for y, name, text in ((100, "VARIABLE", "DESCRIPTION"), (125, "C, Si,", "Constants in the equation of state"),
                          (137, "GAMMA0", ""), (162, "A", "First order volume correction"), (187, "E0", "")):
        page.insert_text((76, y), name, fontsize=9)
        page.insert_text((200, y), text, fontsize=9)
    assert pdf2md.list_table(page, pymupdf.Rect(60, 85, 500, 200)) == "\n".join([
        "|VARIABLE|DESCRIPTION|", "|---|---|", "|C, Si, GAMMA0|Constants in the equation of state|",
        "|A|First order volume correction|", "|E0||"])


def test_a_card_whose_cells_span_two_columns_takes_the_columns_of_its_body():
    doc = pymupdf.open()
    page = doc.new_page()
    for x in (70, 130, 210, 290):  # the body's rules, over the whole height
        page.draw_line((x, 100), (x, 160))
    for x in (170, 250):  # those that only separate the column numbers
        page.draw_line((x, 100), (x, 120))
    for x, texts in ((76, ("Card 2", "Variable", "Type")), (146, ("1", "", "")), (186, ("2", "", "")),
                     (226, ("3", "", "")), (266, ("4", "", "")), (160, ("", "[VAR]1", "F")), (240, ("", "[VAR]2", "F"))):
        for row, text in enumerate(texts):
            page.insert_text((x, 114 + 20 * row), text, fontsize=9)
    drawings = page.get_drawings()
    assert pdf2md.grid_table(page, pymupdf.Rect(60, 95, 300, 165), drawings) == "\n".join([
        "|Card 2|1–2|3–4|", "|---|---|---|", "|Variable|[VAR]1|[VAR]2|", "|Type|F|F|"])


def ruled_card(page, top, rows, widths=(60, 50, 50)):
    """A keyword card as such a manual draws it: narrow rectangles for rules, the vertical ones cut
    at each row, a horizontal one only around the card and under its first row."""
    edges = [70 + sum(widths[:k]) for k in range(len(widths) + 1)]
    tops = [top + sum(height for height, _ in rows[:k]) for k in range(len(rows) + 1)]
    for above, below, (_, texts) in zip(tops, tops[1:], rows):
        for x in edges:
            page.draw_rect(pymupdf.Rect(x, above, x + 0.5, below), color=None, fill=(0, 0, 0))
        for x, text in zip(edges, texts):
            for k, line in enumerate(text.split("\n")):
                page.insert_text((x + 6, above + 13 + 11 * k), line, fontsize=9)
    for y in (tops[0], tops[1], tops[-1]):
        page.draw_rect(pymupdf.Rect(edges[0], y, edges[-1], y + 0.5), color=None, fill=(0, 0, 0))
    return pymupdf.Rect(edges[0] + 4, tops[0] + 4, edges[-1] - 4, tops[-1] - 4)  # as the layout frames it


def test_the_cells_of_a_drawn_grid_are_those_its_rules_close():
    doc = pymupdf.open()
    page = doc.new_page()
    rect = ruled_card(page, 100, [(20, ("Card 1", "1", "2")), (30, ("Variable", "TMAX\nor TMIN", "RATIO")),
                                  (20, ("Type", "F", "F"))])
    page.draw_line((187, 133), (215, 133))  # the bar of a fraction closes no cell
    page.insert_text((76, 185), "Card 2. This card may be skipped.", fontsize=9)
    grid = pdf2md.drawn_cells(page, rect + (0, 0, 0, 20), page.get_drawings())
    assert sorted(" ".join(word[4] for word in cell) for cell in grid.cells.values()) == [
        "1", "2", "Card 1", "F", "F", "RATIO", "TMAX or TMIN", "Type", "Variable"]
    assert " ".join(word[4] for word in grid.outside) == "Card 2. This card may be skipped." and grid.closed
    # The rows are those the rules cut, not the lines of the text.
    assert pdf2md.grid_table(page, rect, page.get_drawings()) == "\n".join([
        "|Card 1|1|2|", "|---|---|---|", "|Variable|TMAX<br>or TMIN|RATIO|", "|Type|F|F|"])
    assert pdf2md.grid_table(page, rect + (0, 0, 0, 20), page.get_drawings()) is None  # a sentence would be lost
    # Two rules frame a paragraph, they draw no table.
    assert pdf2md.drawn_cells(page, pymupdf.Rect(70, 100, 125, 170), page.get_drawings()[:2]) is None
    # Nor do the strokes of two radicals on a line, next to the bar of a framed example.
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(72, 80, 72.5, 300), color=None, fill=(0, 0, 0))
    for x in (200, 280):
        page.draw_line((x, 190), (x, 201))
        page.draw_line((x, 190), (x + 40, 190))
        page.insert_text((x - 50, 200), "C = ", fontsize=10)
        page.insert_text((x + 4, 200), "23/3", fontsize=10)
    assert not pdf2md.drawn_cells(page, pymupdf.Rect(80, 185, 400, 205), page.get_drawings()).closed
    assert pdf2md.drawn_structure(page, [{"class": "text", "bbox": (80, 185, 400, 205)}], []) == []


def test_a_card_of_one_row_is_written_as_its_rules_cut_it():
    doc = pymupdf.open()
    page = doc.new_page()
    # The last field is empty: the layout frames the words, and the card runs far past them.
    ruled_card(page, 100, [(26, ("MID", "RO", "E or\nEA", ""))], widths=(60, 60, 60, 200))
    stacked = "|MID<br>RO|E or<br>EA|\n|---|---|\n\n"
    chunk = {"text": "Before.\n\n" + stacked + "After.", "page_boxes": [
        {"index": 0, "class": "table", "bbox": (74, 104, 240, 122), "pos": (9, 9 + len(stacked))}]}
    text, tables = pdf2md.separate_tables(page, chunk)
    assert text == "Before.\n\n|MID|RO|E or<br>EA||\n|---|---|---|---|\n\nAfter."
    assert [markdown for _, markdown, _ in tables] == ["|MID|RO|E or<br>EA||\n|---|---|---|---|"]
    assert pdf2md.drawn_structure(page, [], tables) == []

    def separated(raw):
        chunk = {"text": raw, "page_boxes": [{"index": 0, "class": "table", "bbox": (74, 104, 240, 122),
                                              "pos": (0, len(raw))}]}
        return pdf2md.separate_tables(page, chunk)[0]

    # The lines stay those the direct reading wrote, their style with them.
    assert separated("|**MID**<br>RO|E or<br>_EA_|\n|---|---|\n\n") == "|**MID**|RO|E or<br>_EA_||\n|---|---|---|---|\n\n"
    # A table already written as drawn is left alone; so is one a line of which the reading did not write.
    for kept in ("|MID|RO|E or<br>EA||\n|---|---|---|---|\n\n", "|MID RO|E or<br>EA|\n|---|---|\n\n",
                 "|MID<br>RO|$\\dot{E}$ or<br>EA|\n|---|---|\n\n"):
        assert separated(kept) == kept


def test_a_line_of_a_table_is_only_written_from_the_same_line_of_the_reading():
    doc = pymupdf.open()

    def written(rows, raw):
        """What a table of these rows gives, the direct reading having written it `raw`."""
        page = doc.new_page()
        rect = ruled_card(page, 100, [(20, row) for row in rows])
        chunk = {"text": raw, "page_boxes": [{"index": 0, "class": "table", "bbox": tuple(rect), "pos": (0, len(raw))}]}
        return pdf2md.separate_tables(page, chunk)[0].strip()

    # Two rows read as one. The same letters and digits are not the same text: "#10" and "+1.0", "145" and "154".
    assert written([("#9", "+1.0", "0.9"), ("#10", "", "+1.0")], "|#9<br>#10|+1.0|0.9<br>**+1.0**|\n|---|---|---|\n\n") == (
        "|#9|+1.0|0.9|\n|---|---|---|\n|#10||**+1.0**|")
    assert written([("A", "1", "154"), ("B", "145", "-")],
                   "|A<br>B|1<br>145|154<br>**-**|\n|---|---|---|\n\n") == "|A|1|154|\n|---|---|---|\n|B|145|**-**|"
    # Its markup is the reading's: bold, italics, a line struck out, a font of code, a script, an escape.
    assert written([("*KEY", "old", "m²"), ("*END", "_", "1.5")],
                   "|\\*KEY<br>_\\*END_|~~old~~<br>\\_|m<sup>2</sup><br>`1.5`|\n|---|---|---|\n\n") == (
        "|\\*KEY|~~old~~|m<sup>2</sup>|\n|---|---|---|\n|_\\*END_|_|`1.5`|")
    # A sign the reading set on a line of its own would be lost, and so would a line no cell holds: the table stays as read.
    for first, last in (("r r<br>/", "2<br>3"), ("r / r<br>/", "2<br>3"), ("r / r", "2<br>3<br>4")):
        apart = f"|A<br>B|{first}|{last}|\n|---|---|---|"
        assert written([("A", "r / r", "2"), ("B", "", "3")], apart + "\n\n") == apart
    assert written([("A", "r / r", "2"), ("B", "", "3")], "|A<br>B|r / r|2<br>3|\n|---|---|---|\n\n") == (
        "|A|r / r|2|\n|---|---|---|\n|B||3|")


def test_the_lines_of_a_column_the_rules_do_not_part_stay_rows():
    doc = pymupdf.open()
    page = doc.new_page()
    names, low, high = "Ftu\nFty\nFcy\nFsu", "35\n25\n24\n18", "50\n40\n20\n12"
    values = ruled_card(page, 100, [(20, ("Basis", "A", "B")), (60, (names, low, high))])
    assert pdf2md.grid_table(page, values, page.get_drawings()) == "\n".join([
        "|Basis|A|B|", "|---|---|---|", "|Ftu|35|50|", "|Fty|25|40|", "|Fcy|24|20|", "|Fsu|18|12|"])
    # The lines of a cell are parted as the direct reading parts them, a cut word left as cut.
    cut = ruled_card(page, 300, [(20, ("Field", "Note", "Pages")), (40, ("Damp-\ning", "MIL-T-\n9046", "12-\n14"))])
    assert pdf2md.grid_table(page, cut, page.get_drawings()) == "\n".join([
        "|Field|Note|Pages|", "|---|---|---|", "|Damp-<br>ing|MIL-T-<br>9046|12-<br>14|"])
    # Two values that stand apart under one heading are two columns the rules do not part.
    wide = ruled_card(page, 500, [(20, ("Ratio", "Stress")), (20, ("3.55", "0.10          0.67"))], widths=(60, 160))
    assert pdf2md.drawn_cells(page, wide, page.get_drawings()).closed
    assert pdf2md.grid_table(page, wide, page.get_drawings()) is None


def test_the_drawn_tables_the_conversion_does_not_give_as_drawn_are_counted():
    doc = pymupdf.open()
    page = doc.new_page()
    rows = [(20, ("Card 1", "1", "2")), (20, ("Variable", "TMAX", "RATIO"))]
    card = ruled_card(page, 100, rows)
    written = "|Card 1|1|2|\n|---|---|---|\n|Variable|TMAX|RATIO|"
    glued = "|Card 1<br>Variable|1<br>TMAX|2<br>RATIO|\n|---|---|---|"
    plot = ruled_card(page, 300, rows)
    page.draw_line((80, 335), (220, 305))  # a curve over a grid: a figure, with its axes and its legend

    def found(kind, rect, tables=()):
        return pdf2md.drawn_structure(page, [{"class": kind, "bbox": tuple(rect)}], tables)

    assert found("picture", card) == ["picture"] and found("text", card) == ["text"]
    assert found("picture", plot) == [] and found("picture", pymupdf.Rect(70, 500, 300, 600)) == []
    assert found("table", card, [(None, written, tuple(card))]) == []
    assert found("table", card, [(None, glued, tuple(card))]) == ["cells"]
    # The two column numbers above a cell that spans them are written "1–2".
    assert found("table", card, [(None, "|Card 1|1–2|\n|---|---|\n|Variable|TMAX|\n||RATIO|", tuple(card))]) == []
    assert found("table", card, [(None, "|Card 1|3–4|\n|---|---|\n|Variable|TMAX|\n||RATIO|", tuple(card))]) == ["cells"]
    wide = ruled_card(page, 620, [(20, ("Card 2", "9", "10"))])
    assert found("table", wide, [(None, "|Card 2|9–10|\n|---|---|", tuple(wide))]) == []
    # A table of values that rules its columns and not its rows: each line is a row, as written.
    values = ruled_card(page, 500, [(20, ("Basis", "A", "B")), (60, ("Ftu\nFty\nFcy\nFsu", "35\n25\n24\n18", "50\n40\n20\n12"))])
    body = "".join(f"\n|{name}|{a}|{b}|" for name, a, b in zip("Ftu Fty Fcy Fsu".split(), (35, 25, 24, 18), (50, 40, 20, 12)))
    assert found("table", values, [(None, "|Basis|A|B|\n|---|---|---|" + body, tuple(values))]) == []
    assert found("table", values, [(None, "|Basis|A|B|\n|---|---|---|" + body.replace("|35|50|", "|35 50||"), tuple(values))]) == ["cells"]
    report = pdf2md.Report(pathlib.Path("x"), structure=[(7, "picture"), (7, "picture"), (9, "cells"), (8, "picture")])
    assert report.lines()[2:] == ["Drawn tables left as pictures, their cells not converted: 3 on p. 7-8",
                                  "Tables whose written cells are not the drawn ones: 1 on p. 9"]


def test_a_formula_reading_that_lacks_what_the_pdf_prints_is_noted():
    # Seen on 2026-12-05: a table taken for a formula lost its header and its row numbers.
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "PDDT   Damage Tensor", fontsize=11)
    page.insert_text((72, 130), "2    1 - D1   0   0", fontsize=11)
    page.insert_text((72, 150), "3    0   1 - D2   0", fontsize=11)
    page.insert_text((72, 300), "Text outside the zone 9", fontsize=11)
    zone = (60, 85, 400, 160)
    words, digits, total, symbols = pdf2md.formula_losses(page, zone, r"\begin{array}{ccc} 1 - D_{1} & 0 & 0 \\ 0 & 1 - D_{2} & 0 \end{array}")
    assert words == ["PDDT", "Damage", "Tensor"]
    assert digits == {"2": 1, "3": 1} and total == 10 and symbols == {}
    page.insert_text((72, 70), "The damage tensor is written as", fontsize=11)
    assert pdf2md.line_above(page, zone, 3) == "is written as"
    assert pdf2md.losses_note("glm-ocr", words, digits, total, symbols, "is written as") == (
        "formula read by glm-ocr may have lost terms or a line, after “is written as”: it lacks "
        "2 of the 10 digits the PDF prints in it (2 3) and the words PDDT, Damage, Tensor")
    # A reading that keeps it all says nothing, whatever its LaTeX: spaced letters, commands, styles.
    page.insert_text((72, 200), "max ext 12", fontsize=11)
    assert pdf2md.formula_losses(page, (60, 185, 400, 210), r"\max f^{\mathrm {e x t}} = 1 2") == ([], {}, 2, {})
    # A name split by a style command is read all the same (seen on 2026-12-07: "TMAX_UBC").
    page.insert_text((72, 230), "TMAXUBC", fontsize=11)
    assert pdf2md.formula_losses(page, (60, 215, 400, 240), r"\mathrm {T M A X} _ {\mathrm {U B C}}") == ([], {}, 0, {})
    # A ligature does not cut a word in two (seen on 2026-12-07: "diﬀerential").
    class Ligature:  # the test fonts have no "ﬀ" glyph: the PDF's word is given as is
        def get_text(self, kind):
            return [(72, 250, 140, 262, "di\ufb00erential", 0, 0, 0)]
    assert pdf2md.formula_losses(Ligature(), (60, 245, 400, 270), r"\text{differential}") == ([], {}, 0, {})
    assert pdf2md.formula_losses(Ligature(), (60, 245, 400, 270), r"\mathrm {e n t i a l}")[0] == ["differential"]
    # Each digit lost counts: a 6x6 matrix read 5x5 loses zeros (four printed here, two read).
    assert pdf2md.formula_losses(page, (60, 120, 400, 160), r"2 \; 1 - D_1 \; 0 \\ 3 \; 0 \; 1 - D_2")[1] == {"0": 2}


def test_a_formula_reading_that_lacks_a_symbol_the_pdf_prints_is_noted():
    # Seen on 2026-12-08 in an LS-DYNA manual, the PDF's text as PyMuPDF gives it (planes cut).
    def lacking(printed, latex):
        return dict(pdf2md.formula_symbols(pdf2md.repair_math(printed, True)) - pdf2md.read_symbols(latex))

    assert lacking("G∗= 휉G", r"G ^ {*} = \zeta G") == {"ξ": 1}
    assert lacking("휂̇ = g0 휈푝", r"\dot {\eta} = g _ {0} v ^ {p}") == {"ν": 1}
    assert lacking("I2휀̅̇′", r"I _ {2 \bar {\varepsilon} ^ {\prime}}") == {"˙": 1}
    assert lacking("φ(S̃′, S̃′′)", r"\phi \left(\tilde {S} ^ {\prime}, \tilde {S}'\right)") == {"′": 1}
    assert lacking("휎푦(휀̅푝, 휀̅̇푝, 푇)", r"\sigma_{y}(\bar{\varepsilon}^{p}, \dot{\varepsilon}^{p}, T)") == {"¯": 1}
    # A wide bar prints as overlines stacked on one letter.
    assert lacking("(휎̅̅̅̅̅ − 휎Y)", r"(\overline {{\sigma}} - \sigma_ {\mathrm {Y}})") == {}
    # Read as printed: variants, apostrophes, a dot on a letter that has its own character.
    assert lacking("ϵ ϕ ϑ Ḋf ∂ ∆σ J′2", r"\epsilon \varphi \vartheta \dot{D}_f \partial \Delta \sigma J'_2") == {}
    # Not counted: a dotless i and its dot, capitals that print as Latin ones, upsilon for a "v".
    assert lacking("HIS횤̇ = Κ Τk υ0", r"\mathrm{HIS}_i = \mathrm{K} T_k v_0") == {}
    class Prime:  # the test fonts have no "′" glyph: the PDF's words are given as is
        def get_text(self, kind):
            return [(72, 90, 100, 102, "a", 0, 0, 0), (110, 90, 140, 102, "=", 0, 0, 1), (150, 90, 170, 102, "b′", 0, 0, 2)]
    assert pdf2md.formula_losses(Prime(), (60, 85, 400, 110), "a = b")[3] == {"′": 1}
    assert pdf2md.formula_losses(Prime(), (60, 85, 400, 110), "a = b'")[3] == {}
    # An umlaut in a word is an accent; a double dot on a lone letter, a second derivative.
    assert pdf2md.formula_symbols("naïve Möller") == {} and pdf2md.formula_symbols("ü = ẍ + üi") == {"˙": 6, "+": 1}
    # A lost sign is a lost term (seen on 2026-12-08: "(1 − 1/M)" read "(1 1/M)"); LaTeX writes a minus "-".
    assert pdf2md.formula_symbols("D(1−1/M) + x") - pdf2md.read_symbols(r"D^{(1 \frac{1}{M})} + x") == {"−": 1}
    assert not pdf2md.formula_symbols("D(1−1/M) + x") - pdf2md.read_symbols(r"D^{(1 - \frac{1}{M})} + x")
    assert pdf2md.losses_note("glm-ocr", [], {}, 0, {"′": 1, "˙": 2}) == (
        "formula read by glm-ocr may have lost terms or a line: it lacks the symbols ′ ˙×2")


def test_the_words_the_page_text_gives_are_not_looked_for_in_a_formula():
    # Seen on 2026-12-07: "Here," between two rows of a formula, a text box of its own, flagged as lacking.
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Here,", fontsize=11)
    page.insert_text((150, 100), "x = 12", fontsize=11)
    zone = (60, 85, 400, 110)
    assert pdf2md.formula_losses(page, zone, "x = 1 2") == (["Here"], {}, 2, {})
    assert pdf2md.formula_losses(page, zone, "x = 1 2", [(70, 88, 105, 104)]) == ([], {}, 2, {})


def test_a_row_that_repeats_a_line_the_page_gives_leaves_the_formula():
    def line(y, text):
        return [(72 + 40 * i, y, 100 + 40 * i, y + 12, word) for i, word in enumerate(text.split())]

    given = line(100, "For solids the following yield criteria is used") + line(130, "From the differential of W, we have")
    misspelt = (r"$$\begin{array}{l} a = b \\ \mathrm {o r}\ \ \mathrm {s o l i d s}\ \ \mathrm {t h e f o l l o w i n g}"
                r"\ \ \mathrm {y i e l d}\ \ \mathrm {c r i t e r i a i s}\ \ \mathrm {u s e d} \\ F = G \\ \end{array}$$")
    assert pdf2md.drop_given_lines(misspelt, given) == r"$$\begin{array}{l} a = b \\ F = G \\ \end{array}$$"
    cut = r"$$\begin{array}{l} \displaystyle \mathrm {e n t i a l}\  W, \ \mathrm {w e h a v e} \\ \dot {W} = 0 \end{array}$$"
    assert pdf2md.drop_given_lines(cut, given) == r"$$\begin{array}{l} \dot {W} = 0 \end{array}$$"
    # A row with symbols, or of other words, stays.
    kept = r"$$\begin{array}{l} \mathrm {i f}\ x > 0 \\ \mathrm {d e n s i t y\ o f\ w a t e r} \end{array}$$"
    assert pdf2md.drop_given_lines(kept, given) == kept


def test_a_line_of_text_taken_for_a_formula_is_the_pdfs():
    # Seen on 2026-12-07: "EQ.2.0: Linear hardening", boxed as a formula, read "L i n e a r h a d d e n i n g".
    def words(text, height=12):
        return [(72 + 50 * i, 100, 120 + 50 * i, 100 + height, word) for i, word in enumerate(text.split())]

    assert pdf2md.text_line(words("EQ.2.0: Linear hardening"), 12) == "EQ.2.0: Linear hardening"
    # A formula, a name, a single word, a subscript: still a formula.
    for text in ("x = a + b", "TMAX UBC", "hardening"):
        assert pdf2md.text_line(words(text), 12) == ""
    assert pdf2md.text_line(words("Linear hardening", 7), 12) == ""
    assert pdf2md.text_line(words("EQ.2.0:") + [(200, 115, 260, 127, "hardening")], 12) == ""
    # In a page, the model is not asked.
    doc, page = formula_page()
    doc[0].insert_text((110, 125), "EQ.2.0: Linear hardening", fontsize=11)
    calls = []
    text, count = pdf2md.read_formulas(page, [b"png"], "glm-ocr", lambda *args: calls.append(args), doc[0])
    assert calls == [] and count == 0 and "\nEQ.2.0: Linear hardening\n" in text


def test_a_line_the_page_gives_between_two_formulas_goes_between_them():
    # Seen on 2026-12-08 in an LS-DYNA manual: two equations boxed as one formula, the line
    # between them given after both, and garbled: "From the differential of W, we have , we have".
    doc = pymupdf.open()
    pdf_page = doc.new_page()
    pdf_page.insert_text((150, 100), "a = b + c", fontsize=11)
    pdf_page.insert_text((72, 130), "From the differential of W, we have", fontsize=11)
    pdf_page.insert_text((150, 160), "d = e", fontsize=11)
    line_box = (70, 119, 300, 134)
    parts = pdf2md.given_parts(pdf_page, (140, 88, 300, 166), (130, 80, 310, 175), [line_box])
    assert [kind for kind, _ in parts] == ["formula", "given", "formula"]
    assert parts[1][1] == "From the differential of W, we have"
    (_, upper), (_, lower) = parts[0], parts[2]
    assert upper[1] == 80 and 102 < upper[3] <= 120 and 132 <= lower[1] < 150 and lower[3] == 175
    # A text box above or below the formulas does not split them.
    assert pdf2md.given_parts(pdf_page, (140, 88, 300, 120), (130, 80, 310, 120), [line_box]) == []

    garbled = "Text.\n\n![](images/f.png)\n\nFrom the differential of W, we have , we have \n\nand thus"
    without, moved = pdf2md.without_given_line(garbled, parts[1][1])
    assert (without, moved) == ("Text.\n\n![](images/f.png)\n\n\nand thus", parts[1][1])
    # A paragraph whole keeps its markup; one with other words, or two that match, stay.
    assert pdf2md.without_given_line("x\nwhere K<sup>max</sup> is the maximum\ny",
                                     "where Kmax is the maximum") == ("x\ny", "where K<sup>max</sup> is the maximum")
    assert pdf2md.without_given_line("where Kmax is the maximum stiffness", "where Kmax is the maximum") is None
    assert pdf2md.without_given_line("Here,\nx\nHere,", "Here,") is None
    assert pdf2md.without_given_line("Here,\nx", "Here,") == ("x", "Here,")
    # Read: the line goes between the two formulas, and leaves its place.
    page = pdf2md.Page(1, garbled.replace("f.png", "g-p0001-03.png"), formula_boxes={3: (130, 80, 310, 175)})
    page.formula_parts[3] = parts
    answers = iter(["$$a = b + c$$", "$$d = e$$"])
    text, count = pdf2md.read_formulas(page, [b"1", b"2"], "glm-ocr", lambda *args: (next(answers), False))
    assert count == 2
    assert text == "Text.\n\n$$a = b + c$$\n\nFrom the differential of W, we have\n\n$$d = e$$\n\n\nand thus"


def test_a_formula_reading_that_only_repeats_a_line_the_page_gives_is_empty():
    # Audit of 2026-12-08: the reading's only row went, and "$$$$" was kept as a formula.
    doc = pymupdf.open()
    pdf_page = doc.new_page()
    pdf_page.insert_text((72, 130), "From the differential of W, we have", fontsize=11)
    pdf_page.insert_text((150, 155), "x = 1", fontsize=11)
    zone = (60, 115, 320, 165)
    page = pdf2md.Page(1, "Text.\n\n![](images/g-p0001-03.png)\n\nFrom the differential of W, we have",
                       formula_boxes={3: zone})
    page.text_boxes = [(70, 119, 300, 134)]
    answer = r"$$\mathrm {F r o m t h e d i f f e r e n t i a l o f W , w e h a v e}$$"
    text, calls = pdf2md.read_formulas(page, [pdf2md.formula_png(pdf_page, zone)], "glm-ocr",
                                       lambda *args: (answer, False), pdf_page)
    # No formula is written, and the one the reading lost is flagged, after a reread at each resolution.
    assert "$$" not in text and calls == 3
    assert len(page.notes) == 1 and "lacks 1 of the 1 digits" in page.notes[0] and "<!-- pdf2md:" in text


def test_a_formula_reading_that_lacks_something_is_read_again_at_other_resolutions():
    # Seen on 2026-12-07: at 300 dpi, glm-ocr read 7 of 9 terms; at 150 dpi, all 9.
    zone = (100.0, 100.0, 300.0, 140.0)
    widths = {dpi: pymupdf.Pixmap(pdf2md.formula_png(pymupdf.open().new_page(), zone, dpi)).width
              for dpi in (pdf2md.ZONE_DPI, *pdf2md.REREAD_DPIS)}

    def read(answers, text=None):
        doc, page = formula_page()
        page.text = text or page.text
        doc[0].insert_text((110, 125), "phi = 1 + 2 + 3", fontsize=11)
        page.formula_parts = {3: [("formula", zone)]}
        asked = []

        def ocr(model, png, formula=False):
            dpi = next(dpi for dpi, width in widths.items() if width == pymupdf.Pixmap(png).width)
            asked.append(dpi)
            return answers[dpi]

        text, calls = pdf2md.read_formulas(page, [pdf2md.formula_png(doc[0], zone)], "glm-ocr", ocr, doc[0])
        assert calls == len(asked)
        return text, page.notes, asked

    whole, two, one = ("$$ \\phi = 1 + 2 + 3 $$", False), ("$$ \\phi = 1 + 2 $$", False), ("$$ \\phi = 1 $$", False)
    # Nothing lacking: read once.
    text, notes, asked = read({300: whole})
    assert asked == [300] and notes == [] and r"$$\phi = 1 + 2 + 3$$" in text
    # Whole at 150 dpi: kept, said in the report, no review comment, 400 dpi not asked.
    text, notes, asked = read({300: two, 150: whole})
    assert asked == [300, 150] and r"$$\phi = 1 + 2 + 3$$" in text and "<!--" not in text
    assert notes == ["formula read by glm-ocr again at 150 dpi, where it lacks less of what the PDF prints than at 300 dpi"]
    # Worse at 150, whole at 400.
    text, notes, asked = read({300: two, 150: one, 400: whole})
    assert asked == [300, 150, 400] and r"$$\phi = 1 + 2 + 3$$" in text and "400 dpi" in notes[0]
    # Unusable or no better elsewhere: the first reading stays, flagged.
    text, notes, asked = read({300: two, 150: ("", False), 400: ("$$ \\phi = 1 + 3 $$", False)})
    assert asked == [300, 150, 400] and r"$$\phi = 1 + 2$$" in text
    assert len(notes) == 1 and "lacks 1 of the 3 digits" in notes[0] and "<!-- pdf2md:" in text
    # A lost term counts before a lost symbol: all the terms without their dot win over a lost term.
    losses = pdf2md.formula_losses
    try:
        pdf2md.formula_losses = lambda page, zone, latex, given=(): (
            ([], {}, 3, {"˙": 1}) if "3" in latex else ([], {"3": 1}, 3, {}))
        text, notes, asked = read({300: two, 150: two, 400: whole})
    finally:
        pdf2md.formula_losses = losses
    assert asked == [300, 150, 400] and r"$$\phi = 1 + 2 + 3$$" in text
    assert notes[0].startswith("formula read by glm-ocr at 400 dpi") and notes[0].endswith("the symbols ˙")
    # Better elsewhere but still lacking: one note, which says the resolution kept.
    text, notes, asked = read({300: one, 150: two, 400: one})
    assert asked == [300, 150, 400] and r"$$\phi = 1 + 2$$" in text
    assert len(notes) == 1 and notes[0].startswith("formula read by glm-ocr at 150 dpi may have lost terms")
    # A formula that finds no place sends the page to the model whole: the notes of its readings go too.
    text, notes, asked = read({300: one, 150: one, 400: one}, text="No image of the formula here.")
    assert text is None and notes == []


def set_root(page, x, y, text, size=12):
    """Sets a root as most documents do: a glyph, and a line drawn from its top over `text`.
    Returns where the bar ends."""
    sign = pymupdf.Font("tiro").glyph_bbox(ord("√")) * size  # its ink, upwards from the baseline
    set_text(page, x, y, "√", size, "MR")
    end = set_text(page, x + sign.x1, y, text, size, "MR")
    page.draw_line((x + sign.x1, y - sign.y1), (end, y - sign.y1), width=0.5)
    return end


def root_errors(page, latex, zone=(90, 100, 400, 130), given=()):
    return pdf2md.root_errors(page, (pdf2md.page_ink(page), pdf2md.math_strokes(page)), zone, latex, given)


def test_a_root_that_ends_elsewhere_than_its_bar_is_seen():
    # Seen on 2026-12-24 in an LS-DYNA manual: a root closed after its fraction, at every
    # resolution, when its bar goes on. No word, digit or symbol is lacking.
    page = pymupdf.open().new_page()
    math_fonts(page)
    end = set_root(page, set_text(page, 100, 120, "v = ", 12, "MR"), 120, "2gh : k + u")
    set_text(page, end, 120, " + w/3", 12, "MR")
    assert root_errors(page, r"v = \sqrt {2 g h : k + u} + w / 3") == ("", "")
    assert root_errors(page, r"v = \sqrt {2 g} h : k + u + w / 3") == ("h:k+u", "")
    assert root_errors(page, r"v = \sqrt {2 g h : k + u + w} / 3") == ("", "w")
    assert root_errors(page, r"v = \sqrt 2 g h : k + u + w / 3")[0] == "gh:k+u"
    # The root itself is gone, or another one is read.
    assert root_errors(page, r"v = 2 g h : k + u + w / 3") == ("2gh:k+u", "")
    # What moves neither in nor out says nothing of the root: a letter misread, lost, read twice.
    for latex in (r"v = \sqrt {2 g n : k + u} + w / 3", r"v = \sqrt {2 g h + u} + w / 3",
                  r"v = \sqrt {2 g h : k + u u} + w / 3", r"v = \sqrt {2 g h : k + u} + w / 3 \quad v"):
        assert root_errors(page, latex) == ("", "")
    # A text box of the page, in the same zone, is not the formula's.
    assert root_errors(page, r"v = \sqrt {2 g h : k + u}", given=[(end, 100, 400, 130)]) == ("", "")
    # Outside the formula's zone, a root is another formula's.
    assert root_errors(page, r"v = 2 g h", zone=(90, 300, 400, 330)) == ("", "")
    # Of a letter two roots share, the one named is that of the root that lost it.
    end = set_root(page, 100, 220, "2a:b")
    set_root(page, set_text(page, end, 220, " + ", 12, "MR"), 220, "au")
    assert root_errors(page, r"\sqrt{2} a : b + \sqrt{a u}", zone=(90, 200, 400, 230)) == ("a:b", "")


def test_the_letters_of_a_root_are_counted_through_the_latex_that_writes_them():
    def depths(latex):
        counted, roots = pdf2md.read_roots(latex)
        return "".join(sorted(char * n for (char, depth), n in counted.items() if depth)), len(roots)

    # One token without braces, an index of the root, a function's name, a letter and its script.
    assert depths(r"\sqrt 2 a") == ("2", 1)
    assert depths(r"\sqrt [3] {a + b} c") == ("ab", 1)
    assert depths(r"\sqrt{\operatorname{tr} (a)} \sqrt{\ln b}") == ("abln" + "rt", 2)
    assert depths(r"\sqrt \alpha \beta") == ("α", 1)
    assert depths(r"\sqrt{\frac{\Delta x_{1}}{\varphi^{2}}} y") == ("12xδφ", 1)
    # An environment, its columns and a line break are commands: no letter of theirs counts.
    assert depths(r"\begin{array}{ll} \sqrt{a} & b \\ \sqrt{\begin{array}{c} c \\ d \end{array}} \end{array}") == ("acd", 2)
    # A root in a root: each letter counts with the number of roots above it, and in each of them.
    assert pdf2md.read_roots(r"\sqrt{a + \sqrt{b}} c") == (
        {("a", 1): 1, ("b", 2): 1, ("c", 0): 1}, [{"a": 1, "b": 1}, {"b": 1}])


def test_a_root_can_only_end_after_a_whole_term_of_its_own_group():
    def ends(latex):
        start = pdf2md.ROOT_RE.search(latex).end()
        return ["".join(latex[start:place].split()) for place, _ in pdf2md.root_ends(latex, start)]

    # The brace that closes the root now is passed over. Not before a script, nor after an operator.
    assert ends(r"\sqrt {a} b ^ {2} + c' / d") == ["{a", "{a}b^{2}", "{a}b^{2}+c'", "{a}b^{2}+c'/d"]
    assert ends(r"\sqrt 2 g \le h") == ["2", "2g", r"2g\leh"]
    assert ends(r"\sqrt {a : b} c") == ["{a", "{a:b", "{a:b}c"]
    # Not inside a group or a bracket that opens under the root: after it closes.
    assert ends(r"\sqrt {a} \frac {b}{c} (d + e)") == ["{a", r"{a}\frac{b}{c}", r"{a}\frac{b}{c}(d+e)"]
    assert ends(r"\sqrt {a} \left[ b \right] ^ {2}") == ["{a", r"{a}\left[b\right]^{2}"]
    assert ends(r"\sqrt {a} \| b \| | c |") == ["{a", r"{a}\|b\|", r"{a}\|b\||c|"]
    assert ends(r"\sqrt {a} \left. b \right| c") == ["{a", r"{a}\left.b\right|", r"{a}\left.b\right|c"]
    # Not past the group, the bracket, the cell, the row or the formula the root stands in.
    for latex in (r"\frac {\sqrt {a} b}{c} d", r"(\sqrt {a} b) (c + d)", r"\left( \sqrt {a} b \right) d", r"$$\sqrt {a} b$$ d",
                  r"\begin{array}{l} \sqrt {a} b & c \end{array}", r"\begin{array}{l} \sqrt {a} b \\ c \end{array}"):
        assert ends(latex) == ["{a", "{a}b"]


def test_a_sign_has_one_name_in_the_pdf_and_in_the_latex():
    for printed, latex in (
            ("⎛⎜⎝a⎞⎟⎠", r"\left( a \right)"), ("⎡⎣a⎤⎦", r"\left[ a \right]"), ("⎧⎨⎩a⎫⎬⎭", r"\lbrace a \rbrace"), ("〈a〉", r"\langle a \rangle"),
            ("‖a‖", r"\lVert a \rVert"), ("∥a∥", r"\| a \|"), ("∣a∣", r"\lvert a \rvert"), ("a′", r"a ^ {\prime}"), ("a'", "a'"),
            ("20°", r"20 ^ {\circ}"), ("a…b", r"a \dots b"), ("a⋅⋅⋅b", r"a \cdots b"), ("a⋅b", r"a \cdot b"), ("a∶b", r"a \colon b"),
            ("a–b", "a - b"), ("a − b", "a - b"), ("a∗b", r"a \ast b"), ("ℓħ", r"\ell \hbar"), ("a ≤ b ≥ c", r"a \leq b \geq c"),
            # Left out: stops and commas, accents, the sign of a root, the bars the PDF sets as glyphs.
            ("1.5, a\u0307", r"1.5, \dot {a}"), ("√\u2060b", r"\sqrt {b}")):
        assert pdf2md.printed_content(printed) == pdf2md.latex_content(latex), latex
    # A character nothing is known of is no sign a reading could hold.
    assert pdf2md.printed_content("a\ufffdb") != pdf2md.latex_content("a + b")


def mended(page, latex, zone=(90, 100, 400, 130), given=()):
    drawn = pdf2md.page_ink(page), pdf2md.math_strokes(page)
    right = pdf2md.mend_roots(page, drawn, zone, latex, given)
    return right and "".join(right.split())


def test_a_root_is_ended_where_its_bar_ends():
    page = pymupdf.open().new_page()
    math_fonts(page)
    end = set_root(page, set_text(page, 100, 120, "v = ", 12, "MR"), 120, "2gh : k + u")
    set_text(page, end, 120, " + w/3", 12, "MR")
    # Too short, with braces or without: only the end of the root moves.
    for latex in (r"v = \sqrt {2 g} h : k + u + w / 3", r"v = \sqrt 2 g h : k + u + w / 3"):
        assert mended(page, latex) == r"v=\sqrt{2gh:k+u}+w/3"
    # Too long: seen, not mended. No model has been seen to do it, and a bar measured too short looks the same.
    latex = r"v = \sqrt {2 g h : k + u + w} / 3"
    assert root_errors(page, latex) == ("", "w") and mended(page, latex) is None
    # Nothing tells where the root ends when a letter or a sign its bar covers is misread or lost,
    # nor whose bar it is when the root is not read, or another one is.
    for latex in (r"v = \sqrt {2 g} n : k + u + w / 3", r"v = \sqrt {2 g} h : k - u + w / 3", r"v = \sqrt {2 g} h k + u + w / 3",
                  r"v = 2 g h : k + u + w / 3", r"v = \sqrt {2 g} h : k + \sqrt {u} + w / 3"):
        assert mended(page, latex) is None
    # What the page already gives as text, in the same zone, is not under the bar.
    end -= pymupdf.Font("tiro").text_length(": k + u", 12)
    assert mended(page, r"v = \sqrt {2 g} h", given=[(end, 100, 400, 130)]) == r"v=\sqrt{2gh}"


def test_each_root_of_a_formula_has_a_bar_of_its_own():
    def printed(*parts):
        """A page that prints each part, under a bar where it starts with "√"."""
        page, x = pymupdf.open().new_page(), 100
        math_fonts(page)
        for part in parts:
            x = set_root(page, x, 120, part[1:]) if part.startswith("√") else set_text(page, x, 120, part, 12, "MR")
        return page

    # Whichever is wrong, and both at once.
    for latex in (r"\sqrt{2} a : b + \sqrt{a u}", r"\sqrt{2 a : b} + \sqrt{a} u", r"\sqrt{2} a : b + \sqrt a u"):
        assert mended(printed("√2a:b", " + ", "√au"), latex) == r"\sqrt{2a:b}+\sqrt{au}"
    # One of the two covers "2x", and nothing in what they hold tells which.
    assert mended(printed("√2", "x + ", "√2x"), r"\sqrt{2} x + \sqrt{2} x") is None
    # A root that is right keeps its bar, even where another could take it.
    assert mended(printed("√ab", " + ", "√2x", " + ", "√2", "x"), r"\sqrt{a} b + \sqrt{2 x} + \sqrt{2} x") == (
        r"\sqrt{ab}+\sqrt{2x}+\sqrt{2}x")
    # A bar is given once: "ab" to all three would put as many letters under bars as the PDF does.
    assert mended(printed("√a", "bb + ", "√ab", " + ", "√abb"), r"\sqrt{a} b b + \sqrt{a b} + \sqrt{a b} b") == (
        r"\sqrt{a}bb+\sqrt{ab}+\sqrt{abb}")
    # Two ways, one of which moves both roots: nothing tells which.
    assert mended(printed("√ab", "c + ", "√abc"), r"\sqrt{a} b c + \sqrt{a b} c") is None
    # A root that stays has the bar of its signs too, when two bars cover the same letters.
    assert mended(printed("√a + b", " + ", "√a - b"), r"\sqrt{a} + b + \sqrt{a - b}") == r"\sqrt{a+b}+\sqrt{a-b}"
    # The end comes right after the last term, before the comma.
    assert mended(printed("√2g", ", u"), r"\sqrt{2} g, \quad u") == r"\sqrt{2g},\quadu"
    # The brace that goes leaves a space behind: "\pi g", not "\pig".
    page = printed("√2πg")
    drawn = pdf2md.page_ink(page), pdf2md.math_strokes(page)
    assert pdf2md.mend_roots(page, drawn, (90, 100, 400, 130), r"\sqrt{2 \pi}g") == r"\sqrt{2 \pi g}"
    # A bar over what the PDF gives no text for tells nothing of its root.
    page = pymupdf.open().new_page()
    math_fonts(page)
    end = set_root(page, 100, 120, "x")
    set_root(page, set_text(page, end, 120, " + ", 12, "MR"), 120, "2g")
    assert mended(page, r"\sqrt{\, x} + \sqrt{2} g", given=[(90, 100, end, 130)]) == r"\sqrt{\,x}+\sqrt{2g}"


def test_the_search_for_the_ends_of_many_roots_is_bounded():
    def column(printed, count=30):
        page = pymupdf.open().new_page()
        math_fonts(page)
        for n in range(count):
            end = set_root(page, 100, 60 + 24 * n, printed[n % len(printed)])
            set_text(page, end, 60 + 24 * n, "xy"[len(printed[n % len(printed)]) - 1:], 12, "MR")
        return page

    zone, latex = (90, 40, 400, 790), r"\begin{array}{l} " + r" \\ ".join([r"\sqrt{2} x y"] * 30) + r" \end{array}"
    # Thirty wrong roots, each with one way to be right: all of them are.
    assert mended(column(["2x"]), latex, zone).count(r"\sqrt{2x}y") == 30
    # Fifteen of them right, and nothing tells which: not all the ways are tried.
    assert mended(column(["2x", "2"]), latex, zone) is None


def test_a_bracket_a_root_takes_in_or_leaves_out_is_seen_and_mended():
    # Seen on 2026-12-26 in a book: the "]" that closes a bracket opened before the root, read under it.
    page = pymupdf.open().new_page()
    math_fonts(page)
    end = set_root(page, set_text(page, 100, 120, "v = [u + ", 12, "MR"), 120, "(a + b)c")
    set_text(page, end, 120, "]w", 12, "MR")
    assert root_errors(page, r"v = [u + \sqrt{(a + b) c}] w") == ("", "")
    assert root_errors(page, r"v = [u + \sqrt{(a + b) c]} w") == ("", "]")
    assert mended(page, r"v = [u + \sqrt{(a + b) c]} w") == r"v=[u+\sqrt{(a+b)c}]w"
    # A reading that never closes the root was cut short: not to be trusted for the rest.
    assert mended(page, r"v = [u + \sqrt{(a + b) c]") is None
    end = set_root(page, 100, 220, "2|a|")
    set_text(page, end, 220, " + b", 12, "MR")
    assert root_errors(page, r"\sqrt{2 | a} | + b", zone=(90, 200, 400, 230)) == ("|", "")
    assert mended(page, r"\sqrt{2 | a} | + b", (90, 200, 400, 230)) == r"\sqrt{2|a|}+b"
    # Another sign is seen, and left where it was read: a bar that ends a little early looks the same.
    end = set_root(page, 100, 420, "a")
    set_text(page, end, 420, " + b", 12, "MR")
    assert root_errors(page, r"\sqrt{a +} b", zone=(90, 400, 400, 430)) == ("", "+")
    assert mended(page, r"\sqrt{a +} b", (90, 400, 400, 430)) is None
    # A sign misread or lost says nothing of the root: the PDF may print it with another character.
    for latex in (r"v = [u + \sqrt{(a - b) c}] w", r"v = [u + \sqrt{a + b c}] w"):
        assert root_errors(page, latex) == ("", "")
    # Nor does a comma, which a bar may run over. And a root that has its bar is right, whatever others cover.
    end = set_text(page, set_root(page, 100, 320, "x"), 320, "!, ", 12, "MR")
    set_root(page, end, 320, "x!")
    for latex in (r"\sqrt{x} !, \sqrt{x !}", r"\sqrt{x} !, \sqrt{x !,}"):
        assert root_errors(page, latex, zone=(90, 300, 400, 330)) == ("", "")


def rooted_page(*lines):
    """A page of formulas, one a line, each in parts: a part that starts with "√" is set under a bar."""
    page = pymupdf.open().new_page()
    math_fonts(page)
    for n, parts in enumerate(lines):
        x = 100
        for part in parts:
            x = (set_root(page, x, 120 + 40 * n, part[1:]) if part.startswith("√")
                 else set_text(page, x, 120 + 40 * n, part, 12, "MR"))
    return page


def checked(page, text):
    """What `check_roots` makes of the reading of a page, but for the blanks, and what it found wrong."""
    drawn = pdf2md.page_ink(page), pdf2md.math_strokes(page)
    text, found = pdf2md.check_roots(page, drawn, tuple(page.rect), text)
    return "".join(text.split()), [found[1:] for found in found]


def test_each_root_of_a_page_read_whole_is_given_a_bar_that_covers_what_it_holds():
    page = rooted_page(("v = ", "√2gh", " + w"), ("a = ", "√2gh : k", " + u"), ("c = ", "√b", "d"))
    right = r"First $v = \sqrt{2 g h} + w$. $$a = \sqrt{2 g h : k} + u$$ Then $c = \sqrt{b} d$."
    plain = "".join(right.split())
    assert checked(page, right) == (plain, [])
    # Closed too early, it is ended where its bar ends. Another holds the same, and is right: it stays.
    assert checked(page, right.replace("h : k}", "h} : k")) == (plain, [(("k", ""), True)])
    # A letter misread under the bar: no place holds what it covers. It is flagged, and stays.
    misread = right.replace("g h : k}", "g n} : k")
    assert checked(page, misread) == ("".join(misread.split()), [(("k", ""), False)])
    # Closed too late: flagged too, on the word of what the PDF prints past the bar.
    late = right.replace("b} d", "b d}")
    assert checked(page, late) == ("".join(late.split()), [(("", "d"), False)])
    # Nothing to say of a letter misread or lost that stands on no side, of a root left out, of one more.
    for reading in (right.replace("g h : k}", "g n : k}"), right.replace("2 g h : k}", "2 g : k}"),
                    r"$v = \sqrt{2 g h} + w$", right + r" $e = \sqrt{x} d$", right + r" $e = \sqrt{b} d$"):
        assert checked(page, reading) == ("".join(reading.split()), [])
    # Never closed, it goes on past its formula: nothing is taken from there to close it.
    for reading in (r"$v = (\sqrt{2gh )$", r"$v = (\sqrt{2gh )$ }"):
        assert checked(page, reading) == ("".join(reading.split()), [])
    # Words are shown apart (LS-DYNA Vol. II, p. 1397).
    page = rooted_page(("u = ", "√1 in the unit"))
    assert checked(page, r"$u = \sqrt{1} \text{ in the unit}$") == (r"$u=\sqrt{1\text{intheunit}}$", [(("in the unit", ""), True)])
    # A bracket that changed sides is put back.
    page = rooted_page(("v = ", "√(2g)", "h"))
    assert checked(page, r"$v = \sqrt{(2g} )h$") == (r"$v=\sqrt{(2g)}h$", [((")", ""), True)])


def test_a_root_of_a_page_read_whole_is_moved_only_where_nothing_else_would_do():
    page = rooted_page(("v = ", "√2gh", " : k"), ("a = ", "√2gh : k"), ("c = ", "√2gh : m"))
    # Two bars would do for one root, and none is taken: it is flagged, with what the nearest covers.
    text = r"$a = \sqrt{2} gh : k$"
    assert checked(page, text) == ("".join(text.split()), [(("gh", ""), False)])
    # One is another root's: that root is right, though it could be ended further on as well.
    assert checked(page, r"$v = \sqrt{2gh} : k$ and $a = \sqrt{2g} h : k$") == (
        r"$v=\sqrt{2gh}:k$and$a=\sqrt{2gh:k}$", [(("h:k", ""), True)])
    # Of these two, one is right, and its formula is the one the reading leaves out: which, nothing says.
    text = r"$a = \sqrt{2gh} : k$ and $c = \sqrt{2gh} : m$"
    assert checked(page, text) == ("".join(text.split()), [(("k", ""), False), (("m", ""), False)])
    # Each of two wrong roots has a bar of its own: both are moved.
    assert checked(rooted_page(("a = ", "√2gh : k"), ("c = ", "√2ab : m")), r"$a = \sqrt{2} gh : k; c = \sqrt{2ab} : m$") == (
        r"$a=\sqrt{2gh:k};c=\sqrt{2ab:m}$", [(("gh:k", ""), True), (("m", ""), True)])
    # One bar for two roots that could both be ended there.
    text = r"$v = \sqrt{2} gh$ and $a = \sqrt{2g} h$"
    assert checked(rooted_page(("v = ", "√2gh")), text) == ("".join(text.split()), [(("gh", ""), False), (("h", ""), False)])


def test_of_two_roots_that_hold_the_same_either_may_be_the_wrong_one():
    page = rooted_page(("v = ", "√2gh", " : k"), ("a = ", "√2gh : k"))
    # Both could be ended further on, for one bar: nothing is moved, both are flagged.
    text = r"$v = \sqrt{2gh} : k$ and $a = \sqrt{2gh} : k$"
    assert checked(page, text) == ("".join(text.split()), [(("k", ""), False)] * 2)
    # Only what stands beside them tells: the first is wrong, though it comes first in the page as the right one does.
    page = rooted_page(("v = ", "√2gh", " + w"), ("a = ", "√2gh : k"))
    assert checked(page, r"$a = \sqrt{2gh} - k$ and $v = \sqrt{2gh} + w$")[1] == [(("k", ""), False)]


def test_a_root_of_a_page_read_whole_is_not_flagged_on_the_word_of_another_bar():
    def silent(page, text):
        return checked(page, text) == ("".join(text.split()), [])

    page = rooted_page(("v = ", "√2gh : k", " + w"))
    # The bar is the first root's, even with a sign misread. The bar of the second is not recognised.
    assert silent(page, r"$v = \sqrt{2gh : k}$ and $a = \sqrt{2gh} - k$")
    assert silent(page, r"$v = \sqrt{2gh + k}$ and $a = \sqrt{2gh} - k$")
    # The bar of a root the reading leaves out, beside a root that is right.
    assert silent(rooted_page(("v = ", "√2gh", " : k"), ("a = ", "√2gh : k")), r"$v = \sqrt{2gh} : k$")
    # Too little in common: letters of its own (Mohr, p. 5), or too few of the bar's.
    assert silent(page, r"$v = \sqrt{2ghm} : k$") and silent(page, r"$v = \sqrt{2mn} : k$")
    # A letter lost under a longer bar is no matter (Ragone, p. 33).
    page = rooted_page(("v = ", "√2abgh : k", " + w"))
    assert checked(page, r"$v = \sqrt{2agh} : k$")[1] == [(("k", ""), False)]
    # What a root takes in stands just past its bar, and the root holds all the bar covers.
    page = rooted_page(("v = ", "√2g", "h + u + w + x"))
    assert checked(page, r"$v = \sqrt{2gh}$")[1] == [(("", "h"), False)]
    assert silent(page, r"$v = \sqrt{2gx}$") and silent(page, r"$v = \sqrt{2gy}$") and silent(page, r"$v = \sqrt{2h}$")
    # A bar over nothing covers no root: a figure's.
    page = rooted_page(("v = gh",))
    ink, (rules, steep) = pdf2md.page_ink(page), pdf2md.math_strokes(page)
    x = next(box[0] for char, box, *_ in ink if char == "g")
    drawn = ink, (rules + [(110, x - 6, x - 3)], steep + [(x - 6, 110, 12)])
    assert len(pdf2md.root_bars(*drawn, tuple(page.rect))) == 1
    assert pdf2md.check_roots(page, drawn, tuple(page.rect), r"$v = \sqrt{gh}$") == (r"$v = \sqrt{gh}$", [])


def test_what_word_writes_in_two_halves_is_one_letter():
    # A letter beyond the first plane, which MuPDF gives twice, the second without width (Park 2020, p. 24): the
    # bar covered two "ρ" and two "p", and "and p" stood after the root.
    class Page:
        def get_text(self, kind, flags):
            chars = [{"c": c, "bbox": (x0, 10, x1, 20), "origin": (x0, 20)}
                     for c, x0, x1 in (("𝜌", 10, 15), ("𝜌", 15, 15), ("a", 15, 20), ("\u2060", 20, 20))]
            return {"blocks": [{"lines": [{"dir": (1, 0), "spans": [{"size": 10, "chars": chars}]}]}]}

    assert [char for char, *_ in pdf2md.page_ink(Page())] == ["𝜌", "a", "\u2060"]


def test_a_wrong_root_of_a_page_read_whole_is_put_right_or_flagged_before_its_paragraph():
    page = rooted_page(("v = ", "√2gh : k", " + w"), ("c = ", "√b", "d ; e = ", "√a", "u"), ("f = ", "√m", "n"))
    pages = [pdf2md.Page(1, "The speed is v = √ 2 g h : k + w. The wave runs at c = √ b d ; e = √ a u. The end: f = √ m n",
                         reason="formulas")]
    answer = ("The speed is\n\n$$v = \\sqrt{2 g h} : k + w$$\n\nThe wave\nruns at $c = \\sqrt{b d} ; e = \\sqrt{a u}$"
              "\n\nThe end: $f = \\sqrt{m n}$")
    pdf2md.read_with_models(page.parent, pages, pdf2md.MODELS, lambda model, png: (answer, False), 150,
                            lambda message: None, zones=False)
    mended, wrong, last = [note for note in pages[0].notes if "formula" in note]
    assert mended == ("formula read by glm-ocr put right, after “The speed is”: it left “k” out of a root whose bar "
                      "covers it in the PDF")
    # Two roots of one formula: one note, one comment.
    assert wrong == ("formula read by glm-ocr may have a wrong root, after “The wave runs at”: it takes “d u” into "
                     "a root whose bar does not cover it in the PDF")
    assert pages[0].text.split("\n\n") == [
        "The speed is", r"$$v = \sqrt{2 g h : k} + w$$", f"<!-- pdf2md: {wrong}; check it against the PDF -->",
        "The wave\nruns at $c = \\sqrt{b d} ; e = \\sqrt{a u}$",
        f"<!-- pdf2md: {last}; check it against the PDF -->", "The end: $f = \\sqrt{m n}$"]


def test_a_wrong_root_of_a_table_is_put_right_or_flagged_before_the_table():
    page = rooted_page(("NAME VALUE",), ("SPEED v = ", "√2gh : k"), ("LIMIT c = ", "√b", "d"))
    native = "|NAME|VALUE|\n|---|---|\n|SPEED|v = √ 2 g h : k|\n|LIMIT|c = √ b d|"
    answer = "| NAME | VALUE |\n|---|---|\n| SPEED | $v = \\sqrt{2 g h} : k$ |\n| LIMIT | $c = \\sqrt{b d}$ |"
    pages = [pdf2md.Page(1, f"Before.\n\n{native}\n\nAfter.", reason="tables with formulas",
                         table_boxes={7: ((90.0, 100.0, 400.0, 210.0), native, None)})]
    pdf2md.read_with_models(page.parent, pages, pdf2md.MODELS, lambda model, png, kind: (answer, False), 150,
                            lambda message: None)
    mended, wrong = pages[0].notes
    assert "put right, after “SPEED”: it left “k”" in mended and "after “LIMIT”: it takes “d”" in wrong
    before, comment, table, after = pages[0].text.split("\n\n")
    assert comment == f"<!-- pdf2md: {wrong}; check it against the PDF -->"
    assert table == answer.replace("h} : k", "h : k}")


def test_the_bar_of_a_root_is_found_however_the_pdf_draws_it():
    # (character, box of its ink, baseline, size): what `page_ink` gives. The bar starts at the sign's edge.
    zone = (0, 0, 300, 100)
    sign = ("√", (20, 30, 28, 52), 50, 12)

    def bars(ink, rules, steep=()):
        return pdf2md.root_bars(ink, (rules, list(steep)), zone)

    assert bars([sign], [(30.2, 28.1, 60)]) == [(30.2, 28.1, 60, 52)]
    # Drawn in two pieces. A fraction's rule, a line elsewhere, are no part of it.
    assert bars([sign], [(30.2, 45, 60), (30.2, 28.1, 45), (41, 30, 40), (30.2, 80, 90)]) == [(30.2, 28.1, 60, 52)]
    # A typed sign, without a bar, covers nothing that can be measured.
    assert bars([sign], [(41, 30, 40)]) == []
    # A tall sign, set as a stack of pieces.
    pieces = [("√", (20, 30, 28, 40), 40, 12), ("√", (20.1, 40, 28, 50), 50, 12), ("⎷", (20, 49.8, 28, 60), 60, 12)]
    assert bars(pieces, [(30, 28, 60)]) == [(30, 28, 60, 60)]
    # A sign its font gives no character: only as tall as a sign, and right against its bar.
    unknown = ("\ufffd", (20, 30, 28, 42), 40, 12)
    assert bars([unknown], [(30.2, 28, 60)]) == [(30.2, 28, 60, 42)]
    assert bars([unknown], [(30.2, 30, 60)]) == []
    assert bars([("\ufffd", (20, 30, 28, 34), 40, 12)], [(30.2, 28, 60)]) == []
    # A bar set as glyphs, one after the other, that `mend_fonts` gives a character without width.
    row = [("\u2060", (x, 30, x + 8, 30.6), 30, 12) for x in (28, 36, 44)]
    assert bars([sign, *row], []) == [(30.3, 28, 52, 52)]
    # Drawn with strokes, down to where the long one starts; or its upper part only.
    assert bars([], [(30, 28, 60)], [(28, 30, 22)]) == [(30, 28, 60, 52)]
    assert bars([("√", (18, 40, 26, 56), 54, 12)], [(30, 28, 60)], [(28, 30, 12)]) == [(30, 28, 60, 56)]
    # The top of a root on the next line, which touches the zone, is not the formula's.
    assert bars([], [(99, 28, 60)], [(28, 99, 22)]) == []
    # A line without a sign is not a root: a fraction, an overline.
    assert bars([("a", (30, 32, 36, 40), 40, 12)], [(30, 28, 60)]) == []


def test_the_foot_of_a_root_goes_down_as_far_as_what_its_bar_covers():
    zone = (0, 0, 300, 100)
    # A thick stroke drawn as its outline, two sides of two lengths (LS-DYNA Vol. II, p. 583).
    outline = [(30, 28.4, 60), (29.5, 28, 60)], [(27.9, 29.9, 9.6), (28.4, 30, 11.4)]
    assert {foot for *_, foot in pdf2md.root_bars([], outline, zone)} == {41.4}
    # The denominator of a fraction under the bar, lower than the sign (Peterson, p. 529); the line below is not one.
    ink = [("√", (20, 30, 28, 48), 44, 18), ("a", (40, 32, 46, 38), 38, 9), ("b", (40, 43, 46, 50), 50, 9),
           ("c", (40, 55, 46, 62), 62, 9)]
    assert pdf2md.root_bars(ink, ([(30, 28, 60), (40, 38, 48)], []), zone) == [(30, 28, 60, 50)]
    assert pdf2md.root_bars(ink, ([(30, 28, 60)], []), zone) == [(30, 28, 60, 48)]


def read_root(*answers):
    """What `read_formulas` makes of "v = √(2gh + u) + 3" when the model gives these answers, all of them
    asked for: the text and the notes."""
    zone = (90.0, 100.0, 400.0, 130.0)
    doc, page = formula_page()
    math_fonts(doc[0])
    end = set_root(doc[0], set_text(doc[0], 110, 120, "v = ", 12, "MR"), 120, "2gh + u")
    set_text(doc[0], end, 120, " + 3", 12, "MR")
    page.formula_parts = {3: [("formula", zone)]}
    left = list(answers)
    text, calls = pdf2md.read_formulas(page, [pdf2md.formula_png(doc[0], zone)], "glm-ocr",
                                       lambda *args: (left.pop(0), False), doc[0])
    assert left == [] and calls == len(answers)
    return text, page.notes


def test_a_formula_whose_root_ends_too_early_is_put_right_without_the_model():
    # Read once, and the report says what was moved. Nothing is left to review in the text.
    text, notes = read_root(r"$$ v = \sqrt{2 g h} + u + 3 $$")
    assert r"$$v = \sqrt{2 g h + u} + 3$$" in text and "<!--" not in text
    assert notes == ["formula read by glm-ocr put right, after “Relative volume:”: "
                     "it left “u” out of a root whose bar covers it in the PDF"]
    # A lost term is another matter: the formula is read again for it, and still flagged.
    text, notes = read_root(*[r"$$ v = \sqrt{2 g h} + u $$"] * 3)
    assert r"$$v = \sqrt{2 g h + u}$$" in text and len(notes) == 2 and " put right, " in notes[0]
    assert notes[1].endswith("it lacks 1 of the 2 digits the PDF prints in it (3) and the symbols +")
    assert f"<!-- pdf2md: {notes[1]}; check it against the PDF -->" in text
    # Mended in another reading, kept because it lacks less.
    text, notes = read_root(r"$$ v = \sqrt{2 g h + u} $$", r"$$ v = \sqrt{2 g h} + u + 3 $$")
    assert r"\sqrt{2 g h + u} + 3" in text and "<!--" not in text
    assert [note.split(",")[0] for note in notes] == ["formula read by glm-ocr again at 150 dpi",
                                                      "formula read by glm-ocr at 150 dpi put right"]


def test_a_formula_whose_root_ends_too_early_is_read_again_then_flagged():
    # "n" read for "h": what the root holds is no longer what its bar covers, and nothing tells where it ends.
    right, short = r"$$ v = \sqrt{2 g h + u} + 3 $$", r"$$ v = \sqrt{2 g n} + u + 3 $$"
    read = read_root

    # Right: read once, nothing to say.
    text, notes = read(right)
    assert right.replace("$$ ", "$$").replace(" $$", "$$") in text and notes == []
    # Too short, and right at 150 dpi: that one is kept, without a comment to review it.
    text, notes = read(short, right)
    assert r"\sqrt{2 g h + u} + 3" in text and "<!--" not in text
    assert len(notes) == 1 and notes[0].startswith("formula read by glm-ocr again at 150 dpi")
    # Too short at every resolution: the first reading stays, and the note says what its root leaves out.
    text, notes = read(short, short, short)
    assert notes == ["formula read by glm-ocr may have a wrong root, after “Relative volume:”: "
                     "it leaves “u” out of a root whose bar covers it in the PDF"]
    assert f"<!-- pdf2md: {notes[0]}; check it against the PDF -->\n\n$$v = \\sqrt{{2 g n}} + u + 3$$" in text
    # Too long: it covers what its bar does not.
    text, notes = read(*[r"$$ v = \sqrt{2 g h + u + 3} $$"] * 3)
    assert len(notes) == 1 and notes[0].endswith(": it takes “3” into a root whose bar does not cover it in the PDF")
    # A lost term counts before a root, and one note says both.
    text, notes = read(short, r"$$ v = \sqrt{2 g h + u} $$", short)
    assert r"\sqrt{2 g n} + u + 3" in text and "may have a wrong root" in notes[0]
    text, notes = read(*[r"$$ v = \sqrt{2 g n} + u $$"] * 3)
    assert len(notes) == 1 and notes[0].startswith("formula read by glm-ocr may have lost terms or a line, after")
    assert notes[0].endswith(": it lacks 1 of the 2 digits the PDF prints in it (3) and the symbols +; "
                             "it leaves “u” out of a root whose bar covers it in the PDF")


def scripted_page(*lines):
    """A page of formulas, one a line, each in parts: "^" or "_" starts a script, "^^" that of a script. Word slants the
    fraction of a script, "n+1⁄2": its head, above the line of the slash, and its foot, below, are a sign each, or in braces."""
    page = pymupdf.open().new_page()
    math_fonts(page)
    for n, parts in enumerate(lines):
        x = 100
        for part in parts:
            deep = len(part) - len(part.lstrip("^_"))
            y, size = 120 + 40 * n + (3 if part[0] == "_" else (0, -8, -12.6)[deep]), (12, 8.5, 6.5)[deep]
            for head, foot, sign in re.findall(r"(\{[^{}]*\}|.)⁄(\{[^{}]*\}|.)|(.)", part[deep:]):
                for text, fall in ((sign, 0), (head, -0.28), ("⁄" if head else "", 0), (foot, 0.47)):
                    if text:
                        x = set_text(page, x, y + fall * size, text.strip("{}"), size, "MR")
    return page


def rescripted(page, text, zone=(0, 0, 600, 800), given=()):
    """What `mend_scripts` makes of a reading, and the scripts it found wrong, whether they are put right."""
    text, found = pdf2md.mend_scripts(page, (pdf2md.page_ink(page), None), zone, text, given)
    assert {start for start, _, _ in found} <= {match.start() for match in pdf2md.MATH_SPAN_RE.finditer(text)}
    return text, [(shown, sure) for _, (_, _, shown), sure in found]


def test_a_script_closed_before_its_slash_is_closed_where_the_pdf_ends_it():
    page = scripted_page(("x", "^n+1⁄2", " = y", "^n+1", " + u", "^n−1⁄2", " + v", "^n+1⁄2"))
    right = r"$$x ^ {n + 1 / 2} = y ^ {n + 1} + u ^ {n - 1 / 2} + v ^ {n + 1 / 2}$$"
    assert rescripted(page, right) == (right, [])
    assert rescripted(page, right.replace("x ^ {n + 1 / 2}", "x ^ {n + 1} / 2")) == (right, [("“n+1⁄2”", True)])
    # All of them, a slash that is set in no other script staying with what follows it.
    assert rescripted(page, right.replace(" / 2}", "} / 2")) == (right, [("“n+1⁄2” ×2, “n−1⁄2”", True)])
    # A model may set a script again after the slash (LS-DYNA, theory manual, p. 748).
    assert rescripted(page, right.replace(" / 2}", "} / _ {2}")) == (
        right.replace("/ 2}", "/ {2}}"), [("“n+1⁄2” ×2, “n−1⁄2”", True)])
    # Each formula of a text, by its place in what the text becomes.
    text = "Of $x^{n+1}/_2$ and\n\n$$v ^ {n + 1} / 2$$\n\nor $y^{n+1}$."
    assert rescripted(page, text) == (text.replace("1}/_2", "1/2}").replace("1} / 2", "1 / 2}"), [("“n+1⁄2”", True)] * 2)
    # Where no script comes before a slash, the page is not looked at.
    assert pdf2md.mend_scripts(None, None, None, "$a / b ^ {2 / 3}$ and/or $c$") == ("$a / b ^ {2 / 3}$ and/or $c$", [])


def test_the_script_a_slash_goes_back_into_may_be_written_or_printed_in_several_ways():
    # Without braces, an index, a script of a script (p. 205), a slash that does not slant, a prime the PDF sets on the letter.
    for parts, cut, right, shown in (
            (("x", "^1⁄2", " + y"), "x ^ 1 / 2 + y", "x ^ {1 / 2} + y", "1⁄2"),
            (("p", "_j+1⁄2", " + y"), "p _ {j + 1} / 2 + y", "p _ {j + 1 / 2} + y", "j+1⁄2"),
            (("e", "^l", "^^n+1⁄2", " + y"), "e ^ {l ^ {n + 1} / 2} + y", "e ^ {l ^ {n + 1 / 2}} + y", "n+1⁄2"),
            (("x", "^n+1/2", " + y"), "x ^ {n + 1} / 2 + y", "x ^ {n + 1 / 2} + y", "n+1/2"),
            (("s′", "^n+1⁄2", " + y"), r"s ^ {\prime n + 1} / 2 + y", r"s ^ {\prime n + 1 / 2} + y", "n+1⁄2"),
            (("s", "^′n+1⁄2", " + y"), r"s ^ {\prime n + 1} / 2 + y", r"s ^ {\prime n + 1 / 2} + y", "′n+1⁄2"),
            (("x", "^−1⁄N", " + y"), r"x ^ {- 1} / \mathrm {N} + y", r"x ^ {- 1 / \mathrm {N}} + y", "−1⁄N")):
        assert rescripted(scripted_page(parts), f"$${cut}$$") == (f"$${right}$$", [(f"“{shown}”", True)])
    # Of two fractions that start alike, the one the reading gives.
    page = scripted_page(("x", "^1⁄2", " + y", "^1⁄{20}"))
    assert rescripted(page, "$$x ^ {1} / 2 + y ^ {1} / 2 0$$") == ("$$x ^ {1 / 2} + y ^ {1 / 2 0}$$", [("“1⁄2”, “1⁄20”", True)])


def test_a_slash_the_pdf_sets_on_the_line_stays_after_its_script():
    def silent(page, text):
        return rescripted(page, text) == (text, [])

    text = "$$x ^ {n + 1} / 2 = y$$"
    assert silent(scripted_page(("x", "^n+1", "/2 = y")), text)
    # Other signs before the slash, or after it: another script. And nothing after it: the script ends there.
    assert silent(scripted_page(("x", "^m+1⁄2", " = y")), text) and silent(scripted_page(("x", "^n+1⁄3", " = y")), text)
    assert silent(scripted_page(("x", "^n+1/", " + y")), r"$$x ^ {n + 1} / \, y$$")
    # Beside a script that holds the slash, whether the reading gives it as it is or as a fraction.
    page = scripted_page(("x", "^n+1⁄2", " = y", "^n+1", "/2"))
    assert silent(page, "$$x ^ {n + 1 / 2} = y ^ {n + 1} / 2$$")
    assert silent(page, r"$$x ^ {n + \frac {1}{2}} = y ^ {n + 1} / 2$$")
    # The PDF prints no more of them than the reading holds.
    assert silent(scripted_page(("x", "^n+1⁄2", " = y")), "$$x ^ {n + 1 / 2} = y ^ {n + 1} / 2$$")
    # Both alike in the reading: one is wrong, and nothing tells which.
    text = "$$x ^ {n + 1} / 2 = y ^ {n + 1} / 2$$"
    assert rescripted(page, text) == (text, [("“n+1⁄2” ×2", False)])
    page = scripted_page(("x", "^n+1⁄2", " = y", "^n+1", "/2 + z", "^n+1⁄2"))
    text += r" $$+ z ^ {n + \frac {1}{2}}$$"
    assert rescripted(page, text) == (text, [("“n+1⁄2” ×2", False)])
    # Another script before a slash on the line says nothing of it.
    page = scripted_page(("x", "^n+1⁄2", " = y", "^m", "/3"))
    assert rescripted(page, "$$x ^ {n + 1} / 2 = y ^ {m} / 3$$") == ("$$x ^ {n + 1 / 2} = y ^ {m} / 3$$", [("“n+1⁄2”", True)])
    # An index before a slash that slants on the line; an underscore that is a character.
    assert silent(scripted_page(("x", "^i⁄2", " = a", "_i", "⁄2 + c")), r"$$x ^ {\frac {i}{2}} = a _ {i} / 2 + c$$")
    assert silent(scripted_page(("x", "^B⁄2", " = A_B/2")), r"$$x ^ {\frac {B}{2}} = \mathrm {A} \_ B / 2$$")
    # A power that is a character of its own, "r²/3".
    assert silent(scripted_page(("x", "^2/3", " = r²/3")), r"$$x ^ {\frac {2}{3}} = r ^ {2} / 3$$")
    # A prime before the slash is no script to close, however many the reading holds.
    assert silent(scripted_page(("x", "^′", "/2 = y")), r"$$x ^ {\prime} / 2 = y = x ^ {\prime} / 2 = y$$")
    # The same signs on the line are no script, alone or after one.
    for parts in (("2/3",), ("x", "^n", "2/3")):
        assert silent(scripted_page(parts, ("r = 1",)), "$$r ^ {2} / 3$$")
    # Only what the zone of the formula prints counts, without the lines the page gives as text.
    page, text = scripted_page(("x", "^n+1⁄2", " = y"), ("u", "^n+1", "/2 = v")), "$$x ^ {n + 1} / 2 = y$$"
    right = [("“n+1⁄2”", True)]
    assert silent(page, text) and rescripted(page, text, (90, 100, 400, 130))[1] == right
    assert rescripted(page, text, given=[(90, 140, 400, 170)])[1] == right


def test_a_script_nothing_tells_how_to_close_is_flagged():
    def flagged(page, text, shown):
        return rescripted(page, text) == (text, [(shown, False)])

    # The slash alone does not tell what a sum is divided by: "x^{(k-1)/k}" (LS-DYNA, theory manual, p. 747).
    assert flagged(scripted_page(("x", "^{k−1}⁄k", " = y")), "$$x ^ {k - 1} / k = y$$", "“k−1⁄k”")
    assert flagged(scripted_page(("x", "^1⁄{1−b}", " = y")), "$$x ^ {1} / {1 - b} = y$$", "“1⁄1−b”")
    # Where all stands on one line, it is as the PDF prints it. A minus sign alone makes no sum.
    assert rescripted(scripted_page(("x", "^k−1/k", " = y")), "$$x ^ {k - 1} / k = y$$") == (
        "$$x ^ {k - 1 / k} = y$$", [("“k−1/k”", True)])
    assert rescripted(scripted_page(("x", "^{−1}⁄2", " = y")), "$$x ^ {- 1} / 2 = y$$") == (
        "$$x ^ {- 1 / 2} = y$$", [("“−1⁄2”", True)])
    # A script or a prime after the last sign, or the rest of a fraction: closed before it, the script would lose its end.
    page = scripted_page(("x", "^1⁄D", " = y"))
    for end in ("D _ {2}", r"D ^ {\prime}", "D '", r"D \prime", r"\frac {D}{2}"):
        assert flagged(page, f"$$x ^ {{1}} / {end} = y$$", "“1⁄D”")
    # More of them than the PDF prints.
    assert flagged(page, "$$x ^ {1} / D = y ^ {1} / D$$", "“1⁄D” ×2")


def test_the_ocr_layer_of_a_scan_does_not_tell_a_script_from_the_line():
    for mode, text in ((0, "$$k ^ {m / n}$$"), (3, "$$k ^ {m} / n$$")):
        page = pymupdf.open().new_page()
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False))
        put(page, (100, 120), "k", 12, mode)
        put(page, (107, 115), "m/n", 10, mode)
        assert rescripted(page, "$$k ^ {m} / n$$")[0] == text


def test_a_term_ends_where_its_signs_are_given_and_its_braces_closed():
    for latex, signs, end in (("2 x", "2", 1), ("{2} + y", "2", 3), (r"\mathrm {X M} + y", "xm", 13), (r"\, 2 0 x", "20", 6),
                              ("3", "2", None), ("2", "2k", None), ("2 m", "2k", None), ("{2 + y}", "2", None), ("} 2", "2", None)):
        assert pdf2md.term_end(latex, 0, tuple(signs)) == end


def summed(page, text, zone=(0, 0, 600, 800), given=()):
    """What `mend_sums` makes of a reading, and the scripts it found wrong, whether they are put right."""
    text, found = pdf2md.mend_sums(page, (pdf2md.page_ink(page), None), zone, text, given)
    assert {start for start, _, _ in found} <= {match.start() for match in pdf2md.MATH_SPAN_RE.finditer(text)}
    return text, [(shown, sure) for _, (_, _, _, shown), sure in found]


def test_a_sum_that_a_slanted_slash_divides_goes_between_parentheses():
    for script, read, right, shown in (
            ("^{k−1}⁄k", "{k - 1 / k}", "{(k - 1) / k}", "k−1⁄k"),
            ("^1⁄{1−b}", "{1 / 1 - b}", "{1 / (1 - b)}", "1⁄1−b"),
            ("^{a+b}⁄{c−d}", "{a+b/c-d}", "{(a+b)/(c-d)}", "a+b⁄c−d"),
            # What stands on the line of the slash, before the fraction or after it, is not divided.
            ("^n{k−1}⁄kn", "{n k - 1 / k n}", "{n (k - 1) / k n}", "nk−1⁄kn"),
            ("^n+1⁄{1−b}+n", "{n + 1 / 1 - b + n}", "{n + 1 / (1 - b) + n}", "n+1⁄1−b+n"),
            # A bracket ends before the sum does, and the primes are left out.
            ("^{(a+b)−c}⁄k", "{(a + b) - c / k}", "{((a + b) - c) / k}", "(a+b)−c⁄k"),
            ("^{k′−1}⁄k", r"{k ^ {\prime} - 1 / k '}", r"{(k ^ {\prime} - 1) / k '}", "k′−1⁄k"),
            # A command goes with its argument.
            ("^{k−1}⁄k", r"{\mathrm {k} - 1 / k}", r"{(\mathrm {k} - 1) / k}", "k−1⁄k"),
            ("^{k−1}⁄k", r"{\mathbf {\mathrm {k}} - 1 / k}", r"{(\mathbf {\mathrm {k}} - 1) / k}", "k−1⁄k"),
            ("^1⁄{1−b}", r"{1 / 1 - \mathrm {b}}", r"{1 / (1 - \mathrm {b})}", "1⁄1−b"),
            ("^1⁄{1−b}", r"{\mathrm {1 / 1 - b}}", r"{\mathrm {1 / (1 - b)}}", "1⁄1−b"),
            ("^{a+b}⁄{c−d}", "{{a + b} / {c - d}}", "{({a + b}) / ({c - d})}", "a+b⁄c−d"),
            ("^1⁄{1−b}c", r"{1 / 1 - \mathrm {b c}}", r"{1 / (1 - \mathrm {b) c}}", "1⁄1−bc")):
        page = scripted_page(("Q", script, " = y"))
        assert summed(page, f"$$Q ^ {read} = y$$") == (f"$$Q ^ {right} = y$$", [(f"“{shown}”", True)])
        assert summed(page, f"$$Q ^ {right} = y$$") == (f"$$Q ^ {right} = y$$", [])
    # Each formula of a text, by its place in what the text becomes, and each script.
    page = scripted_page(("Q", "^{k−1}⁄k", " = y", "^{k+1}⁄k", " + z", "^{k−1}⁄k"))
    text = "Of $Q^{k-1/k}$ and\n\n$$y ^ {k + 1 / k} + z ^ {k - 1 / k} + u ^ {k - 1 / k}$$"
    right = "Of $Q^{(k-1)/k}$ and\n\n$$y ^ {(k + 1) / k} + z ^ {(k - 1) / k} + u ^ {(k - 1) / k}$$"
    assert summed(page, text) == (right, [("“k−1⁄k”", True), ("“k+1⁄k”, “k−1⁄k” ×2", True)])
    assert [start for start, _, _ in pdf2md.mend_sums(page, (pdf2md.page_ink(page), None), (0, 0, 600, 800), text)[1]] == [
        right.index("$"), right.index("$$")]
    # Where no script holds a slash, the page is not looked at.
    text = "$$a / b ^ {k - 1} / k$$ and/or $c$"
    assert pdf2md.mend_sums(None, None, None, text) == (text, [])


def test_what_a_slash_divides_stays_as_it_is_where_the_pdf_does_not_say_otherwise():
    def silent(page, text, **options):
        return summed(page, text, **options) == (text, [])

    for script, read in (("^n+1⁄2", "n + 1 / 2"), ("^{−1}⁄k", "- 1 / k"), ("^{(k−1)}⁄k", "(k - 1) / k"), ("^{e(k−1)}⁄k", "e (k - 1) / k"),
                         # On the line, or read as a fraction, or another script.
                         ("^k−1/k", "k - 1 / k"), ("^{k−1}⁄k", r"\frac {k - 1}{k}"), ("^{k−1}⁄k", "k - 1 / 2"), ("^{k−1}⁄k", "j - 1 / k")):
        assert silent(scripted_page(("Q", script, " = y")), f"$$Q ^ {{{read}}} = y$$")
    # The same signs printed both ways: one may be right, and nothing tells which.
    page = scripted_page(("Q", "^{k−1}⁄k", " = y", "^k−1⁄k"), ("u", "^{n−1}⁄n", " = v"))
    text = "$$Q ^ {k - 1 / k} = y ^ {k - 1 / k} + u ^ {n - 1 / n}$$"
    assert summed(page, text) == (text.replace("n - 1", "(n - 1)"), [("“n−1⁄n”", True), ("“k−1⁄k” ×2", False)])
    text = "$$Q ^ {1 / 1 - b} = y ^ {1 / 1 - b}$$"
    assert summed(scripted_page(("Q", "^1⁄{1−b}", " = y", "^1⁄1−b")), text) == (text, [("“1⁄1−b” ×2", False)])
    # A prime after the foot: closed before it, the sum would lose it.
    for end in (r"b ^ {\prime}", r"b \prime", "b '"):
        text = f"$$Q ^ {{1 / 1 - {end}}} = y$$"
        assert summed(scripted_page(("Q", "^1⁄{1−b′}", " = y")), text) == (text, [("“1⁄1−b′”", False)])
    # Only what the zone of the formula prints counts, without the lines the page gives as text.
    text = "$$u ^ {n - 1 / n} = v$$"
    assert silent(page, text, zone=(90, 100, 400, 130)) and silent(page, text, given=[(90, 140, 400, 170)])
    # Nor do the signs of a scan, that its OCR layer sets where it can.
    for mode, read in ((0, "(k + 1) / k"), (3, "k + 1 / k")):
        page = pymupdf.open().new_page()
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False))
        put(page, (100, 120), "Q", 12, mode)
        for x, y, signs in ((110, 109.6, "k+1"), (124, 112, "⁄"), (126, 116, "k")):
            put(page, (x, y), signs, 8.5, mode)
        assert summed(page, "$$Q ^ {k + 1 / k}$$")[0] == f"$$Q ^ {{{read}}}$$"


def test_a_script_is_told_from_the_line_by_what_carries_it():
    # Signs as `page_ink` gives them, with the places read in the PDFs: (character, x0, y0, x1, y1, baseline, size).
    def slashes(*marks, page=None):
        ink = [(char, tuple(box), line, size) for char, *box, line, size in marks]
        return pdf2md.script_slashes(page, ink, (0, 0, 600, 600))

    # The limits of a sum, above it and under it (LS-DYNA, theory manual, p. 295).
    above = [("l", 314.6, 170.9, 317.4, 177.2, 177.1, 8.5), ("+", 317.4, 172.4, 323.9, 177.5, 177.1, 8.5),
             ("1", 323.9, 168.8, 328.7, 174.7, 174.7, 8.5), ("⁄", 327.2, 169.1, 333.1, 180.8, 177.1, 8.5),
             ("2", 331.7, 175.2, 336.5, 181.1, 181.1, 8.5)]
    under = [("l", 320.5, 203.3, 323.3, 209.6, 209.5, 8.5), ("−", 323.3, 207.1, 329.7, 207.6, 209.5, 8.5),
             ("1", 329.8, 201.2, 334.6, 207.1, 207.1, 8.5), ("⁄", 333.1, 201.5, 339.0, 213.2, 209.5, 8.5),
             ("2", 337.6, 207.6, 342.4, 213.5, 213.5, 8.5)]
    total = ("∑", 318.0, 182.5, 332.9, 199.8, 194.2, 12)
    limits = [(("l", "+", "1"), ("2",), "l+1⁄2", False), (("l", "-", "1"), ("2",), "l−1⁄2", False)]
    assert slashes(total, *above, *under) == limits
    # Without the sum, or with one as large as they are, or beside them, nothing carries them: "2/3" alone in a cell.
    assert slashes(*above) == slashes((*total[:-1], 8.5), *above) == slashes(("∑", 337, 182.5, 352, 199.8, 194.2, 12), *above) == []
    # Those of the sum beside it are on the same line, further off.
    beside = [("2", 295.4, 175.2, 300.2, 181.1, 177.1, 8.5), ("∑", 280.9, 182.5, 295.8, 199.8, 194.2, 12)]
    assert slashes(total, *above, *beside) == limits[:1]
    # A bracket in pieces, whose lines are their own (LS-DYNA Vol. II, p. 1069).
    bracket = [("⎦", 424.3, 206.0, 430.6, 220.6, 220.6, 12), ("⎥", 424.3, 198.5, 430.6, 208.2, 208.2, 12),
               ("⎤", 424.3, 186.2, 430.6, 200.8, 200.8, 12)]
    power = [("−", 430.6, 184.0, 437.0, 184.5, 186.4, 8.5), ("1", 441.4, 178.0, 446.2, 184.0, 184.0, 8.5),
             ("⁄", 444.7, 178.5, 450.6, 190.2, 186.5, 8.5), ("X", 449.0, 184.5, 454.7, 190.5, 190.4, 8.5)]
    minus = [(("-", "1"), ("x",), "−1⁄X", False)]
    assert slashes(*bracket, *power) == minus
    # What is set under it, or above it, is on another line.
    assert slashes(*bracket, *power, ("i", 438, 193, 440.6, 198.9, 198.8, 8.5), ("j", 441, 193, 444, 201, 198.8, 8.5),
                   ("k", 437.5, 166, 441, 172, 172, 8.5)) == minus
    # A script as large as the one that carries it, just before it, all its head raised (p. 375).
    script = [("v", 358.8, 465.5, 363.6, 469.7, 469.6, 8.5), ("n", 364.1, 459.1, 369.4, 463.3, 463.2, 8.5),
              ("+", 369.4, 458.5, 375.8, 463.6, 463.2, 8.5), ("1", 375.8, 457.3, 380.6, 463.2, 463.2, 8.5),
              ("⁄", 379.2, 457.9, 385.1, 469.6, 465.8, 8.5), ("2", 383.6, 464.2, 388.4, 470.1, 470.0, 8.5)]
    assert slashes(*script) == [(("n", "+", "1"), ("2",), "n+1⁄2", True)]
    # Further off, sideways, downwards or upwards, a sign carries nothing.
    for dx, dy in ((-7.5, 0), (0, 25), (0, -20)):
        char, x0, y0, x1, y1, line, size = script[0]
        assert slashes((char, x0 + dx, y0 + dy, x1 + dx, y1 + dy, line + dy, size), *script[1:]) == []
    # What stands on its line is before it only if nothing comes between: the "2" of "2/3 y^{3/2}" (University Physics, p. 345).
    number, base = ("2", 164.3, 371.1, 169.3, 377.9, 377.9, 10), ("y", 170.2, 377.0, 174.6, 383.5, 381.4, 10)
    power = [("3", 175.3, 371.8, 179.3, 377.3, 377.2, 8), ("/", 179.3, 371.8, 181.5, 377.3, 377.2, 8),
             ("2", 181.6, 371.8, 185.6, 377.2, 377.2, 8)]
    for char in "/∕⁄":
        assert slashes(number, base, power[0], (char, *power[1][1:]), power[2]) == [(("3",), ("2",), f"3{char}2", False)]
    # A letter of the mathematical plane, whose code PyMuPDF cuts.
    cut = chr(ord("𝑛") - 0x10000)
    assert slashes(base, (cut, *power[0][1:]), *power[1:], page=RawPage([raw_span(cut)])) == [(("n",), ("2",), "n/2", False)]
    # A number and its fraction, "2 3/2", with a sign of the line above near them.
    near = ("g", 170.2, 361.5, 174.6, 368.0, 365.4, 10)
    assert slashes(near, *power) != [] and slashes(("2", 169.9, 371.1, 174.9, 377.9, 377.9, 10), near, *power) == []
    # What comes just before the slash is a script, though it is as large as its letter, or a character of its own.
    letter, slash, foot = ("r", 100, 95.5, 104, 100, 100, 10), ("/", 109, 93, 112, 100, 100, 10), ("3", 112, 93, 117, 100, 100, 10)
    for script in (("2", 104, 88, 109, 95, 95, 10), ("²", 104, 90, 108, 95, 100, 10), ("₂", 104, 98, 108, 103, 100, 10)):
        assert slashes(letter, script, slash, foot) == [((), ("3",), "/3", False)]
    # A font without a size breaks nothing.
    assert slashes(("/", 100, 100, 104, 108, 108, 0)) == [((), (), "/", False)]


def read_script(*answers):
    """What `read_formulas` makes of "v^n+1⁄2 = u + 3" when the model gives these answers, all of them asked for: the text
    and the notes."""
    zone = (90.0, 100.0, 400.0, 135.0)
    doc, page = formula_page()
    lone = scripted_page(("v", "^n+1⁄2", " = u + 3"))
    lone.insert_text((72, 80), "Relative volume:", fontsize=11)
    page.formula_parts = {3: [("formula", zone)]}
    left = list(answers)
    text, calls = pdf2md.read_formulas(page, [pdf2md.formula_png(lone, zone)], "glm-ocr", lambda *args: (left.pop(0), False), lone)
    assert left == [] and calls == len(answers)
    return text, page.notes


def test_a_formula_whose_script_is_closed_too_early_is_put_right_without_the_model():
    text, notes = read_script("$$ v ^ {n + 1} / 2 = u + 3 $$")
    assert "$$v ^ {n + 1 / 2} = u + 3$$" in text and "<!--" not in text
    assert notes == ["formula read by glm-ocr put right, after “Relative volume:”: "
                     "it closed a script before its slash, “n+1⁄2” in the PDF"]
    # One more than the PDF prints: read again, then flagged, and one note says all.
    twice = "$$ v ^ {n + 1} / 2 = v ^ {n + 1} / 2 = u + 3 $$"
    text, notes = read_script(twice, "$$ v ^ {n + 1 / 2} = u + 3 $$")
    assert "$$v ^ {n + 1 / 2} = u + 3$$" in text and "<!--" not in text and "again at 150 dpi" in notes[0]
    text, notes = read_script(twice, twice, twice)
    assert notes == ["formula read by glm-ocr may have a wrong script, after “Relative volume:”: "
                     "it closes a script before its slash, “n+1⁄2” ×2 in the PDF"]
    assert f"<!-- pdf2md: {notes[0]}; check it against the PDF -->\n\n{twice.replace('$$ ', '$$').replace(' $$', '$$')}" in text
    # With a wrong root, one note says both.
    wrong = ("u", "", "“n+1⁄2”")
    assert pdf2md.losses_note("glm-ocr", [], {}, 0, {}, "", wrong) == (
        "formula read by glm-ocr may have a wrong root: it leaves “u” out of a root whose bar covers it in the PDF; "
        "it closes a script before its slash, “n+1⁄2” in the PDF")
    assert pdf2md.mended_note("glm-ocr", "", wrong) == (
        "formula read by glm-ocr put right: it left “u” out of a root whose bar covers it in the PDF; "
        "it closed a script before its slash, “n+1⁄2” in the PDF")


def test_a_script_of_a_table_or_of_a_page_read_whole_is_put_right_or_flagged_too():
    page = scripted_page(("NAME VALUE",), ("SPEED v = x", "^n+1⁄2"), ("LIMIT c = y", "^{k−1}⁄k"))
    set_root(page, 100, 240, "2gh")
    answer = "| NAME | VALUE |\n|---|---|\n| SPEED | $v = x ^ {n + 1} / 2$ |\n| LIMIT | $c = y ^ {k - 1} / k$ |"
    text, (mended, wrong) = pdf2md.settle_roots(page, (90.0, 100.0, 400.0, 230.0), answer, "glm-ocr")
    assert mended == ("formula read by glm-ocr put right, after “SPEED”: it closed a script before its slash, “n+1⁄2” in the PDF")
    assert wrong == ("formula read by glm-ocr may have a wrong script, after “LIMIT”: "
                     "it closes a script before its slash, “k−1⁄k” in the PDF")
    assert text == f"<!-- pdf2md: {wrong}; check it against the PDF -->\n\n" + answer.replace("1} / 2", "1 / 2}")
    # On a page, the roots are checked after the scripts, in the text these have changed.
    whole = f"{answer}\n\nThe speed is $u = \\sqrt{{2 g}} h$."
    text, notes = pdf2md.settle_roots(page, tuple(page.rect), whole, "glm-ocr")
    assert [note.split(",")[0].partition("glm-ocr ")[2] for note in notes] == ["put right", "may have a wrong script", "put right"]
    assert text.endswith(answer.replace("1} / 2", "1 / 2}") + "\n\nThe speed is $u = \\sqrt{2 g h}$.")
    # Nothing to look for: the page is not even read.
    assert pdf2md.settle_roots(None, (), "$a = b$", "glm-ocr") == ("$a = b$", [])
    assert pdf2md.settle_roots("no page", (), "$a = b$", "glm-ocr") == ("$a = b$", [])


def test_a_formula_closes_all_it_opens_and_says_what_it_lacked():
    # Each checked against MathJax 4.1.3, which Obsidian uses: it refuses the first form and accepts the second.
    for latex, right, *lacked in (
            # A sized bracket without its other half is a plain one, as large as the one that closes it.
            (r"\left( a + b )", " ( a + b )"),
            (r"\left ( a ) + \left\{ b \} + \left\langle c \rangle", r" ( a ) + \{ b \} + \langle c \rangle"),
            (r"( a + b \right) ^ {2}", "( a + b ) ^ {2}"),
            (r"\begin{array}{l} x \left( a \\ + b \Biggr) \\ \end{array}", r"\begin{array}{l} x \Bigg( a \\ + b \Biggr) \\ \end{array}"),
            (r"\left( \frac {a} {b} \bigg)", r" \bigg( \frac {a} {b} \bigg)"),
            (r"\begin{array}{l l} \left( a & b \right) \end{array}", r"\begin{array}{l l} ( a & b ) \end{array}"),
            (r"\max\left.x + \left( a )", r"\max x + ( a )", r"\right"),
            # A bracket is lost if there are not as many of both, but for those that "\right." leaves alone.
            (r"\left( a + ( b )", " ( a + ( b )", ")"),
            (r"\left\{ \left[ a \right) + b \right\} \right]", r"\left\{ \left[ a \right) + b \right\} ]", "("),
            (r"\left( a \right. + \left[ b ]", r"\left( a \right. + [ b ]"),
            (r"\left[ \left( a \right. + b", r" [ \left( a \right. + b", "]"),
            # Bars go by two, and what is no bracket is never sure.
            (r"\left| a | + \left\| b \|", r" | a | + \| b \|"),
            (r"\left\| a + b", r" \| a + b", r"\right"),
            (r"\left| a \right| + b \right|", r"\left| a \right| + b |", r"\left"),
            (r"\left\lfloor a \rfloor", r" \lfloor a \rfloor", r"\right"),
            # A group ends with its cell or its environment, before the number of the formula, or with it.
            (r"\begin{array}{l l} \frac {a} {b & c \end{array}", r"\begin{array}{l l} \frac {a} {b} & c \end{array}", "}"),
            (r"\begin{array}{l} \frac {a} {b \end{array} + c", r"\begin{array}{l} \frac {a} {b} \end{array} + c", "}"),
            (r"\frac {a} {b \tag {1}", r"\frac {a} {b} \tag {1}", "}"),
            (r"x \tag {1} \frac {a} {b", r"x \tag {1} \frac {a} {b}", "}"),
            (r"\begin{array}{l} \frac {a} {b", r"\begin{array}{l} \frac {a} {b}\end{array}", "}", r"\end{array}"),
            (r"\sqrt {a + \frac {b} {c ", r"\sqrt {a + \frac {b} {c}} ", "}", "}"),
            (r"\begin{array}{l} a \\ b", r"\begin{array}{l} a \\ b\end{array}", r"\end{array}"),
            (r"\begin{array}{l} \begin{aligned} a \end{array}", r"\begin{array}{l} \begin{aligned} a\end{aligned} \end{array}", r"\end{aligned}"),
            # What closes nothing goes.
            ("a } + b", "a  + b", "{"),
            (r"\begin{array}{l} a } \\ b \end{array}", r"\begin{array}{l} a  \\ b \end{array}", "{"),
            (r"{ \begin{array}{l} a } \\ b \end{array} }", r"{ \begin{array}{l} a  \\ b \end{array} }", "{"),
            ("a & b", "a  b", r"\begin"),
            (r"a \\ b \end{array}", r"a \\ b ", r"\begin{array}")):
        assert pdf2md.close_groups(latex) == (right, collections.Counter(lacked))
    # Whole, whatever the brackets: an interval, a case, signs that are escaped, a bracket that is one with its size.
    for latex in (r"\left( a \right] + \left\{ \begin {array}{l l} x & y \\ z & t \end {array} \right. \tag {1} ", r"\{ a ) \& \% \Bigg( b |",
                  r"\left ( { \left[ a \right] } \right ) \leftarrow \begin {array}{l} \begin{array}{l} a \end {array} \\ {b} \end{array}"):
        assert pdf2md.close_groups(latex) == (latex, {})


def test_a_term_has_one_exponent_and_one_index():
    for latex, right in (
            ("x ^ {a} ^ {b}", "{x ^ {a}} ^ {b}"),
            ("x _ i _ j + y _ k", "{x _ i} _ j + y _ k"),
            ("x ^ a _ b ^ c", "{x ^ a _ b} ^ c"),
            ("x ^ a _ b ^ c _ d", "{x ^ a _ b} ^ c _ d"),
            ("x ^ a ^ b ^ c", "{{x ^ a} ^ b} ^ c"),
            ("^ a ^ b", "{^ a} ^ b"),
            # A prime is an exponent, and one with the exponent that follows it.
            ("x '' ^ 2 + y ^ 2 '", "x '' ^ 2 + {y ^ 2} '"),
            ("x _ a ' _ b", "{x _ a '} _ b"),
            (r"\dot {x} ' _ {1} ^ {2}", r"{\dot {x} ' _ {1}} ^ {2}"),
            # A term starts with the command it is the argument of, and a script goes as far as its own.
            (r"a \frac {a} {b} ^ 2 ^ 3", r"a {\frac {a} {b} ^ 2} ^ 3"),
            (r"\sqrt [3] {x} ^ 2 ^ 3", r"{\sqrt [3] {x} ^ 2} ^ 3"),
            (r"\dot x ^ 2 ^ 3", r"{\dot x ^ 2} ^ 3"),
            (r"\times {x} ^ 2 ^ 3", r"\times {{x} ^ 2} ^ 3"),
            (r"x ^ \frac {a} {b} ^ c", r"{x ^ \frac {a} {b}} ^ c"),
            (r"\sum \limits _ {i} \limits ^ {n} _ {j}", r"{\sum \limits _ {i} \limits ^ {n}} _ {j}"),
            # What a group holds has terms of its own.
            ("x ^ {y ^ a ^ b} _ c", "x ^ {{y ^ a} ^ b} _ c"),
            (r"\left( x ^ a \right) ^ b ^ c", r"{\left( x ^ a \right) ^ b} ^ c"),
            (r"\begin{array}{l} x ^ a \end{array} ^ d ^ e ", r"{\begin{array}{l} x ^ a \end{array} ^ d} ^ e "),
            (r"\begin{array}{l l} x & ^ a ^ b \\ ^ c ^ d \end{array}", r"\begin{array}{l l} x & {^ a} ^ b \\ {^ c} ^ d \end{array}")):
        assert pdf2md.brace_terms(latex) == (right, right.count("{") - latex.count("{"))
        assert pdf2md.brace_terms(right) == (right, 0)
    for command in ("mathbf", "text", "textbf", "overline", "underline", "widehat", "operatorname", "boldsymbol", "ddot", "bar", "hat",
                    "tilde", "vec", "check", "breve"):
        assert pdf2md.brace_terms(rf"\{command} {{x}} ^ 2 ^ 3") == (rf"{{\{command} {{x}} ^ 2}} ^ 3", 1)
    for command in ("dfrac", "tfrac", "binom", "overset", "underset", "stackrel"):
        assert pdf2md.brace_terms(rf"\{command} {{x}} {{y}} ^ 2 ^ 3") == (rf"{{\{command} {{x}} {{y}} ^ 2}} ^ 3", 1)
    for latex in ("x ^ a _ b y ^ b", "x ' ^ 2 y ' z ^ 2", r"y _ \mathrm {T} \ddot {x} _ i {z} _ j", r"x ^ \frac {a} {b} y ^ c", r"x ^ a \, ^ b {} ^ c",
                  r"\begin{array}{l l} x ^ a & ^ b \\ ^ c \end{array}", r"\sum \limits _ {i} \limits ^ {n}", r"x \_ i \_ j"):
        assert pdf2md.brace_terms(latex) == (latex, 0)


def test_the_formulas_of_a_text_are_made_readable_and_not_its_code():
    text = "Of $x^2^3$ and $y$:\n\n$$\\left( a ^ {b} ^ {c} + d ^ {e} ^ {f}\n\\tag{1}$$\n\nor `$x^2^3$`:\n\n```\n$x^2^3$\n```\n\n~~~\n$$ {\n$$\n~~~\n"
    right = text.replace("$x^2^3$ and", "${x^2}^3$ and").replace(r"\left( a ^ {b}", " ( {a ^ {b}}").replace("d ^ {e}", "{d ^ {e}}")
    lone = right.index("$$")
    assert pdf2md.mend_syntax(text) == (right, [
        (3, ("", "", "", "", "a term"), True), (lone, ("", "", "", "", "2 terms"), True), (lone, ("", "", "", "", "", "“)”"), False)])
    # A dollar of the text is no formula, nor are those that stand apart.
    for text in (r"It costs \$x^2^3\$ or $ x^2^3 $.", "No formula: {x^2^3", ""):
        assert pdf2md.mend_syntax(text) == (text, [])


def test_a_formula_mathjax_refuses_is_put_right_or_read_again_then_flagged():
    text, notes = read_script("$$ v ^ {n} ^ {+ 1 / 2} = u + 3 $$")
    assert "$${v ^ {n}} ^ {+ 1 / 2} = u + 3$$" in text and "<!--" not in text
    assert notes == ["formula read by glm-ocr put right, after “Relative volume:”: it gave a term a second exponent or index"]
    # What a formula lacks to be whole is a guess: it is read again, and flagged if no reading is whole.
    cut, whole = "$$ v ^ {n + 1 / 2} = \\left( u + 3 $$", "$$ v ^ {n + 1 / 2} = u + 3 $$"
    text, notes = read_script(cut, whole)
    assert "$$v ^ {n + 1 / 2} = u + 3$$" in text and "<!--" not in text and len(notes) == 1 and "again at 150 dpi" in notes[0]
    text, notes = read_script(cut, cut, cut)
    assert notes == ["formula read by glm-ocr may have lost terms or a line, after “Relative volume:”: it lacks “)” to be whole"]
    assert f"<!-- pdf2md: {notes[0]}; check it against the PDF -->\n\n$$v ^ {{n + 1 / 2}} = ( u + 3$$" in text
    # Several faults make one note of each kind.
    text, notes = read_script(*["$$ v ^ {n + 1} / 2 = u ^ {} ^ {} + \\frac {3 $$"] * 3)
    assert "$$v ^ {n + 1 / 2} = {u ^ {}} ^ {} + \\frac {3}$$" in text
    assert notes == ["formula read by glm-ocr put right, after “Relative volume:”: it closed a script before its slash, “n+1⁄2” in "
                     "the PDF; it gave a term a second exponent or index",
                     "formula read by glm-ocr may have lost terms or a line, after “Relative volume:”: it lacks “}” to be whole"]


def test_a_sum_without_its_parentheses_is_put_right_without_the_model():
    lone = scripted_page(("Q", "^{k−1}⁄k", " = u", "^k−1⁄k"))
    lone.insert_text((72, 80), "Flow:", fontsize=11)
    ink, readings = (pdf2md.page_ink(lone), pdf2md.math_strokes(lone)), []
    latex, _, roots, mended, dpi = pdf2md.best_reading(
        lone, (90, 100, 140, 135), "$$Q ^ {k - 1 / k}$$", lambda *args: readings.append(args), (), ink)
    assert latex == "$$Q ^ {(k - 1) / k}$$" and not any(roots) and dpi == pdf2md.ZONE_DPI and readings == []
    assert pdf2md.mended_note("glm-ocr", "", mended) == (
        "formula read by glm-ocr put right: it left without parentheses a sum its slash divides, “k−1⁄k” in the PDF")
    # Printed both ways, it is read again, then flagged as a wrong script.
    both = "$$Q ^ {k - 1 / k} = u ^ {k - 1 / k}$$"
    latex, losses, roots, mended, _ = pdf2md.best_reading(
        lone, (90, 100, 400, 135), both, lambda *args: readings.append(args), (), ink)
    assert latex == both and not any(mended) and len(readings) == len(pdf2md.REREAD_DPIS)
    assert pdf2md.losses_note("glm-ocr", *losses, "", roots) == (
        "formula read by glm-ocr may have a wrong script: it leaves without parentheses a sum its slash divides, “k−1⁄k” ×2 in the PDF")


def test_the_formulas_of_a_table_a_page_or_a_scan_are_made_readable_too():
    page = scripted_page(("NAME VALUE",), ("FLOW Q = x", "^{k−1}⁄k"))
    answer = "| NAME | VALUE |\n|---|---|\n| FLOW | $Q = x ^ {k - 1 / k} + y ^ a ^ b$ |\n| LIMIT | $\\frac {c} {d$ |"
    right = answer.replace("k - 1 / k", "(k - 1) / k").replace("y ^ a", "{y ^ a}").replace("{d", "{d}")
    text, notes = pdf2md.settle_roots(page, tuple(page.rect), answer, "glm-ocr")
    doubled, cut, summed = (
        "formula read by glm-ocr put right, after “FLOW”: it gave a term a second exponent or index",
        "formula read by glm-ocr may have lost terms or a line, after “LIMIT”: it lacks “}” to be whole",
        "formula read by glm-ocr put right, after “FLOW”: it left without parentheses a sum its slash divides, “k−1⁄k” in the PDF")
    assert notes == [doubled, cut, summed] and text == f"<!-- pdf2md: {cut}; check it against the PDF -->\n\n{right}"
    # A scan has no text to look at: only what LaTeX refuses is known to be wrong.
    text, notes = pdf2md.settle_roots(None, (), answer, "glm-ocr")
    assert notes == [doubled, cut] and text.endswith(right.replace("(k - 1)", "k - 1"))


def test_a_scan_read_by_a_model_shows_all_its_formulas(tmp_path):
    scans(tmp_path / "scan.pdf", 1)
    answer = "Speed:\n\n$$v ^ {a} ^ {b}$$\n\nThe flow $q$:\n\n$$q = \\sqrt {2 g$$"
    report = pdf2md.convert(tmp_path / "scan.pdf", tmp_path / "out", ocr=lambda model, png: (answer, False), log=lambda message: None,
                            models={"formulas": "glm-ocr", "scan": "glm-ocr"})
    notes = [note for _, note in report.notes if note.startswith("formula")]
    assert notes == ["formula read by glm-ocr put right, after “Speed:”: it gave a term a second exponent or index",
                     "formula read by glm-ocr may have lost terms or a line, after “The flow”: it lacks “}” to be whole"]
    assert read(tmp_path / "out")["0 - scan.md"].rstrip().endswith(
        f"Speed:\n\n$${{v ^ {{a}}}} ^ {{b}}$$\n\nThe flow $q$:\n\n<!-- pdf2md: {notes[1]}; check it against the PDF -->\n\n$$q = \\sqrt {{2 g}}$$")


def test_a_sentence_read_as_a_run_of_letters_comes_back_in_the_words_of_the_pdf():
    # Seen on 2026-12-07 in an LS-DYNA manual: printed "whereithasbeenassumedthat", misspelt by the model.
    words = ["2H", "=", "where", "it", "has", "been", "assumed", "that", "is", "the", "uniaxial", "yield", "stress,"]
    latex = r"2 H \\ \mathrm {w h e r e i t h a s b e e n a s s u m e d t h a t}\ \sigma \mathrm {i s t h e u n i a x i l y i e l d s t r e s s ,}"
    assert pdf2md.restore_prose(latex, words) == (
        r"2 H \\ \text{where it has been assumed that}\ \sigma \text{is the uniaxial yield stress,}")
    # A word alone, a symbol, a subscript stay as read: they print right.
    kept = r"\mathrm {w h e r e} \ \varepsilon^{\mathrm {e f f}} \mathrm {T M A X U B C}"
    assert pdf2md.restore_prose(kept, ["where", "eff", "TMAXUBC"]) == kept
    # A misspelt word of a sentence is corrected; a symbol whose subscript the PDF glues to it is not.
    assert pdf2md.restore_prose(r"\mathrm {s t r a n i n}", ["strain"]) == r"\text{strain}"
    assert pdf2md.restore_prose(r"\mathrm {F A D E X P} _ {i}", ["FADEXPi"]) == r"\mathrm {F A D E X P} _ {i}"
    # Nothing near enough in the PDF: the letters stay, and are noted.
    lone = r"\mathrm {s o m e t h i n g e l s e e n t i r e l y}"
    assert pdf2md.restore_prose(lone, ["where", "it", "has"]) == lone
    assert pdf2md.RUN_TOGETHER_RE.search(lone)
    # A word glued to a symbol is no plain word: the run stops before it.
    assert pdf2md.restore_prose(r"\mathrm {r a t e i n p e r c e n t}", ["rate", "in", "%percent"]) == r"\mathrm {r a t e i n p e r c e n t}"


def test_a_label_beside_a_formula_that_its_reading_lacks_is_given_back():
    # Seen on 2026-12-07: "EQ.0.0:" and "GT.0.02:" lost before the cases of a definition.
    eq = (198, 230, 236, 242, "EQ.0.0:")
    formula = [(249, 228, 262, 244, "ε0"), (263, 230, 272, 242, "="), (275, 226, 330, 246, "(E/k)")]
    assert pdf2md.edge_labels([eq, *formula], r"$$\varepsilon_{0} = (E / k)$$", 12) == ("EQ.0.0:", "")
    # Kept by the reading, even run together: nothing to add.
    assert pdf2md.edge_labels([eq, *formula], r"$$\mathrm{E Q}. 0. 0: \varepsilon_{0} = (E / k)$$", 12) == ("", "")
    # A word that overlaps the formula on its line is part of it, not a label.
    assert pdf2md.edge_labels([(198, 230, 255, 242, "where"), *formula], r"$$\varepsilon_{0} = (E / k)$$", 12) == ("", "")
    # On the right as well, after a gap.
    assert pdf2md.edge_labels([*formula, (340, 230, 380, 242, "default")], r"$$\varepsilon_{0} = (E / k)$$", 12) == ("", "default")


def test_a_formula_reading_is_made_to_keep_the_text_of_its_zone():
    formula = [(249, 228, 262, 240, "ε0"), (263, 228, 272, 240, "="), (275, 226, 290, 242, "k")]
    where = (144, 228, 172, 240, "where")
    assert pdf2md.faithful_formula(r"$$\varepsilon_{0} = k$$", [where, *formula], 12) == "where\n\n$$\\varepsilon_{0} = k$$"
    # A line of text read as a formula is text.
    sentence = [(126, 228, 140, 240, "b)"), (144, 228, 160, 240, "For"), (165, 228, 190, 240, "BCC"), (192, 228, 228, 240, "metals")]
    assert pdf2md.faithful_formula("$$b) For BCC metals (n > 0),$$", sentence, 12) == "b) For BCC metals (n > 0),"
    # A sentence still lost, word after word: the reading is unusable, the whole page will be read.
    # Seen on 2026-12-07: "and G is the elastic shear modulus G = E / 2(1 + v) for the fully compacted
    # honeycomb material", a fraction set in the middle of its line. Both ends come back as labels,
    # "for the fully" between the fraction's terms does not.
    line = ["and", "G", "is", "the", "elastic", "shear", "modulus", "G=", "for", "2(1", "the", "E", "+", "fully",
            "v).", "compacted", "honeycomb", "material"]
    lost = [(100 + 20 * i, 245, 118 + 20 * i, 257, word) for i, word in enumerate(line)]
    assert pdf2md.faithful_formula("$$G = \\frac{E}{2 (1 + v)}$$", lost, 12) is None
    # Subscripts are not a sentence: smaller than the body.
    small = [(300 + 30 * i, 260, 325 + 30 * i, 266, word) for i, word in enumerate(["eff", "air", "skt"])]
    assert pdf2md.faithful_formula("$$\\sigma = 1$$", [*formula, *small], 12) == "$$\\sigma = 1$$"


def test_formulas_are_displayed_as_the_pdf_prints_them():
    # In an array, MathJax would set the limits of a sum beside it: each cell gets the display style.
    array = r"\begin{array}{c c} a & b \\ \hline \sum_{i} x_i & \frac{1}{2} \\ \end{array}"
    assert pdf2md.displayed(array) == (r"\begin{array}{c c} \displaystyle a & \displaystyle b \\ \hline "
                                       r"\displaystyle \sum_{i} x_i & \displaystyle \frac{1}{2} \\ \end{array}")
    assert pdf2md.displayed(r"\begin{array}{l} a = b \\ c \end{array}") == r"\begin{array}{l} a = b \\ c \end{array}"
    # The space asked between two rows stays with their break: "\\ \displaystyle [6pt]" prints "[6pt]".
    spaced = r"\begin{array}{l} \sum a \\[6pt] \sum b \\ [2pt] c \\[4pt] \end{array}"
    assert pdf2md.displayed(spaced) == (r"\begin{array}{l} \displaystyle \sum a \\[6pt] \displaystyle \sum b "
                                        r"\\ [2pt] \displaystyle c \\[4pt] \end{array}")
    # A long arrow over one letter overhangs the "d" before it; over two letters it is the right one.
    # Even the short one touches a differential "d" glued to it: a thin space separates them.
    assert pdf2md.displayed(r"d \overrightarrow {\mathbf {p}} + \overrightarrow{\theta} + \overrightarrow{AB} = \overrightarrow {0}") == (
        r"d \, \vec {\mathbf {p}} + \vec {\theta} + \overrightarrow{AB} = \vec {0}")
    assert pdf2md.block_formula(r"$$\frac{d \overrightarrow{p}}{dt}$$") == r"$$\frac{d \, \vec {p}}{dt}$$"
    assert pdf2md.displayed(r"\mathrm{d}\vec{s} + d \, \vec{s} + \vec{d}") == r"\mathrm{d}\vec{s} + d \, \vec{s} + \vec{d}"


def test_a_formula_box_is_split_at_the_lines_of_text_it_holds():
    doc = pymupdf.open()
    pdf_page = doc.new_page()
    pdf_page.insert_text((72, 100), "Now, we can sum all torques of all external forces:", fontsize=10)
    pdf_page.insert_text((72, 130), "T = 938 N, F = m a", fontsize=10)
    pdf_page.insert_text((72, 160), "Rx = Ax + Bx, Ry = Ay + By", fontsize=10)
    zone = (60.0, 85.0, 400.0, 170.0)
    assert pdf2md.formula_parts(pdf_page, (62.0, 88.0, 398.0, 168.0), zone) == [
        ("text", "Now, we can sum all torques of all external forces:"), ("formula", (60.0, ANY, 400.0, 170.0))]
    # Symbols such as "Rx" or "By" are not words: a box of formulas alone is left whole.
    assert pdf2md.formula_parts(pdf_page, (62.0, 118.0, 398.0, 168.0), zone) == []


def test_the_text_of_a_formula_box_stays_the_pdfs_and_only_formulas_go_to_the_model():
    doc, page = formula_page()
    page.formula_parts = {3: [("formula", (100.0, 100.0, 300.0, 115.0)), ("text", "Refer to the free-body diagram."),
                              ("formula", (100.0, 125.0, 300.0, 140.0))]}
    answers = iter([("$$ a = b $$", False), ("$$ c = d $$", False)])
    calls = []

    def ocr(model, png, formula=False):
        calls.append(formula)
        return next(answers)

    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, lambda message: None)
    assert calls == [True, True]
    assert "$$a = b$$\n\nRefer to the free-body diagram.\n\n$$c = d$$" in page.text


def test_a_line_crossed_by_a_formula_is_not_taken_for_text():
    # A tall formula touching a line of a definition list: read left to right, the words would be shuffled.
    doc = pymupdf.open()
    pdf_page = doc.new_page()
    pdf_page.insert_text((72, 100), "For the weak texture model the yield function is defined as", fontsize=10)
    pdf_page.insert_text((90, 106), "R = Q [1 - exp(-C e)]", fontsize=10)
    pdf_page.insert_text((72, 130), "T = 938 N", fontsize=10)
    pdf_page.insert_text((72, 160), "Body text of the page, at the size of the body.", fontsize=10)
    assert pdf2md.formula_parts(pdf_page, (62.0, 88.0, 398.0, 135.0), (60.0, 85.0, 400.0, 138.0)) == []


def test_powers_of_ten_and_table_cells_are_not_lost_words():
    # The PDF glues an exponent to its base: "1012" is 10<sup>12</sup>, or 10^{12} in a model's LaTeX.
    assert pdf2md.all_words("1 Tm = 10<sup>12</sup> m") == ["1", "tm", "1012", "m"]
    assert pdf2md.all_words("1.00 × 10^{3} and 10 ^ { 12 }") == pdf2md.all_words("1.00 × 103 and 1012")
    assert pdf2md.all_words("ft<sup>2</sup> 10<sup>–2</sup>") == ["ft", "2", "10", "2"]
    # A hyphen at the end of a table cell does not glue the next cell, on the same row, to it.
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "atto-", fontsize=11)
    page.insert_text((140, 100), "a", fontsize=11)
    assert sorted(pdf2md.box_words(page, (60, 80, 400, 130)).elements()) == ["a", "atto"]
    assert sorted(pdf2md.source_words(page, []).elements()) == ["a", "atto"]


def test_the_model_loading_time_is_set_aside_from_the_second_measurement():
    assert pdf2md.remaining({"glm-ocr": [120, 30]}, ["glm-ocr", "glm-ocr"]) == "remaining ≈ 1 min (2 p.)"
    assert pdf2md.remaining({"glm-ocr": [120]}, ["glm-ocr"]) == "remaining ≈ 2 min (1 p.)"


def test_a_model_failure_is_noted_but_a_fault_of_pdf2md_stops_the_conversion(monkeypatch):
    doc, page = formula_page()

    def refusing(model, png, formula=False):
        raise ValueError("unreadable answer")

    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, refusing, 150, lambda message: None)
    assert page.notes == ["reading by glm-ocr failed (unreadable answer)"] and page.reader == "pdf"

    doc, page = formula_page()
    monkeypatch.setattr(pdf2md, "block_formula", lambda text: [][0])
    with pytest.raises(IndexError):
        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda *args: ("$$a$$", False), 150, lambda m: None)


def test_ask_ollama_retries_a_runner_that_fails_then_gives_up(monkeypatch):
    import http.server
    import json
    import threading

    answers = []

    class Ollama(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            status = answers.pop(0)
            reply = json.dumps({"message": {"content": "Texte lu."}}).encode() if status == 200 else b"{}"
            self.send_response(status)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    waits = []
    monkeypatch.setattr(pdf2md.time, "sleep", waits.append)
    server = http.server.HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        # A runner reloading answers 500 then 503: the third attempt gets through.
        answers[:] = [500, 503, 200]
        assert pdf2md.ask_ollama(url, "glm-ocr", b"png", timeout=10) == ("Texte lu.", False)
        assert waits == [5, 10]
        # It keeps failing: after four attempts the error goes up, and a 404 (missing model) at once.
        answers[:], waits[:] = [500] * 4, []
        with pytest.raises(urllib.error.HTTPError):
            pdf2md.ask_ollama(url, "glm-ocr", b"png", timeout=10)
        assert len(waits) == 3 and not answers
        answers[:], waits[:] = [404], []
        with pytest.raises(urllib.error.HTTPError):
            pdf2md.ask_ollama(url, "glm-ocr", b"png", timeout=10)
        assert waits == []
    finally:
        server.shutdown()


def test_failed_readings_come_first_in_the_report(tmp_path):
    doc, page = formula_page()
    other = pdf2md.Page(2, "Rien.", reason="formulas", formula_boxes={3: (100.0, 100.0, 300.0, 140.0)})
    doc.new_page()

    def down(model, png, formula=False):
        raise urllib.error.URLError(ConnectionRefusedError("refused"))

    pdf2md.read_with_models(doc, [page, other], pdf2md.MODELS, down, 150, lambda m: None)
    assert page.failed and other.failed  # the second one is not even tried: the server is down
    report = pdf2md.Report(tmp_path, failed=[1, 2])
    assert report.lines()[2].startswith("Readings by a model that failed: p. 1-2.")
    # Without a model asked for (--ocr no), nothing failed.
    doc, page = formula_page()
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, None, 150, lambda m: None)
    assert not page.failed


def test_a_listing_the_layout_took_for_list_items_is_code_again():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "*DEFINE_FUNCTION", fontname="cour", fontsize=10)
    page.insert_text((72, 101), "$ stress components", fontname="cour", fontsize=10)
    page.insert_text((72, 112), "  float s1, float s2,", fontname="cour", fontsize=10)
    page.insert_text((72, 140), "Text in a proportional font.", fontsize=10)
    item = "- `$ stress components float s1, float s2,`\n\n"
    text = "```\n*DEFINE_FUNCTION\n```\n\n" + item + "Text in a proportional font.\n"
    start = text.index(item)
    boxes = [{"class": "text", "bbox": (70, 80, 300, 92), "pos": (0, start)},
             {"class": "list-item", "bbox": (70, 92, 300, 115), "pos": (start, start + len(item))},
             {"class": "list-item", "bbox": (70, 130, 300, 143), "pos": (start + len(item), len(text))}]
    fenced, moved = pdf2md.fence_code(page, {"text": text, "page_boxes": boxes})
    assert "```\n$ stress components\n  float s1, float s2,\n```" in fenced
    assert "- `" not in fenced
    # The text after it is not code, and its box still points at it.
    start, end = moved[2]["pos"]
    assert fenced[start:end] == "Text in a proportional font.\n"
    assert pdf2md.join_code_blocks(fenced).startswith(
        "```\n*DEFINE_FUNCTION\n$ stress components\n  float s1, float s2,\n```\n\nText")


def listing_page():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "*KEYWORD_OF_MINE", fontname="cour", fontsize=10)
    page.insert_text((72, 101), "$    FIRST    SECOND", fontname="cour", fontsize=10)
    page.insert_text((72, 112), "       1.0       2.5", fontname="cour", fontsize=10)
    return doc, page


def test_a_listing_the_layout_took_for_a_table_or_a_picture_is_code_again():
    code = "```\n*KEYWORD_OF_MINE\n$    FIRST    SECOND\n       1.0       2.5\n```\n\n"
    table = "|`*KEYWORD_OF_MINE`<br>`$    FIRST`|`SECOND`|\n|---|---|\n|`1.0`|`2.5`|\n\n"
    picture = ("![](listing-1-0.png)\n\n<!-- Start of picture text -->\n*KEYWORD_OF_MINE<br>$    FIRST    SECOND<br>"
               "       1.0       2.5<br><!-- End of picture text -->\n\n")
    for kind, written in (("table", table), ("picture", picture)):
        doc, page = listing_page()
        text = written + "After.\n"
        boxes = [{"index": 0, "class": kind, "bbox": (70, 80, 300, 115), "pos": (0, len(written))},
                 {"index": 1, "class": "text", "bbox": (70, 130, 300, 143), "pos": (len(written), len(text))}]
        indexes = []
        fenced, moved = pdf2md.fence_code(page, {"text": text, "page_boxes": boxes}, indexes)
        assert fenced == code + "After.\n" and indexes == [0]
        # No longer a table to separate nor a picture to skip: its words are counted as text.
        assert moved[0]["class"] == "text" and fenced[slice(*moved[1]["pos"])] == "After.\n"
    # Dots in another font stand for the lines left out: the listing is still one.
    doc, page = listing_page()
    page.insert_text((120, 123), ". . .", fontsize=10)
    boxes = [{"index": 0, "class": "table", "bbox": (70, 80, 300, 126), "pos": (0, len(table))}]
    assert pdf2md.fence_code(page, {"text": table, "page_boxes": boxes})[0].startswith("```\n*KEYWORD_OF_MINE\n")
    # A word in a proportional font: a table like any other.
    doc, page = listing_page()
    page.insert_text((72, 123), "Total", fontsize=10)
    assert pdf2md.fence_code(page, {"text": table, "page_boxes": boxes})[0] == table
    # A curve drawn among monospaced labels is a figure, and stays one.
    doc, page = listing_page()
    page.draw_bezier((80, 85), (120, 60), (160, 130), (200, 100))
    boxes = [{"index": 0, "class": "picture", "bbox": (70, 80, 300, 115), "pos": (0, len(picture))}]
    assert pdf2md.fence_code(page, {"text": picture, "page_boxes": boxes})[0] == picture
    # A frame around the listing is no figure.
    doc, page = listing_page()
    page.draw_rect((71, 81, 299, 114))
    assert pdf2md.fence_code(page, {"text": picture, "page_boxes": boxes})[0] == code


def test_a_line_of_a_listing_taken_for_a_heading_is_code_against_a_code_block_only():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "***opening", fontname="cour", fontsize=10)
    page.insert_text((72, 102), " *value 1.0", fontname="cour", fontsize=10)
    page.insert_text((72, 114), "***closing", fontname="cour", fontsize=10)
    page.insert_text((72, 200), "***command", fontname="cour", fontsize=10)
    parts = ["### `***opening` \n\n", "```\n *value 1.0\n```\n\n", "### `***closing` \n\n", "### `***command` \n\n"]
    rects = [(70, 80, 300, 92), (70, 93, 300, 104), (70, 105, 300, 116), (70, 190, 300, 202)]
    boxes, at = [], 0
    for index, (part, rect) in enumerate(zip(parts, rects)):
        boxes.append({"index": index, "class": "text" if index == 1 else "section-header", "bbox": rect,
                      "pos": (at, at + len(part))})
        at += len(part)
    indexes = []
    fenced, moved = pdf2md.fence_code(page, {"text": "".join(parts), "page_boxes": boxes}, indexes)
    assert pdf2md.join_code_blocks(fenced) == "```\n***opening\n *value 1.0\n***closing\n```\n\n### `***command` \n\n"
    assert sorted(indexes) == [0, 2] and moved[3]["class"] == "section-header"


def test_two_boxes_of_a_listing_are_not_joined_as_a_sentence():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "*DEFINE_SOMETHING", fontname="cour", fontsize=10)
    page.insert_text((72, 102), "value(a,b)=a+b", fontname="cour", fontsize=10)
    first, second = "```\n*DEFINE_SOMETHING\n```\n\n", "```\nvalue(a,b)=a+b\n```\n\n"
    boxes = [{"index": 0, "class": "text", "bbox": (70, 80, 300, 92), "pos": (0, len(first))},
             {"index": 1, "class": "text", "bbox": (70, 93, 300, 105), "pos": (len(first), len(first + second))}]
    joined, _ = pdf2md.join_paragraphs(page, first + second, boxes)
    assert joined == first + second
    assert pdf2md.join_code_blocks(joined) == "```\n*DEFINE_SOMETHING\nvalue(a,b)=a+b\n```\n\n"


def test_a_sentence_is_not_joined_to_the_listing_below_it(tmp_path):
    # Joined, the fence no longer opened its line: the code read as text, and the text after it as code.
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "The rotor on its two bearings is then described by the command", fontsize=10)
    for i, line in enumerate(("rotor overhung", "  blades 64", "  length 0.35")):
        page.insert_text((72, 106 + 12 * i), line, fontname="cour", fontsize=10)
    page.insert_text((72, 170), "The units are those of the mesh, and nothing checks them.", fontsize=10)
    head, tail = "The rotor is described by the command\n\n", "```\nrotor overhung\n```\n\n"
    boxes = [{"index": 0, "class": "text", "bbox": (70, 80, 400, 93), "pos": (0, len(head))},
             {"index": 1, "class": "text", "bbox": (70, 97, 300, 133), "pos": (len(head), len(head + tail))}]
    assert pdf2md.join_paragraphs(page, head + tail, boxes)[0] == head + tail
    pdf = tmp_path / "law.pdf"
    doc.save(pdf)
    pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    note = read(tmp_path / "out")["0 - law.md"]
    assert "\n```\nrotor overhung\n  blades 64\n  length 0.35\n```\n" in note


def test_code_blocks_that_only_blank_lines_separate_are_joined():
    assert pdf2md.join_code_blocks("```\na\n```\n\n```\nb\n```\n") == "```\na\nb\n```\n"
    # A block with a language, or text between, keeps them apart.
    assert pdf2md.join_code_blocks("```\na\n```\n\n```c\nb\n```") == "```\na\n```\n\n```c\nb\n```"
    assert pdf2md.join_code_blocks("```\na\n```\nx\n```\nb\n```") == "```\na\n```\nx\n```\nb\n```"
    assert pdf2md.join_code_blocks("```\na\n```\n\n") == "```\na\n```\n\n"


# --- fonts without Unicode ---------------------------------------------------------

NUMBERED = {code: f"C{code}" for code in range(33, 256)}  # the glyphs of a 3B2 font: "C65" for "A"


def silence(doc, font, name, glyphs):
    """Has a font of the PDF keep its characters to itself, as some typesetters do: called `name`, its
    glyphs named by `glyphs`, {code: name}, and no table to tell what they stand for."""
    xref = next(entry[0] for entry in doc.get_page_fonts(0) if entry[4] == font)
    widths = " ".join(str(round(1000 * pymupdf.Font(font).glyph_advance(code))) for code in range(32, 256))
    differences = " ".join(f"{code}/{glyph}" for code, glyph in glyphs.items())
    for key, value in (("BaseFont", f"/ABCDEF+{name}"), ("FirstChar", "32"), ("LastChar", "255"),
                       ("Widths", f"[{widths}]"), ("Encoding", f"<</Type/Encoding/Differences[{differences}]>>")):
        doc.xref_set_key(xref, key, value)


def test_fonts_whose_pdf_gives_no_unicode_are_read_all_the_same(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox((72, 72, 500, 200), "the turbo\xc2 \xb1machine carries its blades on a disc whose stiffness sets "
                        "the first critical speed `of the whole machine'.", fontname="tiro", fontsize=11)
    page.insert_text((72, 230), "The thickness is", fontname="tiro", fontsize=11)
    page.insert_text((150, 230), "$", fontname="symb", fontsize=11)
    page.insert_text((160, 230), "0.5 inch at the rim of the disc.", fontname="tiro", fontsize=11)
    silence(doc, "tiro", "AdvTimes", NUMBERED)
    silence(doc, "symb", "WPMathA", {36: "dollar"})
    pdf = tmp_path / "disc.pdf"
    doc.save(pdf)
    before = pdf.read_bytes()
    report = pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    note = read(tmp_path / "out")["0 - disc.md"]
    # Codes 194 and 177: a mark that draws nothing, which MuPDF follows by a space, then the en dash.
    assert ("the turbo–machine carries its blades on a disc whose stiffness sets the first critical speed "
            "‘of the whole machine’.") in " ".join(note.split())
    assert "The thickness is ≥ 0.5 inch at the rim of the disc." in note
    assert not any("missing" in message for _, message in report.notes)
    assert pdf.read_bytes() == before


def test_a_glyph_nothing_is_known_of_is_not_guessed():
    doc = pymupdf.open()
    page = doc.new_page()
    lines = {"tiro": "a disc carries the rotor of a turbine", "tibo": "Vp", "helv": "abgdwp", "symb": "$%", "cour": "$% ab",
             "tiit": "rotor"}
    for i, (font, line) in enumerate(lines.items()):
        page.insert_text((72, 72 + 40 * i), line, fontname=font)
    silence(doc, "tiro", "AdvTimes", NUMBERED)
    silence(doc, "tibo", "AdvTimes-b", {86: "C86", 112: "C112"})  # two letters: its family tells it is text
    silence(doc, "helv", "AdvPi9", {ord(letter): f"C{ord(letter)}" for letter in "abgdwp"})  # α β γ δ ω π
    silence(doc, "symb", "WPMathA", {36: "dollar", 37: "percent"})
    silence(doc, "tiit", "Other", {code: f"C{code - 32}" for code in range(33, 256)})  # numbered as they come
    pdf2md.mend_fonts(doc)
    # Without flags, as the note is read: by default, MuPDF gives the bare code of an unknown character.
    assert doc[0].get_text(flags=0).split("\n")[:6] == [lines["tiro"], "Vp", "\ufffd" * 6, "≥\ufffd", "$% ab", "\ufffd" * 5]


def table_of(letters, digits=4):
    """The table of a font, ToUnicode, that tells its glyphs so: {code: characters}."""
    rows = "\n".join(f"<{code:0{digits}X}> <{told.encode('utf-16-be').hex().upper()}>" for code, told in letters.items())
    return (f"begincmap\n1 begincodespacerange\n<{'0' * digits}> <{'F' * digits}>\nendcodespacerange\n"
            f"{len(letters)} beginbfchar\n{rows}\nendbfchar\nendcmap").encode()


def told_by(table):
    """{code: characters} read back from the table of a font."""
    return {int(code, 16): bytes.fromhex(told.decode()).decode("utf-16-be")
            for code, told in re.findall(rb"<([0-9A-F]{4})> <([0-9A-F]+)>\n", table.split(b"beginbfchar")[1])}


def test_a_letter_word_gives_twice_is_read_once_and_a_wrong_one_by_its_place(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "The speed at which half of the plates are pierced is", fontname="tiro", fontsize=11)
    page.insert_text((72, 104), "written", fontname="tiro", fontsize=11)
    page.insert_text((112, 104), "vbl", fontname="tiit", fontsize=11)
    page.insert_text((140, 104), "here, and it depends on their thickness.", fontname="tiro", fontsize=11)
    page.insert_text((72, 118), "abcdek", fontname="tiit", fontsize=11)
    # What Acrobat makes of Word's "𝑣𝑏𝑙": each letter twice, the l told as the b its word starts with. Where the
    # table already tells the glyph otherwise, that letter is written in the page, beside its drawing.
    told = {ord(c): chr(0x1D44E + ord(c) - ord("a")) * 2 for c in "abcdekv"} | {ord("l"): "𝑏𝑏"}
    table = doc.get_new_xref()
    doc.update_object(table, "<<>>")
    doc.update_stream(table, table_of(told, digits=2))
    doc.xref_set_key(next(f[0] for f in doc.get_page_fonts(0) if f[4] == "tiit"), "ToUnicode", f"{table} 0 R")
    for xref in page.get_contents():
        drawn = doc.xref_stream(xref)
        doc.update_stream(xref, drawn.replace(
            b"[<61626364656b>]TJ", b"[<6162>]TJ /Span<</ActualText<FEFFD835DC4ED835DC4E>>> BDC [<63>]TJ EMC [<64656b>]TJ"))
    pdf = tmp_path / "plates.pdf"
    doc.save(pdf)
    before = pdf.read_bytes()
    raw, mended = pymupdf.open(pdf), pymupdf.open(pdf)
    assert {"𝑣𝑣𝑏𝑏𝑏𝑏", "𝑎𝑎𝑏𝑏𝑎𝑎𝑑𝑑𝑒𝑒𝑘𝑘"} <= {word[4] for word in raw[0].get_text("words")}  # as MuPDF reads them
    pdf2md.mend_fonts(mended)
    assert {"𝑣𝑏𝑙", "𝑎𝑏𝑐𝑑𝑒𝑘"} <= {word[4] for word in mended[0].get_text("words")}
    assert mended[0].get_pixmap().samples == raw[0].get_pixmap().samples
    report = pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    note = " ".join(read(tmp_path / "out")["0 - plates.md"].split())
    assert "is written _vbl_ here, and it depends on their thickness. _abcdek_" in note
    assert not any("missing" in message for _, message in report.notes)
    assert "Letters of formulas the PDF gives as others, read by their place in the font: l" in report.lines()
    assert pdf.read_bytes() == before


def test_only_the_place_of_a_glyph_among_letters_in_order_tells_its_letter():
    def mended(letters):
        return told_by(pdf2md.letters_once(table_of(letters))[0])

    italic = {0x700 + i: chr(0x1D434 + i) * 2 for i in (0, 2, 3, 11, 19, 21)}  # A C D L T V
    small = {0x71A + i: chr(0x1D44E + i) * 2 for i in (1, 4, 6, 8, 12, 21)}  # b e g i m v
    once = {code: letter[0] for code, letter in (italic | small).items()}
    assert mended(italic | small) == once
    # Told as the first letter of their word: "VM", "bl", "th".
    wrong = {0x70C: "𝑉𝑉", 0x725: "𝑏𝑏", 0x721: "𝑇𝑇"}
    assert mended(italic | small | wrong) == once | {0x70C: "𝑀", 0x725: "𝑙", 0x721: "ℎ"}
    assert pdf2md.letters_once(table_of(italic | small | wrong))[1] == ["𝑀", "𝑙", "ℎ"]
    # The only glyph told so: nothing says it is told wrong.
    assert mended(italic | {0x70C: "𝜎𝜎"})[0x70C] == "𝜎"
    # A drawing of the same letter in another size stands with its own, away from these.
    assert mended(italic | small | {0xB00: "𝑉𝑉", 0xB40: "𝜎𝜎"}) == once | {0xB00: "𝑉", 0xB40: "𝜎"}
    # Past the last letter in order: one of the same alphabet as the one told, which has its glyph among them.
    assert mended(italic | {0x717: "𝐿𝐿"})[0x717] == "𝑋"
    assert mended(italic | {0x717: "𝑀𝑀", 0xB00: "𝑀𝑀"})[0x717] == "𝑀"
    assert mended(italic | {0x71B: "𝐿𝐿"})[0x71B] == "𝐿"
    # Three letters in order may be so by chance, four are not.
    few = {code: italic[code] for code in (0x700, 0x702, 0x715)}
    assert mended(few | {0x70C: "𝑉𝑉"})[0x70C] == "𝑉" and mended(few | {0x703: "𝐷𝐷", 0x70C: "𝑉𝑉"})[0x70C] == "𝑀"
    # These fonts have no final sigma: the glyph after the rho is a sigma, whatever is told of the tau.
    greek = {0x7DA + i: chr(0x1D6FC + i) * 2 for i in (1, 4, 10, 11, 16)}  # β ε λ μ ρ
    assert mended(greek | {0x7EB: "𝜎𝜎", 0x7EC: "𝜎𝜎"})[0x7EB] == "𝜎"


def test_a_table_that_tells_no_letter_twice_is_left_as_it_is():
    # "ff" is a ligature, and nothing says a letter out of order is wrong where none is told twice.
    letters = {0x700 + i: chr(0x1D434 + i) for i in (0, 2, 3, 11, 19, 21)}
    for table in (table_of(letters | {0x70C: "𝑉", 0x050: "ff", 0x051: "ffi"}), b"", b"no table"):
        assert pdf2md.letters_once(table) == (table, [])
    # Told by a range or a list, a letter is told once, and no more is known of it.
    table = table_of({0x700: "𝐴𝐴"}).replace(b"endcmap", b"1 beginbfrange\n<0702> <0702> <D835DC49D835DC49>\n"
                                            b"<0703> <0704> [<D835DC37D835DC37> <0041>]\nendbfrange\nendcmap")
    assert pdf2md.letters_once(table)[0] == table.replace(b"D835DC34D835DC34", b"D835DC34").replace(
        b"D835DC49D835DC49", b"D835DC49").replace(b"D835DC37D835DC37", b"D835DC37")


def test_signs_a_pdf_tells_as_spaces_are_read_in_the_font_itself(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    font = pymupdf.Font("tiro")
    embedded = page.insert_font(fontname="M", fontbuffer=font.buffer)
    page.insert_text((72, 90), "The disc is cut in steps of", fontname="tiro", fontsize=11)
    page.insert_text((200, 90), "0.015 or 0.012", fontname="M", fontsize=11)
    page.insert_text((280, 90), "of its radius, near the bore first.", fontname="tiro", fontsize=11)
    # What Word tells of some of the digits it draws: a list of spaces. Both numbers read "0.01".
    assert [font.has_glyph(ord(digit)) for digit in "0125"] == [0x11, 0x12, 0x13, 0x16]
    table = int(doc.xref_get_key(embedded, "ToUnicode")[1].split()[0])
    doc.update_stream(table, doc.xref_stream(table).replace(
        b"endcmap", b"1 beginbfrange\n<0013> <0016> [<0020> <0020> <0020> <0020>]\nendbfrange\nendcmap"))
    pdf = tmp_path / "disc.pdf"
    doc.save(pdf)
    before = pdf.read_bytes()
    raw, mended = pymupdf.open(pdf), pymupdf.open(pdf)
    assert [word[4] for word in raw[0].get_text("words") if word[4].startswith("0")] == ["0.01", "0.01"]
    assert pdf2md.mend_fonts(mended) == []  # the font tells them: none is guessed from its place
    assert [word[4] for word in mended[0].get_text("words") if word[4].startswith("0")] == ["0.015", "0.012"]
    assert mended[0].get_pixmap().samples == raw[0].get_pixmap().samples
    report = pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    assert "in steps of 0.015 or 0.012 of its radius" in " ".join(read(tmp_path / "out")["0 - disc.md"].split())
    assert not any("missing" in message for _, message in report.notes)
    assert pdf.read_bytes() == before


def test_a_sign_told_as_a_space_stays_one_unless_its_font_or_its_place_tells_it(monkeypatch):
    def read_again(told, program=b""):
        table, placed = pdf2md.spaces_read(table_of(told), program)
        return pdf2md.characters_told(table), placed

    font = pymupdf.Font("tiro")
    glyph = {c: font.has_glyph(ord(c)) for c in "0123456789 "}
    right = {code: c for c, code in glyph.items()}
    lost = right | {glyph["2"]: " ", glyph["5"]: "\xa0"}
    assert read_again(lost, font.buffer) == (right, [])
    assert pdf2md.spaces_read(table_of(right), font.buffer) == (table_of(right), [])  # its space is one
    assert pdf2md.characters_told(pdf2md.spaces_read(table_of(lost).replace(b"endcmap", b""), font.buffer)[0]) == right
    # A font that cannot be read, or that is not embedded: PyMuPDF would open one of its own, its digits where most
    # fonts have them.
    usual = {3: " ", 21: " "} | {19 + i: str(i) for i in range(10) if i != 2}
    assert read_again(lost, b"no font") == (lost, []) and read_again(usual) == (usual, [])
    # The codes are not the glyphs of the font: its table says nothing of them. Nor is it known by two signs.
    moved = {code + 1: c for code, c in lost.items()}
    assert read_again(moved, font.buffer) == (moved, [])
    few = {glyph["5"]: " ", glyph["6"]: "6", glyph["9"]: "9"}
    assert read_again(few, font.buffer) == (few, [])
    other = lost | {font.has_glyph(ord(c)): c.upper() for c in "abcdefghijkl"}
    assert read_again(other, font.buffer) == (other, [])
    # Most of its signs may be told as spaces: four of the others tell that the table is the right one.
    assert read_again(right | {glyph[c]: " " for c in "456789"}, font.buffer) == (right, [])

    class Twofold:
        """A font with two characters for a glyph, and one with a private code."""
        def __init__(self, fontbuffer):
            pass

        def valid_codepoints(self):
            return [0x2D, 0x30, 0x31, 0x32, 0x33, 0xAD, 0xE000]

        def has_glyph(self, point):
            return {0xAD: 0x2D}.get(point, point & 0xFFF)

    monkeypatch.setattr(pymupdf, "Font", Twofold)
    digits = {0x30 + i: str(i) for i in range(4)}
    assert read_again(digits | {0x2D: " ", 0: " "}, b"font") == (digits | {0x2D: "-", 0: " "}, [])


def test_a_letter_told_as_a_space_is_read_by_its_place_among_letters_in_order(monkeypatch):
    def read_again(told):
        table, placed = pdf2md.spaces_read(table_of(told), b"")
        return pdf2md.characters_told(table), placed

    italic = {0x700 + i: chr(0x1D44E + i) for i in (0, 1, 2, 4, 10, 14)} | {0x900: "𝑎𝑏"}  # a b c e k o
    blank = {0x003: " ", 0x703: " ", 0x707: " ", 0x70F: " "}
    assert read_again(italic | blank) == (italic | blank | {0x703: "𝑑", 0x707: "ℎ"}, ["𝑑", "ℎ"])
    # Between two alphabets, each side tells another letter.
    greek = {0x712 + i: chr(0x1D6FC + i) for i in (0, 1, 2, 3, 16, 18)}  # α β γ δ ρ σ
    assert read_again(italic | greek | {0x710: " "}) == (italic | greek | {0x710: " "}, [])
    # These fonts have no final sigma: what stands between the rho and the sigma is not known. Nor is it where Unicode
    # leaves a hole, its ℬ being elsewhere.
    assert read_again(greek | {0x723: " "}) == (greek | {0x723: " "}, [])
    script = {0x700 + i: chr(0x1D49C + i) for i in (0, 2, 3, 6)}
    assert read_again(script | {0x701: " "}) == (script | {0x701: " "}, [])
    # The glyphs of a text may be numbered as they come: "AB DEF" would give a C.
    plain = {1 + i: c for i, c in enumerate("AB DEFGH")}
    assert read_again(plain) == (plain, [])

    # In a document, where the font tells nothing itself: the letters read so are given, for the report.
    doc = pymupdf.open()
    page, font = doc.new_page(), pymupdf.Font("tiit")
    embedded = page.insert_font(fontname="M", fontbuffer=font.buffer)
    page.insert_text((72, 90), "abcdefg", fontname="M")
    told = {font.has_glyph(ord(c)): " " if c == "d" else chr(0x1D44E + ord(c) - ord("a")) for c in "abcdefg"}
    doc.update_stream(int(doc.xref_get_key(embedded, "ToUnicode")[1].split()[0]), table_of(told))
    monkeypatch.setattr(pdf2md, "own_characters", lambda program, told: {})
    mended = pymupdf.open(stream=doc.tobytes())
    assert pdf2md.mend_fonts(mended) == ["𝑑"] and mended[0].get_text("words")[0][4] == "𝑎𝑏𝑐𝑑𝑒𝑓𝑔"


def test_the_table_of_a_font_is_read_with_its_runs_and_its_lists():
    table = (b"beginbfchar\n<0003> <0020>\n<01> <D835DC4E>\nendbfchar\nbeginbfrange\n<0372> <0373> <0030>\n"
             b"<0374><0376>[<0020> <0066 0069>\n<00660069>]\n<0500> <0501> <D835DC4E>\nendbfrange")
    assert pdf2md.characters_told(table) == {
        3: " ", 1: "𝑎", 0x372: "0", 0x373: "1", 0x374: " ", 0x375: "fi", 0x500: "𝑎", 0x501: "𝑏"}
    # What a broken table tells is left out, or read as far as it goes.
    assert pdf2md.characters_told(b"beginbfchar <0003> <zz> <0004> <004> <0005> <0041> endbfchar") == {4: "@", 5: "A"}
    assert pdf2md.characters_told(b"no table") == {}
    assert len(pdf2md.characters_told(b"beginbfrange <00000000> <FFFFFFFF> <0000> endbfrange")) == 0x10000
    assert pdf2md.characters_told(b"beginbfrange <0001> <0002> <DBFFDFFF> endbfrange") == {1: "\U0010FFFF", 2: "\U0010FFFF"}


def test_fonts_that_cannot_be_listed_do_not_stop_the_conversion(tmp_path, monkeypatch):
    def stumble(doc, number, full=False):
        raise ValueError("'utf-8' codec can't encode character")

    make_pdf(tmp_path / "manual.pdf")
    monkeypatch.setattr(pymupdf.Document, "get_page_fonts", stumble)
    said = []
    report = pdf2md.convert(tmp_path / "manual.pdf", tmp_path / "out", pages="1", log=said.append)
    assert report.code == 0 and any(line.startswith("Fonts left as the PDF gives them") for line in said)


def test_a_page_whose_text_cannot_be_read_is_treated_as_a_scan(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), "The first page is set in a font that says its characters.", fontsize=11)
    page = doc.new_page()
    page.insert_textbox((72, 90, 500, 200), "the rotor of a turbine carries its blades on a disc whose stiffness sets "
                        "the first critical speed of the whole machine", fontname="tiro", fontsize=11)
    xref = next(entry[0] for entry in doc.get_page_fonts(1) if entry[4] == "tiro")
    silent = " ".join(f"{code}/x{code}" for code in range(33, 127))  # names no reader knows, no Unicode
    doc.xref_set_key(xref, "Encoding", f"<</Type/Encoding/Differences[{silent}]>>")
    pdf = tmp_path / "rotor.pdf"
    doc.save(pdf)
    report = pdf2md.convert(pdf, tmp_path / "alone", ocr=None, log=lambda message: None)
    note = read(tmp_path / "alone")["0 - rotor.md"]
    assert (report.unread, report.code) == ([2], 2)
    assert "*Page 2: its fonts give no readable text, not converted.*" in note and "\ufffd" not in note
    report = pdf2md.convert(pdf, tmp_path / "read", ocr=lambda model, png: ("The rotor of a turbine.", False),
                            log=lambda message: None)
    assert report.by_model == [(2, "qwen3.6:35b", "page without readable text")] and report.code == 0
    assert "The rotor of a turbine." in read(tmp_path / "read")["0 - rotor.md"]


def test_a_sign_nothing_tells_is_not_written_as_its_code():
    # Rewritten from the words of the PDF, a table or a line beside a formula would show "0.5 6 0.1" for "0.5 ± 0.1".
    doc = pymupdf.open()
    page = doc.new_page()
    for x in (72, 172, 272):
        page.draw_line((x, 100), (x, 140))
    for y in (100, 120, 140):
        page.draw_line((72, y), (272, y))
    for x, y, cell in ((80, 114, "Radius"), (180, 114, "Width"), (80, 134, "0.5"), (110, 134, "0.1"), (180, 134, "2.0")):
        page.insert_text((x, y), cell, fontname="tiro", fontsize=11)
    page.insert_text((98, 134), "6", fontname="symb", fontsize=11)
    page.insert_text((72, 200), "where the radius is known to 0.1", fontname="tiro", fontsize=11)
    page.insert_text((240, 200), "6", fontname="symb", fontsize=11)
    for x, y, line in ((72, 230, "R = a + b"), (72, 260, "so that we have"), (72, 290, "R = c + d"), (72, 330, "TOL"),
                       (180, 330, "Tolerance of the radius,"), (72, 350, "RO"), (180, 350, "Density")):
        page.insert_text((x, y), line, fontname="tiro", fontsize=11)
    for x, y in ((150, 260), (293, 330)):
        page.insert_text((x, y), "6", fontname="symb", fontsize=11)
    for x, piece, font in ((400, "(1.", "tiro"), (411.9, "6", "symb"), (417.4, ")", "tiro")):  # an equation number
        page.insert_text((x, 230), piece, fontname=font, fontsize=11)
    page.insert_text((72, 380), "x = a", fontname="cour", fontsize=11)
    page.insert_text((111.6, 380), "6", fontname="cobo", fontsize=11)
    silence(doc, "symb", "AdvPi9", {54: "C54"})
    silence(doc, "cobo", "AdvCourier", {54: "C54"})
    grid = pdf2md.drawn_cells(page, pymupdf.Rect(72, 100, 272, 140), page.get_drawings())
    assert "|0.5 \ufffd 0.1|2.0|" in pdf2md.grid_tables(grid)[0][2]
    parts = pdf2md.formula_parts(page, (70, 185, 300, 235), (60, 180, 310, 240))
    assert parts[0] == ("text", "where the radius is known to 0.1 \ufffd")
    parts = pdf2md.given_parts(page, (70, 218, 300, 295), (60, 215, 310, 300), [(70, 248, 300, 264)])
    assert parts[1] == ("given", "so that we have \ufffd")
    assert "|TOL|Tolerance of the radius, \ufffd|" in pdf2md.list_table(page, pymupdf.Rect(60, 318, 400, 355))
    assert [word[4] for word in pdf2md.zone_words(page, (70, 248, 300, 264))] == ["so", "that", "we", "have", "\ufffd"]
    assert pdf2md.pdf_tags(page, [(60, 215, 450, 240)]) == []
    assert pdf2md.monospaced_lines(page, (70, 368, 300, 384)) == ["x = a \ufffd"]


@pytest.mark.parametrize("line, unread", [("fig. one", []), ("the only line of its page, above the figure", [1])])
def test_unreadable_text_taken_back_does_not_pass_for_another(tmp_path, line, unread):
    # The layout discards the line, and MuPDF gives by default the bare codes of its characters. A few
    # of them do not cost the page its figure.
    doc = pymupdf.open()
    page = doc.new_page()
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), False)
    picture.set_rect(picture.irect, (200, 60, 60))
    page.insert_image(pymupdf.Rect(100, 150, 400, 330), pixmap=picture)
    page.insert_text((100, 60), line, fontname="tiro", fontsize=11)
    silence(doc, "tiro", "Other", {code: f"x{code}" for code in range(33, 127)})
    for _ in range(3):  # three pages end with an empty line: a line without letters is not the same one again
        doc.new_page()
    doc.save(tmp_path / "figure.pdf")
    report = pdf2md.convert(tmp_path / "figure.pdf", tmp_path / "out", ocr=None, log=lambda message: None)
    note = read(tmp_path / "out")["0 - figure.md"]
    assert report.unread == unread and line not in note
    assert (note.count("\ufffd"), report.images) == ((0, 0) if unread else (len("fig.one"), 1))


def test_unreadable_text_the_layout_kept_is_not_taken_back(tmp_path):
    # It holds no word, as the text of a page the layout emptied, and it came out twice.
    doc = pymupdf.open()
    page = doc.new_page()
    for y, line in ((150, "• one"), (170, "• two"), (190, "• six")):
        page.insert_text((72, y), line, fontname="tiro", fontsize=11)
    silence(doc, "tiro", "Other", {code: f"x{code}" for code in range(33, 127)})
    doc.save(tmp_path / "list.pdf")
    report = pdf2md.convert(tmp_path / "list.pdf", tmp_path / "out", ocr=None, log=lambda message: None)
    assert read(tmp_path / "out")["0 - list.md"].count("\ufffd") == len("onetwosix")
    assert not any("taken back" in note for _, note in report.notes)


def test_the_unreadable_text_of_a_picture_does_not_count():
    # LS-DYNA manual, Vol. II, p. 256: a flow chart whose labels give no Unicode, shown as it is drawn.
    labels = "<!-- Start of picture text -->\n" + "\ufffd" * 300 + "<br>\n<!-- End of picture text -->\n"
    page = "![](images/chart-p0256-01.png)\n\n" + labels + "\nFigure M2-2. Flow chart \ufffd \uf8f1\n"
    assert pdf2md.unreadable(page) == (2, len("FigureM2-2.Flowchart??"))


# --- what a Markdown reader shows of a note -----------------------------------------


@pytest.mark.parametrize("text, closed", [
    ("Listing:\n```\nx = 1", "```"),                        # an answer cut before the end of its code
    ("````python\nx = 1\n```", "````"),                     # three marks do not close four
    ("```\nx = 1\n```python\ny = 2", "```"),                # a mark followed by a word closes nothing
    ("$$\nE = mc^2", "$$"),
    ("```\ncost: $$\n```\n$$\nE = mc^2", "$$"),              # the dollars of a listing do not pair with a formula
    ("```\nx = 1\n```\n$$E = mc^2$$", ""),
    ("```\nx = 1\n```python\ny = 2\n```\nText.", ""),
    ("```x = 1``` is a line of code.", ""),
    ("1. Do this:\n   ```\n   x = 1\n   ```\n- ```\n  y = 2\n  ```\nText.", ""),
    (r"A price of \$\$ and a formula, $$E = mc^2$$", ""),
])
def test_a_block_left_open_is_closed_with_its_page(text, closed):
    assert pdf2md.displayable(text) == ((f"{text}\n{closed}", ["open"]) if closed else (text, []))


@pytest.mark.parametrize("table, shown, found", [
    # As in the LS-DYNA manual, Vol. II, p. 220: the bars are the text's, and a reader drops the cells beyond the header.
    ("|NAME|USE|\n|---|---|\n||below 0: |LAW|gives a table|",
     "|NAME|USE|\n|---|---|\n||below 0: \\|LAW\\|gives a table|", ["row"]),
    # MMPDS-08, p. 534: a head written again on two rows, and the rule under the last.
    ("|Minimum|Data|\n|Size|Lots|\n|---|---|\n|20|10|", "|Minimum|Data|\n|---|---|\n|Size|Lots|\n|20|10|", []),
    ("|Title|\n|Size|Lots|\n|---|---|\n|20|10|", "|Title||\n|---|---|\n|Size|Lots|\n|20|10|", []),
    ("|a|b|\n|:---|---:|\n|1|\n|1|2|", "|a|b|\n|:---|---:|\n|1|\n|1|2|", []),
    ("|x| < 1 and |y| < 2\n|z| < 3", "|x| < 1 and |y| < 2\n|z| < 3", []),
    ("```\n|a|\n|---|\n|1|2|\n```", "```\n|a|\n|---|\n|1|2|\n```", []),
])
def test_a_table_is_shown_with_all_its_cells(table, shown, found):
    assert pdf2md.displayable(f"Above.\n\n{table}\n\nBelow.") == (f"Above.\n\n{shown}\n\nBelow.", found)


def test_what_no_word_check_sees_is_in_the_report(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 90), "The first page shows signs its font keeps to itself:", fontname="tiro", fontsize=11)
    page.insert_text((330, 90), "$" * 24, fontname="symb", fontsize=11)
    page.insert_textbox((72, 130, 500, 300), "The paragraph that follows makes a page of it, and not a line the layout "
                        "takes for a running header.", fontname="tiro", fontsize=11)
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False))
    doc.new_page().insert_text((72, 90), "The third page follows the listing.", fontsize=11)
    silence(doc, "symb", "AdvPi9", {36: "C36"})
    doc.save(tmp_path / "signs.pdf")
    report = pdf2md.convert(tmp_path / "signs.pdf", tmp_path / "out", log=lambda message: None,
                            ocr=lambda model, png: ("A listing:\n```\nx = 1", False))
    note = read(tmp_path / "out")["0 - signs.md"]
    assert note.index("x = 1\n```\n") < note.index("<!-- p. 3 -->")
    assert report.structure == [(1, "signs"), (2, "open")]
    assert ["Code blocks or formulas left open, closed at the end of their page: 1 on p. 2",
            'Pages with unreadable characters ("\ufffd" or a private code): 1 on p. 1'] == report.lines()[-3:-1]


def test_the_tables_of_a_page_a_model_read_whole_are_not_those_of_the_direct_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf2md, "drawn_structure", lambda page, boxes, tables: ["cells"])
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), "A page whose drawn table came out wrong.", fontsize=11)
    doc.save(tmp_path / "table.pdf")
    for ocr, structure in ((None, [(1, "cells")]),
                           (lambda model, png: ("A page whose drawn table came out wrong.", False), [])):
        report = pdf2md.convert(tmp_path / "table.pdf", tmp_path / "out", ocr_pages="1", ocr=ocr, overwrite=True,
                                log=lambda message: None)
        assert report.structure == structure


# --- margins, equation numbers, report ---------------------------------------------


def margin_page(lines):
    """A page whose lines are set from y = 90 down, 16 points apart; returns the page and each line's box."""
    doc = pymupdf.open()
    page = doc.new_page()
    boxes = []
    for i, line in enumerate(lines):
        page.insert_text((72, 90 + 16 * i), line, fontsize=11)
        boxes.append((60, 78 + 16 * i, 560, 94 + 16 * i))
    return doc, page, boxes


def test_a_caption_the_layout_took_for_a_footer_is_kept():
    header, number, caption = "Rotating Machinery Vibration", "6", "FIGURE 1.3 Initial growth of instability."
    section, body = "Self-Excited Vibrations", "Body text that names Self-Excited Vibrations."
    doc, page, boxes = margin_page([header, number, section, caption])
    layout = [{"class": "page-header", "bbox": boxes[0]}, {"class": "page-header", "bbox": boxes[1]},
              {"class": "page-header", "bbox": boxes[2]}, {"class": "text", "bbox": boxes[2]},
              {"class": "page-footer", "bbox": boxes[3]}]
    # The running title recurs on other pages; the section's name is in the page's text.
    repeated = {pdf2md.line_key(header)}
    assert pdf2md.margin_text(page, layout, repeated, body) == ("", caption)
    # A running header naming a bookmark's section is let go, even when it does not recur.
    other = "Example of a 3D Open Enclosure"
    doc, page, boxes = margin_page([other])
    layout = [{"class": "page-header", "bbox": boxes[0]}]
    titles = {pdf2md.line_key("5.9. Example of a 3D Open Enclosure")}
    assert pdf2md.margin_text(page, layout, set(), "", titles) == ("", "")
    assert pdf2md.margin_text(page, layout, set(), "") == (other, "")


def test_a_lone_equation_number_becomes_the_tag_of_its_formula():
    text = "Before:\n\n$$a = b \\\\ c = d$$\n\n$$(1. 1 5)$$\n\nAfter, as Equations 1.15 say."
    assert pdf2md.attach_lone_tags(text) == "Before:\n\n$$a = b \\\\ c = d \\tag{1.15}$$\n\nAfter, as Equations 1.15 say."
    # A formula that already has its number keeps it; a number in a sentence stays.
    tagged = "$$x \\tag{2}$$\n\n$$(3)$$"
    assert pdf2md.attach_lone_tags(tagged) == tagged
    assert pdf2md.attach_lone_tags("See (1.2).\n\n$$(1.2)$$") == "See (1.2).\n\n$$(1.2)$$"


def test_equation_numbers_a_whole_page_reading_lost_come_back():
    text = "Text.\n\n$$v_1 = a$$\n$$V = b$$\n\nAs in Equations 1.21:\n\n$$M x = 0$$\n\nEnd."
    restored, lost = pdf2md.restore_tags(text, ["1.20", "1.21"])
    assert lost == []
    assert "$$V = b \\tag{1.20}$$" in restored and "$$M x = 0 \\tag{1.21}$$" in restored
    assert "$$v_1 = a$$" in restored
    # Kept as read when it holds them, in either form.
    assert pdf2md.restore_tags("$$a \\tag{1.20}$$ and $$b$$ (1.21)", ["1.20"]) == (
        "$$a \\tag{1.20}$$ and $$b$$ (1.21)", [])
    # Three formulas, two numbers: nothing says which goes where, the loss is reported.
    three = "$$a$$\n\nx\n\n$$b$$\n\ny\n\n$$c$$"
    assert pdf2md.restore_tags(three, ["1.20", "1.21"]) == (three, ["1.20", "1.21"])


def test_pdf_tags_are_the_numbers_printed_in_formula_zones():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "x = y + z          (1.20)", fontsize=11)
    page.insert_text((72, 200), "As said in (1.21), the text goes on.", fontsize=11)
    assert pdf2md.pdf_tags(page, [(60, 85, 560, 110)]) == ["1.20"]


def test_a_struck_radical_sign_is_a_radical_sign():
    assert pdf2md.STRUCK_ROOT_RE.sub("√", "ωn = ~~\ufffd~~ k/m and c = 2 ~~√~~ km") == "ωn = √ k/m and c = 2 √ km"
    assert pdf2md.STRUCK_ROOT_RE.sub("√", "~~withdrawn~~") == "~~withdrawn~~"


def test_the_report_names_the_pages_a_whole_reading_may_mend():
    report = pdf2md.Report(pathlib.Path("x"), reread=[33, 54, 55])
    assert report.lines()[-1] == ("Pages that lose 3 PDF words of three letters or more, for a model to read "
                                  "whole: --ocr-pages 33,54-55")
    assert pdf2md.parse_pages("33,54-55", 100) == [33, 54, 55]


def test_a_production_code_is_not_the_title_of_the_entry_note():
    assert pdf2md.document_title("K10362_C013", "Adams") == "Adams"
    assert pdf2md.document_title("Microsoft Word - guide.docx", "guide") == "guide"
    assert pdf2md.document_title("thesis.dvi", "thesis") == "thesis"
    assert pdf2md.document_title("", "guide") == "guide"
    assert pdf2md.document_title("Rotating  Machinery Vibration", "x") == "Rotating Machinery Vibration"
    assert pdf2md.document_title("Introduction", "x") == "Introduction"


def test_a_cache_that_cannot_be_written_is_said_once(tmp_path):
    (tmp_path / "fichier").write_text("pas un dossier")
    said = []
    cached = pdf2md.Cached(lambda model, png: ("lu", False), tmp_path / "fichier", "hote", log=said.append)
    assert cached("m", b"une") == cached("m", b"autre") == ("lu", False)
    assert len(said) == 1 and "cannot be kept" in said[0] and "--cache" in said[0]


def glued_line(page, y, words, gap=1.2, fontsize=10, x=72):
    """Words set side by side without a space character, `gap` points apart, as TeX justifies a tight line."""
    font = pymupdf.Font("helv")
    for word in words.split():
        page.insert_text((x, y), word, fontsize=fontsize, fontname="helv")
        x += font.text_length(word, fontsize) + gap


def test_words_a_tight_justification_glued_are_cut_apart():
    doc = pymupdf.open()
    page = doc.new_page()
    glued_line(page, 100, "solvable only as a simultaneous pair.")
    glued_line(page, 120, "C H A P T E R", gap=1.5)  # letter spacing: no tight gap
    glued_line(page, 140, "linear damp-")
    assert pdf2md.glued_words(page) == {"solvableonlyasasimultaneouspair.": "solvable only as a simultaneous pair.",
                                        "lineardamp-": "linear damp-"}
    assert [w[4] for w in pdf2md.page_words(page)][0] == "solvable only as a simultaneous pair."
    glued = pdf2md.glued_words(page)
    # Through the emphasis the layout adds, and across the hyphen that ends a line.
    assert pdf2md.respace("is solvableonlyasa _simultaneous_ pair. A lineardamping", glued) == (
        "is solvable only as a _simultaneous_ pair. A linear damping")
    assert pdf2md.respace("insolvableonlyasasimultaneouspair.", glued) == "insolvable only as a simultaneous pair."
    # A formula takes characters out of the word ("only" here): what is left of it is spaced too.
    first = [char for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])
             for span in line["spans"] for char in span["chars"] if round(char["origin"][1]) == 100]
    pieces = pdf2md.glued_words(page, {pdf2md.char_key(char) for char in first[8:12]})
    assert pieces["asasimultaneouspair."] == "as a simultaneous pair." and "solvable" not in pieces


def test_a_glued_paragraph_converts_to_searchable_words(tmp_path):
    pdf = tmp_path / "tex.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    sentences = ["Coupling means that these two differential equations are not independent,",
                 "and thus are solvable only as a simultaneous pair. The stiffness and damping",
                 "coupling of the two motion equations clearly reflects the physical model."] * 3
    for i, sentence in enumerate(sentences):
        glued_line(page, 90 + 14 * i, sentence)
    doc.save(pdf)
    report = pdf2md.convert(pdf, tmp_path / "out", log=lambda message: None)
    text = " ".join(text_of(tmp_path / "out").split())
    assert "solvable only as a simultaneous pair. The stiffness and damping" in text
    assert not any("missing" in note for _, note in report.notes)


def test_a_glued_word_is_not_cut_in_the_link_of_an_image(tmp_path):
    # The name of the PDF is in that of its images, and may hold the word (Gayda 2002): the image was found no more.
    pdf = tmp_path / "Tests of a simultaneouspair (2).pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    pixmap = pymupdf.Pixmap(pymupdf.csGRAY, (0, 0, 200, 120), 0)
    pixmap.clear_with(90)
    page.insert_image((72, 120, 272, 240), pixmap=pixmap)
    page.insert_text((72, 280), "The two springs above are not independent, and the solution is that", fontsize=10)
    page.insert_text((72, 294), "of a", fontsize=10)
    glued_line(page, 294, "simultaneous pair", x=94)
    page.insert_text((180, 294), "of equations, as this page says in two lines.", fontsize=10)
    doc.save(pdf)
    pdf2md.convert(pdf, tmp_path / "out", log=lambda message: None)
    text = text_of(tmp_path / "out")
    assert "of a simultaneous pair of equations" in " ".join(text.split())
    linked = pdf2md.IMAGE_RE.findall(text)
    assert linked and all((tmp_path / "out" / "images" / name).is_file() for name in linked)


def test_a_number_is_cut_from_a_word_but_not_from_a_lone_letter():
    assert pdf2md.word_boundary("Figure", "2.16is") and pdf2md.word_boundary("2.16", "isone")
    assert pdf2md.word_boundary("pair.", "The") and pdf2md.word_boundary("(A),", "View")
    assert not pdf2md.word_boundary("4", "m2R2") and not pdf2md.word_boundary("c", "2")
    assert not pdf2md.word_boundary("x", "˙x")


def test_an_underscore_drawn_as_a_rule_joins_its_name_again():
    # LaTeX draws "\_" as a rule at the foot of the line; the text has a space there.
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "***behavior linear elastic", fontsize=12, fontname="cour")
    space = [w for w in page.get_text("words") if w[4] == "linear"][0][2]
    page.draw_line((space + 0.6, 101), (space + 6.6, 101), width=0.4)
    page.insert_text((72, 140), "a classical linear elastic behavior", fontsize=12, fontname="cour")
    assert pdf2md.drawn_underscores(page) == {("linear", "elastic")}
    pairs = {("linear", "elastic"), ("mechanical", "step"), ("step", "phase"), ("THERMAL", "STRAIN"), ("no", "J")}
    text = ("***behavior linear ~~e~~ lastic**\n\na classical linear elastic behavior\n\n"
            "`THERMAL` ~~`S`~~ `TRAIN ]`\n\n***behavior mechanical ~~s~~ tep ~~p~~ hase\n\n`no` ~~`J`~~ option")
    assert pdf2md.restore_underscores(text, pairs) == (
        "***behavior linear_elastic**\n\na classical linear elastic behavior\n\n"
        "`THERMAL_STRAIN ]`\n\n***behavior mechanical_step_phase\n\n`no` ~~`J`~~ option")


def test_a_heading_may_add_a_word_before_the_bookmark_title():
    lines = ["text before", "***behavior linear_elastic**", "**Description:**"]
    assert pdf2md.find_title(lines, "linear_elastic", 0) == (1, 2)
    assert pdf2md.find_title(["**The model umat and more**"], "umat", 0) is None
    assert pdf2md.find_title(["**Chapter 1 Introduction**"], "Introduction", 0) is None


def test_a_heading_run_into_its_paragraph_takes_its_bookmark_before_it():
    # MMPDS sets its headings at the start of their paragraph, in small capitals.
    paragraph = ("4.1.7 OBSOLETE ALLOYS, TEMPERS, AND PRODUCT FORMS – Table 4.1.7 includes a summary "
                 "of the magnesium alloys that have been removed from the Handbook.")
    lines = ["A paragraph of 4.1.6.", paragraph, "Table 4.1.7 Obsolete Alloys, Tempers, and Product Forms"]
    assert pdf2md.find_title(lines, "4.1.7 Obsolete Alloys, Tempers, and Product Forms", 0) == (1, 1)
    marked, missing = pdf2md.mark_headings("\n".join(lines), [(5, "4.1.7 Obsolete Alloys, Tempers, and Product Forms")])
    assert marked[:3] == ["A paragraph of 4.1.6.", 5, paragraph] and missing == []
    assert pdf2md.find_title(["5.1.3 MANUFACTURING CONSIDERATIONS —Comments relating"],
                             "5.1.3 Manufacturing Considerations", 0) == (0, 0)
    # A title quoted in running text, or followed by more words, is not a heading.
    assert pdf2md.find_title(["See 4.1.7 Obsolete Alloys – below."], "4.1.7 Obsolete Alloys", 0) is None
    assert pdf2md.find_title(["Joining Methods for thin sheet – none."], "Joining Methods", 0) is None


def test_a_value_the_columns_cut_in_two_is_whole_again():
    # MMPDS centres a value over an A and a B column; the direct reading cuts it at their boundary.
    table = "\n".join([
        "|Thickness, in … |0.016-|0.062|0.063-|0.249|",
        "|---|---|---|---|---|",
        "|Basis … |A|B|A|B|",
        "|L … |6|7|6|8|",
        "|E, 10<sup>3 </sup>ksi … ||6|.5||",
        "|Specification … |AMS|4377|||",
        "|Thickness, in … |0.0<br>0.0|15-<br>79|0.0<br>1|80-<br>2|"])
    words = collections.Counter("Thickness, in. 0.016-0.062 0.063-0.249 Basis A B A B L 6 7 6 8 E, 103 ksi 6.5 "
                                "Specification AMS 4377 Thickness, in. 0.015- 0.079 0.080- 0.187".split())
    assert pdf2md.join_cut_words(table, words).split("\n") == [
        "|Thickness, in … |0.016-0.062||0.063-0.249||",
        "|---|---|---|---|---|",
        "|Basis … |A|B|A|B|",
        "|L … |6|7|6|8|",
        "|E, 10<sup>3 </sup>ksi … ||6.5|||",
        "|Specification … |AMS|4377|||",
        "|Thickness, in … |0.015-<br>0.079||0.0<br>1|80-<br>2|"]


def test_a_greek_letter_that_names_a_quantity_does_not_send_a_table_to_a_model():
    for cell in ("|ω, lb/in.<sup>3 </sup> … |0.0639|", "|Physical Properties:<br>ω, lb|", "|ρ|Mass density|"):
        assert not pdf2md.MATH_GREEK_RE.search(cell), cell
    for cell in ("|υr= υ<br>υ0|", "|heat capacity (_ρCp_)|", "|small deformation **_ϵ_**–**_σ_**|", "|1 + ν|"):
        assert pdf2md.MATH_GREEK_RE.search(cell), cell


def test_invisible_text_over_a_picture_of_the_page_is_an_ocr_layer():
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    for image, mode, layer in ((True, 3, True), (True, 0, False), (False, 3, False)):
        doc = pymupdf.open()
        page = doc.new_page()
        if image:
            page.insert_image(page.rect, pixmap=picture)
        page.insert_text((72, 100), "Repeat this experiment with Fig. 27", fontsize=11, render_mode=mode)
        assert pdf2md.ocr_layer(page) is layer, (image, mode)


def test_a_reading_of_an_ocr_layer_is_judged_on_the_layer_s_longer_words():
    layer = ("Repeat this experiment with Fig. 27, clamp 7 2 and apply To to the shaft. The torque "
             "in the shaft is To sin cot and the angle of twist of the shaft is therefore larger.")
    expected = collections.Counter(pdf2md.all_words(layer))
    good = ("Repeat this experiment with Fig. 27, clamp $I_2$ and apply $T_0$ to the shaft. The torque "
            "in the shaft is $T_0 \\sin \\omega t$ and the angle of twist of the shaft is therefore larger.")
    short = "Repeat this experiment with Fig. 27, clamp $I_2$ and apply $T_0$ to the shaft."
    for answer, kept in ((good, True), (short, False)):
        doc = pymupdf.open()
        doc.new_page()
        # The direct reading of the layer ran words together: no reading could give them back.
        page = pdf2md.Page(1, "Repeat<sup>thisexperiment</sup> with Fig. 27, clamp<sup>7 2and</sup> apply …",
                           reason=pdf2md.OCR_LAYER, expected=expected, ocr_layer=True)
        assert pdf2md.garbled(page)
        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png: (answer, False), 150,
                                lambda message: None)
        assert (page.reader == "glm-ocr") is kept, page.notes
    # The same reading of a page whose text is the PDF's own loses its numbers: rejected.
    doc = pymupdf.open()
    doc.new_page()
    page = pdf2md.Page(1, layer, reason="reading requested", expected=expected)
    pdf2md.read_with_models(doc, [page], pdf2md.MODELS, lambda model, png: (good, False), 150, lambda message: None)
    assert page.reader == "pdf"


def test_a_running_head_the_reading_leaves_out_does_not_count_as_lost():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 60), "42 ONE DEGREE OF FREEDOM", fontsize=11)
    page.insert_text((72, 100), "Repeat this experiment with Fig. 27.", fontsize=11)
    page.insert_text((72, 120), "Then the shaft at the section A.", fontsize=11)
    missing = pdf2md.all_words("42 ONE DEGREE OF FREEDOM section")
    assert pdf2md.running_lines(page, missing) == collections.Counter(pdf2md.all_words("42 ONE DEGREE OF FREEDOM"))
    # A line the reading keeps in part is not a running head it left out.
    assert pdf2md.running_lines(page, ["degree", "freedom"]) == collections.Counter()


def test_a_number_written_beside_its_formula_is_not_added_again():
    text = "$$a = b$$ (1.20)\n\n$$c = d$$ (1.21)"
    assert pdf2md.restore_tags(text, ["1.20", "1.21"]) == (text, [])
    # Alone on the next line, it is beside its formula too; the other one is still put back.
    restored, lost = pdf2md.restore_tags("$$a = b$$\n\n(1.20)\n\nText.\n\n$$c = d$$", ["1.20", "1.21"])
    assert restored == "$$a = b$$\n\n(1.20)\n\nText.\n\n$$c = d \\tag{1.21}$$" and lost == []


def test_a_space_put_back_goes_beside_the_marks_of_the_layout():
    glued = {"pair.The": "pair. The", "2The": "2 The"}
    assert pdf2md.respace("pair._The_ next", glued) == "pair. _The_ next"
    assert pdf2md.respace("_a pair._The next", glued) == "_a pair._ The next"
    assert pdf2md.respace("pair.**The** next", glued) == "pair. **The** next"
    assert pdf2md.respace("pair.<sub>The</sub> next", glued) == "pair. <sub>The</sub> next"
    assert pdf2md.respace("x<sup>2</sup>The next", glued) == "x<sup>2</sup> The next"


# --- whole conversions of synthetic pages: the paths between the functions ----------

GREEK_FONT = pymupdf.Font("cjk")  # PyMuPDF's own font with Greek letters
RUN = ("the rotor of a turbine carries its blades on a disc whose stiffness sets the first critical speed "
       "of the whole machine and the margin the designer keeps above the running speed").split()


def put(page, point, text, size=10, mode=0):
    if "F0" not in [font[4] for font in page.get_fonts()]:
        page.insert_font(fontname="F0", fontbuffer=GREEK_FONT.buffer)
    page.insert_text(point, text, fontsize=size, fontname="F0", render_mode=mode)


def raised_run(page, top, mode=0):
    """A paragraph whose words go up three at a time, with no space character between them.

    The direct reading glues each raised run into one superscript, "<sup>thewholemachine</sup>",
    as it does with the OCR layer of Den Hartog, Mechanical Vibrations.
    """
    x, y = 72, top
    for i, word in enumerate(RUN):
        raised = i % 6 in (1, 2, 3)
        size = 8 if raised else 11
        put(page, (x, y - (3 if raised else 0)), word, size, mode)
        x += GREEK_FONT.text_length(word, fontsize=size) + 3.5
        if x > 480:
            x, y = 72, y + 16


def scan_page(doc):
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False))
    raised_run(page, 100, mode=3)  # invisible: an OCR layer


def test_a_conversion_reads_a_garbled_ocr_layer_whole(tmp_path):
    doc = pymupdf.open()
    scan_page(doc)  # 1: read whole, for its OCR layer
    scan_page(doc)  # 2: asked for: the request comes first
    raised_run(doc.new_page(), 100)  # 3: the PDF's own text, garbled: suggested for --ocr-pages
    scan_page(doc)  # 4: its reading loses words: rejected, and not suggested again
    pdf = tmp_path / "scan.pdf"
    doc.save(pdf)
    answers = iter([" ".join(RUN), " ".join(RUN), " ".join(RUN[:8])])
    report = pdf2md.convert(pdf, tmp_path / "out", ocr_pages="2", ocr=lambda model, png: (next(answers), False),
                            log=lambda message: None)
    assert report.by_model == [(1, "glm-ocr", pdf2md.OCR_LAYER), (2, "glm-ocr", "reading requested")]
    assert report.reread == [3]
    assert any(page == 4 and note.startswith("reading by glm-ocr rejected") for page, note in report.notes)
    assert "the rotor of a turbine carries its blades" in read(tmp_path / "out")["0 - scan.md"]


def test_a_conversion_keeps_a_caption_the_layout_took_for_a_footer(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 80, 520, 300), " ".join(RUN), fontsize=11)
    page.insert_image(pymupdf.Rect(150, 580, 450, 775),
                      pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False))
    # So low on the page, the layout takes the caption for a footer and leaves it out of the text.
    page.insert_text((150, 800), "Figure 3. Campbell diagram of the disc", fontsize=8)
    page.insert_text((290, 820), "12", fontsize=9)  # the folio
    pdf = tmp_path / "disc.pdf"
    doc.save(pdf)
    pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    note = read(tmp_path / "out")["0 - disc.md"]
    assert "Figure 3. Campbell diagram of the disc" in note
    assert "\n12\n" not in note


def test_a_conversion_sends_a_table_to_a_model_only_for_its_formulas(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    put(page, (72, 80), "Table 1. Properties of the alloy", 11)
    for r, row in enumerate([["Property", "Value"], ["Ftu, ksi", "39"], ["ω, lb/in.3", "0.0639"]]):
        for c, cell in enumerate(row):
            put(page, (76 + 150 * c, 103 + 18 * r), cell)
    for r in range(4):
        page.draw_line((72, 90 + 18 * r), (372, 90 + 18 * r))
    for x in (72, 222, 372):
        page.draw_line((x, 90), (x, 144))
    put(page, (72, 260), "Table 2. Law of the material", 11)
    for r, row in enumerate([["Name", "Law"], ["elastic", "σ = E ε"], ["plastic", "σ = K εⁿ"]]):
        for c, cell in enumerate(row):
            put(page, (76 + 150 * c, 283 + 18 * r), cell)
    for r in range(4):
        page.draw_line((72, 270 + 18 * r), (372, 270 + 18 * r))
    for x in (72, 222, 372):
        page.draw_line((x, 270), (x, 324))
    raised_run(page, 400)  # words the direct reading loses
    pdf = tmp_path / "alloy.pdf"
    doc.save(pdf)
    tables = []

    def ocr(model, png, kind=False):
        tables.append(kind)
        return "", False

    pdf2md.convert(pdf, tmp_path / "out", ocr=ocr, log=lambda message: None)
    # "ω" names a density: one table only, the law's, goes to the model.
    assert tables == [pdf2md.TABLE]

    def unreachable(model, png, kind=False):
        raise OSError("server unreachable")

    report = pdf2md.convert(pdf, tmp_path / "out2", ocr=unreachable, log=lambda message: None)
    # The model did not answer: the report says so, and does not suggest reading the page again.
    assert report.failed == [1] and report.reread == []


def test_a_table_with_formulas_is_found_again_in_its_repaired_page(tmp_path):
    # Kept before the page's repairs, "linearelastic" was looked for in a text that reads
    # "linear elastic": the table was not found, and its formulas were never reread.
    doc = pymupdf.open()
    page = doc.new_page()
    put(page, (72, 260), "Table 2. Law of the material", 11)
    for r, (name, law) in enumerate([("Name", "Law"), ("linear elastic", "σ = E ε"), ("plastic", "σ = K εⁿ")]):
        glued_line(page, 283 + 18 * r, name, x=76)
        put(page, (226, 283 + 18 * r), law)
    for r in range(4):
        page.draw_line((72, 270 + 18 * r), (372, 270 + 18 * r))
    for x in (72, 222, 372):
        page.draw_line((x, 270), (x, 324))
    pdf = tmp_path / "law.pdf"
    doc.save(pdf)
    tables = []

    def ocr(model, png, kind=False):
        tables.append(kind)
        return "", False

    report = pdf2md.convert(pdf, tmp_path / "out", ocr=ocr, log=lambda message: None)
    assert tables == [pdf2md.TABLE]
    assert not any("not found" in note for _, note in report.notes), report.notes
    assert "|linear elastic|" in text_of(tmp_path / "out")


def formula_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 80, 520, 160), "The stress follows the strain through the modulus "
                        "of the material, as long as the load stays below the yield point.", fontsize=11)
    for y, formula, number in ((200, "σ = E ε", "(1.20)"), (260, "τ = G γ", "(1.21)")):
        put(page, (250, y), formula, 13)
        page.insert_text((480, y), number, fontsize=11)
    page.insert_textbox(pymupdf.Rect(72, 300, 520, 400), "Both laws hold for small strains only.", fontsize=11)
    doc.save(path)


def test_a_conversion_reports_the_equation_numbers_a_whole_reading_lost(tmp_path):
    pdf = tmp_path / "laws.pdf"
    formula_pdf(pdf)
    prose = ("The stress follows the strain through the modulus of the material, as long as the load stays "
             "below the yield point.")
    end = "Both laws hold for small strains only."
    for formulas, numbered, lost in (
            ("$$\\sigma = E \\varepsilon$$\n$$\\tau = G \\gamma$$", False, True),  # one group, two numbers
            ("$$\\sigma = E \\varepsilon$$ (1.20)\n\n$$\\tau = G \\gamma$$ (1.21)", True, False)):
        reading = f"{prose}\n\n{formulas}\n\n{end}"
        report = pdf2md.convert(pdf, tmp_path / "out", ocr_pages="1", overwrite=True,
                                ocr=lambda model, png, kind=False: (reading, False), log=lambda message: None)
        assert report.by_model == [(1, "glm-ocr", "reading requested")], report.notes
        notes = [note for _, note in report.notes if note.startswith("equation number(s)")]
        assert notes == (["equation number(s) the reading by glm-ocr lost: (1.20), (1.21)"] if lost else [])
        text = read(tmp_path / "out")["0 - laws.md"]
        assert "\\tag" not in text
        assert text.count("(1.20)") == (1 if numbered else 0)


def test_images_laid_one_over_the_other_cover_the_page_once():
    rect = pymupdf.Rect
    assert pdf2md.union_area([rect(0, 0, 10, 10), rect(0, 0, 10, 10)]) == 100
    assert pdf2md.union_area([rect(0, 0, 10, 10), rect(5, 5, 15, 15)]) == 175
    assert pdf2md.union_area([rect(0, 0, 10, 10), rect(20, 0, 30, 10), rect()]) == 200
    # Three copies of a picture over a third of the page do not make a scan of it.
    doc = pymupdf.open()
    page = doc.new_page()
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    for _ in range(3):
        page.insert_image(pymupdf.Rect(0, 0, page.rect.width, page.rect.height / 3), pixmap=picture)
    assert pdf2md.classify(page) == "scan"  # a figure without text: only a model can read it
    page.insert_text((72, 700), "A", fontsize=11)
    assert pdf2md.classify(page) == "text"


def spaced_line(page, x, y, words, fontsize=10):
    """Words set one by one, the spaces between them in another font: each a span of its own,
    as some typesetters leave them. Returns where the line ends."""
    for i, word in enumerate(words.split()):
        if i:
            page.insert_text((x, y), " ", fontsize=fontsize, fontname="tiro")
            x += pymupdf.get_text_length(" ", fontname="tiro", fontsize=fontsize)
        page.insert_text((x, y), word, fontsize=fontsize, fontname="helv")
        x += pymupdf.get_text_length(word, fontname="helv", fontsize=fontsize)
    return x


def test_the_text_a_lowered_subscript_lifts_is_text_again(tmp_path):
    pdf = tmp_path / "vectors.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    spaced_line(page, 72, 100, "The displacement of the camper is drawn as an arrow, and the magnitude")
    # The line opens with the subscript of a vector, set lower: MuPDF marks the text after it
    # superscript, and the layout glues its words (OpenStax, University Physics).
    page.insert_text((72, 116.7), "AB", fontsize=8, fontname="helv")
    spaced_line(page, 84, 114, "from point A to point B is the length of the arrow, drawn to scale.")
    end = spaced_line(page, 72, 128, "The area of a square of side a is a")
    page.insert_text((end + 0.5, 124), "2", fontsize=7, fontname="helv")  # an exponent proper
    spaced_line(page, 72, 142, "whatever the units in which its sides are measured.")
    doc.save(pdf)
    report = pdf2md.convert(pdf, tmp_path / "out", log=lambda message: None)
    text = text_of(tmp_path / "out")
    assert "magnitude AB from point A to point B is the length of the arrow, drawn to scale." in text
    assert "side a is a<sup>2</sup> whatever" in text
    assert report.notes == []


def test_lifted_text_gets_the_spaces_of_the_pdf_back_through_the_marks_of_the_layout():
    lifted = {"(seeFigure2.6(c)).Thismeanshis": ("(see Figure 2.6(c)). This means his", True),
              ".WhenwesubstituteEquation2.4intoEquation": (". When we substitute Equation 2.4 into Equation", False)}
    # Superscripts side by side are one run; the arrow of the vector after it stays a superscript.
    assert pdf2md.unlift("**D** _DB_<sup>(see</sup><sup>**Figure2.6**(c)).Thismeanshis</sup><sup>**→**</sup> **D**",
                         lifted) == "**D** _DB_ (see **Figure 2.6**(c)). This means his<sup>**→**</sup> **D**"
    assert pdf2md.unlift("**Figure 2.6** shows it<sup>.Whenwesubstitute</sup><sup>**Equation2.4**into</sup>"
                         "<sup>**Equation**</sup> **2.5**", lifted) == (
        "**Figure 2.6** shows it. When we substitute **Equation 2.4** into **Equation** **2.5**")
    assert pdf2md.unlift("x<sup>2</sup> and<sup>(see</sup>", lifted) == "x<sup>2</sup> and<sup>(see</sup>"
    # "**" is one mark: after a bold of the line, the one that ends "2.4" closes.
    assert pdf2md.respace("**Figure 2.6** and **Equation2.4**into it", {"Equation2.4into": "Equation 2.4 into"}) == (
        "**Figure 2.6** and **Equation 2.4** into it")


def test_a_paragraph_the_layout_cut_into_boxes_is_whole_again():
    page = pymupdf.open().new_page()
    parts = [("page-header", (72, 26, 132, 33), ""),
             ("text", (72, 100, 540, 124), "If you walk from the tent to the hole, as shown \n\n"),
             ("text", (72, 125, 540, 160), "in **Figure 2.3**, the vector is an arrow. To solve it, we \n\n"),
             # A box that opens with an arrow lifted like a superscript comes as a footnote, in a quote.
             ("text", (72, 163, 540, 190), "> <sup>**→**</sup> need to draw the vector **D** to scale. \n\n"),
             ("text", (72, 200, 540, 212), "**Solution** \n\n"),
             ("text", (72, 214, 540, 240), "the speed is constant, as the graph of its position shows, also \n\n"),
             ("text", (72, 242, 540, 260), "**dot product** the result of the scalar multiplication of \n\n"),
             ("picture", (72, 262, 540, 400), "\n\n"),
             ("text", (72, 402, 540, 420), "two vectors, and so on, \n\n"),
             ("text", (72, 422, 540, 440), "(a) 2D elements \n\n"),
             ("text", (72, 441, 540, 455), "(b) 3D elements \n\n"),  # parts of a figure, one under the other
             ("text", (72, 500, 540, 520), "far below the box before. \n\n"),
             ("text", (72, 522, 290, 540), "a column that ends \n\n"),
             ("text", (320, 542, 540, 560), "beside the next one. \n\n")]
    text, boxes = "", []
    for index, (kind, bbox, part) in enumerate(parts):
        boxes.append({"index": index, "class": kind, "bbox": bbox, "pos": (len(text), len(text) + len(part))})
        text += part
    joined, moved = pdf2md.join_paragraphs(page, text, boxes)
    assert joined.split("\n\n")[0] == ("If you walk from the tent to the hole, as shown in **Figure 2.3**, the vector is "
                                       "an arrow. To solve it, we <sup>**→**</sup> need to draw the vector **D** to scale. ")
    # A heading in bold, a term of a glossary, a figure, a gap, a part of a figure, another column:
    # no paragraph goes on.
    assert joined.count("\n\n") == text.count("\n\n") - 2
    for box, (_, _, part) in list(zip(moved, parts))[4:]:
        assert joined[box["pos"][0]:box["pos"][1]] == part
    assert moved[1]["pos"][0] == 0 and boxes[3]["pos"] != moved[3]["pos"]  # the boxes given are not changed


def test_what_opens_a_box_tells_whether_it_goes_on_with_the_sentence_before():
    assert pdf2md.opens_lower("> <sup>**→**</sup> need to draw") and pdf2md.opens_lower("**2.12** to write")
    assert pdf2md.opens_lower(", and turn it") and pdf2md.opens_lower("(a), instantaneous acceleration")
    assert not pdf2md.opens_lower("> <sup>**→**</sup> **F** _R_ is")  # the tag is no word
    assert not pdf2md.opens_lower("**dot product** the result") and not pdf2md.opens_lower("(b) 3D elements")
    assert not pdf2md.opens_lower("\ufffd\ufffd\ufffd \ufffd\ufffd a")  # a font the PDF maps to nothing


def test_a_sentence_that_runs_on_to_the_next_page_stays_one_paragraph():
    section = pdf2md.Section(None, 1, [
        (1, "The direction of the x-axis is given"), (1, ""),
        (2, "by the unit vector i to the east, the direction of the"),
        (3, "y-axis by j. A page ends a sentence here."), (3, ""),
        (4, "and the next opens with a small letter."), (4, ""), (4, "A list ends its page without a full stop"),
        (5, "- a list item"), (5, ""), (5, "> a quote"), (5, "")])
    assert pdf2md.render(section, []) == (
        "<!-- p. 1 -->\n\nThe direction of the x-axis is given <!-- p. 2 -->\n"
        "by the unit vector i to the east, the direction of the <!-- p. 3 -->\ny-axis by j. A page ends a sentence here."
        "\n\n<!-- p. 4 -->\n\nand the next opens with a small letter.\n\nA list ends its page without a full stop\n"
        "<!-- p. 5 -->\n\n- a list item\n\n> a quote\n")
    # The text of a picture stays a block.
    assert pdf2md.render(pdf2md.Section(None, 1, [(1, "picture text<br><!-- End of picture text -->"), (1, ""),
                                                  (2, "and a sentence.")]), []) == (
        "<!-- p. 1 -->\n\npicture text<br><!-- End of picture text -->\n\n<!-- p. 2 -->\n\nand a sentence.\n")
    # A page left out of the conversion, a question numbered by a letter, a sentence closed
    # inside its brackets: no sentence runs on (OpenStax, University Physics, p. 58 to 60, 153 to 154).
    section = pdf2md.Section(None, 1, [
        (1, "but the direction of the new vector"), (1, ""), (3, "displacement vector from point A"), (3, ""),
        (4, "a. From the functional form of"), (4, ""), (5, "the acceleration (as a traffic engineer would.)"),
        (5, ""), (6, "and a new page.")])
    assert pdf2md.render(section, []) == (
        "<!-- p. 1 -->\n\nbut the direction of the new vector\n\n<!-- p. 3 -->\n\ndisplacement vector from point A"
        "\n\n<!-- p. 4 -->\n\na. From the functional form of <!-- p. 5 -->\nthe acceleration (as a traffic engineer"
        " would.)\n\n<!-- p. 6 -->\n\nand a new page.\n")


MATH_FONTS = {"MI": ("STIXGeneral-Italic", "tiit"), "MR": ("STIXGeneral-Regular", "tiro"),
              "MB": ("STIXGeneral-Bold", "tibo")}


def math_fonts(page):
    """PyMuPDF's Times under the names of STIX, the math fonts of OpenStax: its name is what
    tells a math font."""
    doc = page.parent
    for alias, (name, base) in MATH_FONTS.items():
        xref = page.insert_font(fontname=alias, fontbuffer=pymupdf.Font(base).buffer)
        descendant = int(doc.xref_get_key(xref, "DescendantFonts")[1].strip("[]").split()[0])
        descriptor = int(doc.xref_get_key(descendant, "FontDescriptor")[1].split()[0])
        for number, key in ((xref, "BaseFont"), (descendant, "BaseFont"), (descriptor, "FontName")):
            doc.xref_set_key(number, key, f"/{name}")


def set_text(page, x, y, text, size=10, font="helv"):
    """Sets text at (x, y), in Helvetica or in a font of `math_fonts`. Returns where it ends,
    measured in the font itself: the widths of Base-14 Times lack "Δ" and "−"."""
    page.insert_text((x, y), text, fontsize=size, fontname=font)
    return x + pymupdf.Font(MATH_FONTS.get(font, (None, font))[1]).text_length(text, fontsize=size)


def inline_pdf(path):
    """A paragraph with formulas set in it, as OpenStax sets them: an index, a vector, a bar,
    a fraction and a radical drawn with strokes."""
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    set_text(page, 72, 300, "A cart rolls along a straight track at a speed that does not change from start to end.")
    x = set_text(page, 72, 314, "The speed ")
    x = set_text(page, x, 314, "v", font="MI")
    x = set_text(page, x, 316, "0", 7, "MR")
    set_text(page, x, 314, " of the cart is constant, and it costs $5 to ride it. Its displacement")
    set_text(page, 71.4, 321.3, "→", font="MB")  # the arrow over the vector, its index half an em after it
    x = set_text(page, 72, 328, "D", font="MB")
    x = set_text(page, x + 4, 330, "AB", 7, "MI")
    x = set_text(page, x, 328, " is drawn as an arrow, and its mean speed is ")
    set_text(page, x + 0.5, 322.6, "–", 7, "MR")  # the bar over v
    x = set_text(page, x, 328, "v", font="MI")
    left = set_text(page, x + 1, 328, "=", font="MR") + 1
    set_text(page, set_text(page, left, 322, "Δ", font="MR"), 322, "x", font="MI")
    set_text(page, set_text(page, left, 334.5, "Δ", font="MR"), 334.5, "t", font="MI")
    page.draw_line((left, 325), (left + 12, 325), width=0.5)
    set_text(page, left + 14, 328, " over the trip.")
    x = set_text(page, 72, 342, "Its length is ")
    page.draw_line((x, 338), (x + 2, 336), width=0.5)  # the radical, drawn up to the bar over a + b
    page.draw_line((x + 2, 336), (x + 4.5, 343), width=0.5)
    page.draw_line((x + 4.5, 343), (x + 7, 332.5), width=0.5)
    end = set_text(page, set_text(page, set_text(page, x + 7.5, 342, "a", font="MI"), 342, " + ", font="MR"),
                   342, "b", font="MI")
    page.draw_line((x + 7, 332.5), (end + 0.5, 332.5), width=0.5)
    set_text(page, end + 1, 342, ", the root of a sum.")
    x = set_text(page, 72, 356, "The points ")
    for letter, after in (("x", ", "), ("y", " and "), ("z", " lie on the track, at an angle ")):
        x = set_text(page, set_text(page, x, 356, letter, font="MI"), 356, after)
    x = set_text(page, set_text(page, x, 356, "θ", font="MI"), 356, " of ")
    set_text(page, set_text(page, x, 356, "37°", font="MR"), 356, " to it.")
    doc.save(path)


def test_a_formula_set_in_a_paragraph_is_written_in_latex(tmp_path):
    pdf = tmp_path / "cart.pdf"
    inline_pdf(pdf)
    report = pdf2md.convert(pdf, tmp_path / "out", ocr=never_called, log=lambda message: None)
    text = read(tmp_path / "out")["0 - cart.md"]
    assert ("The speed $v_{0}$ of the cart is constant, and it costs \\$5 to ride it. Its displacement "
            "$\\vec{\\mathbf{D}}_{AB}$ is drawn as an arrow, and its mean speed is "
            "$\\bar{v}=\\frac{\\Delta x}{\\Delta t}$ over the trip. Its length is $\\sqrt{a+b}$, the root of a sum. "
            "The points $x$, $y$ and $z$ lie on the track, at an angle _θ_ of 37° to it.") in text
    # The formulas lose no word of the PDF: nothing is to be read again.
    assert report.notes == [] and report.reread == []


def test_a_box_the_renderer_would_write_otherwise_is_left_as_it_is(tmp_path):
    import pymupdf4llm

    pdf = tmp_path / "cart.pdf"
    inline_pdf(pdf)
    doc = pymupdf.open(pdf)
    chunk = pymupdf4llm.to_markdown(doc, page_chunks=True, header=False, footer=False, use_ocr=False,
                                    write_images=False)[0]
    text, boxes, taken = pdf2md.inline_formulas(doc[0], chunk)
    assert "$v_{0}$" in text and [box["pos"] for box in boxes] != [box["pos"] for box in chunk["page_boxes"]]
    assert {key[0] for key in taken} >= {"v", "0", "Δ", "D", "A", "B"}
    # A text the functions of pymupdf4llm do not give back from the same characters: its box keeps it.
    changed = {**chunk, "text": chunk["text"].replace("A cart rolls", "A cart  rolls")}
    assert pdf2md.inline_formulas(doc[0], changed) == (changed["text"], changed["page_boxes"], frozenset())


def test_a_script_inside_a_word_of_the_pdf_is_a_word_of_its_own_where_the_readings_set_it_apart():
    page = pymupdf.open().new_page()
    math_fonts(page)
    x = set_text(page, 72, 100, "The distance ")
    x = set_text(page, x, 100, "D", font="MI")
    x = set_text(page, x, 102, "AB", 7, "MI")  # an index, set against its base: the PDF writes "DAB"
    x = set_text(page, x, 100, " is near 10")
    x = set_text(page, x, 96, "4", 7)
    x = set_text(page, x, 100, " metres; the damping c")
    x = set_text(page, x, 102, "x", 7)  # in the font of the text: the direct reading glues it too
    set_text(page, x, 100, " is low.")
    words = [word[4] for word in pdf2md.page_words(page)]
    assert words[2:6] == ["DAB", "is", "near", "104"] and words[9] == "cx"
    words = [word[4] for word in pdf2md.marked_words(page)]
    assert words[2:6] == ["D<sub>AB</sub>", "is", "near", "10<sup>4</sup>"] and words[9] == "cx"
    # As the readings write them: a span of its own, LaTeX; a power stays one word.
    for reading in ("The distance D AB is near 10<sup>4</sup> metres; the damping cx is low.",
                    "The distance $D_{AB}$ is near $10^{4}$ metres; the damping cx is low."):
        assert pdf2md.pdf_words(page, lambda x, y: True) == collections.Counter(pdf2md.all_words(reading))
    # In a table, the direct reading glues an index to its base, as the PDF does.
    assert pdf2md.box_words(page, (72, 80, 300, 110))["dab"] == 1
    # Taken by a formula, an index of the text's font is written apart by its LaTeX: it counts apart.
    index = next(char for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])
                 for span in line["spans"] if span["size"] < 8 for char in span["chars"] if char["c"] == "x")
    assert [word[4] for word in pdf2md.marked_words(page, {pdf2md.char_key(index)})][9] == "c<sub>x</sub>"
    assert [word[4] for word in pdf2md.marked_words(page)][9] == "cx"


def test_the_repairs_of_the_text_leave_a_formula_as_it_is():
    assert pdf2md.mended("the sum $a+ab$ of ab", {"ab": "a b"}, []) == "the sum $a+ab$ of a b"
    assert pdf2md.INLINE_FORMULA_RE.findall("costs \\$5 and \\$6, so $x_{1}$, not $ y$ or $2 $") == ["$x_{1}$"]


def test_a_letter_of_a_math_alphabet_is_a_plain_letter_with_its_style():
    cut = chr(0xD44E)
    math = pdf2md.Glyph({"c": cut, "bbox": (0, 0, 1, 1), "origin": (0, 1)},
                        {"size": 10, "font": "STIXGeneral-Italic", "flags": pymupdf.TEXT_FONT_ITALIC},
                        (0, 0, 0, 0))
    assert pdf2md.plain_letter(cut, math) == ("a", None, True)  # MuPDF cuts it from its plane
    assert pdf2md.plain_letter("ℰ") == ("E", r"\mathcal", False)
    assert pdf2md.plain_letter("𝑭") == ("F", "bold", True) and pdf2md.plain_letter("ℝ") == ("R", r"\mathbb", False)
    assert pdf2md.plain_letter("θ") == ("θ", None, False)


def test_text_marked_superscript_after_a_lowered_index_is_text_again_in_a_box_rendered_anew():
    def span(text, size, flags, y):
        return {"chars": [{"c": c} for c in text], "size": size, "flags": flags, "origin": (72, y)}

    blocks = [{"lines": [
        {"spans": [span("A line of the text of the page, in its size", 9.5, 4, 400)]},
        # A line of MuPDF that opens with an index set lower: the full stop after it is marked
        # superscript, though it sits on the line of the text (OpenStax p. 58).
        {"spans": [span("AB", 8, 6, 429.4), span(".", 10, 5, 426.7)]},
        {"spans": [span("2", 6.5, 5, 440)]}]}]  # a superscript proper
    assert pdf2md.lifted_spans(blocks) == {(0, 1, 1)}


def test_two_fractions_side_by_side_are_two_fractions(tmp_path):
    pdf = tmp_path / "interval.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    set_text(page, 72, 500, "The mean velocity over each interval of the trip is the slope of its line, and")
    x = set_text(page, 72, 520, "over the second one ")
    set_text(page, x + 0.5, 514.6, "–", 7, "MR")  # the bar over v
    x = set_text(page, set_text(page, x, 520, "v", font="MI") + 1, 520, "=", font="MR") + 1
    # Their numerators on one baseline, as OpenStax sets them (p. 122): the second fraction's
    # numerator runs on past the first's rule.
    for top, bottom in ((("Δ", "x"), ("Δ", "t")), (("0.5 m − 0.5 m",), ("1.0 s − 0.5 s",))):
        ends = []
        for y, part in ((516.4, top), (525.9, bottom)):
            end = x
            for piece in part:
                end = set_text(page, end, y, piece, font="MI" if piece in "xt" else "MR")
            ends.append(end)
        page.draw_line((x, 517.6), (max(ends), 517.6), width=0.6)
        x = set_text(page, max(ends) + 1, 520, "=", font="MR") + 1
    x = set_text(page, x, 520, "0.0 m/s", font="MR")
    set_text(page, x, 520, ": the cart stays where it is.")
    set_text(page, 72, 540, "It does not move during that second, as the graph of its position shows.")
    doc.save(pdf)
    pdf2md.convert(pdf, tmp_path / "out", ocr=never_called, log=lambda message: None)
    text = read(tmp_path / "out")["0 - interval.md"]
    assert "over the second one $\\bar{v}=\\frac{\\Delta x}{\\Delta t}=\\frac{0.5" in text
    assert "$: the cart stays" in text and "$$" not in text


def test_a_letter_alone_counts_without_its_accent_as_latex_sets_it_apart():
    assert pdf2md.all_words("the rate ṫ, written $\\dot{t}$") == ["the", "rate", "t", "written", "dot", "t"]
    assert pdf2md.all_words("un café à côté") == ["un", "café", "a", "côté"]  # a word keeps its accents


def glyph(c, x0, x1, oy, size=10, font="MTGU", top=None, bottom=None):
    """A character as `extractRAWDICT` gives it, its box from `top` (an x-height above its
    origin by default) to `bottom` (its origin)."""
    char = {"c": c, "bbox": (x0, oy - 0.7 * size if top is None else top, x1, oy if bottom is None else bottom),
            "origin": (x0, oy)}
    return pdf2md.Glyph(char, {"size": size, "flags": 0, "font": font}, (0, 0, 0, x0))


def test_the_glyphs_of_a_box_are_those_the_renderer_writes_with_it():
    def span(c, x0, x1, y0, y1, size):
        return {"bbox": (x0, y0, x1, y1), "size": size, "flags": 0, "font": "Palatino-Roman",
                "chars": [{"c": c, "bbox": (x0, y0, x1, y1), "origin": (x0, y1)}]}

    line = {"dir": (1.0, 0.0), "bbox": (62.8, 108.8, 72.1, 118.3),
            "spans": [span("φ", 62.8, 68.9, 108.8, 117.4, 10), span("s", 68.9, 72.1, 114.6, 118.3, 7.6)]}
    # The index's own middle, 116.45, is below the box; the renderer still writes it with the box.
    glyphs, _ = pdf2md.box_glyphs([{"lines": [line]}], pymupdf.Rect(50, 100, 300, 116.2))
    assert [g.c for g in glyphs] == ["φ", "s"]


def test_a_radical_sign_without_unicode_against_its_bar_is_a_radical():
    sign = glyph("\ufffd", 106.3, 114.6, 94.8, font="MTSYN", top=94.3, bottom=106.3)  # MathTime's, Adams p. 33
    omega, minus, alpha = glyph("ω", 114.6, 121.6, 103.5), glyph("−", 128.6, 136.3, 103.5, font="MTSYN"), \
        glyph("α", 138.5, 144.0, 103.5)
    glyphs = [sign, omega, minus, alpha]
    found = pdf2md.find_structures(glyphs, [(94.5, 114.6, 148.3)], [], set(), glyphs)
    assert [atom.kind for atom in found] == ["sqrt"] and found[0].base is sign
    assert [atom.base.c for atom in found[0].num] == ["ω", "−", "α"]


def structures(glyphs, rules, steep=()):
    """The LaTeX of the fractions and radicals read in a box, by their place from the left."""
    found = pdf2md.find_structures(glyphs, rules, list(steep), set(), glyphs)
    return [pdf2md.latex_of([atom]) for atom in sorted(found, key=lambda atom: atom.x0)]


def test_a_radical_holds_the_fraction_that_stands_under_its_bar():
    # Drawn with strokes, the bar and the rule nearly as wide: "√F/μ" (OpenStax p. 817).
    speed = [glyph("F", 300.6, 306.7, 213.1, font="Math-Italic"), glyph("T", 307.3, 311.8, 215.7, 8, "Math-Italic"),
             glyph("μ", 304.0, 309.0, 222.6, font="Math-Italic")]
    drawn = [(216.7, 299.9, 313.1), (204.9, 299.9, 313.6)], [(299.9, 204.9, 19.8)]
    assert structures(speed, *drawn) == [r"\sqrt{\frac{F_{T}}{\mu}}"]
    # A tall sign, the fraction beside other terms: "√(D:D) ½" (LS-DYNA Vol. II, p. 2150).
    rate = [glyph("√", 177.8, 186.6, 226.0, 12, top=211.6, bottom=234.0), glyph("1", 186.6, 191.4, 221.3, 8.5),
            glyph("2", 186.6, 191.4, 231.6, 8.5), glyph("D", 193.4, 203.4, 226.9, 12, "Math-Italic"),
            glyph(":", 203.4, 206.4, 226.9, 12), glyph("D", 208.4, 218.4, 226.9, 12, "Math-Italic")]
    assert structures(rate, [(223.9, 186.6, 191.4), (211.9, 186.6, 218.4)]) == [r"\sqrt{\frac{1}{2}D:D}"]
    # The denominator stands lower than the sign: "√(1 + T²/M²)" (Peterson, p. 529).
    ratio = [glyph("√", 288.3, 300.3, 224.5, 18.5, top=210.7, bottom=229.2), glyph("1", 299.0, 303.9, 224.2, 8.8),
             glyph("+", 306.3, 311.5, 222.8, 8.8), glyph("T", 317.2, 323.2, 219.0, 8.8, "Math-Italic"),
             glyph("2", 324.2, 328.3, 214.6, 7.3), glyph("M", 316.3, 324.6, 230.7, 8.8, "Math-Italic"),
             glyph("2", 325.1, 329.2, 226.3, 7.3)]
    assert structures(ratio, [(208.3, 299.4, 330.6), (220.4, 315.0, 329.1)]) == [r"\sqrt{1+\frac{T^{2}}{M^{2}}}"]
    # Beside a fraction, whose numerator is no line of text for all that. Its row is that of its fraction.
    beside = [glyph("1", 100, 106, 216), glyph("2", 100, 106, 230), glyph("√", 110, 118, 222, 12, top=206, bottom=234),
              glyph("3", 119, 125, 216), glyph("4", 119, 125, 230)]
    rules = [(219, 99.5, 106.5), (206.4, 118, 126), (219, 118.5, 125.5)]
    assert structures(beside, rules) == [r"\frac{1}{2}", r"\sqrt{\frac{3}{4}}"]
    assert {atom.line for atom in pdf2md.find_structures(beside, rules, [], set(), beside)} == {222}


def test_a_radical_holds_the_radical_that_stands_under_its_bar():
    glyphs = [glyph("√", 100, 108, 209, 12, top=196, bottom=212), glyph("1", 108, 114, 210), glyph("+", 116, 123, 210),
              glyph("√", 125, 132, 209, top=200, bottom=212), glyph("2", 132, 137, 210)]
    assert structures(glyphs, [(196.4, 108, 137.5), (200.4, 132, 137.5)]) == [r"\sqrt{1+\sqrt{2}}"]


def test_the_frame_of_a_chart_is_no_radical():
    # Its side starts where its top does, as the stroke of a radical does with its bar.
    glyphs = [glyph("a", 60, 65, 110), glyph("0", 60, 65, 130)]
    assert structures(glyphs, [(100, 50, 250)], [(50, 100, 80)]) == []
    # No radical is so tall for its letters: this one is not.
    assert structures(glyphs, [(100, 50, 250)], [(50, 100, 30)]) != []


def test_a_fraction_holds_the_radical_that_stands_in_one_of_its_parts():
    # "1/√3", the bar just below the fraction's rule (LS-DYNA Vol. II, p. 1804): the root came out first, "√3 ¹".
    root = [glyph("1", 186.1, 190.9, 437.0, 8.5), glyph("√", 183.1, 189.1, 449.6, 8.5, top=442.5, bottom=452.3),
            glyph("3", 189.1, 193.9, 450.7, 8.5)]
    assert structures(root, [(442.7, 189.1, 193.9), (439.7, 183.1, 193.9)]) == [r"\frac{1}{\sqrt{3}}"]
    # "(6 ± √(6² − 3))/2 = 3 ± √24/2": two fractions on one line (OpenStax p. 946). The exponent of a term
    # before them stands as high as the first numerator, and is no line of text running past its rule.
    line = [glyph("t", 91.4, 94.2, 562.1), glyph("2", 95.0, 99.0, 558.0, 8), glyph("6", 156.8, 161.8, 558.0),
            glyph("±", 164.0, 170.9, 558.0), glyph("6", 178.1, 183.1, 558.0), glyph("2", 183.7, 187.7, 553.9, 8),
            glyph("−", 190.0, 196.8, 558.0), glyph("3", 209.9, 214.9, 558.0), glyph("2", 183.3, 188.3, 568.3),
            glyph("2", 249.9, 254.9, 558.9), glyph("4", 254.9, 259.9, 558.9), glyph("2", 249.9, 254.9, 568.3)]
    rules = [(546.9, 178.1, 215.4), (559.9, 156.1, 215.5), (550.5, 249.9, 260.4), (559.9, 244.2, 260.5)]
    assert structures(line, rules, [(178.1, 546.9, 11.3), (249.9, 550.5, 8.4)]) == [
        r"\frac{6\pm\sqrt{6^{2}-3}}{2}", r"\frac{\sqrt{24}}{2}"]


def test_what_stands_far_from_a_rule_says_nothing_of_the_size_of_its_fraction():
    # "2/5" under a line of the text's size, a title's letter further down (OpenStax p. 970): measured against
    # that letter, the line's "=" was no text, and went into the numerator.
    glyphs = [glyph("ω", 102.0, 108.0, 495.6), glyph("=", 111.0, 117.8, 495.6), glyph("2", 121.0, 126.0, 495.6),
              glyph("2", 110.4, 115.4, 508.9), glyph("5", 110.4, 115.4, 518.4), glyph("T", 110.0, 116.0, 553.2, 12)]
    assert structures(glyphs, [(511.0, 109.8, 116.1)]) == [r"\frac{2}{5}"]


def test_scripts_more_numerous_than_the_letters_do_not_set_the_size_of_a_part():
    # "√(δI² + δII²)" (LS-DYNA Vol. II, p. 1339): five indices and exponents for two letters.
    glyphs = [glyph("√", 490.1, 498.7, 388.3, 12, top=376.1, bottom=394.2), glyph("δ", 498.7, 504.2, 389.2, 12),
              glyph("I", 504.2, 507.5, 392.6, 8.5, "Math-Italic"), glyph("2", 504.5, 509.3, 384.8, 8.5),
              glyph("+", 512.4, 521.5, 389.2, 12), glyph("δ", 524.2, 529.6, 389.2, 12),
              glyph("I", 529.7, 532.9, 392.6, 8.5, "Math-Italic"), glyph("I", 532.9, 536.2, 392.6, 8.5, "Math-Italic"),
              glyph("2", 529.9, 534.7, 384.8, 8.5)]
    assert structures(glyphs, [(376.4, 498.7, 537.0)]) == [r"\sqrt{\delta_{I}^{2}+\delta_{II}^{2}}"]
    # A denominator whose index is longer than its letters hangs lower than the size of the index reaches (Vol. I, p. 2139).
    mass = [glyph("m", 333.8, 343.2, 275.5, 12, "Math-Italic"), glyph("m", 333.8, 343.2, 292.2, 12, "Math-Italic")] + [
        glyph(c, 343.2 + 4 * i, 347.2 + 4 * i, 295.0, 8.5) for i, c in enumerate("tracked")]
    assert structures(mass, [(281.2, 333.8, 371.2)]) == [r"\frac{m}{m_{\text{tracked}}}"]
    # The increment "∆" is a letter, though Unicode has it a sign (Vol. II, p. 1664).
    step = [glyph("u", 213.0, 218.0, 569.0, 8.5, "Math-Italic"), glyph("∆", 210.0, 215.2, 578.2, 8.5),
            glyph("m", 215.2, 220.5, 580.0, 6.5, "Math-Italic")]
    assert structures(step, [(571.0, 210.0, 220.5)]) == [r"\frac{u}{\Delta_{m}}"]


def test_the_index_of_a_root_is_no_exponent_of_what_stands_before_it():
    # "3 × ∛NUMNP" (LS-DYNA Vol. I, p. 3565): read as "3 ×³ √NUMNP".
    def root(*before):
        return structures([*before, glyph("√", 346.8, 355.2, 469.3, 12, top=459.2, bottom=473.0),
                           glyph("N", 355.2, 365.2, 470.9, 12, "Math-Italic")], [(459.6, 355.2, 365.2)])

    assert root(glyph("×", 336.1, 343.6, 470.9, 12), glyph("3", 346.8, 350.8, 465.4, 6.5)) == [r"\sqrt[3]{N}"]
    # A longer one starts before the sign. An exponent stands before it, all of it.
    assert root(glyph("n", 339.0, 343.0, 465.4, 6.5, "Math-Italic"), glyph("+", 343.0, 346.8, 465.4, 6.5),
                glyph("1", 346.8, 350.8, 465.4, 6.5)) == [r"\sqrt[n+1]{N}"]
    assert root(glyph("x", 336.1, 342.0, 470.9, 12), glyph("2", 342.4, 346.4, 465.4, 6.5)) == [r"\sqrt{N}"]
    # Nor is a script of the line above, over the sign too (Peterson, p. 279).
    assert root(glyph("1", 350.0, 353.0, 458.0, 6.5)) == [r"\sqrt{N}"]


def test_the_script_of_a_script_hangs_on_it_and_stays_on_its_line():
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    italic = next(alias for alias, (name, _) in MATH_FONTS.items() if "Italic" in name)
    set_text(page, 72, 100, "The upper line of the paragraph ends here", 12)
    x = set_text(page, 72, 117.3, "and the term ", 12)
    x = set_text(page, x, 117.3, "x", 12, italic)
    x = set_text(page, x, 112.2, "p", 8.5, italic)
    # Halfway between the two lines: the exponent of an exponent, not an index of the line above.
    x = set_text(page, x, 108.6, "n", 6.5, italic)
    x = set_text(page, x, 117.3, " goes on with ", 12)
    x = set_text(page, x, 117.3, "y", 12, italic)
    x = set_text(page, x, 119.5, "k", 8.5, italic)
    x = set_text(page, x, 121, "0", 6.5, italic)
    # A comma set small after an index is no index of it.
    set_text(page, x, 119.5, ",", 6.5, italic)
    blocks, strokes = pdf2md.raw_text_blocks(page), pdf2md.math_strokes(page)
    rows = pdf2md.box_rows(blocks, pymupdf.Rect(70, 85, 500, 125), strokes)
    written = {round(baseline): [pdf2md.latex_of(run) for run in pdf2md.formula_runs(atoms)] for baseline, atoms in rows}
    assert written[100] == []
    assert written[117] == ["x^{p^{n}}", "y_{k_{0}}"]


def test_a_script_goes_with_the_line_of_its_letter():
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    # A number set just lower than its formula, "35. v² = v₀² + 2ax": the index is nearer to its line (University Physics, p. 954).
    set_text(page, 72, 103.6, "35.")
    x = set_text(page, 100, 100, "v", font="MI")
    set_text(page, x, 103.2, "0", 8, "MR")
    set_text(page, x, 95.9, "2", 8, "MR")
    x = set_text(page, x + 6, 100, " + 2", font="MR")
    set_text(page, x, 100, "a", font="MI")
    # The exponent of an exponent's letter, too high for either line: "e^-cε_p^q" (LS-DYNA Vol. II, p. 1013).
    x = set_text(page, 72, 160, "as in the upper line, then e")
    x = set_text(page, 72, 187.2, "and the lower line: ")
    x = set_text(page, x, 187.2, "e", 10, "MI")
    x = set_text(page, x, 181.9, "−c", 7, "MI")
    x = set_text(page, x, 181.9, "z", 7, "MI")
    set_text(page, x, 183.8, "p", 5.4, "MI")
    x = set_text(page, x, 178.1, "nq", 5.4, "MI")
    set_text(page, x, 179.5, "r", 4.5, "MI")
    blocks, strokes = pdf2md.raw_text_blocks(page), pdf2md.math_strokes(page)

    def written(*box):
        return [pdf2md.latex_of(run) for _, atoms in pdf2md.box_rows(blocks, pymupdf.Rect(box), strokes) for run in pdf2md.formula_runs(atoms)]

    assert written(70, 85, 500, 110) == ["v_{0}^{2}+2a"]
    assert written(70, 145, 500, 192) == ["e^{-cz_{p}^{nq_{r}}}"]


def scripted(*glyphs):
    """The LaTeX of a row of 12 points whose baseline is 228, after five letters of its size, its accents and scripts found by their place."""
    row, used = [*(glyph("w", 100 + 10 * k, 108 + 10 * k, 228, 12, "STIXGeneral-Italic") for k in range(5)), *glyphs], set()
    marks = pdf2md.find_accents(row, used)
    row = [g for g in row if g not in used]
    written = pdf2md.latex_of(pdf2md.row_atoms(row, [], marks, 228, 12, pdf2md.scripts_of(row, (), marks)))
    assert written.startswith("wwwww")
    return written[5:].strip()


def test_a_letter_carries_an_index_and_an_exponent_one_above_the_other():
    def small(c, x0, x1, oy, font="STIXGeneral-Italic", size=8.5):
        return glyph(c, x0, x1, oy, size, font)

    def row(*scripts):
        """An "S", then smaller characters, sorted by their left ends as the page mixes them."""
        return scripted(glyph("S", 241.3, 248.0, 228, 12, "STIXGeneral-Italic"), *(small(*script) for script in scripts))

    # "S_ij^n+1" (LS-DYNA Vol. II, p. 242): what stands just left of the "+" is the "j", not the "n".
    i, j, n = ("i", 248.0, 250.8, 230.9), ("j", 250.8, 253.5, 230.9), ("n", 248.0, 253.4, 222.9)
    plus, one = ("+", 253.3, 259.8, 222.9), ("1", 259.8, 264.6, 222.9, "STIXGeneral-Regular")
    assert row(i, n, j, plus, one) == "S_{ij}^{n+1}"
    # The longer of the two goes on past the other. It may be in the font of the text, "k^ss_xy" (Adams, p. 101).
    assert row(i, n, j, plus, one, ("k", 264.6, 269.0, 230.9)) == "S_{ijk}^{n+1}"
    assert row(i, j, ("s", 253.4, 256.7, 222.9, "Palatino-Roman")) == r"S_{ij}^{\mathrm{s}}"
    # The index may come second, "v²ₓ" (OpenStax, p. 91).
    assert row(("2", 248.0, 252.8, 222.9, "STIXGeneral-Regular"), ("x", 252.7, 257.0, 230.9)) == "S_{x}^{2}"
    # On the baseline, further on, higher ("v² |ᴮ", OpenStax, p. 352) or as large as the letter, it is no script of it.
    assert row(i, j, ("n", 253.6, 259.0, 228.5)) == "S_{ij}n"
    assert row(i, j, ("n", 257.5, 262.9, 224.6)) == "S_{ij}n"
    assert row(("2", 248.0, 252.8, 222.9), ("B", 254.5, 259.4, 217.0)) == "S^{2}B"
    assert row(i, j, (")", 254.0, 258.0, 230.0, "STIXGeneral-Regular", 12)) == "S_{ij})"
    # The comma of an index is in the font of the formula, "ε^n_p,start" (LS-DYNA Vol. II, p. 1798); that of the
    # sentence is in the font of the text, "J₂, the second invariant" (p. 266).
    p = ("p", 248.0, 252.8, 230.9)
    assert row(p, n, (",", 252.9, 255.4, 230.9), ("s", 255.4, 259.0, 230.9)) == "S_{p,s}^{n}"
    assert row(i, j, (",", 254.1, 256.6, 230.0, "Palatino-Roman", 10)) == "S_{ij},"


def test_a_script_goes_on_past_its_own_index():
    def row(*after, up=-5):
        """An "S" and its script, "|v" with an "r" as index, then other characters."""
        return scripted(glyph("S", 241.3, 248.0, 228, 12, "STIXGeneral-Italic"), glyph("|", 248.0, 250.2, 228 + up, 8.5, "STIXGeneral-Regular"),
                        glyph("v", 250.2, 254.2, 228 + up, 8.5, "STIXGeneral-Italic"), glyph("r", 254.2, 257.2, 230 + up, 6.5, "STIXGeneral-Italic"), *after)

    def bar(x=257.5, oy=223, size=8.5):
        return glyph("|", x, x + 2.2, oy, size, "STIXGeneral-Regular")

    # "e^-DC|v_rel|" (LS-DYNA Vol. I, p. 1143): the second bar stands on the line of the first, after a smaller index.
    assert row(bar()) == "S^{|v_{r}|}"
    # And what follows it, "g²(t)" in an exponent (p. 2269).
    assert row(bar(), glyph("t", 259.7, 262.2, 223, 8.5, "STIXGeneral-Italic")) == "S^{|v_{r}|t}"
    # The font of the text does as well, "θ_N_G2,2" (Adams, p. 154).
    assert row(glyph(",", 257.5, 259.4, 230, 8.5, "Palatino-Roman"), up=2) == "S_{|v_{r},}"
    # The other script of the letter may come after the index of the first.
    assert row(bar(oy=230.9)) == "S_{|}^{|v_{r}}"
    # Back on the line of the letter, further on, or of another size, it goes on with nothing.
    assert row(bar(oy=228, size=12)) == row(bar(oy=228)) == row(bar(x=262)) == "S^{|v_{r}}|"
    assert row(bar(size=7.5)) == "S^{|v_{r}}|"


def test_a_script_is_set_on_the_letter_it_was_measured_on():
    def small(c, x0, x1, oy, size=8.5, font="STIXGeneral-Regular"):
        return glyph(c, x0, x1, oy, size, font)

    sigma = glyph("σ", 247, 254, 228, 12, "STIXGeneral-Italic")
    index = [small(c, x, x + 2.8, 230.8, font="STIXGeneral-Italic") for c, x in (("i", 253.9), ("j", 256.7))]
    # Set over "σ", "∇" comes just after the comma of the text (LS-DYNA Vol. II, p. 269).
    comma, nabla = glyph(",", 241, 244, 228, 12, "Palatino-Roman"), small("∇", 248.4, 254.4, 220.6)
    assert scripted(comma, sigma, nabla, *index) == r",\sigma_{ij}^{\nabla}"
    # The sign and the figure of "kgm⁻³" may be of two sizes (Mazière 2009, p. 2).
    assert scripted(glyph("m", 241, 251, 228, 12), small("−", 251, 257, 223), small("3", 257, 261, 223, 7.5)) == r"\mathrm{m}^{-3}"
    # Above or below that letter, wherever the line of the row was found (University Physics, p. 954).
    row = [glyph("a", 100, 106, 228, 12, "STIXGeneral-Italic"), small("m", 106, 113, 231), small("2", 113, 116, 232.5, 6.5)]
    for baseline in (228, 232):
        atoms = pdf2md.row_atoms(row, [], {}, baseline, 12, pdf2md.scripts_of(row))
        assert pdf2md.latex_of(atoms) == r"a_{\mathrm{m}_{2}}"
        # The letter ends with the last of its scripts: what follows it is measured from there.
        assert atoms[0].x1 == 116


def test_an_index_slid_under_a_letter_that_leans_is_its_index():
    def row(c="σ", x=205.7, oy=230.4, size=8.5, fonts=("STIXGeneral-Italic",) * 2, tall=12, after=()):
        """A letter that covers the start of a "y"."""
        return scripted(glyph(c, 200, 206.5, 228, tall, fonts[0]), glyph("y", x, x + 4.5, oy, size, fonts[1]), *after)

    # As Word sets it (Park 2020, p. 14), the index in the font of the text or not (Wang 2018, p. 14).
    assert row() == row(fonts=("STIXGeneral-Italic", "Palatino-Italic")) == r"\sigma_{y}"
    # Beside it on the line, under its middle, or lower: no index. Nor under a letter of the text.
    for other in (dict(oy=228.9), dict(x=202.9), dict(oy=234.5), dict(size=12), dict(fonts=("Palatino-Italic", "STIXGeneral-Italic"))):
        assert row(**other) == r"\sigma y", other
    # What stands under a sum is a limit, and a tall delimiter carries no index, whole or in pieces.
    assert row("∑") == r"\sum y"
    assert row("(", tall=18) == row("⎝") == "(y"
    # The exponent of the same letter comes after its index.
    assert row(after=[glyph("2", 210.3, 214.6, 223, 8.5, "STIXGeneral-Regular")]) == r"\sigma_{y}^{2}"


def test_the_signs_of_a_slanted_fraction_are_one_script():
    def row(letter, *signs, size=8.5):
        """A letter, then signs given by their left ends and their heights over its baseline: (sign, x, height)."""
        written = scripted(*(glyph("w", 150 + 10 * k, 158 + 10 * k, 228, 12, "STIXGeneral-Italic") for k in range(4)),
                           glyph(letter, 200, 208, 228, 12, "STIXGeneral-Italic"),
                           *(glyph(c, x, x + {"⁄": 5.9, "+": 6.5, "−": 6.5}.get(c, 4.8), 228 - up, size, "STIXGeneral-Regular") for c, x, up in signs))
        assert written.startswith("wwww")
        return written[4:].strip()

    # The head stands too high for a script (LS-DYNA, theory manual, p. 73), or the foot too low (p. 286).
    assert row("ε", ("v", 208, -3.3), ("n", 208.1, 7.9), ("+", 213, 7.9), ("1", 219.5, 10.3), ("⁄", 222.9, 7.9), ("2", 227.3, 3.9)) == r"\varepsilon_{\mathrm{v}}^{\mathrm{n}+1/2}"
    assert row("φ", ("j", 208, -5.1), ("+", 212.9, -5.1), ("3", 219.4, -2.5), ("⁄", 222.8, -5.1), ("2", 227.2, -9.05)) == r"\varphi_{\mathrm{j}+3/2}"
    # The slash alone was left on the line (Vol. II, p. 718).
    assert row("V", ("0", 208, -2.8), ("1", 213.3, 8.8), ("⁄", 216.6, 6.4), ("3", 221.1, 2.5)) == "V_{0}^{1/3}"
    # Several signs above, or below (p. 461).
    assert row("v", ("−", 208, 8.2), ("1", 214.5, 10.6), ("0", 219.3, 10.6), ("⁄", 222.7, 8.2), ("3", 227.1, 4.3)) == "v^{-10/3}"
    assert row("E", ("1", 208, 10.6), ("⁄", 211.4, 8.2), ("(", 215.8, 4.3), ("n", 220.6, 4.3), ("−", 225.4, 4.3), ("1", 231.9, 4.3), (")", 236.7, 4.3)) == r"E^{1/(\mathrm{n}-1)}"
    # A fraction as large as the text stands on the line, and so does a smaller one when its slash does.
    assert row("v", ("1", 212, 3.4), ("⁄", 216.8, 0), ("2", 222, -5.5), size=12) == "v1/2"
    assert row("v", ("1", 208.3, 2.4), ("⁄", 211.7, 0), ("2", 216.1, -3.9)) == "v1/2"

    def fractions(*signs, size=8.5):
        found = pdf2md.slanted_fractions([glyph(c, x, x + 4.8, 228 - up, size if c == "⁄" else 8.5) for c, x, up in signs])
        return [("".join(g.c for g in signs), whole.x0) for whole, signs in found]

    one, slash, two = ("1", 100, 2.4), ("⁄", 103.4, 0), ("2", 107.8, -3.9)
    assert fractions(one, slash, two) == [("⁄12", 100)]
    # Each keeps to its own signs, and a sign of the next line is not one of them.
    assert fractions(one, slash, two, ("+", 113, 0), ("3", 120, 2.4), ("⁄", 123.4, 0), ("4", 127.8, -3.9)) == [("⁄12", 100), ("⁄34", 120)]
    assert fractions(("n", 88, 0), ("+", 94, 0), one, slash, two) == [("⁄12", 100)]
    assert fractions(one, slash, ("2", 107.8, -12)) == fractions(one, slash) == fractions(slash, two) == []
    # Written in a row, "(k−1)⁄k" would read "k−1⁄k" (theory manual, p. 747): it is not put together. Nor are signs smaller than the slash.
    assert fractions(("k", 90.4, 2.4), ("−", 95.2, 2.4), one, slash, ("k", 107.8, -3.9)) == fractions(one, slash, two, size=12) == []


def test_an_accent_set_after_an_index_is_that_of_the_letter():
    def sign(c, x=210.8, oy=228, size=12, width=5):
        return glyph(c, x, x + width, oy, size, "STIXGeneral-Italic")

    def row(*after, letter="ε", script="0", down=2.8):
        """An "ε", its script and the dot that Word sets after it, as large as the "ε"; then other glyphs."""
        end = 205.3 + 4.8 * len(script)
        return scripted(sign(letter, 200, width=5.3), *(sign(c, 205.3 + 4.8 * k, 228 + down, 8.5, 4.8) for k, c in enumerate(script)),
                        sign("\u0307", end, 228 + down, width=0), *after)

    # LS-DYNA Vol. II, p. 1056, then p. 777; a second letter in the index.
    assert row(sign("=")) == r"\dot{\varepsilon}_{0}="
    assert row(script="∗", down=-3.6) == r"\dot{\varepsilon}^{*}"
    assert row(script="ij") == r"\dot{\varepsilon}_{ij}"
    # A second index may follow (p. 276), a letter further on, and another accent.
    assert row(sign("i", oy=230.8, size=8.5)) == r"\dot{\varepsilon}_{0i}"
    assert row(sign("t", 214)) == r"\dot{\varepsilon}_{0}t"
    assert row(sign("="), sign("γ", 224), sign("\u0307", 229, width=0)) == r"\dot{\varepsilon}_{0}=\dot{\gamma}"
    # TeX sets an accent before its letter: against a letter to come, nothing says whose it is.
    assert row(sign("n")) == r"\varepsilon_{\dot{0}}n"
    # Nor when what carries the index is no letter.
    assert row(letter=")") == r")_{\dot{0}}"

    epsilon, zero = sign("ε", 200, width=5.3), sign("0", 205.3, 230.8, 8.5, 4.8)
    dot, over = sign("\u0307", 210.1, 230.8, width=0), sign("\u0307", 205.3, width=0)
    def marks(*glyphs):
        return pdf2md.find_accents(list(glyphs), set())
    # What stands on the line above changes nothing: a letter, an accent, a small character.
    assert marks(sign("w", 202, 212), epsilon, zero, dot) == marks(sign("\u0307", 209, 212, width=0), epsilon, zero, dot) == {epsilon: dot}
    for height in (212, 221):
        assert marks(sign("w", 190), sign("n", 201, height, 8.5, 4.3), epsilon, over) == {epsilon: over}
    # A letter keeps the accent it has (p. 886), near the other or not.
    bar, index = sign("\u0305", 205.3, width=0), [sign(c, 205.3 + 4.8 * k, 230.8, 8.5, 4.8) for k, c in enumerate("ijk")]
    last = sign("\u0307", 219.7, 230.8, width=0)
    assert marks(epsilon, bar, zero, dot) == {epsilon: bar, zero: dot} and marks(epsilon, bar, *index, last) == {epsilon: bar, index[2]: last}
    # In the size of the index, it is the index's; further from it, no one's.
    small, far = sign("\u0307", 210.1, 230.8, 8.5, 0), sign("\u0307", 214, 230.8, width=0)
    assert marks(epsilon, zero, small) == {zero: small} and marks(epsilon, zero, far) == {}
    # A long bar is set in pieces (p. 2112), and the letter before a fraction is not that of its index.
    pieces = [sign("\u0305", x, 230.8, width=0) for x in (210.1, 211)]
    assert marks(epsilon, zero, *pieces) == {zero: pieces[0]}
    assert pdf2md.find_accents([sign("w", 190), epsilon, zero, dot], {epsilon}) == {zero: dot}


def test_a_bar_over_an_index_is_the_superscript_of_its_base():
    phi, minus = glyph("φ", 354.8, 360.9, 103.5), glyph("−", 360.9, 366.8, 99.9, 7.6, "MTSYN")
    index = glyph("s", 360.9, 364.1, 106.2, 7.6, "Palatino-Roman")  # φ⁻ₛ, Adams p. 33
    assert pdf2md.find_accents([phi, minus, index], set()) == {}
    v, bar = glyph("v", 200.3, 204.7, 520.1, font="STIXGeneral-Italic"), glyph("–", 200.5, 204.5, 514.7, 8)
    assert pdf2md.find_accents([v, bar], set()) == {v: bar}  # v̄, OpenStax
    # A larger glyph makes no index of the letter from another line, a "|" 83 points higher (University Physics, p. 952), nor from its own.
    r, arrow = glyph("r", 94, 98.4, 489), glyph("→", 91.3, 101.1, 484.3)
    for height in (406, 489):
        assert pdf2md.find_accents([glyph("|", 91.3, 93.3, height, 13.9), arrow, r], set()) == {r: arrow}


def test_a_formula_that_leaves_a_character_of_its_own_in_the_text_stays_text():
    def run(*glyphs):
        atoms = [pdf2md.Atom("glyph", g) for g in glyphs]
        return atoms, "latex", glyphs[0], [], []

    x, equals, y = glyph("x", 100, 105, 200), glyph("=", 107, 114, 200), glyph("y", 116, 121, 200)
    plus, nine = glyph("+", 123, 128, 200), glyph("9", 130, 135, 200, font="Palatino-Roman")
    zero = glyph("0", 135, 140, 200, font="Palatino-Roman")
    glyphs = [x, equals, y, plus, nine, zero]
    whole = run(x, equals, y)
    assert pdf2md.whole_runs([whole], glyphs) == [whole]
    # A sign the formula did not understand, inside its box: "x = √y" would read "x = y".
    sign = glyph("\ufffd", 106, 115, 190, font="MTSYN", top=190, bottom=201)
    assert pdf2md.whole_runs([whole], glyphs + [sign]) == []
    # A formula that ends against a digit left in the text cuts a number: "+ 9" before "0".
    assert pdf2md.whole_runs([run(plus, nine)], glyphs) == []


def test_a_fraction_another_formula_took_something_out_of_stays_text():
    def fraction(x0, x1, above, below):
        atom = pdf2md.Atom("frac", x0=x0, x1=x1)
        atom.num, atom.den = ([pdf2md.Atom("glyph", g) for g in part] for part in (above, below))
        return [atom], "latex", above[0], [], []

    def kept(x=112, up=0):
        """Whether each is, of "mₑ/s½t" and of the "½" set apart (University Physics, p. 957)."""
        half = [glyph("1", x, x + 4, 200.7 + up, 8), glyph("2", x + 0.1, x + 4.1, 208.8 + up, 8)]
        wide = [glyph("m", 106, 113, 190), glyph("e", 113, 116, 192, 8), glyph("s", 101, 105, 204.3), glyph("t", 117, 120, 204.3)]
        runs = [fraction(100, 121, wide[:2], wide[2:]), fraction(x, x + 4, half[:1], half[1:])]
        whole = pdf2md.whole_runs(runs, wide + half)
        return [run in whole for run in runs]

    assert kept() == [False, True]
    # Beside it, or on the next line, it takes nothing out of it.
    assert kept(x=125) == kept(up=16) == [True, True]


def test_a_variable_with_a_script_may_follow_another_but_a_note_call_ends_an_italic_word():
    def atom(c, x0, x1, sub="", sup=""):
        a = pdf2md.Atom("glyph", glyph(c, x0, x1, 325.4, font="Palatino-Italic"))
        a.sub = [pdf2md.Atom("glyph", glyph(sub, x1, x1 + 3.8, 327.0, 7.6, "Palatino-Roman"))] if sub else []
        a.sup = [pdf2md.Atom("glyph", glyph(sup, x1, x1 + 3.8, 321.4, 7.6, "Palatino-Roman"))] if sup else []
        a.x1 = x1 + 3.8 if sub or sup else x1
        return a

    # "m₁v₁²", Adams p. 73: the m carries an index, it is no letter of a word.
    assert pdf2md.atom_kind([atom("m", 100, 107.8, sub="1"), atom("v", 111.6, 116.6, "1", "2")], 1) == "math"
    # "_al_³": the note's call hangs on the last letter of an italic word.
    assert pdf2md.atom_kind([atom("a", 100, 105), atom("l", 105, 108, sup="3")], 1) == "prose"


def test_an_upright_letter_against_a_symbol_is_the_formulas_and_a_wide_gap_ends_one():
    def atoms(*specs):
        return [pdf2md.Atom("space", glyph(" ", x0, x1, 232.4, font="Palatino-Roman")) if c == " "
                else pdf2md.Atom("glyph", glyph(c, x0, x1, 232.4, font=font)) for c, x0, x1, font in specs]

    # "α ± iωd" (Adams, p. 32): the imaginary unit is set upright, against the ω.
    row = atoms(("±", 345.2, 353.0, "MTSYN"), (" ", 353.0, 355.2, "Palatino-Roman"),
                ("i", 355.2, 358.1, "Palatino-Roman"), ("ω", 358.2, 365.2, "MTGU"))
    assert pdf2md.atom_kind(row, 2) == "neutral"
    # "forω": the letter ends a word.
    word = atoms(("o", 280.0, 285.4, "Palatino-Roman"), ("r", 285.4, 289.4, "Palatino-Roman"),
                 ("ω", 289.5, 296.5, "MTGU"))
    assert pdf2md.atom_kind(word, 1) == "prose"
    # "k δ = 0" and "F =", two labels 0.8 em apart (Adams, p. 31), are two formulas.
    labels = atoms(("k", 135.0, 140.1, "WarnockPro-It"), ("δ", 140.1, 144.0, "MT-Symbol"),
                   ("=", 152.0, 157.0, "MT-Symbol"), ("0", 160.0, 164.0, "WarnockPro"),
                   ("F", 171.9, 176.6, "WarnockPro-It"), ("=", 179.0, 184.0, "MT-Symbol"))
    assert [[a.base.c for a in part] for part in pdf2md.split_gaps(labels)] == [["k", "δ", "=", "0"], ["F", "="]]


# --- bars drawn over letters -----------------------------------------------------------


def covered(marks, rules, zone=(0, 0, 600, 800)):
    """What the bars of a zone cover, from the left. Marks as (character, left, right, baseline, size, top of its ink,
    and its foot where that is not the baseline)."""
    ink = [(c, (x0, top, x1, foot[0] if foot else oy), oy, size) for c, x0, x1, oy, size, top, *foot in marks]
    found = pdf2md.drawn_bars(ink, (list(rules), []), zone)
    return ["".join(ink[i][0] for i in places) for _, places in sorted(found, key=lambda bar: bar[0][0][1])]


def outline(y, x0, x1):
    """A bar as Elsevier's articles draw it, the outline of a thin rectangle: two strokes."""
    return [(y, x0, x1), (y + 0.3, x0, x1)]


def test_a_bar_is_told_from_the_rule_of_a_fraction():
    # "D = (ε̄ₚ/ε̄_f)" (Li 2022, K418, p. 4): each letter has its bar, and the rule none.
    line = [("D", 82.7, 88.5, 597.3, 8, 592.1), ("=", 90.7, 96.8, 597.3, 8, 594.3), ("(", 99, 102.1, 597.3, 8, 591.3),
            (")", 108.7, 111.8, 597.3, 8, 591.3)]
    parts = [("ε", 102.1, 105.6, 591.8, 8.2, 588.1), ("p", 105.6, 108.2, 593, 5.2, 590.7),
             ("ε", 102.4, 105.9, 602.7, 8.2, 598.9), ("f", 106, 107.7, 604, 5.2, 600.4)]
    over, rule, under = outline(586.8, 102.1, 105.6), outline(595.1, 102.1, 108.7), outline(597.7, 102.4, 106)
    assert covered(line + parts, over + rule + under) == ["ε", "ε"]
    # A rule as wide as the letter under it, and as near: the line of its neighbours passes on it.
    tall, near = ("E", 102.4, 107.6, 602.7, 8, 597.3), outline(595.1, 102.4, 107.6)
    assert covered([*line, tall], near) == []
    # Without them, the numerator that stands on it does. It is a bar where nothing does, or where the line above runs on.
    above = ("a", 103, 107, 591, 8, 587.3)
    assert covered([above, tall], near) == [] and covered([tall], near) == ["E"]
    assert covered([above, ("b", 108.5, 113, 591, 8, 586), tall], near) == ["E"]
    # The numerator may be a little wider than the rule, and a word stand on its line, further off.
    assert covered([("m", 101.4, 108.6, 591, 8, 587.3), tall], near) == covered([above, ("b", 160, 165, 591, 8, 586), tall], near) == []
    # "3M/(EI)", a bar over "EI" (LS-DYNA, theory manual, p. 214): the rule comes between the bar and the numerator.
    beam = [("=", 277.7, 286.8, 299.2, 12, 294.5), ("3", 290.2, 296.1, 290.5, 12, 282.3), ("M", 296.2, 307.5, 290.5, 12, 282.2),
            ("(", 290.2, 295.2, 309.4, 12, 301.4), ("E", 295.2, 302.5, 309.4, 12, 301.1), ("I", 302.5, 306.5, 309.4, 12, 301.1),
            (")", 307.2, 312.3, 309.4, 12, 301.4), ("x", 312.2, 317, 312.1, 8.5, 308)]
    assert covered(beam, [(296.2, 290.2, 317.5), (299.3, 295.2, 307.1)]) == ["EI"]
    # A high numerator, "= ∂u/∂D" and its brace (LS-DYNA Vol. II, p. 153): nothing is beside the denominator.
    rate = [("=", 315.8, 324.9, 181.1, 12, 176.4), ("⎨", 300, 306, 209.8, 12, 195.5), ("∂", 329.5, 336.4, 190.7, 12, 181.9),
            ("u", 336.4, 343, 190.7, 12, 184.9), ("∂", 330.8, 337.7, 209.8, 12, 201), ("D", 337.7, 347, 209.8, 12, 201.5)]
    assert covered(rate, [(199.2, 329.5, 348.4)]) == []
    # Fractions side by side: "1/c ∂g/∂σ" (Z-mat, p. 166), and "1/X² + 1/Y²" (LS-DYNA Vol. II, p. 1175).
    flow = [("1", 136.6, 142, 614.6, 10.9, 607.4), ("∂", 145.5, 151.3, 614.6, 10.9, 606.8), ("g", 152, 157.2, 614.6, 10.9, 609.8),
            ("c", 136.9, 141.6, 629.5, 10.9, 624.7), ("∂", 144.4, 150.2, 629.5, 10.9, 621.7), ("σ", 150.8, 158.3, 629.5, 10.9, 624.6)]
    assert covered(flow, [(619.3, 136.6, 142), (619.3, 144.4, 158.7)]) == []
    sides = [("1", 399.4, 405.3, 392.6, 12, 384.3), ("X", 395.2, 403.8, 410.6, 12, 402.3), ("2", 404.3, 409.1, 406.4, 8.5, 400.6),
             ("1", 427.9, 433.9, 392.6, 12, 384.3), ("Y", 424.1, 432.1, 410.6, 12, 402.2), ("2", 432.6, 437.4, 406.4, 8.5, 400.6)]
    assert covered(sides, [(398.3, 395.2, 409.6), (398.3, 424.1, 437.8)]) == []


def test_a_bar_may_stand_close_under_the_line_above():
    # Two rows of a column (LS-DYNA, theory manual, p. 70): the one above runs on past the bar.
    rows = [("γ", 302.5, 309.7, 565.6, 12, 559.8), ("2", 309.7, 314.5, 569.6, 8.5, 563.8), ("ς", 315, 320.7, 565.6, 12, 559.8),
            ("γ", 302, 309.2, 581.3, 12, 575.5), ("2", 309.2, 314, 585.4, 8.5, 579.5), ("ξ", 314.5, 320, 581.3, 12, 572.7)]
    assert covered(rows, [(573.7, 302, 309.2)]) == ["γ"]
    # A list of symbols (Xie 2023, p. 2): each is alone on the line of its meaning, the one above nearer than a numerator climbs.
    listed = [("σ", 49.4, 53.4, 546.3, 8.2, 542.6), ("h", 53.7, 56.6, 547.7, 5.6, 543.6),
              ("σ", 49.4, 53.4, 556.8, 8.2, 553.1), ("L", 53.7, 56.6, 558, 5.6, 554.2)]
    meaning = [("A", 85.3, 90.7, oy, 8, oy - 5.5) for oy in (546.3, 556.8)]
    assert covered(listed + meaning, outline(541.4, 49.4, 57.1) + outline(551.8, 49.4, 57.1)) == ["σh", "σL"]
    # Without its meaning, the lower one is a denominator.
    assert covered(listed, outline(541.4, 49.4, 57.1) + outline(551.8, 49.4, 57.1)) == ["σh"]
    # A dot stands on the bar as on the letter (Li 2022, K418, p. 7).
    assert covered([("˙", 63.8, 66, 392.9, 8, 387.6, 388.5), ("u", 62.9, 66.9, 394.6, 8, 391.1)], outline(389.9, 62.9, 66.9)) == ["u"]
    # A combining accent is no letter of its own (LS-DYNA Vol. II, p. 1828), even where its ink reaches the bar.
    assert covered([("ε", 388.4, 393.8, 286.1, 12, 280.3), ("\u0307", 393.8, 393.8, 286.1, 12, 278.2, 279.4)], [(278.5, 388.4, 393.7)]) == ["ε"]
    # Just under a word of that line, the stroke underlines it.
    words = [(c, x, x + 5, 100, 10, 95.5) for c, x in (("s", 95), ("a", 100), ("t", 105), ("u", 113))]
    for y, found in ((102, []), (104, ["v2"])):
        assert covered([*words, ("v", 100, 105, y + 7, 10, y + 2.5), ("2", 105, 108, y + 7, 10, y + 1.5)], [(y, 100, 108)]) == found


def test_a_line_of_the_layout_is_no_bar():
    def under(*rules, letters="E", size=10, top=93, width=6, before=()):
        """Letters of this width set from x = 100, a point under the rules."""
        marks = [(c, 100 + width * k, 100 + width * (k + 1), 100, size, top) for k, c in enumerate(letters)]
        return covered([*before, *marks], rules or [(92, 100, 100 + width * len(letters))])

    assert under() == ["E"] and under(letters="TUS") == ["TUS"] and under(letters="E2") == ["E2"]
    # Under a line of text, further than a numerator climbs. By its exponent, or by a text of another column.
    for mark in (("x", 100, 106, 80, 10, 75), ("n", 106, 111, 94, 7, 91), ("x", 300, 305, 94, 10, 89.5)):
        assert under(before=[mark]) == ["E"], mark
    # Longer or shorter than what it covers, on either side, or too far above it.
    assert under((92, 97, 106)) == under((92, 100, 109)) == under((92, 103, 106)) == under(top=95.5) == []
    # A word, a row of signs, or a line as long as one of text.
    assert under(letters="TUSK") == under(letters="+=") == []
    assert under(letters="⊗") == ["⊗"] and under(letters="\ufffd") == ["\ufffd"]
    assert under(letters="a+b", width=19.5) == ["a+b"] and under(letters="a+b", width=20.5) == []
    # Through the letter, or a second line through it: the grid of a chart.
    assert under((94.5, 100, 106)) == under((92, 100, 106), (97, 90, 200)) == []
    # A piece of a broken line. Two bars side by side are shorter.
    assert under((92, 100, 121), (92, 121.5, 142), letters="a+b", width=7) == []
    assert under((92, 100, 106), (92, 106.5, 112), letters="ab") == ["a", "b"]


def set_barred(page, x, y, text, size=10, font="MI", index="", dot=False):
    """Sets letters, and an index if any, under a bar drawn just above them, the outline of a thin rectangle: two strokes.
    A dot may stand on the bar. Returns where they end."""
    face = pymupdf.Font(MATH_FONTS.get(font, (None, font))[1])
    top = y - size * (max(face.glyph_bbox(ord(c)).y1 for c in text) + 0.12)
    end = set_text(page, x, y, text, size, font)
    if index:
        end = set_text(page, end, y + 0.2 * size, index, 0.7 * size, font)
    for height in (top, top + 0.3):
        page.draw_line((x, height), (end, height), width=0.3)
    if dot:
        ink = pymupdf.Font("tiro").glyph_bbox(ord("˙")) * size
        set_text(page, (x + end - ink.x0 - ink.x1) / 2, top - 1 + ink.y0, "˙", size, "MR")
    return end


def test_the_bar_of_a_root_is_that_of_no_letter():
    page = pymupdf.open().new_page()
    math_fonts(page)
    set_root(page, 100, 120, "2a")
    set_barred(page, 100, 160, "a", 12)
    drawn = pdf2md.page_ink(page), pdf2md.math_strokes(page)
    assert [bar[0][0] > 130 for bar, _ in pdf2md.drawn_bars(*drawn, tuple(page.rect))] == [True]
    # "1/√2", the sign named "p" by its font (Chianese 2013, p. 78), or by nothing.
    half = [("1", 263.2, 268.6, 399.1, 10.9, 391.9), ("2", 267.7, 273.2, 415.2, 10.9, 407.9)]
    rules = [(403.8, 258.6, 273.2), (406, 267.7, 273.2)]
    for sign in "p\ufffd":
        assert covered([*half, (sign, 258.6, 267.7, 406.2, 10.9, 405.8, 416.7)], rules) == []
    # A letter or a bracket that rises as high before the bar is no sign: it stands on the line.
    for before in (("f", 94, 100, 100, 10, 91.9), ("p", 94, 100, 100, 10, 95, 103), ("(", 96, 100, 100, 10, 91.9, 103)):
        assert covered([before, ("E", 100, 106, 100, 10, 93)], [(92, 100, 106)]) == ["E"], before


def test_an_arrow_is_no_rule():
    def rules(*lines):
        page = pymupdf.open().new_page()
        for line in lines:
            page.draw_line(line[:2], line[2:], width=0.5)
        return [tuple(round(v, 1) for v in rule) for rule in pdf2md.math_strokes(page)[0]]

    # The vector of a diagram, its head in two strokes (Adams, Rotating Machinery Vibration, p. 405).
    shaft, head = (113.1, 160.6, 129.6, 160.6), [(128.3, 163.2, 129.2, 160.6), (129.2, 160.6, 128.3, 158.1)]
    assert rules(shaft, *head) == [] and rules(shaft) == [(160.6, 113.1, 129.6)]
    # Half a head, one that comes before the end of the stroke, or one beside it: a rule all the same.
    for others in (head[:1], [(a - 1.5, b, c - 1.5, d) for a, b, c, d in head], [(128.3, 163.2, 129.2, 161.6), (129.2, 161.6, 128.3, 159.1)]):
        assert len(rules(shaft, *others)) == 1, others


def row_formulas(page, *box):
    """The formulas read in a box of a page, from its characters, its strokes and its accents."""
    blocks = pdf2md.raw_text_blocks(page)
    rows = pdf2md.box_rows(blocks, pymupdf.Rect(box), pdf2md.math_strokes(page), pdf2md.drawn_accents(page, blocks))
    return [pdf2md.latex_of(run) for _, atoms in rows for run in pdf2md.formula_runs(atoms)]


def test_a_letter_is_written_with_the_bar_drawn_over_it():
    page = pymupdf.open().new_page()
    math_fonts(page)

    def line(y, *parts):
        """A line of text: words as they are, letters under a bar as (letters, index under it, index beside it)."""
        x = set_text(page, 72, y, "of ")
        for part in parts:
            if isinstance(part, str):
                x = set_text(page, x, y, part)
                continue
            letters, under, beside = part
            x = set_barred(page, x, y, letters, index=under)
            x = set_text(page, x, y + 2, beside, 7, "MI") if beside else x
        return row_formulas(page, 70, y - 9, 500, y + 4)

    assert line(100, "the stress ", ("σ", "", "h"), " and the strain ", ("ε", "", ""), " there") == [r"\bar{\sigma}_{h}", r"\bar{\varepsilon}"]
    # Even where the box is drawn around the letters, below the bars.
    assert row_formulas(page, 70, 95.5, 500, 104) == [r"\bar{\sigma}_{h}", r"\bar{\varepsilon}"]
    # The bar covers the index too (Xie 2023, p. 3), or two letters (LS-DYNA, theory manual, p. 214).
    assert line(130, "the mean ", ("σ", "h", ""), " and the beam ", ("EI", "", ""), " there") == [r"\overline{\sigma_{h}}", r"\overline{EI}"]
    # An index beyond the bar is that of the whole. No formula is written where the bar covers a part of the index only.
    assert line(160, "the mean ", ("σ", "h", "m"), " and the beam ", ("EI", "", "m"), " there") == [None, r"\overline{EI}_{m}"]
    # A dot over the bar of two letters is that of neither: it stays beside them.
    set_text(page, set_barred(page, set_text(page, 72, 190, "the rate "), 190, "EI", dot=True), 190, " there")
    assert row_formulas(page, 70, 178, 500, 194) == [r"\overline{EI}"]


def test_a_bar_goes_with_its_letter_through_a_formula():
    page = pymupdf.open().new_page()
    math_fonts(page)
    x = set_text(page, 72, 100, "its ratio ")
    # "ε̄ₚ/ε̄_f": three rules, the middle one alone is that of the fraction.
    left = x + 1
    end = set_text(page, set_barred(page, left, 93, "ε"), 95, "p", 7, "MI")
    set_text(page, set_barred(page, left, 107, "ε"), 109, "f", 7, "MI")
    page.draw_line((left - 1, 97.5), (end + 1, 97.5), width=0.5)
    x = set_text(page, end + 1, 100, " = ", font="MR")
    # A dot over a bar, the rate of a mean: it stands on the bar, away from its letter.
    set_text(page, set_barred(page, x, 100, "ε", dot=True), 102, "p", 7, "MI")
    assert row_formulas(page, 70, 82, 500, 112) == [r"\frac{\bar{\varepsilon}_{p}}{\bar{\varepsilon}_{f}}=\dot{\bar{\varepsilon}}_{p}"]
    # Under a root, whose bar is another.
    x = set_text(page, 72, 160, "or ")
    sign = pymupdf.Font("tiro").glyph_bbox(ord("√")) * 14
    set_text(page, x, 160, "√", 14, "MR")
    end = set_text(page, set_barred(page, x + sign.x1, 160, "a"), 160, "+b", font="MI")
    page.draw_line((x + sign.x1, 160 - sign.y1), (end, 160 - sign.y1), width=0.5)
    assert row_formulas(page, 70, 145, 500, 165) == [r"\sqrt{\bar{a}+b}"]
    # In a text whose font is not that of formulas, the bar alone makes one.
    set_text(page, set_barred(page, set_text(page, 72, 200, "the mean "), 200, "s", font="tiit"), 200, " there")
    assert row_formulas(page, 70, 188, 500, 204) == [r"\bar{s}"]


# --- bars drawn under letters ----------------------------------------------------------


def underlined(marks, rules, over=None, zone=(0, 0, 600, 800)):
    """What the bars under the letters of a zone cover, from the left. Marks as in `covered`; `over`: the bars over letters, those
    `drawn_bars` finds unless given."""
    ink = [(c, (x0, top, x1, foot[0] if foot else oy), oy, size) for c, x0, x1, oy, size, top, *foot in marks]
    strokes = list(rules), []
    found = pdf2md.drawn_underlines(ink, strokes, zone, pdf2md.drawn_bars(ink, strokes, zone) if over is None else over)
    return ["".join(ink[i][0] for i in places) for _, places in sorted(found, key=lambda bar: bar[0][0][1])]


def test_a_bar_under_a_letter_is_told_from_the_rule_of_a_fraction():
    # A vector of a text, "V̲" (Maziere 2007, p. 31), its bar longer than the letter.
    vector, bar = ("V", 350.9, 358.3, 591.8, 10.9, 584.3), (593.4, 350.9, 361.1)
    assert underlined([vector], [bar]) == ["V"]
    # Under it, the next line of the text, or what hangs from the bar: it is the rule of a fraction.
    under = ("h", 352, 358, 605.4, 10.9, 597.7)
    text = [("s", 340.7, 345, 605.4, 10.9, 600.5), ("e", 345.6, 350.4, 605.4, 10.9, 600.5), under]
    assert underlined([vector, *text], [bar]) == ["V"] and underlined([vector, under], [bar]) == []
    # Beside others on its line, the letter is of a text: only what is nearer than the next line hangs from it.
    beside = ("=", 366, 374.5, 591.8, 10.9, 587.8)
    assert underlined([vector, beside, under], [bar]) == ["V"]
    assert underlined([vector, beside, ("h", 352, 358, 603.7, 10.9, 596)], [bar]) == []
    # Neither those further along or on another line, nor the letter that comes beside the stroke in the next line.
    assert underlined([vector, ("=", 380, 388.5, 591.8, 10.9, 587.8), under], [bar]) == []
    assert underlined([vector, ("=", 366, 374.5, 597, 10.9, 593), under], [bar]) == []
    assert underlined([vector, ("h", 360, 366, 605.4, 10.9, 597.7)], [bar]) == ["V"]


def test_the_rule_of_a_fraction_is_no_bar_under_its_numerator():
    # The exponent before a fraction may be on the line of the numerator (University Physics, p. 281).
    assert underlined([("1", 302.1, 306.1, 247.8, 8, 242.4), ("3", 312.8, 317.8, 247.8, 10, 241.1), ("2", 312.8, 317.8, 260.4, 10, 253.6)],
                      [(249.1, 312.2, 318.4)]) == []
    # So may be a piece of the bars around it, "|Sᵤₜ/σ|" (Peterson, p. 74).
    ratio = [("S", 339.1, 342.7, 147.5, 7.2, 142.6), ("u", 342.7, 345.7, 149.3, 6, 146.6), ("t", 345.7, 347.4, 149.3, 6, 146), ("σ", 339.9, 343.7, 157.6, 7.2, 154.5)]
    assert underlined([("|", 334.7, 337.9, 147.5, 10, 142.1, 148.1), *ratio], [(150.3, 339.1, 348)]) == []
    # The brace after a fraction, on the line of the denominator, makes no text of both (LS-DYNA, theory manual, p. 254).
    force = [("f", 255.6, 258.9, 289.3, 12, 280.5, 292.6), ("l", 256.6, 259.9, 306, 12, 297.2)]
    assert underlined([*force, ("{", 265.9, 273, 306, 12, 298.8)], [(295, 255.6, 260.9)]) == []
    assert underlined([*force, ("a", 262, 267, 306, 12, 300.2)], [(295, 255.6, 260.9)]) == ["f"]
    # Fractions side by side: the other numerator is no neighbour on a line of text.
    sides = [("a", 100, 105, 100, 10, 95.5), ("b", 100, 105, 113, 10, 106), ("c", 110, 114.5, 100, 10, 95.5), ("d", 110, 115, 113, 10, 106)]
    assert underlined(sides, [(102, 99.5, 105.5), (102, 109.5, 115.5)]) == []
    # The denominator may have a bar over it, as wide as the rule (Li 2022, K418, p. 4, has one on either side).
    assert underlined([("x", 102.4, 106, 593.4, 8, 589.7), ("ε", 102.4, 105.9, 602.7, 8.2, 598.9)],
                      outline(595.1, 102.2, 106.2) + outline(597.7, 102.4, 106)) == []
    # That of a root covers a part of it: what is under the root still hangs from the rule.
    assert underlined([("a", 100, 105, 100, 10, 95.5), ("b", 105, 110, 100, 10, 93), ("√", 100, 105, 105, 10, 104, 114.5), ("2", 105, 110, 113.5, 10, 107)],
                      [(102, 99.5, 110.5), (104, 105, 110.5)]) == []
    # A letter of the numerator has its bar, and one of the denominator, "∂f̲/∂u̲" (Maziere 2007, p. 31): the rule comes between them.
    rate = [("∂", 100, 105, 100, 10, 93), ("f", 105, 109, 100, 10, 93), ("∂", 100, 105, 111.5, 10, 105), ("u", 105, 110, 111.5, 10, 107)]
    assert underlined(rate, [(102, 105, 109.4), (104, 99.5, 110.5), (113, 105, 110.4)]) == ["f", "u"]
    # A sign without a name, as tall as an integral, under the null vector (p. 30).
    assert underlined([("0", 190.6, 196.8, 568.3, 10.9, 561.1), ("\ufffd", 190.6, 196.6, 576.6, 10.9, 576.6, 600.8)], [(569.8, 190.6, 196.8)]) == ["0"]


def test_a_bar_goes_under_a_letter_and_its_index():
    # "T̲ᵢ" (Maziere 2009, Part I, p. 3): the index alone is against the bar.
    load = [("T", 275, 279.5, 285.4, 8, 279.5), ("i", 281.1, 283, 286.8, 6.1, 282.1)]
    assert underlined(load, [(288.3, 274.6, 283.8)]) == ["Ti"]
    # Its letter tells on which line it is.
    assert underlined([*load, ("=", 288, 293, 285.4, 8, 282), ("a", 276, 280, 297.5, 8, 294)], [(288.3, 274.6, 283.8)]) == ["Ti"]
    # "σ̲ᵢⱼ" (LS-DYNA, theory manual, p. 205): Word slides the index under its letter, past the bar.
    stress = [("σ", 205.2, 212.2, 151.8, 12, 145.9), ("i", 212.2, 214.9, 154.7, 8.5, 149), ("j", 214.9, 217.7, 154.7, 8.5, 149, 157)]
    assert underlined(stress, [(153.7, 205.2, 213.2)]) == ["σ"]
    # The line of a text goes through its tails.
    page = [(c, 100 + 6 * k, 106 + 6 * k, 100, 10, 93, *foot) for k, (c, *foot) in enumerate((("P",), ("a",), ("g", 102)))]
    assert underlined(page, [(101.2, 100, 118)]) == [] and underlined(page, [(103, 100, 118)]) == ["Pag"]


def test_a_line_of_the_layout_is_no_bar_under_a_letter():
    def above(*rules, letters="E", width=6, after=(), **more):
        """Letters of this width set from x = 100 on the line y = 100, two points above the rules."""
        marks = [(c, 100 + width * k, 100 + width * (k + 1), 100, 10, 93) for k, c in enumerate(letters)]
        return underlined([*marks, *after], rules or [(102, 100, 100 + width * len(letters))], **more)

    assert above() == ["E"] and above(letters="T2") == ["T2"] and above(letters="⊗") == ["⊗"]
    # A thick bar is two strokes. The line above the letter is not under it.
    assert above((102, 100, 106), (102.4, 100, 106)) == ["E"] == above(after=[("x", 100, 106, 88, 10, 83)])
    # Longer or shorter than what it covers, on either side, too far under it, or through it.
    for rule in ((102, 97.2, 106), (102, 100, 108.8), (102, 102.8, 106), (102, 100, 103.2), (102.9, 100, 106), (99.6, 100, 106)):
        assert above(rule) == ["E"], rule
    for rule in ((102, 96.8, 106), (102, 100, 109.2), (102, 103.2, 106), (102, 100, 102.8), (103.1, 100, 106), (99.4, 100, 106)):
        assert above(rule) == [], rule
    # A word, a row of signs, or a line as long as one of text.
    assert above(letters="TUSK") == above(letters="+=") == above(letters="a+b", width=20.5) == [] != above(letters="a+b", width=19.5)
    # A piece of a line, on either side; two bars apart are not, nor what is drawn at another height.
    assert above((102, 100, 106), (102, 106.5, 140)) == above((102, 100, 106), (102, 60, 99.5)) == [] != above((102, 100, 106), (103, 106.5, 140))
    assert above((102, 100, 106), (102, 107.5, 113.5), letters="E", after=[("F", 107.5, 113.5, 100, 10, 93)]) == ["E", "F"]
    # The bar over a letter of the next line.
    lower = [("a", 95, 99.5, 110.5, 10, 106), ("E", 100, 106, 110.5, 10, 103.5), ("b", 106.5, 111, 110.5, 10, 103)]
    assert above(after=lower, over=[]) == ["E"] and above(after=lower, over=[([(102, 100, 106)], [2])]) == []


def set_underlined(page, x, y, text, size=10, font="MI", index="", gap=0.0, more=0.0):
    """Sets letters, and an index if any, over a bar drawn just under them, as TeX does: `gap` ems before the index, the bar `more` ems
    longer. Returns where the bar ends."""
    face = pymupdf.Font(MATH_FONTS.get(font, (None, font))[1])
    foot = y - size * min(0, *(face.glyph_bbox(ord(c)).y0 for c in text))
    end = set_text(page, x, y, text, size, font)
    if index:
        end, foot = set_text(page, end + gap * size, y + 0.18 * size, index, 0.7 * size, font), foot + 0.18 * size
    page.draw_line((x, foot + 0.14 * size), (end + more * size, foot + 0.14 * size), width=0.4)
    return end + more * size


def test_a_letter_is_written_with_the_bar_drawn_under_it():
    page = pymupdf.open().new_page()
    math_fonts(page)

    def line(y, *parts):
        """A line of text: words as they are, letters over a bar as (letters, index over it, index beside it)."""
        x = set_text(page, 72, y, "of ")
        for part in parts:
            if isinstance(part, str):
                x = set_text(page, x, y, part)
                continue
            letters, above, beside = part
            x = set_underlined(page, x, y, letters, index=above, more=0.2)
            x = set_text(page, x + 0.5, y + 3, beside, 7, "MI") if beside else x
        return row_formulas(page, 70, y - 9, 500, y + 0.5)

    # The box may be drawn around the letters, above the bars.
    assert line(100, "the vector ", ("V", "", "i"), " and the load ", ("f", "", ""), " there") == [r"\underline{V}_{i}", r"\underline{f}"]
    # The bar covers the index too, or not that of both (Maziere 2009, Part I, p. 3), or two letters.
    assert line(130, "the load ", ("T", "i", ""), " and the first ", ("T", "i", "k"), " or ", ("EI", "", ""), " there") == [
        r"\underline{T_{i}}", r"\underline{T_{i}}_{k}", r"\underline{EI}"]
    # What comes after two letters under a bar is the index of both.
    assert line(145, "the beam ", ("EI", "", "m"), " there") == [r"\underline{EI}_{m}"]
    # A bar over it as well. Over one of the two letters, no formula says it.
    x = set_text(page, 72, 160, "the mean ")
    end = set_barred(page, x, 160, "a")
    set_underlined(page, x, 160, "a")
    x = set_text(page, end, 160, " and ")
    set_underlined(page, set_barred(page, x, 160, "b") - pymupdf.Font("tiit").text_length("b", fontsize=10), 160, "bc")
    assert row_formulas(page, 70, 148, 500, 164) == [r"\underline{\bar{a}}", None]


def test_a_bar_under_a_letter_goes_with_it_through_a_formula():
    page = pymupdf.open().new_page()
    math_fonts(page)
    # "∂f̲/∂u̲": three rules, that of the fraction in the middle.
    left = set_text(page, 72, 100, "its rate ") + 1
    set_underlined(page, set_text(page, left, 94, "∂", font="MR"), 94, "f")
    end = set_underlined(page, set_text(page, left, 108, "∂", font="MR"), 108, "u")
    page.draw_line((left - 1, 98.8), (end + 1, 98.8), width=0.4)
    set_text(page, end + 2, 100, "= 0", font="MR")
    assert row_formulas(page, 70, 82, 500, 114) == [r"\frac{\partial\underline{f}}{\partial\underline{u}}=0"]


def test_an_accent_goes_on_a_letter_with_a_bar_under_it():
    page = pymupdf.open().new_page()
    math_fonts(page)
    dot = pymupdf.Font("tiro").glyph_bbox(ord("˙")) * 10
    x = set_text(page, 72, 100, "its rate ")
    end = set_underlined(page, x, 100, "x")
    set_text(page, (x + end - dot.x0 - dot.x1) / 2, 95, "˙", font="MR")
    set_text(page, end, 100, " there")
    assert row_formulas(page, 70, 85, 500, 104) == [r"\dot{\underline{x}}"]


def test_an_underlined_text_is_no_formula():
    page = pymupdf.open().new_page()
    math_fonts(page)

    def line(y, letters, font, before="the point ", after=" of a disc", other="helv"):
        x = set_text(page, 72, y, before, font=other)
        set_text(page, set_underlined(page, x, y, letters, font=font), y, after, font=other)
        return row_formulas(page, 70, y - 14, 500, y + 4)

    # In a font of the text, one letter in italic or in bold is a variable, and "0" the null vector.
    assert line(100, "x", "tiit") == [r"\underline{x}"] and line(120, "x", "tibo") == [r"\underline{\mathbf{x}}"]
    assert line(140, "0", "helv") == [r"\underline{0}"]
    # The link of a figure, letters in upright, or several of them, or a sign.
    assert line(160, "2", "helv") == line(180, "x", "helv") == line(200, "xy", "tiit") == line(210, "x y", "tiit") == line(220, "2", "tibo") == []
    # The first letter of a word, or the last figure of a number; not what is set against a bracket, or before a letter in another style.
    assert line(240, "M", "tiit", after="ulti", other="tiit") == line(260, "0", "helv", "1") == []
    assert line(280, "x", "tiit", "(", ")", "tiit") == [r"(\underline{x})"] and line(300, "x", "tibi", after="dv", other="tiit") == [r"\underline{\boldsymbol{x}}"]
    # Nor a letter alone between words in its style, whatever the line above it.
    set_text(page, 72, 310, "the line above is in italic as well", font="tiit")
    assert line(320, "x", "tiit", "the point ", " of", "tiit") == [r"\underline{x}"]


def test_the_index_of_a_letter_with_a_bar_under_it_is_set_lower():
    page = pymupdf.open().new_page()
    math_fonts(page)
    # "f̲ᵢ" (Maziere 2007, p. 31): past the bar, and as near to the next line of the text as to its own.
    x = set_text(page, 72, 100, "the loads ")
    x = set_text(page, set_underlined(page, x, 100, "f", more=0.1) + 1.8, 104.4, "i", 7, "MI")
    set_text(page, x, 100, " and others")
    set_text(page, 72, 112.4, "do not depend on what comes there")
    assert row_formulas(page, 70, 90, 500, 116) == [r"\underline{f}_{i}"]
    # In the font of the text, the index is after a space: inside the bar, and past it (Maziere 2009, Part I, p. 3).
    x = set_text(page, 72, 150, "the loads ")
    x = set_underlined(page, x, 150, "T", font="tibi", index="i", gap=0.2)
    set_text(page, x + 1, 153.9, "0", 7, "tiro")
    set_text(page, x + 9, 150, "on the disc")
    assert row_formulas(page, 70, 140, 500, 156) == [r"\underline{\boldsymbol{T}_{\boldsymbol{i}}}_{0}"]
    # Without a bar, a space ends the script. So does a wider one after the bar.
    x = set_text(page, set_text(page, 72, 180, "the "), 180, "x", font="MI")
    set_text(page, set_text(page, x + 2, 183.9, "0", 7, "tiro") + 4, 180, "on the disc")
    assert row_formulas(page, 70, 170, 500, 186) == ["x"]

    def after(y, right, down, size=7):
        """What is read where a "0" comes to the right of the bar, and under the line."""
        x = set_text(page, 72, y, "the loads ")
        x = set_underlined(page, x, y, "T", font="tibi")
        set_text(page, set_text(page, x + right, y + down, "0", size, "tiro") + 4, y, "on the disc")
        return row_formulas(page, 70, y - 10, 500, y + 14)

    assert after(210, 2, 3.9) == [r"\underline{\boldsymbol{T}}_{0}"]
    # Nor is what stands on the line an index, what is as large as the letter, or what is set in the next line.
    assert after(240, 7, 3.9) == after(270, 2, 0) == after(300, 2, 3.9, 10) == after(330, 2, 9) == [r"\underline{\boldsymbol{T}}"]
    # What comes before the bar is not past it: a sign set apart from "F" is no index of it.
    x = set_text(page, set_text(page, set_text(page, 72, 360, "the sum "), 360, "F", font="MI"), 360, " ")
    set_text(page, set_underlined(page, set_text(page, x, 363.5, "2", 7, "tiro"), 360, "V", font="tibi"), 360, " on the disc")
    assert not any("F_" in latex for latex in row_formulas(page, 70, 350, 500, 366))
    # In lines as near to each other as this, the nearest letter has it.
    for y, script, shift in ((420, "1", 4.4), (431, "2", -4.1)):
        x = set_underlined(page, set_text(page, 72, y, "the vector "), y, "V", font="tibi")
        set_text(page, set_text(page, x + 1, y + shift, script, 7, "tiro") + 2, y, " is the speed of the point")
    assert row_formulas(page, 70, 410, 500, 436) == [r"\underline{\boldsymbol{V}}_{1}", r"\underline{\boldsymbol{V}}^{2}"]
    # After a bar over a letter, what is as low is the exponent of the next line.
    x = set_barred(page, set_text(page, 72, 390, "the mean "), 390, "x")
    set_text(page, 72, 401, "and the")
    set_text(page, x + 0.5 - pymupdf.Font("tiit").text_length("a", fontsize=10), 401, "a", font="tiit")
    set_text(page, x + 0.5, 397, "2", 7, "tiro")
    assert row_formulas(page, 70, 380, 500, 405)[0] == r"\bar{x}"


def test_what_a_formula_leaves_of_a_line_keeps_its_height():
    def line(*chars):
        """A line of MuPDF, one span a character: (character, left, top, bottom, baseline)."""
        spans = [{"bbox": (x, y0, x + 5, y1), "origin": (x, oy), "size": 7, "flags": 4, "char_flags": 16, "font": "F",
                  "chars": [{"c": c, "bbox": (x, y0, x + 5, y1), "origin": (x, oy)}]} for c, x, y0, y1, oy in chars]
        return [{"type": 0, "lines": [{"bbox": (chars[0][1], min(c[2] for c in chars), chars[-1][1] + 5, max(c[3] for c in chars)), "spans": spans}]}]

    def left(blocks, *gone):
        return pdf2md.page_dict(blocks, {(0, 0, s, 0) for s in gone})[0]["lines"][0]["bbox"]

    # The "∼" set under a letter that a formula took elsewhere (Maziere 2009, Part I, p. 2): alone, it would tie its line to the next one.
    tilde = line(("∼", 344, 544.8, 546.2, 547.6), ("(", 353, 536.1, 543.6, 542.1), ("x", 358, 537.6, 542.1, 542.1))
    assert left(tilde, 1, 2) == (344, 536.1, 349, 546.2)
    # What stands on the line has its own height, whatever is taken beside it: a tall bracket, or the index before a word.
    tall = line((",", 344, 541.2, 543.3, 542.1), ("(", 353, 530, 552, 542.1))
    word = line(("i", 344, 539.5, 545.2, 545.2), ("a", 353, 537.6, 542.1, 542.1))
    assert left(tall, 1) == (344, 541.2, 349, 543.3) and left(word, 0) == (353, 537.6, 358, 542.1)


def test_a_reading_that_loses_a_bar_under_a_letter_is_seen():
    page = pymupdf.open().new_page()
    math_fonts(page)
    end = set_text(page, set_underlined(page, 100, 120, "σ"), 120, " = a + ", font="MR")
    set_underlined(page, end, 120, "b")
    drawn, zone = (pdf2md.page_ink(page), pdf2md.math_strokes(page)), (90, 100, 400, 130)

    def lost(latex, **more):
        return pdf2md.lost_bars(page, drawn, **{"zone": zone, "latex": latex, "under": True, **more})

    assert [lost(latex) for latex in (r"\underline {\sigma} = a + \underbar{b}", r"\underline{\sigma} = a + b", r"\sigma = a + b")] == [0, 1, 2]
    # A brace under a sum is no bar, nor is that over a letter. One too many says nothing, and what the page's text gives is not looked for.
    assert lost(r"\underbrace{\sigma} = \bar{a} + b") == 2 and lost(r"\underline{\sigma} = \underline{a} + \underline{b}") == 0
    assert lost(r"\sigma = a", given=[(end - 1, 100, 400, 130)]) == 1
    # Each kind is told by its own sign.
    assert lost(r"\sigma = a + b", under=False) == 0
    set_barred(page, set_text(page, 100, 160, "= ", font="MR"), 160, "a")
    set_underlined(page, set_text(page, 200, 160, "+ ", font="MR"), 160, "c")
    _, losses, _, _, _ = pdf2md.best_reading(page, (90, 140, 400, 170), "= a + c", lambda png, zone: None, (), (pdf2md.page_ink(page), pdf2md.math_strokes(page)))
    assert losses[3] == {"¯": 1, "_": 1} and pdf2md.losses_note("glm-ocr", *losses).endswith("it lacks the symbols ¯ _")


# Combining marks, and their widths in thousandths of an em: a piece of a bar, TeX's arrow, a wide tilde, and what has none.
# The last one is no accent: Word writes a row of it under a tall bracket.
ACCENTS = {"\u0305": 140, "\u20d7": 500, "\u0303": 1220, "\u0307": 0, "\u0338": 0, "\u0301": 0, "\u034f": 0}


def accent_font(page, name="Accents"):
    """A font of `ACCENTS`, "cour", that draws nothing: only the place and the width of a glyph count."""
    doc, font = page.parent, page.insert_font(fontname="cour")
    glyph, table = doc.get_new_xref(), doc.get_new_xref()
    for xref, stream in (glyph, b"0 0 d0"), (table, table_of({65 + k: sign for k, sign in enumerate(ACCENTS)}, digits=2)):
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, stream)
    doc.update_object(font, f"<</Type/Font/Subtype/Type3/Name/{name}/FontBBox[0 0 1000 1000]/FontMatrix[.001 0 0 .001 0 0]/Resources<<>>"
                            f"/FirstChar 65/LastChar {64 + len(ACCENTS)}/Widths[{' '.join(map(str, ACCENTS.values()))}]"
                            f"/Encoding<</Differences[65{'/a' * len(ACCENTS)}]>>/CharProcs<</a {glyph} 0 R>>/ToUnicode {table} 0 R>>")


def set_accent(page, sign, x, y, end=None, **options):
    """Sets an accent of `ACCENTS` at (x, y); up to `end`, a row of pieces, the last of which goes back to end there."""
    step, places = ACCENTS[sign] / 100, [x]
    if end is not None:
        places = [x + step * k for k in range(int((end - x) / step))] + [end - step]
    for place in places:
        page.insert_text((place, y), chr(65 + list(ACCENTS).index(sign)), fontname="cour", fontsize=10, **options)


def accented_page():
    page = pymupdf.open().new_page()
    math_fonts(page)
    accent_font(page)
    return page


def test_an_accent_goes_to_the_letter_the_page_draws_it_over():
    page = accented_page()
    # Word sets the accent after its letter, a bar in pieces: "B̅̅̅̅̅" (LS-DYNA, theory manual, p. 74), the dot of a rate above.
    x = set_text(page, 72, 100, "the tensor ")
    end = set_text(page, x, 100, "B", font="MB")
    set_accent(page, "\u0305", x, 98, end)
    x = set_text(page, end, 100, " at the rate ")
    end = set_text(page, x, 100, "ε", font="MI")
    set_accent(page, "\u0305", x, 100, end)
    set_accent(page, "\u0307", x + 4.5, 98)
    set_text(page, end, 100, " there")
    assert row_formulas(page, 70, 90, 500, 104) == [r"\bar{\mathbf{B}}", r"\dot{\bar{\varepsilon}}"]
    # Two bars, one above the other (p. 294).
    x = set_text(page, 72, 130, "or ")
    end = set_text(page, x, 130, "χ", font="MI")
    for y in (130, 128):
        set_accent(page, "\u0305", x, y, end)
    set_text(page, end, 130, " there")
    assert row_formulas(page, 70, 120, 500, 134) == [r"\bar{\bar{\chi}}"]
    # The dot comes after the index, or the prime, of its letter (LS-DYNA Vol. II, p. 1056).
    x = set_text(page, 72, 160, "or ")
    end = set_text(page, x, 160, "ε", font="MI")
    after = set_text(page, end, 162, "0", 7, "MR")
    set_accent(page, "\u0307", x + 4.5, 160)
    x = set_text(page, after, 160, " and ")
    end = set_text(page, x, 160, "w", font="MI")
    after = set_text(page, end, 157, "k", 7, "MI")
    set_accent(page, "\u0307", x + 6, 160)
    set_text(page, after, 160, " there")
    assert row_formulas(page, 70, 150, 500, 164) == [r"\dot{\varepsilon}_{0}", r"\dot{w}^{k}"]
    # TeX draws it before its letter: MuPDF hangs the arrow on the letter before, or on the text (z-mat, p. 133).
    x = set_text(page, 72, 190, "the normal ")
    set_accent(page, "\u20d7", x + 0.5, 188)
    end = set_text(page, x, 190, "n", font="MI") + 1
    end = set_text(page, set_text(page, end, 190, "=", font="MR") + 1, 190, "u", font="MI")
    after = set_text(page, end, 192, "N", 7, "MI")
    set_accent(page, "\u20d7", after + 0.3, 190)
    set_text(page, set_text(page, after, 190, "v", font="MI"), 190, " there")
    assert row_formulas(page, 70, 180, 500, 194) == [r"\vec{n}=u_{N}\vec{v}"]
    # Of two, it draws the highest first.
    x = set_text(page, 72, 310, "the rate ")
    set_accent(page, "\u0307", x + 6, 306)
    set_accent(page, "\u0305", x, 308, x + 6.67)
    set_text(page, set_text(page, x, 310, "w", font="MI"), 310, " there")
    assert row_formulas(page, 70, 298, 500, 314) == [r"\dot{\bar{w}}"]
    # A letter of the text's italic under an arrow is a variable, even against another: "F⃗ = ma⃗" (Adams, p. 246).
    x = set_text(page, 72, 220, "the law ")
    set_accent(page, "\u20d7", x + 1, 217)
    x = set_text(page, set_text(page, x, 220, "F", font="MI") + 1, 220, "=", font="MR") + 1
    x = set_text(page, x, 220, "m", font="tiit")
    set_accent(page, "\u20d7", x, 220)
    set_text(page, set_text(page, x, 220, "a", font="tiit"), 220, " there")
    assert row_formulas(page, 70, 210, 500, 224) == [r"\vec{F}=m\vec{a}"]
    # The stroke of "≠" is drawn before its "=" (z-mat, p. 84).
    x = set_text(page, set_text(page, set_text(page, 72, 250, "where "), 250, "k", font="MI"), 250, "=", font="MR")
    x = set_text(page, x, 250, "i", font="MI") + 2
    set_accent(page, "\u0338", x, 250)
    set_text(page, set_text(page, set_text(page, x, 250, "=", font="MR") + 2, 250, "j", font="MI"), 250, " there")
    assert row_formulas(page, 70, 240, 500, 254) == [r"k=i\neq j"]
    # What a gradient is that of: no letter, though it bears an accent as one (Adams, p. 213).
    page.insert_font(fontname="nabla", fontbuffer=pymupdf.Font("cjk").buffer)
    x = set_text(page, 72, 280, "the slope ")
    set_accent(page, "\u20d7", x + 2.5, 280)
    page.insert_text((x, 280), "∇", fontname="nabla", fontsize=10)
    set_text(page, set_text(page, x + 10, 280, "p", font="MI"), 280, " there")
    assert row_formulas(page, 70, 270, 500, 284) == [r"\vec{\nabla}p"]


def test_an_accent_makes_a_formula_by_its_font_and_none_in_a_word():
    # The letters of "F⃗ = ma⃗" are in the italic of the text, their arrows in a math font (Adams, p. 230).
    for name, formulas in (("CMMI10", [r"\vec{F}=m\vec{a}"]), ("Accents", [])):
        page = pymupdf.open().new_page()
        math_fonts(page)
        accent_font(page, name)
        x = set_text(page, 72, 100, "the law ")
        set_accent(page, "\u20d7", x + 1, 97)
        x = set_text(page, set_text(page, set_text(page, x, 100, "F", font="tiit") + 1, 100, "=") + 1, 100, "m", font="tiit")
        set_accent(page, "\u20d7", x, 100)
        set_text(page, set_text(page, x, 100, "a", font="tiit"), 100, " there")
        assert row_formulas(page, 70, 90, 500, 104) == formulas
    # The accents of a language are no mathematics.
    x = set_text(page, 72, 130, "the r")
    set_accent(page, "\u0301", x + 4.5, 130)
    x = set_text(page, x, 130, "esum")
    set_accent(page, "\u0301", x + 4.5, 130)
    set_text(page, set_text(page, x, 130, "e of "), 130, "x", font="MI")
    assert row_formulas(page, 70, 120, 500, 134) == ["x"]


def test_a_wide_accent_is_that_of_all_it_covers():
    page = accented_page()

    def scripted_letter(x, y, letter, below="", above=""):
        """A letter with an index and an exponent one under the other. Returns the end of the widest."""
        end = set_text(page, x, y, letter, font="MI")
        return max([end] + [set_text(page, end, y + shift, script, 7, "MI")
                            for script, shift in ((below, 2), (above, -5)) if script])

    # "U_s" under one bar, its exponent beside it (LS-DYNA Vol. I, p. 4258), or under it too, though set higher (Vol. II, p. 2112).
    x = set_text(page, 72, 100, "the force ")
    end = scripted_letter(x, 100, "U", "s")
    set_accent(page, "\u0305", x, 97, end)
    x = set_text(page, set_text(page, end, 96, "k", 7, "MI"), 100, " and ")
    end = scripted_letter(x, 100, "λ", "A", "e")
    set_accent(page, "\u0305", x, 97, end)
    set_text(page, end, 100, " there")
    assert row_formulas(page, 70, 88, 500, 104) == [r"\overline{U_{s}}^{k}", r"\overline{\lambda_{A}^{e}}"]
    # A dot above the bar is that of the whole, one below it that of its letter (Vol. II, p. 2213 and 2143).
    x = set_text(page, 72, 130, "the rate ")
    end = set_text(page, x, 130, "ab", font="MI")
    set_accent(page, "\u0305", x, 128, end)
    set_accent(page, "\u0307", x + 5, 126)
    x = set_text(page, end, 130, " and ")
    end = set_text(page, x, 130, "ab", font="MI")
    set_accent(page, "\u0307", x + 5.5, 130)
    set_accent(page, "\u0305", x, 128, end)
    set_text(page, end, 130, " there")
    assert row_formulas(page, 70, 118, 500, 134) == [r"\dot{\overline{ab}}", r"\overline{\dot{a}b}"]
    # A tilde over a name in the font of the text (p. 1998).
    x = set_text(page, set_text(page, set_text(page, 72, 160, "where "), 160, "k", font="MI"), 160, " is set to ")
    end = set_text(page, x, 160, "FT")
    set_accent(page, "\u0303", x, 158)
    set_text(page, end, 160, " there")
    assert row_formulas(page, 70, 148, 500, 164) == ["k", r"\widetilde{\mathrm{FT}}"]
    # One wider than its letter is no less that of the letter it is centred on.
    x = set_text(page, 72, 280, "the mean ")
    set_accent(page, "\u0303", x + (6.67 - 12.2) / 2, 278)
    x = set_text(page, set_text(page, set_text(page, x, 280, "wi", font="MI"), 280, " and "), 280, "i", font="MI")
    set_accent(page, "\u0303", x + (6.67 - 12.2) / 2, 278)
    set_text(page, set_text(page, x, 280, "w", font="MI"), 280, " there")
    assert row_formulas(page, 70, 268, 500, 284) == [r"\tilde{w}i", r"i\tilde{w}"]
    # An arrow over a letter and its dot, or under the dot (Adams, p. 140 and 74), and a bar over a wide letter and its dot.
    dot = pymupdf.Font("tiro").glyph_bbox(ord("˙")) * 10
    x = set_text(page, 72, 190, "the spin ")
    end = set_text(page, x, 190, "θ", font="MI")
    set_text(page, (x + end - dot.x0 - dot.x1) / 2, 186, "˙", font="MR")
    set_accent(page, "\u20d7", x, 183.7)
    x = set_text(page, end, 190, " and ")
    end = set_text(page, x, 190, "H", font="MI")
    set_accent(page, "\u20d7", x + 1.2, 187.7)
    set_text(page, (x + end - dot.x0 - dot.x1) / 2, 185.1, "˙", font="MR")
    x = set_text(page, end, 190, " or ")
    end = set_text(page, x, 190, "M", font="MI")
    set_text(page, (x + end - dot.x0 - dot.x1) / 2, 186, "˙", font="MR")
    set_accent(page, "\u0305", x, 185, end)
    set_text(page, end, 190, " there")
    assert row_formulas(page, 70, 176, 500, 194) == [r"\vec{\dot{\theta}}", r"\dot{\vec{H}}", r"\bar{\dot{M}}"]
    # An arrow that reaches the index of a narrow letter is that of the letter. A bar has the pieces it takes.
    x = set_text(page, 72, 220, "the normal ")
    end = scripted_letter(x, 220, "t", "i")
    set_accent(page, "\u20d7", x - 0.7, 218)
    x = set_text(page, end, 220, " and ")
    end = set_text(page, x, 220, "ij", font="MI")
    set_accent(page, "\u0305", x, 218, end)
    set_text(page, end, 220, " there")
    assert row_formulas(page, 70, 208, 500, 224) == [r"\vec{t}_{i}", r"\overline{ij}"]
    # No formula says a bar over a part of what another covers.
    x = set_text(page, 72, 250, "the mean ")
    end = set_text(page, x, 250, "abc", font="MI")
    set_accent(page, "\u0305", x + 5, 248, end)
    set_accent(page, "\u0305", x, 246, end)
    set_text(page, end, 250, " there")
    assert row_formulas(page, 70, 238, 500, 254) == [None]


def test_an_accent_is_that_of_no_letter_beside_it():
    page = accented_page()
    # Over the bracket of "ε(w)" (Ressa 2023, p. 49), which no formula says: it stays text.
    x = set_text(page, 72, 100, "the rate ")
    x = set_text(page, x, 100, "ε", font="MI")
    end = set_text(page, x, 100, "(", font="MR")
    set_text(page, end, 100, "w", font="MI")
    set_accent(page, "\u0307", (x + end) / 2 + 3, 100)
    x = set_text(page, set_text(page, end + 6.67, 100, ")", font="MR"), 100, " there")
    assert row_formulas(page, 70, 90, 500, 104) == []
    # A bar alone, on its line above another (LS-DYNA Vol. I, p. 2857).
    set_accent(page, "\u0305", 80, 130, 90)
    x = set_text(page, 72, 139, "or ")
    set_text(page, set_text(page, x, 139, "H", font="MI"), 139, " there")
    assert row_formulas(page, 70, 120, 500, 143) == ["H"]
    # Nearer to the index than to its letter, which it is as large as, or to a sign (Vol. II, p. 2113 and 777).
    x = set_text(page, 72, 170, "the rate ")
    end = set_text(page, x, 170, "ε", font="MI")
    after = set_text(page, end, 172, "A", 7, "MI")
    set_accent(page, "\u0307", x + 7.5, 170)
    x = set_text(page, after, 170, " and ")
    end = set_text(page, x, 170, "ε", font="MI")
    after = set_text(page, end, 170, "*", font="MR")
    set_accent(page, "\u0307", x + 7.5, 170)
    set_text(page, after, 170, " there")
    assert row_formulas(page, 70, 160, 500, 174) == [r"\dot{\varepsilon}_{A}", r"\dot{\varepsilon}*"]
    # The arrow of an index is none of the accents of the next line (Vol. II, p. 212, Peterson, p. 460).
    end = set_text(page, 72, 200, "of the gradient ")
    for gap in (0, 1.5):
        end = set_text(page, end, 200, "J", font="MI")
        for sign, font in (("s", "MI"), ("→", "MR"), ("t", "MI")):
            end = set_text(page, end, 202.6, sign, 7, font) + gap
        end = set_text(page, end, 200, " there ")
    set_text(page, 72, 212.2, "between the configuration at both ends of it")
    assert row_formulas(page, 70, 190, 500, 216) == [r"J_{s\to t}"] * 2
    # That of a vector may come close after an exponent as high as it, or after another (University Physics, p. 196), and a dot
    # touch an exponent.
    end = set_text(page, set_text(page, set_text(page, 72, 240, "where "), 240, "ω", font="MI"), 235.3, "2", 8, "MR")
    set_text(page, end + 4.3, 235.3, "→", font="MB")
    x = set_text(page, set_text(page, end + 4.7, 240, "r", font="MB"), 240, " and ")
    for letter in "DD":
        set_text(page, x, 234, "→", font="MB")
        x = set_text(page, x, 240, letter, font="MB")
    x = set_text(page, set_text(page, set_text(page, x, 240, " or "), 240, "w", font="MI"), 236, "2", 7, "MR")
    set_text(page, x, 236, "˙", font="MR")
    set_text(page, set_text(page, x, 240, "r", font="MI"), 240, " there")
    assert row_formulas(page, 70, 228, 500, 244) == [r"\omega^{2}\ \vec{\mathbf{r}}", r"\vec{\mathbf{D}}\vec{\mathbf{D}}",
                                                     r"w^{2}\dot{r}"]


def test_the_accents_that_are_moved_or_dropped_are_found_in_the_trace():
    def accents(draw):
        """The accents of a page of "w" and "y" side by side, at 200: [(how many characters tell each, what it stands over)]."""
        page = accented_page()
        draw(page)
        blocks = pdf2md.raw_text_blocks(page)
        letters = {(b, l, s, i): char["c"] for b, block in enumerate(blocks) for l, line in enumerate(block["lines"])
                   for s, span in enumerate(line["spans"]) for i, char in enumerate(span["chars"])}
        return [(len(marks), "".join(letters[place] for place in under))
                for _, marks, under in pdf2md.drawn_accents(page, blocks)]

    def letters(page, gap=0.0):
        return set_text(page, set_text(page, 100, 200, "w", font="MI") + gap, 200, "y", font="MI")

    # An accent that ends a line is dropped by PyMuPDF: "J" lost the arrow drawn before it (z-mat, p. 132).
    def last(page):
        letters(page)
        set_accent(page, "\u0307", 106.3, 200)

    assert accents(last) == [(0, "w")]

    # A mark of another kind is no accent, and MuPDF sets the next one as if it were not there.
    def marked(page):
        end = letters(page)
        set_accent(page, "\u034f", 104, 200)
        set_accent(page, "\u0307", 106.3, 200)
        set_text(page, end, 200, " there")

    assert accents(marked) == [(1, "w")]

    # Of two dots after their letters, MuPDF sets the first where the second is, which it drops as the same: one character
    # tells both.
    def after(page):
        end = letters(page)
        set_accent(page, "\u0307", 106.3, 200)
        set_accent(page, "\u0307", end, 200)
        set_text(page, end, 200, " there")
        assert page.get_text().count("\u0307") == 2 and sum(char["c"] == "\u0307" for block in pdf2md.raw_text_blocks(page)
                                                            for line in block["lines"] for span in line["spans"]
                                                            for char in span["chars"]) == 1

    assert accents(after) == [(1, "w"), (1, "y")]

    # Two bars at one height, one for each letter, or one for both, which goes on over the space after them.
    def bars(page):
        end = letters(page, gap=2)
        set_accent(page, "\u0305", 100, 198, 106.67)
        set_accent(page, "\u0305", 108.67, 198, end)
        set_text(page, end, 200, " there")

    def bar(page):
        end = letters(page)
        set_accent(page, "\u0305", 100, 198, end + 1.5)
        set_text(page, end, 200, " there")

    assert [under for _, under in accents(bars)] == ["w", "y"] and [under for _, under in accents(bar)] == ["wy"]

    # Each drawn after its letter, two bars that touch are two (LS-DYNA, theory manual, p. 183).
    def touching(page):
        x = 100
        for letter in "wy":
            end = set_text(page, x, 200, letter, font="MI")
            set_accent(page, "\u0305", x, 198, end)
            x = end
        set_text(page, x, 200, " there")

    assert [under for _, under in accents(touching)] == ["w", "y"]

    # So are a bar and a dot of one letter, though at one height, and the dot of a letter and the arrow of the next, that
    # MuPDF sets at the same place.
    def pair(page):
        end = letters(page)
        set_accent(page, "\u0305", 100, 198, 106.67)
        set_accent(page, "\u0307", 106.3, 198)
        set_text(page, end, 200, " there")

    def between(page):
        x = set_text(page, 100, 200, "w", font="MI")
        set_accent(page, "\u0307", 106.3, 200)
        set_accent(page, "\u20d7", x, 198)
        set_text(page, x, 200, "y", font="MI")

    assert [under for _, under in accents(pair)] == ["w", "w"] and accents(between) == [(1, "w"), (1, "y")]

    # An accent that opens a line of MuPDF's, first of the page or after a drawing, keeps its place.
    def first(page):
        set_accent(page, "\u20d7", 101, 200)
        letters(page)

    def drawn_after(page):
        set_text(page, 100, 100, "Text")
        page.insert_image((100, 110, 120, 130), pixmap=pymupdf.Pixmap(pymupdf.csGRAY, (0, 0, 8, 8), 0))
        first(page)

    assert accents(first) == accents(drawn_after) == [(1, "w")]

    # A text struck twice, to look bold, has one accent: MuPDF drops the second.
    def twice(page):
        for shift in (0, 0.3):
            set_text(page, 100 + shift, 200 + shift, "w", font="MI")
            set_accent(page, "\u0307", 106.3 + shift, 200 + shift)
            set_text(page, 107 + shift, 200 + shift, " there")

    assert accents(twice) == [(1, "w")]

    # One under the letters is that of none.
    def under(page):
        set_accent(page, "\u20d7", 101, 204.5)
        letters(page)

    assert accents(under) == [(1, "")]

    # A stroke goes with a sign that it crosses, not with a letter.
    def stroke(page):
        set_accent(page, "\u0338", 100, 200)
        letters(page)

    assert accents(stroke) == [(1, "")]

    # Text set upwards has no accent here, and is under none.
    def upwards(page):
        last(page)
        set_accent(page, "\u0307", 110.5, 198, rotate=90)

    def over_upwards(page):
        set_accent(page, "\u20d7", 101, 200)
        page.insert_text((106, 203), "w", fontname="MI", fontsize=10, rotate=90)

    assert accents(upwards) == [(0, "w")] and accents(over_upwards) == [(0, "")]

    # A turned page is traced as it was before it was turned.
    def turned(page):
        last(page)
        page.set_rotation(90)

    assert accents(turned) == []


def test_an_accent_follows_its_letter_where_no_formula_is_written_too(tmp_path):
    page = accented_page()
    set_text(page, 72, 100, "The element has one point, and its strain is the mean over the whole of its volume.")
    x = set_text(page, 72, 114, "It uses the tensor ")
    end = set_text(page, x, 114, "B", font="MB")
    set_accent(page, "\u0305", x, 112, end)
    x = set_text(page, end, 114, " in each of them, with a gas at ")
    end = set_text(page, x, 114, "T", font="MI")
    set_accent(page, "\u0305", x, 112, end)
    set_accent(page, "\u0307", x + 5, 110)
    set_text(page, set_text(page, end, 114, "_gas", font="MI"), 114, " inside.")  # no formula says "_"
    x = set_text(page, 72, 128, "The normal of a face is ")
    set_accent(page, "\u20d7", x + 0.5, 126)
    x = set_text(page, set_text(page, x, 128, "n", font="MI") + 1, 128, "=", font="MR") + 1
    set_accent(page, "\u20d7", x + 0.5, 126)
    x = set_text(page, set_text(page, x, 128, "u", font="MI"), 128, ", and its traction ")
    set_accent(page, "\u20d7", x - 0.8, 126)
    set_text(page, set_text(page, x, 128, "t_n", font="MI"), 128, " on the other side.")

    def note():
        page.parent.save(tmp_path / "mesh.pdf")
        pdf2md.convert(tmp_path / "mesh.pdf", tmp_path / "out", ocr=None, log=lambda message: None, overwrite=True)
        return read(tmp_path / "out")["0 - mesh.md"]

    assert ("It uses the tensor $\\bar{\\mathbf{B}}$ in each of them, with a gas at _T\u0305\u0307_gas_ inside. The normal of a face is "
            "$\\vec{n}=\\vec{u}$, and its traction _t\u20d7_n_ on the other side.") in note()
    # On a page without a font of formulas, whose paragraphs are otherwise as they were.
    page = pymupdf.open().new_page()
    accent_font(page)
    set_text(page, 72, 100, "The element has one point, and its strain is the mean over the whole of its volume.")
    x = set_text(page, 72, 114, "It costs $5, for a normal ")
    set_accent(page, "\u20d7", x + 0.5, 112)
    x = set_text(page, set_text(page, x, 114, "n", font="tiit"), 114, " and two faces where ") + 2
    x = set_text(page, x, 114, "i ", font="tiit")
    set_accent(page, "\u0338", x, 114)
    set_text(page, set_text(page, set_text(page, x, 114, "= ", font="tiro"), 114, "j", font="tiit"), 114, " in all.")
    assert "It costs $5, for a normal _n\u20d7_ and two faces where _i_ ≠ _j_ in all." in note()
    # One that opens a paragraph leaves the end of the one before, where MuPDF sets it. Over two letters, it follows both; over
    # nothing, it stays.
    blocks = [{"lines": [{"spans": [{"chars": [{"c": c} for c in chars]}]}]} for chars in ("n\u20d7", "ab")]
    before, after = ([(b, 0, 0, 0), (b, 0, 0, 1)] for b in (0, 1))
    assert [pdf2md.accented_text(blocks, [("\u20d7", before[1:], after)], set(places)) for places in (before, after)] == [
        {before[1]: ""}, {after[1]: "b\u20d7"}]
    assert pdf2md.accented_text(blocks, [("\u20d7", before[1:], [])], set(before)) == {}


def test_a_row_of_bars_is_one_and_a_stroke_goes_through_its_sign_in_a_table_too():
    # LS-DYNA Vol. II, p. 1003, Adams, p. 56, z-mat, p. 84.
    assert pdf2md.mended("|σ\u0305\u0305\u0305\u0305 or E\u0304|_ω\u0338_ =0|i = \u0338 j|", {}, []) == "|σ\u0305 or E\u0304|_ω_ ≠0|i ≠  j|"


def test_a_reading_that_loses_a_drawn_bar_is_seen():
    page = pymupdf.open().new_page()
    math_fonts(page)
    end = set_text(page, set_barred(page, 100, 120, "σ"), 120, " = a + ", font="MR")
    set_barred(page, end, 120, "b")
    drawn, zone = (pdf2md.page_ink(page), pdf2md.math_strokes(page)), (90, 100, 400, 130)

    def lost(latex, **more):
        return pdf2md.lost_bars(page, drawn, **{"zone": zone, "latex": latex, **more})

    # No character of the PDF says them: `formula_losses` does not see them go.
    assert pdf2md.formula_losses(page, zone, r"\sigma = a + b")[3] == {}
    assert [lost(latex) for latex in (r"\bar {\sigma} = a + \overline{b}", r"\bar{\sigma} = a + b", r"\sigma = a + b")] == [0, 1, 2]
    # One bar too many says nothing. Another formula's bar is not looked for, nor that of a text the page gives.
    assert lost(r"\bar{\sigma} = \bar{a} + \bar{b}") == 0 == lost(r"\sigma", zone=(90, 300, 400, 330))
    assert lost(r"\bar{\sigma} = a", given=[(end - 1, 100, 400, 130)]) == 0
    assert lost(r"\sigma = a", given=[(end - 1, 100, 400, 130)]) == 1
    # A bar the PDF prints as a character counts with those it draws.
    set_text(page, 300, 120, "¯")
    assert lost(r"\bar{\sigma} = a + \bar{b}") == 1 and lost(r"\bar{\sigma} = a + \bar{b}, \bar{c}") == 0


def test_a_formula_read_without_its_bar_is_read_again_then_flagged():
    def read(*answers):
        doc, page = formula_page()
        math_fonts(doc[0])
        set_text(doc[0], set_barred(doc[0], 110, 125, "p", 11), 125, " = 1 + 2 + 3", 11, "MR")
        page.formula_parts = {3: [("formula", (100.0, 100.0, 300.0, 140.0))]}
        asked = iter(answers)
        text, calls = pdf2md.read_formulas(page, [pdf2md.formula_png(doc[0], (100.0, 100.0, 300.0, 140.0))], "glm-ocr",
                                           lambda model, png, formula=False: (next(asked), False), doc[0])
        return text, calls, page.notes

    bare, whole = "$$ p = 1 + 2 + 3 $$", r"$$ \bar {p} = 1 + 2 + 3 $$"
    text, calls, notes = read(whole)
    assert calls == 1 and notes == [] and r"$$\bar {p} = 1 + 2 + 3$$" in text
    text, calls, notes = read(bare, bare, whole)
    assert calls == 3 and r"$$\bar {p} = 1 + 2 + 3$$" in text and "<!--" not in text
    assert notes == ["formula read by glm-ocr again at 400 dpi, where it lacks less of what the PDF prints than at 300 dpi"]
    text, calls, notes = read(bare, bare, bare)
    assert calls == 3 and "$$p = 1 + 2 + 3$$" in text and "<!-- pdf2md:" in text
    assert len(notes) == 1 and notes[0].endswith("it lacks the symbols ¯")


def test_the_bar_of_a_letter_in_a_title_or_a_table_is_written_over_it(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    x = set_text(page, 72, 80, "2.1 The mean stress ", 14, "hebo")
    title = set_text(page, set_barred(page, x, 80, "σ", 14), 80, " in a disc of ", 14, "hebo")
    page.insert_textbox((72, 100, 520, 160), "The table gives what was measured on each of the discs, one a line, the speed in the "
                        "first column and the stress in the second one, as the mean over the section and its largest value.", fontsize=10)
    for y in (180, 198, 216, 234):
        page.draw_line((72, y), (372, y), width=0.7)
    for x in (72, 172, 272, 372):
        page.draw_line((x, 180), (x, 234), width=0.7)
    for n, cells in enumerate((("speed", "", "largest"), ("100", "250", "300"), ("200", "500", "600"))):
        for k, cell in enumerate(cells):
            set_text(page, 78 + 100 * k, 193 + 18 * n, cell)
    set_text(page, set_barred(page, 178, 193, "σ"), 193, " (MPa)")
    x = set_text(page, 72, 260, "A paragraph follows the table, on the mean ")
    set_text(page, set_barred(page, x, 260, "a + b"), 260, ", and goes on to the end of the line.")

    def converted():
        doc.save(tmp_path / "disc.pdf")
        report = pdf2md.convert(tmp_path / "disc.pdf", tmp_path / "out", ocr=None, log=lambda message: None, overwrite=True)
        return read(tmp_path / "out")["0 - disc.md"], report

    # pymupdf4llm takes the bar for a stroke through the letter, "~~σ~~".
    note, report = converted()
    assert "# **2.1 The mean stress** _σ̄_ **in a disc of**" in note and "|speed|_σ̄_<br> (MPa)|largest|" in note
    # That of a formula goes with what it covers, spaces and all.
    assert "on the mean $\\overline{a+b}$, and goes on" in note and report.structure == []
    # Kept apart for a model, the table is found again in the text of its page.
    pages, _ = pdf2md.read_native(pymupdf.open(tmp_path / "disc.pdf"), [1], tmp_path, "disc", 150, lambda message: None)
    [(_, native, _)] = pages[1].table_boxes.values()
    assert "_σ̄_" in native and native in pages[1].text
    # That of capitals is too high for it, and nothing says it in the text: the report does.
    set_barred(page, title, 80, "EI", 14)
    note, report = converted()
    assert "# **2.1 The mean stress** _σ̄_ **in a disc of** _EI_" in note and report.structure == [(1, "bars")]
    assert "Letters written without the bar the PDF draws over them: 1 on p. 1" in report.lines()


def test_a_struck_letter_is_barred_only_where_the_pdf_bars_it():
    page = pymupdf.open().new_page()
    math_fonts(page)
    x = set_text(page, set_barred(page, 100, 100, "a"), 100, " and ")
    set_barred(page, x, 100, "b")
    first = {pdf2md.char_key(char) for block in pdf2md.raw_text_blocks(page) for line in block["lines"] for span in line["spans"]
             for char in span["chars"] if char["origin"][0] < 101}

    def found(text, kind="table", taken=frozenset()):
        return pdf2md.barred_letters(page, text, [{"class": kind, "bbox": (90, 80, 300, 110)}], taken)

    assert found("|~~a~~ and <u>b</u>|") == ({"a", "b"}, 0)
    # The bars nothing says in the text are counted: not those of a formula, nor those of a picture.
    assert found("|~~a~~ and b|") == ({"a"}, 1) and found("|a and b|", "text") == (set(), 2)
    assert found("|$\\bar{a}$ and b|", taken=first) == (set(), 1) and found("a and b", "picture") == (set(), 0)
    # Struck twice and barred once: nothing tells which of the two.
    assert found("|~~a~~ or ~~a~~ and <u>b</u>|") == ({"b"}, 1)
    assert pdf2md.mended("|~~a~~ and <u>b</u>, ~~c~~|", {}, [], barred={"a", "b"}) == "|a\u0304 and b\u0304, ~~c~~|"


def test_the_bar_of_a_root_set_as_glyphs_is_no_accent(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    set_text(page, 72, 100, "A paragraph comes first, and says what the sum is, the one of two lengths a and b.")
    x = set_text(page, 72, 114, "Its length is ")
    sign = pymupdf.Font("tiro").glyph_bbox(ord("√")) * 11
    set_text(page, x, 114, "√", 11, "MR")
    left, top = x + sign.x1, 114 - sign.y1
    end = set_text(page, left, 114, "a+b", font="MI")
    # Pieces of 3.5 points; the last one goes back, to end where the bar does.
    for start in [left + 3.5 * k for k in range(int((end - left) / 3.5))] + [end - 3.5]:
        page.insert_text((start, top), "\x81", fontname="cour", fontsize=10)
    set_text(page, end, 114, ", the root of a sum.")
    # The font of Elsevier's articles tells the piece as the overline of a letter.
    font, table = next(entry[0] for entry in doc.get_page_fonts(0) if entry[4] == "cour"), doc.get_new_xref()
    doc.update_object(table, "<<>>")
    doc.update_stream(table, table_of({0x81: "\u0305"}, digits=2))
    for key, value in (("BaseFont", "/ABCDEF+TeX_CM_Maths_Extension"), ("FirstChar", "129"), ("LastChar", "129"),
                       ("Widths", "[350]"), ("ToUnicode", f"{table} 0 R")):
        doc.xref_set_key(font, key, value)
    pdf = tmp_path / "sum.pdf"
    doc.save(pdf)
    raw, mended = pymupdf.open(pdf), pymupdf.open(pdf)
    pdf2md.mend_fonts(mended)
    assert "\u0305" in raw[0].get_text() and "\u0305" not in mended[0].get_text()
    assert mended[0].get_pixmap().samples == raw[0].get_pixmap().samples
    assert pdf2md.radical_bars(raw[0]) == [] and all(char != pdf2md.RADICAL_PIECE for char, *_ in pdf2md.page_ink(mended[0]))
    assert [tuple(round(v, 1) for v in bar) for bar in pdf2md.radical_bars(mended[0])] == [(round(top, 1), round(left, 1), round(end, 1))]
    # The bar tells what the root covers, in the text and in a model's reading.
    zone = (x - 2, 100, end + 1, 120)
    assert root_errors(mended[0], r"\sqrt{a + b}", zone) == ("", "") and root_errors(mended[0], r"\sqrt{a} + b", zone) == ("b", "")
    report = pdf2md.convert(pdf, tmp_path / "out", ocr=None, log=lambda message: None)
    assert "Its length is $\\sqrt{a+b}$, the root of a sum.\n" in read(tmp_path / "out")["0 - sum.md"]
    assert report.notes == [] and report.structure == []
    # Where no formula is written, nothing is left of it.
    assert pdf2md.mended("the term _b_ \u034f\u034f\u034f , then (\u034f\u034f√a", {}, []) == "the term _b_ , then (√a"
    # The trace of a turned page is not that of its text.
    mended[0].set_rotation(90)
    assert pdf2md.radical_bars(mended[0]) == []
    # A font that tells this code otherwise keeps it, and so does another font.
    for name, sign in (("TeX_CM_Maths_Extension", "~"), ("Courier", "\u0305")):
        doc.xref_set_key(font, "BaseFont", f"/ABCDEF+{name}")
        doc.update_stream(table, table_of({0x81: sign}, digits=2))
        other = pymupdf.open(stream=doc.tobytes())
        pdf2md.mend_fonts(other)
        assert sign in other[0].get_text()


# --- tables with formulas and their readings: invented text, defects of real ones --------

# The entries of an invented bearing bench, not a manual's: only the shape of each table and what
# glm-ocr did to it (rows merged or split, spaces lost, words in another language, a nu read as a
# "v") come from real readings. A manual's own text must not enter this file: the project is public.


def markdown(*lines):
    return "\n".join(lines)


def line_starting(table, prefix):
    return next(line for line in table.splitlines() if line.startswith(prefix))


CHANNELS_NATIVE = markdown(
    "|Channel Number #|Meaning|",
    "|---|---|",
    "|NC + 5|Weighting factor for bearing drift (taken<br>from TABWF)|",
    "|NC + 6|Exponent for load fading FADX|",
    "|NC + 7|Computed film height, hf|",
    "|NC + 8|Wobble index W|",
    "|NC + 9|Final wear parameter Q for pad size PADSZ|",
    "|NC + 10|Final wear threshold QCRIT for pad size<br>PADSZ|",
    "|NC + 11|Smoothed load ratio:|",
    "||ζk+1<br>sm =<br>1<br>Qk+1<br>(Qk× ζk<br>sm + (Qk+1 −Qk) × ζk+1)|",
    "|NC + 12|Tilt angle value T (only stored if TABTL<br>points to a grid)|",
    "|NC + 13|Other wear value:Q<sup>1/WEAREXP</sup>|",
    "|NC + 14|Smoothed tilt angle:<br>|",
    "||Tk+1<br>sm =<br>1<br>Qk+1<br>(Qk× Tk<br>sm + (Qk+1 −Qk) × Tk+1)|",
    "|NC + 15|PADSTOP flag (set to -1 when the middle probe<br>reaches HCRIT/QCRIT)|",
    "|NC + 16|Number of probes/rings (NPROBE > 0/< 0) that must<br>trip before a pad is retired|",
    "|NC + 17|Wear depth tied to the nominal pad size<br>(only if PADSZ < 0)|",
    "|NC + 18|Net wear value (load reduction factor)|",
    "|NC + 19|Channel for the 3D grid TABTL (only if<br>NCHAN ≠ 0)|",
    "|NC + 20|Random offset on bearing drift (only with the SCATTERED switch)|",
)
CHANNELS_READ = markdown(
    "|Channel Number #|Meaning|",
    "|---|---|",
    "|NC+5|Weighting factor for bearing drift (taken from TABWF)|",
    "|NC+6|Exponent for load fading FADX|",
    "|NC+7|Computed film height $h_{f}$|",
    "|NC+8|Wobble index $W$|",
    "|NC+9|Final wear parameter $Q$ for pad size PADSZ|",
    "|NC+10|Final wear threshold QCRIT for pad size PADSZ|",
    r"|NC+11|Smoothed load ratio： $\zeta_{k+1}^{\mathrm{sm}}=\frac{1}{Q_{k+1}}\left(Q_{k}\times\zeta_{k}^{\mathrm{sm}}+(Q_{k+1}-Q_{k})\times\zeta_{k+1}\right)$|",
    "|NC+12|Tilt angle value $T$ (only stored if TABTL points to a grid)|",
    "|NC+13|Other wear value： $Q^{1/WEAREXP}$|",
    r"|NC+14|Smoothed tilt angle： $T_{k+1}^{\mathrm{sm}}=\frac{1}{Q_{k+1}}\left(Q_{k}\times T_{k}^{\mathrm{sm}}+(Q_{k+1}-Q_{k})\times T_{k+1}\right)$|",
    "|NC+15|PADSTOP flag (set to-1 when the middle probe reaches HCRIT/QCRIT)|",
    "|NC+16|Number of probes/rings (NPROBE＞0/＜0) that must trip before a pad is retired|",
    "|NC+17|Wear depth tied to the nominal pad size (only if PADSZ＜0)|",
    "|NC+18|Net wear value (load reduction factor)|",
    "|NC+19|Channel for the 3D grid TABTL (only if NCHAN≠0)|",
    "|NC+20|Random offset on bearing drift (only with the SCAT-TERED switch)|",
)

LIMITS_NATIVE = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|GID|Group of pads this wear rule looks after.  Give a<br>number or a name already in use (see *PADS).|",
    "|SKIP|The skip mark (0.0 suits most benches).  A limit of *PAD_ADD_WEAR<br>that holds this mark is left aside, and<br>its test never runs.  A blank limit is left aside too.<br>For instance, to let a pad run dry, pick an odd mark<br>such as 1234, put 0.0 in HMIN, and 1234 in the other limits<br>of *PAD_ADD_WEAR.|",
    "|QTOP|Highest load of a pad, Qmax.  An entry of exactly zero<br>stops this test, as the first benches did.|",
    "|HMIN|Lowest film of a pad, hmin.  An entry of exactly zero<br>stops this test, as the first benches did.|",
    "|DRIFT|Highest mean drift of a pad:|",
    "||χrms = ∑<sup>√3</sup><br>5<br>χkl<br>midχkl<br>mid<br>kl<br>.|",
)
LIMITS_READ = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|GID|Group of pads this wear rule looks after. Give a number or a name already in use(see*PADS).|",
    "|SKIP|The skip mark(0.0suits most benches).A limitof*PAD_ADD_WEARthat holds this mark is left aside,and its test never runs.A blank limit is left aside too.For instance,to let a pad run dry,pick an odd mark such as1234,put0.0inHMIN,and1234in the other limitsof*PAD_ADD_WEAR.|",
    "|QTOP|Highest load of a pad,Qmax.An entry of exactly zero stops this test,as the first benches did.|",
    "|HMIN|Lowest film of a pad,hmin.An entry of exactly zero stops this test,as the first benches did.|",
    r"|DRIFT|Highest mean drift of a pad: $ \chi_{\mathrm{rms}}=\sum_{kl}\sqrt{\frac{3}{5}\chi_{kl}^{\mathrm{mid}}\chi_{kl}^{\mathrm{mid}}}. $|",
)

SEALS_NATIVE = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|GAMA|Groove shape exponent, γ|",
    "|R|Land, groove width ratio|",
    "|D|Runout rule exponent|",
    "|W|Runout rule factor|",
    "|Z0|Starting point of the groove on the H1 axis, Z0|",
    "|C|Floating ring factor, c̅|",
    "|N|Floating ring setting|",
    "|SHOW|Keep the following signal for the bench screen, where it is<br>listed as “total ring leakage:”<br>EQ.1: leakage setting, κ|",
    "||EQ.2: land -H1 axis offset, Z(κ)|",
    "||EQ.3: mean leakage speed ων<br>p|",
    "||EQ.4:first groove depth, H1|",
    "||EQ.5: second groove depth,√H2|",
    "||EQ.6: spare|",
    "||EQ.7: spare|",
    "||EQ.8: seal pass number|",
    "||EQ.9: number of sweeps|",
    "|STYPE|Seal flag:|",
    "||EQ.1: brushes (their gap may close)|",
    "||EQ.2: labyrinth and honeycomb (gap doesn’t close)|",
    "|QUICK|Sweep flag:<br>EQ.0: quick (set number of sweeps)<br>EQ.1: fully swept|",
    "||With the quick sweep, the leakage may sit a little<br>off its curve; in return, the bench ends its run much<br>sooner.|",
    "|HOFF|Gap Cut Off, HOFF < 0 (positive when closing).|",
)
SEALS_READ = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|GAMA|Groove shape exponent，γ|",
    "|R|Land，groove width ratio|",
    "|D|Runout rule exponent|",
    "|W|Runout rule factor|",
    r"|Z0|Starting point of the groove on the $H_{1}$ axis，$Z_{0}$|",
    r"|C|Floating ring factor，$\bar{c}$|",
    "|N|Floating ring setting|",
    "|SHOW|Keep the following signal for the bench screen，where it is listed as“total ring leakage”|",
    r"||EQ.1: leakage setting，$\kappa$|",
    r"||EQ.2: land-H1 axis offset，$Z(\kappa)$|",
    r"||EQ.3: mean leakage speed $\omega_{\nu}^{p}$|",
    r"||EQ.4: first groove depth，$H_{1}$|",
    r"||EQ.5: second groove depth，$\sqrt{H_{2}}$|",
    "||EQ.6: spare|",
    "||EQ.7: spare|",
    "||EQ.8: seal pass number|",
    "||EQ.9: number of sweeps|",
    "|STYPE|Seal flag：|",
    "||EQ.1: brushes(their gap may close)|",
    "||EQ.2: labyrinth and honeycomb(gap doesn't close)|",
    "|QUICK|Sweep flag：|",
    "||EQ.0: quick(set number of sweeps)|",
    "||EQ.1: fully swept|",
    "||With the quick sweep，the leakage may sit a little off its curve；in return，the bench ends its run much sooner。|",
    "|HOFF|Gap Cut Off，HOFF＜0(positive when closing)。|",
)

PROBES_NATIVE = markdown(
    "|Channel Number #|Meaning|",
    "|---|---|",
    "|2|If MODE = 7 or any S-value is given as a table of the shaft<br>speed: averaged load-equivalent speed (see Note 1)|",
    "|3|cos α, where α is the tilt angle between the probe holder and the casing flange|",
    "|4|−sin α, where α is given in the line of channel number<br>#3|",
    "|6|Filtered sweep rate|",
    "|7|Present film gap|",
    "|8|Present gap slope|",
    "|9|Probe offset term α11|",
    "|10|Probe offset term α22|",
    "|11|Probe offset term α12|",
    "|24|Oil heat if OILFLAG = 1|",
    "|29|Predrift (see Note 8)|",
)
PROBES_READ = markdown(
    "|通道编号#|Meaning|",
    "|---|---|",
    "|2|IfMODE=7或anyS-value是定义as a table of the shaft speed: averaged load-equivalent speed(seeNote1)|",
    "|3|cosα,whereα是tilt angle between the probe holder和the casing flange|",
    "|4|$-sinα$,whereα是定义in the line of channel number#3|",
    "|6|Filtered sweep rate|",
    "|7|Present film gap|",
    "|8|Present gap slope|",
    r"|9|Probe offset term $ \alpha_{11} $|",
    r"|10|Probe offset term $ \alpha_{22} $|",
    r"|11|Probe offset term $ \alpha_{12} $|",
    "|24|Oil heat ifOILFLAG=1|",
    "|29|Predrift(seeNote8)|",
)

AXES_NATIVE = markdown(
    "|ENTRY|MEANING<br>EQ.4: Swap probe axes b and c once GAMA has turned them<br>Figure B2-2 shows where the bench reads SWAP on its<br>way to the last probe axes.  A GAMA found on *PROBE_RING{OPTION}_wins, and it turns the probe in every MODE.  Without it, MODE = 3 takes the GAMA<br>of Line 5.  In the remaining modes, SWAP alone moves the axes, and no GAMA turn is made.|",
    "|---|---|",
    "|FOLLOW|Probe a-axis follow flag (ring probes only)<br>EQ.0: a-axis turns with its ring (default)<br>EQ.1: a-axis follows the wear too|",
    "|XP, YP, ZP|Place of the point p in MODE = 1 and 4.|",
    "|A1, A2, A3|(a1, a2, a3)are the parts of arrow a in MODE = 2.|",
    "|D1, D2, D3|(d1, d2, d3)are the parts of arrow d in MODE = 2.|",
    "|V1, V2, V3|(v1, v2, v3)are the parts of arrow v in MODE = 3 and 4.|",
    "|GAMA|Probe turn in degrees in MODE = 0 (rings and wide rings<br>only) and MODE = 3.   A probe line may bring its own GAMA,<br>see *PROBE_RING_GAMA. *PROBE_WRING_GAMA, and *PROBE_BLOCK_ORTHO.|",
    "|TABC|Table of the film load against travel on the c-<br>axis.  Travel means λc−1 where λc is the length ratio on<br>the c-axis.|",
    "|TABAB|Table of the ab film drag against ab-travel<br>in the ab-plane.  Travel means the sin(γab) where γab is the<br>lean angle.|",
    "|TABBC|Table of the bc film drag against bc-travel<br>in the bc-plane.  Travel means the sin(γbc)where γbc is the<br>lean angle.|",
    "|TABCA|Table of the ca film drag against ca-travel<br>in the ca-plane.  Travel means the sin(γca) where γca is the<br>lean angle.|",
)
AXES_READ = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "||EQ.4: Swap probe axes b and c once GAMA has turned them|",
    "||Figure B2-2 shows where the bench reads SWAP on its way to the last probe axes. A GAMA found on *PROBE-RING_OPTION* wins, and it turns the probe in every MODE. Without it, MODE=3 takes the GAMA of Line 5. In the remaining modes, SWAP alone moves the axes, and no GAMA turn is made.|",
    "|FOLLOW|Probe a-axis follow flag (ring probes only)|",
    "||EQ.0: a-axis turns with its ring (default)|",
    "||EQ.1: a-axis follows the wear too|",
    "|XP, YP, ZP|Place of the point p in MODE=1 and 4.|",
    "|A1,A2,A3|(a1,a2,a3) are the parts of arrow a in MODE=2.|",
    "|D1,D2,D3|(d1,d2,d3) are the parts of arrow d in MODE=2.|",
    "|V1,V2,V3|(v1,v2,v3) are the parts of arrow v in MODE=3 and 4.|",
    "|GAMA|Probe turn in degrees in MODE=0 (rings and wide rings only) and MODE=3. A probe line may bring its own GAMA, see *PROBE_RING_GAMA*. *PROBE_WRING_GAMA*, and *PROBE_BLOCK_ORTHO.|",
    r"|TABC|Table of the film load against travel on the c-axis. Travel means $\lambda_{c}-1$ where $\lambda_{c}$ is the length ratio on the c-axis.|",
    r"|TABAB|Table of the ab film drag against ab-travel in the ab-plane. Travel means the $\sin(\gamma_{ab})$ where $\gamma_{ab}$ is the lean angle.|",
    r"|TABBC|Table of the bc film drag against bc-travel in the bc-plane. Travel means the $\sin(\gamma_{bc})$ where $\gamma_{bc}$ is the lean angle.|",
    r"|TABCA|Table of the ca film drag against ca-travel in the ca-plane. Travel means the $\sin(\gamma_{ca})$ where $\gamma_{ca}$ is the lean angle.|",
)

OIL_NATIVE = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|RHOKV|ρkv, oil density times film volume|",
    "|TSTART|Tini, oil temperature of the idle bench in degrees K|",
    "|ALPHA|α, mixing number (most benches sit between 0 and 2)|",
    "|OMG0|ωo, number that scales the sweep rate in the formula ofΘo(time<sup>-1</sup>)|",
)
OIL_READ = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    r"|RHOKV|$\rho k_{v}$，oil density times film volume|",
    r"|TSTART|$T_{\mathrm{ini}}$，oil temperature of the idle bench in degrees K|",
    r"|ALPHA|$\alpha$，mixing number（most benches sit between0和2）|",
    r"|OMG0|$\omega_{0}$，number that scales the sweep rate in the formula of$\Theta_{0}$（time$^{-1}$）|",
)
RATES_NATIVE = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|AINVI|1 ⁄ ai , film number|",
    "|BINVI|1 ⁄ bi , film number|",
    "|WDOTS|ω̇o,s, nominal sweep-rate (time-1)|",
    "|G0S|g0,s, scaled starting effort for a pad/oil contact|",
    "|AINVS|1 ⁄ as , film number|",
    "|BINVS|1 ⁄ bs , film number|",
)
RATES_READ = markdown(
    "|ENTRY|MEANING|",
    "|---|---|",
    "|AINVI|1/ai，film number|",
    "|BINVI|1/bi，film number|",
    r"|WDOTS|$\dot{\omega}_{o,s}$，nominal sweep-rate(time-1)|",
    "|G0S|g0,s，scaled starting effort for a pad/oil contact|",
    "|AINVS|1/as，film number|",
    "|BINVS|1/bs，film number|",
)

PROTECTED_TABLES = [
    ("words in another language", markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|TBC|Table that holds the film function C.  Its formula is in the Notes.  The travel column of TBC and TBT must_grow_all_along.  A table may reach the suction side.|",
        "|TBT|Table that holds the film function T.  Its formula is in the Notes.|",
        "|εV1, εV2, …, εVN|Film travel, ln(V), where V is the relative gap.  The first<br>travel entry, EV1, must be 0.0 or positive when the table reaches<br>the suction side with the next entries_shrinking_all_along.|",
        "|C1, C2, …, CN|Entries of the film function C (load per pad).|",
        "|T1, T2, …, TN|Entries of the film function T (plain number).|",
    ), markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|TBC|Table that holds the film function C. Its formula is in the Notes. The travel column of TBC and TBT must grow all along. A table may reach the suction side.|",
        "|TBT|Table that holds the film function T. Its formula is in the Notes.|",
        r"|$\varepsilon_{V1},\varepsilon_{V2},\dots,\varepsilon_{VN}$|Film travel，ln(V)，where V是相对 gap.The first travel entry，EV1，must be0.0orpositivewhen the table reaches the suction side with the next entries shrinking all along.|",
        r"|$C_{1},C_{2},\dots,C_{N}$|Entries of the film functionC（load per pad）.|",
        r"|$T_{1},T_{2},\dots,T_{N}$|Entries of the film functionT（plain number）.|",
    )),
    ("lone letters glued to a word", markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|E0|ε0, travel at the first contact or b in Stribeck (see the notes<br>below)|",
        "|N|n, wear exponent for the pad face or c in Stribeck|",
        "|ESR0|εSR0, in the power rule of the sweep|",
        "|M|m, exponent for the sweep rate|",
        "|WEAR|Wear choice:|",
        "||LT.0.0: Its opposite is the number of a table|",
        "||EQ.1.0: Power rule|",
        "||EQ.2.0: Stribeck|",
        "|A|Film shape exponent|",
    ), markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|E0|ε0，travel at the first contact orb in Stribeck(see the notes below)|",
        "|N|n，wear exponent for the pad face orc in Stribeck|",
        "|ESR0|εSR0，in the power rule of the sweep|",
        "|M|m，exponent for the sweep rate|",
        "|WEAR|Wear choice： LT.0.0：Its opposite is the number of a table EQ.1.0：Power rule EQ.2.0：Stribeck|",
        "|A|Film shape exponent|",
    )),
    ("nu read as v, short table", markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|GID|Pad group. Its number or name must be ﬁxed and ﬁnal (see *PADS).|",
        "|RO|Oil density|",
        "|E|Kirby’s stiffness, E|",
        "|PR|Kirby’s ratio,ν|",
        "|K|k, film coeﬃcient or a in Stribeck (see the notes below)|",
    ), markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|GID|Pad group. Its number or name must be fixed and final(see*PADS)|",
        "|RO|Oil density|",
        "|E|Kirby's stiffness,E|",
        "|PR|Kirby's ratio,v|",
        "|K|k,film coefficient ora in Stribeck(see the notes below)|",
    )),
    ("nu read as v, long table", markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|GID|Pad group. Its number or name must be ﬁxed and ﬁnal (see *PADS).|",
        "|RO|Oil density.|",
        "|E|Kirby’s stiffness, E.|",
        "|PR|Kirby’s ratio, ν.|",
        "|TBHXX|Table of film load vs. film travel and sweep rate on the chosen side (XX is one of 00, 45, or 90). The Notes below ﬁx its layout. TBH00 must be ﬁlled. An empty table copies TBH00.|",
        "|TBHBI|Table of double load vs. double travel and sweep rate, its layout is in the Notes below. Left empty, it is ﬁlled from TBH00 and the ﬁrst S-values, to stay near the plain 3-pad bench.|",
        "|TBHSH|Table of side load vs. side travel and sweep rate, its layout is in the Notes below. Left empty, it is dropped, to stay near the plain 3pad bench.|",
        "|ROUND|Rounding switch for the corners of the pad outline. Set to 1 to round them.|",
        "|TFLG|Table reading ﬂag: EQ.0.0: Loads in tables TBHXX follow travel and sweep rate (default). EQ.1.0: Loads in tables TBHXX follow travel and channel #12. A GRID_3D brings travel, sweep rate, and channel #12 together. Channel #12 is a free user-|",
    ), markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|GID|Pad group. Its number or name must be fixed and final(see*PADS)|",
        "|RO|Oil density|",
        "|E|Kirby's stiffness,E|",
        "|PR|Kirby's ratio,v|",
        "|TBHXX|Table of film load vs. film travel and sweep rate on the chosen side(XXis one of00,45,or90).The Notes below fix its layout.TBH00must be filled.An empty table copiesTBH00|",
        "|TBHBI|Table of double load vs.double travel and sweep rate,its layout is in the Notes below.Left empty,it is filled fromTBH00and the firstS-values,to stay near the plain3-pad bench.|",
        "|TBHSH|Table of side load vs.side travel and sweep rate,its layout is in the Notes below.Left empty,it is dropped,to stay near the plain3-pad bench.|",
        "|ROUND|Rounding switch for the corners of the pad outline.Set to1to round them.|",
        "|TFLG|Table reading flag:EQ.0.0:Loads in tablesTBHXXfollow travel and sweep rate(default).EQ.1.0:Loads in tablesTBHXXfollow travel and channel#12.A GRID_3Dbrings travel,sweep rate,and channel#12together.Channel#12is a free user-|",
    )),
    ("a conjunction in another language", markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|XK|Oil stiffness|",
        "|XLAM|Length ratio of a brush once its bristles are taut|",
        "|FANG|Lean in degrees of a probe around the c-axis, read<br>in MODE = 0 (rings only) and MODE = 3 (every probe).<br>A probe line may bring its own lean; see *PRO-|",
    ), markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|XK|Oil stiffness|",
        "|XLAM|Length ratio of a brush once its bristles are taut|",
        "|FANG|Lean in degrees of a probe around the c-axis, read in MODE=0(rings only)和MODE=3(every probe).A probe line may bring its own lean;see*PRO-|",
    )),
    ("nu read as v among other letters", markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|GID|Pad group.  Its number or name must be fixed and final (see *PADS).|",
        "|RO|Oil density|",
        "|E|Kirby's stiffness, E|",
        "|PR|Kirby's ratio, ν|",
        "|PLIMIT|Pull limit, fn|",
        "|SLIMIT|Side limit, fs|",
        "|CRUMB|Crumbling effort, gc|",
        "|KEEP|Side grip left, β|",
        "|THICK|Oil thickness, η|",
        "|FRA_BR|Share of bristles in the ring|",
        "|E_BR|Kirby's stiffness of the bristles|",
        "|YS_BR|Bending limit of the bristles|",
    ), markdown(
        "|ENTRY|MEANING|",
        "|---|---|",
        "|GID|Pad group. Its number or name must be fixed and final(see*PADS)|",
        "|RO|Oil density|",
        "|E|Kirby's stiffness,E|",
        "|PR|Kirby's ratio,v|",
        "|PLIMIT|Pull limit,fn|",
        "|SLIMIT|Side limit,fS|",
        "|CRUMB|Crumbling effort,gc|",
        "|KEEP|Side grip left,β|",
        "|THICK|Oil thickness,η|",
        "|FRA_BR|Share of bristles in the ring|",
        "|E_BR|Kirby's stiffness of the bristles|",
        "|YS_BR|Bending limit of the bristles|",
    )),
]


def test_native_continuations_are_replaced_once_without_flattened_duplicates():
    merged, taken, _ = pdf2md.rows_with_formulas(CHANNELS_NATIVE, CHANNELS_READ)
    lines = merged.splitlines()
    assert taken == 7
    assert len(lines) == len(CHANNELS_NATIVE.splitlines()) - 2
    for prefix in ("|NC+11|", "|NC+14|"):
        assert sum(line.startswith(prefix) for line in lines) == 1
    for native_line in (
        line_starting(CHANNELS_NATIVE, "|NC + 11|"),
        line_starting(CHANNELS_NATIVE, "||ζk+1"),
        line_starting(CHANNELS_NATIVE, "|NC + 14|"),
        line_starting(CHANNELS_NATIVE, "||Tk+1"),
    ):
        assert native_line not in lines
    assert merged.count(r"\zeta_{k+1}^{\mathrm{sm}}") == 1
    assert merged.count(r"T_{k+1}^{\mathrm{sm}}") == 1


def test_native_continuations_reject_prose_numbers_operators_and_duplicate_keys():
    native11 = line_starting(CHANNELS_NATIVE, "|NC + 11|")
    continuation = line_starting(CHANNELS_NATIVE, "||ζk+1")
    read11 = line_starting(CHANNELS_READ, "|NC+11|")
    read12 = line_starting(CHANNELS_READ, "|NC+12|")
    native12 = line_starting(CHANNELS_NATIVE, "|NC + 12|")
    mutations = [
        (CHANNELS_NATIVE, CHANNELS_READ.replace(read11, read11.replace("ratio：", "ratio：added "), 1), 6),
        (CHANNELS_NATIVE, CHANNELS_READ.replace(read11, read11.replace(r"\frac{1}{Q_{k+1}}", r"\frac{1}{Q_{k+2}}", 1), 1), 6),
        (CHANNELS_NATIVE, CHANNELS_READ.replace(read11, read11.replace(r"\times", r"\div", 1), 1), 6),
        (CHANNELS_NATIVE.replace(native12, native12.replace("NC + 12", "NC + 11"), 1), CHANNELS_READ, 5),
        (CHANNELS_NATIVE, CHANNELS_READ.replace(read12, read12.replace("NC+12", "NC+11"), 1), 5),
    ]
    for native, read, expected_taken in mutations:
        merged, taken, _ = pdf2md.rows_with_formulas(native, read)
        lines = merged.splitlines()
        assert taken == expected_taken
        assert native11 in lines and continuation in lines
        assert not any(line.startswith("|NC+11|") for line in lines)
        assert sum(line.startswith("|NC+14|") for line in lines) == 1

    lines = CHANNELS_READ.splitlines()
    first = next(index for index, line in enumerate(lines) if line.startswith("|NC+11|"))
    second = next(index for index, line in enumerate(lines) if line.startswith("|NC+12|"))
    lines[first], lines[second] = lines[second], lines[first]
    permuted = markdown(*lines)
    assert pdf2md.table_row_permutation(CHANNELS_NATIVE, permuted)
    assert pdf2md.rows_with_formulas(CHANNELS_NATIVE, permuted) == (
        CHANNELS_NATIVE, 0, collections.Counter())


def test_failed_continuation_merge_cannot_duplicate_formula_through_second_cell_key():
    native = markdown(
        "|K|V|",
        "|---|---|",
        "|A|value x|",
        "||+ y|",
    )
    merged_read = r"|A|value $z+y$|"
    separate_read = r"||$+ y$|"
    read = markdown("|K|V|", "|---|---|", merged_read, separate_read)
    native_cells = pdf2md.table_cells(line_starting(native, "|A|"))
    continuation_cells = pdf2md.table_cells(line_starting(native, "||+ y|"))
    merged_cells = pdf2md.table_cells(merged_read)
    separate_cells = pdf2md.table_cells(separate_read)
    combined = native_cells[1] + " " + continuation_cells[1]

    # The merged row alters x to z, so both the combined and ordinary comparisons fail.
    # The separate continuation is faithful and matches only through its second-cell key.
    assert not pdf2md.table_cell_compatible(combined, merged_cells[1])
    assert not pdf2md.table_cell_compatible(native_cells[1], merged_cells[1])
    assert pdf2md.table_cell_compatible(continuation_cells[1], separate_cells[1])
    merged, taken, _ = pdf2md.rows_with_formulas(native, read)
    assert taken == 1
    assert merged == markdown("|K|V|", "|---|---|", "|A|value x|", separate_read)
    assert merged.count(r"$+ y$") == 1
    assert r"$z+y$" not in merged


def test_the_unresolved_sum_limit_continuation_remains_refused():
    assert pdf2md.rows_with_formulas(LIMITS_NATIVE, LIMITS_READ) == (
        LIMITS_NATIVE, 0, collections.Counter())


def test_blank_first_cells_use_a_unique_normalized_second_cell_key():
    merged, taken, _ = pdf2md.rows_with_formulas(SEALS_NATIVE, SEALS_READ)
    native_eq4 = line_starting(SEALS_NATIVE, "||EQ.4:")
    read_eq4 = line_starting(SEALS_READ, "||EQ.4:")
    assert taken == 3
    assert read_eq4 in merged.splitlines() and native_eq4 not in merged.splitlines()
    assert line_starting(SEALS_READ, "|Z0|") in merged.splitlines()
    assert line_starting(SEALS_READ, "|C|") in merged.splitlines()


def test_blank_first_cell_key_rejects_duplicates_prose_and_an_altered_index():
    native_eq4 = line_starting(SEALS_NATIVE, "||EQ.4:")
    read_eq4 = line_starting(SEALS_READ, "||EQ.4:")
    native_eq5 = line_starting(SEALS_NATIVE, "||EQ.5:")
    read_eq5 = line_starting(SEALS_READ, "||EQ.5:")
    mutations = [
        (SEALS_NATIVE, SEALS_READ.replace(read_eq4, read_eq4.replace("first groove", "first added groove"), 1)),
        (SEALS_NATIVE, SEALS_READ.replace(read_eq4, read_eq4.replace(r"$H_{1}$", r"$H_{2}$"), 1)),
        (SEALS_NATIVE.replace(native_eq5, native_eq4, 1), SEALS_READ),
        (SEALS_NATIVE, SEALS_READ.replace(read_eq5, read_eq4, 1)),
    ]
    for native, read in mutations:
        merged, taken, _ = pdf2md.rows_with_formulas(native, read)
        assert taken == 2
        assert native_eq4 in merged.splitlines()
        assert read_eq4 not in merged.splitlines()
        assert not any(line.startswith("||EQ.4: ") for line in merged.splitlines())


def test_spatial_guard_allows_safe_rows_but_not_incompatible_cells():
    assert pdf2md.table_structure_refusal(PROBES_NATIVE, PROBES_READ) == (
        "with incompatible cell content or notation")
    merged, taken, _ = pdf2md.rows_with_formulas(PROBES_NATIVE, PROBES_READ)
    assert taken == 3
    for prefix in ("|9|", "|10|", "|11|"):
        assert line_starting(PROBES_READ, prefix) in merged.splitlines()
        assert line_starting(PROBES_NATIVE, prefix) not in merged.splitlines()
    for prefix in ("|2|", "|3|", "|4|"):
        assert line_starting(PROBES_NATIVE, prefix) in merged.splitlines()
        assert line_starting(PROBES_READ, prefix) not in merged.splitlines()

    native = pdf2md.markdown_table([["K", "V"], ["A", "$x+1$"], ["B", "$y$"]])
    read = pdf2md.markdown_table([["K", "V"], ["A", "$x-1$"], ["B", "$y$"]])
    assert pdf2md.table_structure_refusal(native, read) == "with incompatible cell content or notation"
    merged, taken, _ = pdf2md.rows_with_formulas(native, read)
    assert taken == 1
    assert "|A|$x+1$|" in merged.splitlines() and "|B|$y$|" in merged.splitlines()
    assert "|A|$x-1$|" not in merged.splitlines()


def test_one_faithful_row_is_recovered_without_changing_the_altered_ones():
    assert pdf2md.table_structure_refusal(OIL_NATIVE, OIL_READ) == (
        "with incompatible cell content or notation")
    merged, taken, _ = pdf2md.rows_with_formulas(OIL_NATIVE, OIL_READ)
    assert taken == 1
    assert line_starting(OIL_READ, "|RHOKV|") in merged.splitlines()
    for prefix in ("|TSTART|", "|ALPHA|", "|OMG0|"):
        assert line_starting(OIL_NATIVE, prefix) in merged.splitlines()
        assert line_starting(OIL_READ, prefix) not in merged.splitlines()

    top_merged, top_taken, _ = pdf2md.rows_with_formulas(RATES_NATIVE, RATES_READ)
    assert top_taken == 1
    assert line_starting(RATES_READ, "|WDOTS|") in top_merged.splitlines()


def test_sin_rows_are_recovered_and_the_whole_table_shape_is_still_refused():
    assert pdf2md.table_refusal(AXES_NATIVE, AXES_READ) == (
        "of a different shape (15 rows × 2 columns instead of 11 × 2)")
    merged, taken, _ = pdf2md.rows_with_formulas(AXES_NATIVE, AXES_READ)
    assert taken == 4
    for prefix in ("|TABC|", "|TABAB|", "|TABBC|", "|TABCA|"):
        assert line_starting(AXES_READ, prefix) in merged.splitlines()
        assert line_starting(AXES_NATIVE, prefix) not in merged.splitlines()
    assert pdf2md.table_cell_words(r"$\sin(\gamma_{ab})$", canonical=False) == ["sin", "γ", "ab"]
    assert pdf2md.table_cell_compatible("sin(γab)", r"$\sin(\gamma_{ab})$")


def test_sin_rows_reject_cos_omitted_sin_and_altered_indices():
    native_ab = line_starting(AXES_NATIVE, "|TABAB|")
    read_ab = line_starting(AXES_READ, "|TABAB|")
    bad_rows = [
        read_ab.replace(r"\sin", r"\cos"),
        read_ab.replace(r"\sin", ""),
        read_ab.replace(r"\gamma_{ab}", r"\gamma_{cd}"),
    ]
    for bad_row in bad_rows:
        assert not pdf2md.table_cell_compatible(
            line_starting(AXES_NATIVE, "|TABAB|").split("|")[2], bad_row.split("|")[2])
        merged, taken, _ = pdf2md.rows_with_formulas(
            AXES_NATIVE, AXES_READ.replace(read_ab, bad_row, 1))
        assert taken == 3
        assert native_ab in merged.splitlines()
        assert read_ab not in merged.splitlines() and bad_row not in merged.splitlines()


def test_altered_table_readings_have_zero_fallback_rows():
    assert len(PROTECTED_TABLES) == 6
    for case, native, read in PROTECTED_TABLES:
        assert pdf2md.table_refusal(native, read), case
        assert pdf2md.rows_with_formulas(native, read) == (
            native, 0, collections.Counter()), case


def scans(path, count):
    """A PDF of `count` pages without text, each a different image: as many readings to ask."""
    doc = pymupdf.open()
    for number in range(count):
        page = doc.new_page()
        picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        picture.clear_with(30 + 30 * number)
        page.insert_image(page.rect, pixmap=picture)
    doc.save(path)


def test_readings_asked_ahead_are_under_way_together_and_give_the_same_notes(tmp_path):
    import hashlib
    import threading

    pdf = tmp_path / "scan.pdf"
    scans(pdf, 6)

    def reads(model, png):
        return f"Page whose image is {hashlib.sha256(png).hexdigest()[:12]}.", False

    together = threading.Barrier(3)

    def waits_for_two_others(model, png):
        # Gets through only while three readings are under way: one after the other, it times out.
        together.wait(timeout=30)
        return reads(model, png)

    one, three = tmp_path / "one", tmp_path / "three"
    pdf2md.convert(pdf, one, ocr=reads, log=lambda message: None)
    ahead = pdf2md.Ahead(waits_for_two_others, 3)
    report = pdf2md.convert(pdf, three, ocr=ahead, log=lambda message: None)
    assert report.code == 0 and not ahead.asked
    # The entry note is named after its folder; the pages are in the other one.
    assert read(three)["0 - scan.md"] == read(one)["0 - scan.md"]
    assert read(three)["three.md"] == read(one)["one.md"] and read(one)["0 - scan.md"].count("Page whose image") == 6


def test_the_readings_asked_ahead_are_the_ones_the_page_then_asks(tmp_path):
    def asked_by(make):
        doc, page = make()
        foreseen = [(png, kind) for png, kind in pdf2md.first_readings(doc[0], page, 150)]
        calls = []

        def ocr(model, png, kind=False):
            calls.append((png, kind))
            return {True: ("$$ v_r = \\frac{V}{V_0} $$", False), pdf2md.TABLE: (READ_TABLE, False)}.get(kind, ("Lu.", False))

        pdf2md.read_with_models(doc, [page], pdf2md.MODELS, ocr, 150, lambda message: None)
        return foreseen, calls

    for make, kinds in ((formula_page, [True]), (table_page, [pdf2md.TABLE]),
                        (lambda: table_page(reason="reading requested"), [False])):
        foreseen, calls = asked_by(make)
        assert foreseen == calls and [kind for _, kind in calls] == kinds
    # A table left out of the reading is not asked ahead either.
    doc, page = table_page()
    assert list(pdf2md.first_readings(doc[0], page, 150, tables=False)) == []
    # Without zones, the whole page.
    doc, page = formula_page()
    assert [kind for _, kind in pdf2md.first_readings(doc[0], page, 150, zones=False)] == [False]


def test_a_reading_ahead_is_not_asked_twice_nor_when_the_cache_keeps_it(tmp_path):
    pdf = tmp_path / "scan.pdf"
    scans(pdf, 4)
    calls = []

    def reads(model, png):
        calls.append(png)
        return "Lu.", False

    for out, expected in (("a", 4), ("b", 4)):  # the second conversion finds every reading in the cache
        cached = pdf2md.Cached(pdf2md.Ahead(reads, 2), tmp_path / "cache", "hote")
        assert pdf2md.ahead_of(cached) is cached.ocr and pdf2md.ahead_of(reads) is None
        pdf2md.convert(pdf, tmp_path / out, ocr=cached, log=lambda message: None)
        assert len(calls) == expected and len(set(calls)) == 4 and not cached.ocr.asked
    assert cached.hits == 4 and not cached.ocr.started  # nothing to ask: no thread either


def test_a_refused_key_stops_the_readings_asked_ahead_too(tmp_path):
    pdf = tmp_path / "scan.pdf"
    scans(pdf, 8)
    calls = []

    def refused(model, png):
        calls.append(model)
        raise PermissionError("HTTP 401: key refused")

    ahead = pdf2md.Ahead(refused, 2)
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=ahead, log=lambda message: None)
    # The pages under way were asked; none is after the refusal.
    assert 1 <= len(calls) <= 2 and report.unread == list(range(1, 9)) and not ahead.asked
    assert sum("HTTP 401" in note for _, note in report.notes) == 1


def test_jobs_sets_the_readings_asked_at_once_from_the_command_line(tmp_path, monkeypatch, capsys):
    pdf = tmp_path / "scan.pdf"
    scans(pdf, 1)
    readers = []

    def convert(pdf, out, ocr=None, **kwargs):
        readers.append(ocr)
        return types.SimpleNamespace(out=out, lines=lambda: [], code=0)

    monkeypatch.setattr(pdf2md, "convert", convert)
    monkeypatch.setenv("PDF2MD_CACHE", str(tmp_path / "cache"))
    assert pdf2md.main([str(pdf)]) == 0 and pdf2md.ahead_of(readers[-1]) is None
    assert pdf2md.main([str(pdf), "--jobs", "4"]) == 0
    assert isinstance(readers[-1], pdf2md.Cached) and pdf2md.ahead_of(readers[-1]).jobs == 4
    assert pdf2md.main([str(pdf), "--jobs", "4", "--no-cache"]) == 0 and isinstance(readers[-1], pdf2md.Ahead)
    assert pdf2md.main([str(pdf), "--jobs", "4", "--ocr", "no"]) == 0 and readers[-1] is None
    with pytest.raises(SystemExit):
        pdf2md.main([str(pdf), "--jobs", "0"])
    assert "a positive integer is expected" in capsys.readouterr().err


def ocr_reply(*pages):
    """Mistral's answer to an OCR request: one Markdown per page."""
    return 200, {}, {"pages": [{"index": index, "markdown": text, "images": []} for index, text in enumerate(pages)],
                     "model": "mistral-ocr-4-1", "usage_info": {"pages_processed": len(pages)}}


def test_a_mistral_ocr_model_is_asked_at_its_own_address_with_the_image_alone():
    server, url, received = serve_api([ocr_reply("$$\nv_r = \\frac{V}{V_0}\n$$"), ocr_reply("Lu.", "Suite."), (200, {}, {})])
    try:
        formula = pdf2md.ask_api(url, "secret", "mistral-ocr-latest", b"png", timeout=10, formula=True)
        assert formula == ("$$\nv_r = \\frac{V}{V_0}\n$$", False)
        assert pdf2md.block_formula(formula[0]) == r"$$v_r = \frac{V}{V_0}$$"
        assert pdf2md.ask_api(url, "secret", "mistral-ocr-2512", b"png", timeout=10) == ("Lu.\n\nSuite.", False)
        # An answer without a page is an empty reading, which the conversion takes for an unread page.
        assert pdf2md.ask_api(url, "secret", "mistral-ocr-latest", b"png", timeout=10) == ("", False)
    finally:
        server.shutdown()
    path, headers, body = received[0]
    assert path == "/v1/ocr" and headers["Authorization"] == "Bearer secret"
    # No prompt, and none of the fields of a conversation: this address refuses what it does not know.
    assert body == {"model": "mistral-ocr-latest",
                    "document": {"type": "image_url", "image_url": "data:image/png;base64,cG5n"}}
    # Another model of the same service is asked as any OpenAI-compatible one.
    server, url, received = serve_api([api_reply("Lu.")])
    try:
        assert pdf2md.ask_api(url, "secret", "mistral-small-latest", b"png", timeout=10) == ("Lu.", False)
    finally:
        server.shutdown()
    assert received[0][0] == "/v1/chat/completions"


def test_the_reasons_mistral_gives_are_said_and_a_refused_key_stops_the_reading(monkeypatch):
    monkeypatch.setattr(pdf2md.time, "sleep", lambda seconds: None)
    for reply, kind, said in [
        ((401, {}, {"message": "Unauthorized", "request_id": "abc"}), PermissionError, "HTTP 401: Unauthorized"),
        ((422, {}, {"detail": [{"loc": ["body", "document"], "msg": "Input should be a valid document"}]}),
         RuntimeError, "Input should be a valid document"),
        ((429, {}, {"message": "Requests rate limit exceeded"}), PermissionError, "HTTP 429: Requests rate limit exceeded"),
    ]:
        server, url, received = serve_api([reply])
        try:
            with pytest.raises(kind, match=re.escape(said)):
                pdf2md.ask_api(url, "secret", "mistral-ocr-latest", b"png", timeout=10)
        finally:
            server.shutdown()
        assert len(received) == (pdf2md.API_TRIES if reply[0] == 429 else 1)


def test_mistral_needs_no_model_named_and_reads_its_key_from_the_environment():
    key = {"MISTRAL_API_KEY": "secret"}
    ocr, models, notice = reader_for("api", "mistral", environ=key)
    assert ocr and models == {"formulas": "mistral-ocr-latest", "scan": "mistral-ocr-latest"}
    assert "api.mistral.ai" in notice and "secret" not in notice
    assert "api.eu.mistral.ai" in reader_for("api", "Mistral-EU", environ=key)[2]
    # A model named takes the place of the service's own, for the role it is named for or for both.
    assert reader_for("api", "mistral", "scan_model", "mistral-ocr-2512", environ=key)[1] == {
        "formulas": "mistral-ocr-2512", "scan": "mistral-ocr-2512"}
    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        reader_for("api", "mistral")
    # A service without a model of its own still asks for one.
    with pytest.raises(ValueError, match="name the model"):
        reader_for("api", "scaleway", environ={"SCW_SECRET_KEY": "secret"})
    assert set(pdf2md.SERVICE_MODELS) <= set(pdf2md.SERVICES)


def test_a_scan_is_read_through_mistral_ocr_and_its_image_links_leave_no_name(tmp_path):
    pdf = tmp_path / "scan.pdf"
    scans(pdf, 2)
    server, url, received = serve_api([ocr_reply("![img-0.jpeg](img-0.jpeg)\n\nFigure 1: a disk.\n\n$$a = b$$"),
                                       ocr_reply("![image](image_1.png)\n\nSecond page.")])
    try:
        report = pdf2md.convert(pdf, tmp_path / "sortie", log=lambda message: None,
                                models={"formulas": "mistral-ocr-latest", "scan": "mistral-ocr-latest"},
                                ocr=lambda model, png, formula=False: pdf2md.ask_api(url, "secret", model, png, 10, formula))
    finally:
        server.shutdown()
    text = read(tmp_path / "sortie")["0 - scan.md"]
    assert report.code == 0 and [path for path, _, _ in received] == ["/v1/ocr", "/v1/ocr"]
    assert "Figure 1: a disk." in text and "$$a = b$$" in text and "Second page." in text
    assert "img-0" not in text and "image" not in text
    assert sum("link to a missing figure removed" in note for _, note in report.notes) == 2


def test_a_model_that_refuses_any_text_gets_the_image_alone():
    server, url, received = serve_api([api_reply("Lu.")] * 4)
    try:
        for kind in (False, True, pdf2md.TABLE):
            assert pdf2md.ask_api(url, "secret", "lightonocr-3-0.8b", b"png", timeout=10, formula=kind) == ("Lu.", False)
        pdf2md.ask_api(url, "secret", "maternion/LightOnOCR-3:4b", b"png", timeout=10)
    finally:
        server.shutdown()
    contents = [body["messages"][0]["content"] for _, _, body in received]
    assert all(content == [{"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}}]
               for content in contents[:3])
    # Ollama's build keeps the prompt it was measured with.
    assert contents[3][0] == {"type": "text", "text": pdf2md.DEFAULT_PROMPT}


def test_a_title_is_written_as_the_markdown_that_displays_it_letter_for_letter():
    literal = pdf2md.literal
    assert literal("*KEY_010/*KEY_NAME") == r"\*KEY_010/\*KEY_NAME"
    # An underscore opens emphasis only at the edge of a word.
    assert literal("_OPTION_ of KEY_NAME_") == r"\_OPTION\_ of KEY_NAME\_"
    assert literal("Note] end [1], <option>, `code`, $5 and C:\\dir") == r"Note\] end \[1\], \<option>, \`code\`, \$5 and C:\dir"
    assert literal("Chapter 2: Beta (β), 50 % & more") == "Chapter 2: Beta (β), 50 % & more"
    # A backslash is doubled only where it would escape what follows it.
    assert literal("ALE\\S-ALE and a\\*b, the end\\") == "ALE\\S-ALE and a\\\\\\*b, the end\\\\"
    assert pdf2md.link("1 - a b.md", "*a* [b]") == r"[\*a\* \[b\]](1%20-%20a%20b.md)"


def test_a_bookmark_with_asterisks_keeps_them_in_its_heading_and_in_the_contents(tmp_path):
    pdf = tmp_path / "guide.pdf"
    doc = pymupdf.open()
    for title in ("*KEY_010/*KEY_NAME", "*KEY_020"):
        page = doc.new_page()
        page.insert_text((72, 90), title, fontsize=20)
        page.insert_text((72, 130), BODY, fontsize=11)
    doc.set_toc([[1, "*KEY_010/*KEY_NAME", 1], [2, "Remarks on *KEY_010", 1], [1, "*KEY_020", 2]])
    doc.save(pdf)
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=None, log=lambda message: None)
    notes = read(tmp_path / "sortie")
    # The bookmarks are still found by their own title, and the files keep their names.
    assert report.misplaced == [("Remarks on *KEY_010", 1)] and set(notes) == {
        "1 - KEY_010 KEY_NAME.md", "2 - KEY_020.md", "sortie.md"}
    assert notes["1 - KEY_010 KEY_NAME.md"].startswith("# \\*KEY_010/\\*KEY_NAME\n")
    assert "\n## Remarks on \\*KEY_010\n" in notes["1 - KEY_010 KEY_NAME.md"]
    assert "- [\\*KEY_010/\\*KEY_NAME](1%20-%20KEY_010%20KEY_NAME.md) — p. 1" in notes["sortie.md"]
    assert "  - Remarks on \\*KEY_010 — p. 1" in notes["sortie.md"]


def ranges_page(lines):
    doc = pymupdf.open()
    page = doc.new_page()
    for row, line in enumerate(lines):
        page.insert_text((72, 100 + 14 * row), line, fontsize=11)
    return doc


def test_the_hyphen_of_two_numbers_parted_by_a_line_break_is_kept(tmp_path):
    doc = ranges_page(["The sizing follows the invented standard XK 4410-",
                       "7:2031, and the tables of its annex. See also pages 451-",
                       "465 of the handbook, which is not 451465 pages long, and a hyphen-",
                       "ated word that stays one word once the line is joined back."])
    assert pdf2md.cut_ranges(doc[0].get_text("words")) == [("4410", "7"), ("451", "465")]
    # The direct reading drops both hyphens, as it does that of the word.
    read_as = ("the standard XK 44107:2031, and pages 451465 of the handbook, which is not 451465 pages long, "
               "and a hyphenated word")
    # The second number is printed whole elsewhere on the page: nothing says which is which.
    assert pdf2md.restore_ranges(read_as, doc[0]) == read_as.replace("44107", "4410-7")
    # The number of a formula set aside by `mended` is not a number of the text.
    assert pdf2md.restore_ranges("see \x0044107\x00 and 44107", doc[0]) == "see \x0044107\x00 and 4410-7"
    # The measure counts the two numbers apart: a reading that runs them together lacks both.
    expected = pdf2md.pdf_words(doc[0], lambda x, y: True)
    assert expected["4410"] == expected["7"] == expected["451"] == expected["465"] == expected["451465"] == 1
    assert expected["hyphenated"] == 1 and "44107" not in expected

    pdf = tmp_path / "guide.pdf"
    doc.save(pdf)
    report = pdf2md.convert(pdf, tmp_path / "sortie", ocr=None, log=lambda message: None)
    text = read(tmp_path / "sortie")["0 - guide.md"]
    assert "XK 4410-7:2031, and" in text and "a hyphenated word" in text
    # The one left as read is named: the report no longer lets it through.
    assert text.count("451465") == 2 and report.notes == [(1, "2 PDF word(s) missing from the converted text: 451 465")]


def test_a_range_cut_at_a_line_break_and_printed_whole_elsewhere_is_restored(tmp_path):
    doc = ranges_page(["Journal of Invented Mechanics, Vol. 64, pp. 451-465, (2019). The same",
                       "paper is cited again below with its pages cut by the line: pp. 451-",
                       "465, (2019), and nothing else on this page carries these numbers."])
    read_as = "pp. 451-465, (2019). The same paper is cited again: pp. 451465, (2019), and"
    assert pdf2md.restore_ranges(read_as, doc[0]) == read_as.replace("451465", "451-465")
    # Without a number on both sides of the line break, the hyphen is the cut of a word.
    doc = ranges_page(["The model K-", "465 and the pages 451-", "onwards are not ranges of numbers."])
    assert pdf2md.cut_ranges(doc[0].get_text("words")) == []


def test_the_tables_a_picture_holds_are_written_with_the_sentences_between_them():
    def drawn(extra=None):
        doc = pymupdf.open()
        page = doc.new_page()
        ruled_card(page, 100, [(26, ("MID", "RO", "E or\nEA", ""))], widths=(60, 60, 60, 200))
        page.insert_text((70, 146), "Card 2. This card may be left", fontsize=9)
        page.insert_text((70, 157), "blank.", fontsize=9)
        ruled_card(page, 170, [(20, ("CMO", "CON1", "", ""))], widths=(60, 60, 60, 200))
        if extra:
            extra(page)
        return page

    def chunk(kind, raw):
        return {"text": "Before.\n\n" + raw + "After.", "page_boxes": [
            {"index": 3, "class": kind, "bbox": (68, 98, 300, 192), "pos": (9, 9 + len(raw))}]}

    picture = ("![](images/p1-01.png)\n\n<!-- Start of picture text -->\nMID RO E or<br>EA<br>Card 2. This card may be left"
               "<br>blank.<br>CMO CON1<br><!-- End of picture text -->\n\n")
    written = ("|MID|RO|E or<br>EA||\n|---|---|---|---|\n\nCard 2. This card may be left blank.\n\n"
               "|CMO|CON1|||\n|---|---|---|---|\n\n")
    rewritten = []
    text, tables = pdf2md.separate_tables(drawn(), chunk("picture", picture), rewritten)
    assert text == "Before.\n\n\n" + written + "After."
    assert rewritten == [3] and [markdown for _, markdown, _ in tables] == [
        "|MID|RO|E or<br>EA||\n|---|---|---|---|", "|CMO|CON1|||\n|---|---|---|---|"]
    # The same in a table the layout merged, which `split_table` does not part: a sentence is no table.
    merged = "|MID RO E or|EA|\n|---|---|\n|Card 2. This card may be left blank.|CMO CON1|\n\n"
    text, tables = pdf2md.separate_tables(drawn(), chunk("table", merged))
    assert text == "Before.\n\n" + written + "After." and len(tables) == 2
    # The layout often frames the sentence a second time, alone, and the reading writes it after
    # the table: its words are that box's, and it comes back between the two cards.
    cut = "|MID RO E or|EA|\n|---|---|\n|rd 2. This card may be left blank.|CMO CON1|\n\n"
    sentence = "Card 2. This card may be left blank.\n\n"
    twice = {"text": "Before.\n\n" + cut + sentence + "After.", "page_boxes": [
        {"index": 3, "class": "table", "bbox": (80, 98, 300, 192), "pos": (9, 9 + len(cut))},
        {"index": 4, "class": "text", "bbox": (68, 136, 200, 160), "pos": (9 + len(cut), 9 + len(cut) + len(sentence))}]}
    text, tables = pdf2md.separate_tables(drawn(), twice)
    assert text == "Before.\n\n" + written + "After." and len(tables) == 2
    # The same in a paragraph, where the direct reading wrote the fields in a row.
    plain = "MID RO E or EA Card 2. This card may be left blank. CMO CON1\n\n"
    assert pdf2md.separate_tables(drawn(), chunk("text", plain))[0] == "Before.\n\n" + written + "After."
    # A paragraph with a style the rules would not give back stays as read.
    styled = "**MID** RO E or EA Card 2. This card may be left blank. CMO CON1\n\n"
    assert pdf2md.separate_tables(drawn(), chunk("text", styled))[0] == "Before.\n\n" + styled + "After."
    # A figure stays a picture: it has a curve. So does a picture with a word beside its table.
    for extra in (lambda page: page.draw_circle((200, 150), 8),
                  lambda page: page.insert_text((455, 115), "(a)", fontsize=9)):
        rewritten = []
        text, tables = pdf2md.separate_tables(drawn(extra), {**chunk("picture", picture), "page_boxes": [
            {"index": 3, "class": "picture", "bbox": (68, 98, 480, 192), "pos": (9, 9 + len(picture))}]}, rewritten)
        assert text == "Before.\n\n" + picture + "After." and not tables and not rewritten
    # A picture of formulas shows them as they are set: it stays a picture.
    page = drawn(lambda page: put(page, (266, 185), "α = β", size=9))
    assert pdf2md.separate_tables(page, chunk("picture", picture))[0] == "Before.\n\n" + picture + "After."


def test_what_stands_between_the_tables_of_a_zone_is_a_list_or_a_sentence_or_two():
    def drawn(lines):
        doc = pymupdf.open()
        page = doc.new_page()
        ruled_card(page, 100, [(20, ("MID", "RO", "E", ""))], widths=(60, 60, 60, 200))
        for k, (name, text) in enumerate(lines):
            page.insert_text((76, 146 + 12 * k), name, fontsize=9)
            page.insert_text((200, 146 + 12 * k), text, fontsize=9)
        return page

    rect = pymupdf.Rect(68, 98, 452, 200)
    # Names facing their descriptions, with no rule: a list, written as the two columns it is.
    page = drawn([("VARIABLE", "DESCRIPTION"), ("MID", "Material identification, a unique num-"), ("", "ber"),
                  ("RO", "Mass density")])
    assert [(markdown, table) for _, markdown, table in pdf2md.ruled_parts(page, rect, page.get_drawings())] == [
        ("|MID|RO|E||\n|---|---|---|---|", True),
        ("|VARIABLE|DESCRIPTION|\n|---|---|\n|MID|Material identification, a unique number|\n|RO|Mass density|", True)]
    # Lines that fill the width are sentences, and more than three of them are not known to be:
    # the zone is left as the direct reading wrote it.
    filled = [("This card is read when the option is set and the flag of the first card is not", ""),
              ("zero. Leave it blank otherwise, in which case the defaults of the first card hold.", "")]
    page = drawn(filled)
    assert [markdown for _, markdown, table in pdf2md.ruled_parts(page, rect, page.get_drawings()) if not table] == [
        "This card is read when the option is set and the flag of the first card is not zero. Leave it blank "
        "otherwise, in which case the defaults of the first card hold."]
    page = drawn(filled + filled)
    assert pdf2md.ruled_parts(page, rect, page.get_drawings()) is None
    # The words of a box of text that lies over the zone are that box's.
    page = drawn(filled)
    assert [markdown for _, markdown, _ in pdf2md.ruled_parts(page, rect, page.get_drawings(), [(68, 138, 452, 165)])] == [
        "|MID|RO|E||\n|---|---|---|---|"]


def test_a_header_parted_from_its_rows_by_a_double_rule_is_the_same_table():
    doc = pymupdf.open()
    page = doc.new_page()
    ruled_card(page, 100, [(20, ("Point", "Component", "Description"))], widths=(60, 80, 120))
    ruled_card(page, 125, [(20, ("1", "Axial stress", "Total strain")), (30, ("3", "Shear stress", "Internal en-\nergy"))],
               widths=(60, 80, 120))
    rect = pymupdf.Rect(68, 98, 334, 177)
    grid = pdf2md.drawn_cells(page, rect, page.get_drawings())
    assert [markdown for _, _, markdown in pdf2md.grid_tables(grid)] == [
        "|Point|Component|Description|\n|---|---|---|\n|1|Axial stress|Total strain|\n|3|Shear stress|Internal en-<br>ergy|"]
    # Further apart, they are two tables; a word cut at the end of a line of its cell is whole again.
    page = doc.new_page()
    ruled_card(page, 100, [(20, ("MID", "RO", "E"))], widths=(60, 80, 120))
    ruled_card(page, 140, [(30, ("CMO", "CON1", "Internal en-\nergy"))], widths=(60, 80, 120))
    assert [markdown for _, markdown, _ in pdf2md.ruled_parts(page, pymupdf.Rect(68, 98, 334, 172), page.get_drawings())] == [
        "|MID|RO|E|\n|---|---|---|", "|CMO|CON1|Internal energy|\n|---|---|---|"]


def name_list_page():
    """A list of names facing their descriptions, as a keyword manual sets it, and the boxes a
    layout makes of it: the name in the box of its description or not, the options apart."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((90, 100), "VARIABLE", fontsize=10)
    page.insert_text((300, 100), "DESCRIPTION", fontsize=10)
    page.draw_line((180, 106), (540, 106))  # under the descriptions only
    for x, y, text in ((100, 125, "MID"), (182, 125, "Material identification: a unique number or a label which"),
                       (182, 137, "must be given."), (104, 160, "RO"), (182, 160, "Mass density"),
                       (108, 185, "N"), (182, 185, "Coupling flag:"), (194, 200, "EQ.0: none,"),
                       (194, 215, "EQ.1: coupled to the ellipsoid of this number, whatever"), (230, 227, "its sign."),
                       (72, 260, "Remarks follow the list and fill the width of the page, as any paragraph does.")):
        page.insert_text((x, y), text, fontsize=10)
    old = ["**DESCRIPTION**\n\n", "VARIABLE DESCRIPTION MID Material identification: a unique number or a label which must be "
           "given. RO Mass density\n\n", "N Coupling flag:\n\n", "- EQ.0: none,\n\n- EQ.1: coupled to the ellipsoid of this "
           "number, whatever its sign.\n\n", "Remarks follow the list and fill the width of the page, as any paragraph does.\n\n"]
    frames = [("section-header", (296, 90, 370, 104)), ("text", (85, 88, 460, 165)), ("text", (100, 176, 250, 189)),
              ("list-item", (190, 191, 440, 231)), ("text", (70, 250, 440, 264))]
    boxes, at = [], 0
    for index, ((kind, bbox), written) in enumerate(zip(frames, old)):
        boxes.append({"index": index, "class": kind, "bbox": bbox, "pos": (at, at + len(written))})
        at += len(written)
    return page, {"text": "".join(old), "page_boxes": boxes}


def test_a_list_of_names_is_known_by_its_headings_its_rule_and_its_two_columns():
    page, chunk = name_list_page()
    (members, rows), = pdf2md.name_lists(page, chunk["page_boxes"])
    assert [box["index"] for box in members] == [0, 1, 2, 3]

    def words(rect):
        return " ".join(word[4] for word in page.get_text("words") if pdf2md.in_boxes(word, [tuple(rect)]))

    assert [(name and words(name), [words(piece) for piece in pieces]) for name, pieces in rows] == [
        ("VARIABLE", ["DESCRIPTION"]),
        ("MID", ["Material identification: a unique number or a label which must be given."]),
        ("RO", ["Mass density"]),
        ("N", ["Coupling flag:", "EQ.0: none,", "EQ.1: coupled to the ellipsoid of this number, whatever its sign."])]
    # Not a list: a rule under both headings (a table's); a box of the layout that is not text;
    # headings over a paragraph that fills the width.
    boxes = chunk["page_boxes"]
    assert pdf2md.name_lists(page, [{**box, "class": "table"} if box["index"] == 1 else box for box in boxes]) == []
    # One name is a list, the last of one that ends at the top of its page: it stops at the picture.
    (_, rows), = pdf2md.name_lists(page, [box for box in boxes if box["index"] != 1] + [
        {"index": 1, "class": "text", "bbox": (85, 88, 460, 140), "pos": (0, 0)},
        {"index": 5, "class": "picture", "bbox": (85, 150, 460, 165), "pos": (0, 0)}])
    assert [name and words(name) for name, _ in rows] == ["VARIABLE", "MID"]
    # A name the layout took for a title is a name all the same, on a line that keeps to the two columns.
    titled = [box for box in boxes if box["index"] != 1] + [
        {"index": 1, "class": "text", "bbox": (85, 88, 460, 140), "pos": (0, 0)},
        {"index": 5, "class": "section-header", "bbox": (85, 150, 460, 165), "pos": (0, 0)}]
    (_, rows), = pdf2md.name_lists(page, titled)
    assert [name and words(name) for name, _ in rows] == ["VARIABLE", "MID", "RO", "N"]
    page.draw_line((80, 107), (540, 107))
    assert len(pdf2md.name_lists(page, boxes)) == 1  # the rule under the descriptions is still there
    doc = pymupdf.open()
    other = doc.new_page()
    other.insert_text((90, 100), "VARIABLE", fontsize=10)
    other.insert_text((300, 100), "DESCRIPTION", fontsize=10)
    other.draw_line((80, 106), (540, 106))
    other.insert_text((100, 125), "MID", fontsize=10)
    other.insert_text((182, 125), "Material identification", fontsize=10)
    other.insert_text((104, 140), "RO", fontsize=10)
    other.insert_text((182, 140), "Mass density", fontsize=10)
    assert pdf2md.name_lists(other, [{"index": 0, "class": "text", "bbox": (80, 88, 460, 145), "pos": (0, 0)}]) == []


def test_a_list_of_names_is_written_as_a_table_its_options_one_to_a_line():
    page, chunk = name_list_page()
    text, boxes = pdf2md.set_name_lists(page, chunk)
    # One box of text for each name and each paragraph, as the renderer writes it; the rest is untouched.
    assert text.replace(" \n", "\n") == ("VARIABLE\n\nDESCRIPTION\n\nMID\n\nMaterial identification: a unique number or a label which must be given.\n\n"
                    "RO\n\nMass density\n\nN\n\nCoupling flag:\n\nEQ.0: none,\n\nEQ.1: coupled to the ellipsoid of this number, "
                    "whatever its sign.\n\nRemarks follow the list and fill the width of the page, as any paragraph does.\n\n")
    assert [text[slice(*box["pos"])] for box in boxes if "list" not in box] == [
        "Remarks follow the list and fill the width of the page, as any paragraph does.\n\n"]
    assert all(box["class"] == "text" for box in boxes)
    text, boxes = pdf2md.write_name_lists(text, boxes)
    assert text.replace(" \n", "\n") == ("|VARIABLE|DESCRIPTION|\n|---|---|\n"
                    "|MID|Material identification: a unique number or a label which must be given.|\n|RO|Mass density|\n"
                    "|N|Coupling flag:<br>EQ.0: none,<br>EQ.1: coupled to the ellipsoid of this number, whatever its sign.|\n\n"
                    "Remarks follow the list and fill the width of the page, as any paragraph does.\n\n")
    assert sorted((box["class"], text[slice(*box["pos"])][:9]) for box in boxes) == [
        ("name-list", "|VARIABLE"), ("text", "Remarks f")]
    # A page without such a list comes back as it is.
    plain = {"text": "Remarks.\n\n", "page_boxes": [{"index": 0, "class": "text", "bbox": (70, 250, 440, 264), "pos": (0, 10)}]}
    assert pdf2md.set_name_lists(page, plain) == (plain["text"], plain["page_boxes"])
    assert pdf2md.write_name_lists(plain["text"], plain["page_boxes"]) == (plain["text"], plain["page_boxes"])


def test_a_bar_in_a_cell_of_a_list_is_no_column_boundary():
    assert pdf2md.list_cell("For |CMO| = 2.0, the\nnode with this ID.\n\n") == r"For \|CMO\| = 2.0, the node with this ID."
    # In a formula an escaped bar would be the double bar of a norm.
    assert pdf2md.list_cell(r"plane number, $|n|$, or $\|x\|$ and $|\alpha|+|b|$") == (
        r"plane number, $\vert n\vert$, or $\Vert x\Vert$ and $\vert\alpha\vert+\vert b\vert$")
    assert pdf2md.list_cell("costs \\$5 | each") == "costs \\$5 \\| each"
    assert pdf2md.list_cell("```\nMID\n```\n\n") == "`MID`" and pdf2md.list_cell("> lifted\n\n") == "lifted"


def test_an_index_stays_on_its_line_and_a_name_may_run_over_two_lines():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((90, 100), "VARIABLE", fontsize=10)
    page.insert_text((300, 100), "DESCRIPTION", fontsize=10)
    page.draw_line((180, 106), (540, 106))
    for x, y, text, size in ((100, 125, "FPC", 10), (182, 125, "Unconfined strength f", 10), (279, 128, "c", 6),
                             (279, 120, "2", 6), (286, 125, "of the concrete", 10),
                             (92, 150, "A, B0, GAM-", 10), (182, 150, "Parameters of the model of fracture, which the rate", 10),
                             (96, 162, "MA, C, N", 10), (182, 162, "of strain changes.", 10),
                             (104, 187, "RO", 10), (182, 187, "Mass density", 10), (104, 199, "E", 10), (182, 199, "Modulus", 10)):
        page.insert_text((x, y), text, fontsize=size)
    boxes = [{"index": 0, "class": "text", "bbox": (85, 88, 460, 205), "pos": (0, 0)}]
    (members, rows), = pdf2md.name_lists(page, boxes)

    def words(rect):
        return " ".join(word[4] for word in page.get_text("words") if pdf2md.in_boxes(word, [tuple(rect)]))

    # The index and the exponent are of the line of their letter, not two lines of their own;
    # "MA, C, N" ends the name "GAM-" began, where "E" under "RO" is another name.
    assert [(words(name), len(pieces)) for name, pieces in rows] == [
        ("VARIABLE", 1), ("FPC", 1), ("A, B0, GAM- MA, C, N", 1), ("RO", 1), ("E", 1)]
    assert sorted(words(rows[1][1][0]).split()) == sorted("Unconfined strength f c 2 of the concrete".split())


def test_a_formula_alone_in_a_cell_is_read_with_the_size_of_the_text_of_its_list():
    doc = pymupdf.open()
    page = doc.new_page()
    math_fonts(page)
    set_text(page, 90, 100, "VARIABLE")
    set_text(page, 300, 100, "DESCRIPTION")
    page.draw_line((180, 106), (540, 106))
    set_text(page, 100, 125, "EU")
    set_text(page, 182, 125, "The modulus kept when the load comes off, a share of the first one:")
    x = set_text(page, 220, 143, "E", font="MI")
    x = set_text(page, x, 145, "unload", 7)
    x = set_text(page, x, 143, " = ", font="MR")
    x = set_text(page, x, 143, "c", font="MI")
    x = set_text(page, x, 145, "fac", 7)
    set_text(page, x, 143, "E", font="MI")
    set_text(page, 104, 168, "RO")
    set_text(page, 182, 168, "Mass density of the material, in the units of the model, whatever they")
    set_text(page, 182, 180, "are.")
    old = ("VARIABLE DESCRIPTION EU The modulus kept when the load comes off, a share of the first one: "
           "_E_ unload = _c_ fac _E_ RO Mass density of the material, in the units of the model, whatever they are.\n\n")
    chunk = {"text": old, "page_boxes": [{"index": 0, "class": "text", "bbox": (85, 88, 520, 185), "pos": (0, len(old))}]}
    text, boxes = pdf2md.set_name_lists(page, chunk)
    assert [text[slice(*box["pos"])].strip() for box in boxes] == [
        "VARIABLE", "DESCRIPTION", "EU", "The modulus kept when the load comes off, a share of the first one:",
        "_E_ unload = _c_ fac _E_", "RO", "Mass density of the material, in the units of the model, whatever they are."]
    assert boxes[4]["around"] != boxes[4]["bbox"]
    # Alone, the line has more small letters than others, and its indices are not known as
    # such; the column of the descriptions gives the size of the text.
    written = pdf2md.inline_formulas(page, {"text": text, "page_boxes": boxes})[0]
    assert "$E_{\\text{unload}}=c_{\\text{fac}}E$" in written and "$" not in written.replace("$E_{\\text{unload}}=c_{\\text{fac}}E$", "")
    alone = [{key: value for key, value in box.items() if key != "around"} for box in boxes]
    assert "_{\\text{unload}}" not in pdf2md.inline_formulas(page, {"text": text, "page_boxes": alone})[0]
    table = pdf2md.write_name_lists(written, pdf2md.inline_formulas(page, {"text": text, "page_boxes": boxes})[1])[0]
    assert "|EU|The modulus kept when the load comes off, a share of the first one:<br>$E_{\\text{unload}}=c_{\\text{fac}}E$|" in table.replace(" |", "|")


def test_a_formula_is_delimited_so_that_a_markdown_reader_takes_it_for_one():
    # A bracket the text opened is closed by the text, not inside the formula.
    assert pdf2md.delimited("in units of [time $]^{-1}$. See") == "in units of [time]$^{-1}$. See"
    assert pdf2md.delimited("a flux in [length $]^{3}/$ ([length $]^{2}$ [time])") == "a flux in [length]$^{3}/$ ([length]$^{2}$ [time])"
    assert pdf2md.delimited("x [b $c$ d] z") == "x [b $c$ d] z"
    # A star of the text would pair with the star of a formula: the formula writes "\ast".
    assert pdf2md.delimited(r"the “*” mark, then $\dot{e}^{*}$ and $a*b$") == r"the “*” mark, then $\dot{e}^{\ast}$ and $a\ast b$"
    assert pdf2md.delimited(r"the note $\text{a*b}*c$") == r"the note $\text{a*b}\ast c$"
    # An underscore inside a word would pair with the one of an index: it is escaped where
    # there is one, and only there; an emphasis, code and an address keep theirs.
    assert (pdf2md.delimited(r"on CARD_ONE_TWO (and the $a_{i}$): see _this_, `A_B` and https://x.y/a_b")
            == r"on CARD\_ONE\_TWO (and the $a_{i}$): see _this_, `A_B` and https://x.y/a_b")
    assert pdf2md.delimited("on CARD_ONE_TWO (and the $a$): bare") == "on CARD_ONE_TWO (and the $a$): bare"
    assert pdf2md.delimited("first CARD_ONE line\nthen $x_{1}$\n\nnext CARD_ONE") == "first CARD\\_ONE line\nthen $x_{1}$\n\nnext CARD_ONE"
    # In a table, cell by cell.
    assert pdf2md.delimited("|CARD_ONE|the $a_{i}$ of CARD_ONE|see CARD_ONE|") == r"|CARD_ONE|the $a_{i}$ of CARD\_ONE|see CARD_ONE|"
    # Code, a displayed formula and the text of a picture are left as they are.
    for text in ("```\n$ A_B is $x_{i}*y$\n```", "$$a_{i}*b$$",
                 "<!-- Start of picture text -->\nA_B $x_{i}*y$<br><!-- End of picture text -->"):
        assert pdf2md.delimited(text) == text


def test_a_formula_a_model_writes_with_a_space_inside_its_dollars_loses_it():
    clean = pdf2md.clean_model_output
    assert clean(r"| $ \alpha_{11} $ | $ L $ | $x$ | $12.5 $ |") == r"| $\alpha_{11}$ | $L$ | $x$ | $12.5$ |"
    assert clean(r"$ \text{two words} + a_{1} $") == r"$\text{two words} + a_{1}$"
    # Words between two dollars are no formula: prices, the comment marks of a data set, a lone brace.
    for text in ("costs $ 5 and $ 6", "$ node set of the part $", "$ { $", "$ node set $ and more"):
        assert clean(text) == text
    assert clean("$ node set $ and $ a = b $") == "$ node set $ and $a = b$"


def test_a_title_is_found_in_a_line_whose_underscores_are_escaped():
    text = pdf2md.delimited("*CARD_ONE_TWO — The law of the $a_{i}$ is given here.\n\nMore.")
    assert text.startswith(r"*CARD\_ONE\_TWO — The law")
    lines, missing = pdf2md.mark_headings(text, [(0, "*CARD_ONE_TWO")])
    assert missing == [] and lines[0] == 0 and lines[1].startswith(r"*CARD\_ONE\_TWO — The law")
