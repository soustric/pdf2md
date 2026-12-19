#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf4llm==2.2", "pymupdf==2.2"]
# ///
"""pdf2md — converts a PDF into a folder of Markdown notes.

The text is read directly from the PDF (pymupdf4llm). The PDF's bookmarks are the only
source of the structure: they give the headings, their level and the split into files.
A vision model served by Ollama only reads the pages that need it: those where a formula
was detected, and those that have no text.

    python pdf2md.py guide.pdf
    python pdf2md.py guide.pdf --level 2 --ollama http://localhost:11434
    python pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini

The result is written next to the PDF, in a folder named after it. Nothing is ever
deleted there: the folder may sit in a synchronised vault.
"""
from __future__ import annotations

import argparse
import base64
import collections
import dataclasses
import datetime
import difflib
import hashlib
import html
import html.parser
import itertools
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import pymupdf

__version__ = "0.9.33"

MAX_DPI = 600
MIN_CHARS = 20  # below this, and under a large image, the page is taken for a scan
SCAN_COVER = 0.5  # share of the page an image must cover for a barely written page to be a scan
OCR_HIDDEN = 0.9  # share of a page's characters that must be invisible for its text to be an OCR layer
MAX_LOSS = 0.10  # share of the PDF's words a model may lose before its reading is rejected
BATCH = 25  # pages read at once: bounds memory and gives progress
# A dense page rendered at 150 dpi costs nearly 2800 input tokens: Ollama's default
# context (4096) truncates the answer before the end of the page.
NUM_CTX = 16384
NUM_PREDICT = 8000
# Reading is not reasoning: a model that thinks first is slower, and tempted to "correct" what it reads.
# The bench switches it on to measure that (bench.py measure --think).
THINK = False
UNREAD = "unread"
OCR_LAYER = "OCR layer of a scan"  # why a page whose OCR layer the direct reading garbles is read whole
MODELS = {"formulas": "glm-ocr", "scan": "qwen3.6:35b"}  # Ollama's
# Services that speak OpenAI's API (/chat/completions): address, variable that holds the key.
SERVICES = {
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "scaleway": ("https://api.scaleway.ai/v1", "SCW_SECRET_KEY"),
    "opencode": ("https://opencode.ai/zen/v1", "OPENCODE_API_KEY"),
}
API_KEY_VARIABLE = "PDF2MD_API_KEY"  # key for an address given in full
API_TRIES = 4  # a shared service refuses at times (429, 5xx), an Ollama runner restarts: the page is asked again
MAX_WAIT = 60
QUOTA_RE = re.compile(r"usage limit|quota|insufficient", re.I)  # a 429 that no waiting lifts
# To change when a kept reading is no longer valid: new prompt, new cleanup…
CACHE_VERSION = 1
# Layout boxes whose text is not expected in the conversion.
SKIPPED_BOXES = {"page-header", "page-footer", "picture", "formula"}

# Prompt specific to a model, recognised by the start of its name.
PROMPTS = {"glm-ocr": "Text Recognition:"}
# Prompt for a lone formula, cut out of its page.
FORMULA_PROMPTS = {"glm-ocr": "Formula Recognition:"}
DEFAULT_FORMULA_PROMPT = "Convert this formula to LaTeX. Output only the LaTeX, between $$ delimiters."
# Prompt for a lone table. glm-ocr answers in HTML, the others in Markdown.
TABLE_PROMPTS = {"glm-ocr": "Table Recognition:"}
DEFAULT_TABLE_PROMPT = (
    "Convert this table to a Markdown table. Keep every word and number exactly as printed, and keep "
    "every row and column. Write formulas and symbols as LaTeX between $ delimiters. "
    "Output only the Markdown table."
)
TABLE = "table"  # third argument of the reader for a lone table; True for a lone formula
TABLE_RULE_RE = re.compile(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?")  # the "|---|---|" line
# Cutting out a formula. Measured on 03/12/2026 with glm-ocr on 23 formulas of the LS-DYNA manual:
# at 200 dpi and a 3-point margin, four mistakes the whole page does not make ("V" for
# "∇", a broken "\times", added bars); at 300 dpi and 12 points, only one.
ZONE_DPI = 300
ZONE_MARGIN = 12  # in points, without biting into the neighbouring text
# A formula tight against the edge of the image reads badly: bounded by its neighbours, the cut-out
# made two of those mistakes again; surrounded by white, none of the three.
ZONE_PAD = 12  # in points
# A formula whose reading lacks what the PDF prints is read again at these resolutions, cheapest
# first, until a reading lacks nothing. Measured on 07/12/2026 with glm-ocr on the 15 formulas
# flagged in 14 pages of the LS-DYNA manual: at 150 dpi, 7 lacked less (labels, a second line,
# two of nine terms), in a few seconds; at 400 dpi, two more (boxes reduced to fractions), in up
# to five minutes. 200 dpi found nothing 150 did not, 600 nothing 400 did not.
REREAD_DPIS = (150, 400)
# The layout's classes whose text the page's text gives.
TEXT_CLASSES = ("text", "list-item", "section-header", "caption", "footnote", "title")
# A lowercase word in a formula, letters spaced or not ("\mathrm {i f}"), and what is not
# one: a function name sticks to its argument.
WORD_RE = re.compile(r"\\mathrm\s*\{((?:[a-z] ?){2,})\}")
OPERATORS = frozenset("max min sin cos tan exp log ln det tr sgn sign sup inf lim arg dim mod diag const".split())
# A remark in parentheses after a value: "= 0 (\mathrm {A r r h e n i u s})". It starts
# with a word of at least three letters, lowercase after the first: "f (\mathrm {x})"
# and "g (\mathrm {S H K V B})" are arguments, not remarks.
REMARK_RE = re.compile(r"(?<=[A-Za-z0-9}])\s*\((?=\\mathrm\s*\{[A-Za-z] ?(?:[a-z] ?){2,}[^{}]*\}\s*\))")
LINE_TOLERANCE = 3.5  # in points: two words are on the same line if their middles are closer than this
COLUMN_GAP = 12  # in points: horizontal blank that separates two columns of a list without rules
MIN_GRID = 20  # in points: height below which rules are only an underline
REVIEW_DPI = 110  # image of a page in the review: readable, and light over six hundred pages
DEFAULT_PROMPT = (
    "Convert this document page to Markdown. Keep every word and number exactly as printed, "
    "in the original language. Render tables as Markdown tables and equations as LaTeX. "
    "Do not complete text that is cut off or unreadable. Output only the Markdown."
)

IMAGE_RE = re.compile(r"!\[[^\]]*\]\(images/([^)\s]+)\)")
# Any image link, those a model writes to the figure it sees included: "![Figure 3.30](image)".
LINK_RE = re.compile(r"!\[([^\]]*)\]\(([^)\n]*)\)")
RAW_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^\n]*?\.(?:png|jpe?g))\)", re.I)
PICTURE_TEXT_RE = re.compile(r"<!-- Start of picture text -->.*?<!-- End of picture text -->", re.S)
HEADING_RE = re.compile(r"^(#{1,6}\s|\*\*.*\*\*\s*$)")
NOT_A_TITLE_RE = re.compile(r"^\s*(\||!\[|<!--)")
LEADERS_RE = re.compile(r"\s*(?:\.\s?){5,}")  # leader dots of a table of contents
# The bar of a radical sign crosses it: the direct reading writes it struck out, "~~√~~", and a
# math font without a Unicode map gives "�" for the sign itself (Adams, Rotating Machinery Vibration).
STRUCK_ROOT_RE = re.compile(r"~~\s*[\ufffd√]\s*~~")
# The comment that flags, beside it, a formula whose reading lacks what the PDF prints.
REVIEW_COMMENT_RE = re.compile(r"<!-- pdf2md: .*? -->\n\n")
# A monospaced font its PDF does not flag as such.
MONO_FONT_RE = re.compile(r"courier|mono|consol", re.I)
# A subscript or superscript tag counts as a space, and a digit is separated from the letter
# it touches: "H<sub>2</sub>O", "H2O", "H 2 O" and "H$_2$O" give the same words.
TAG_RE = re.compile(r"</?(?:sup|sub|br)>", re.I)
# Except a power of ten: the PDF glues the exponent to its base, "1012" for 10¹², where the
# text gives "10<sup>12</sup>" and a model "10^{12}". Glued alike, they count as the same word.
POWER_RE = re.compile(r"(\d)(?:<sup>\s*(\d+)\s*</sup>|\s*\^\s*(?:\{\s*(\d+)\s*\}|(\d)))", re.I)
BOUNDARY_RE = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
# A model writes in LaTeX the Greek letter the PDF carries as is: "\rho" counts as "ρ".
# Without this, a page full of symbols loses "its words" and its reading is wrongly rejected.
GREEK = dict(zip("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho".split(),
                 "αβγδεζηθικλμνξοπρ"))
GREEK.update(zip("sigma tau upsilon phi chi psi omega".split(), "στυφχψω"))
GREEK.update(varepsilon="ε", vartheta="θ", varpi="π", varrho="ρ", varsigma="σ", varphi="φ")
LATEX_GREEK_RE = re.compile(r"\\(" + "|".join(sorted(GREEK, key=len, reverse=True)) + r")(?![A-Za-z])", re.I)
GREEK_RE = re.compile("[\u0370-\u03FF]")
# A Greek letter in a formula: next to an operator, over a flattened fraction ("υr= υ<br>υ0"),
# or set in italics as math. Upright and alone, it names a quantity in words: "ω, lb/in.3".
_OPERATOR = "[=+\\-\u2212\u00b1\u00d7/^\u2264\u2265]"
MATH_GREEK_RE = re.compile(r"[\u0370-\u03FF]\s*(?:" + _OPERATOR + r"|<br>)|" + _OPERATOR + r"\s*[\u0370-\u03FF]"
                           r"|_(?=[^_|\s])[^_|]*[\u0370-\u03FF][^_|]*_")
# Formulas a model delimits the LaTeX way. A backslash before the bracket
# (a line break followed by spacing) does not open a formula.
INLINE_MATH_RE = re.compile(r"(?<!\\)\\\((.+?)(?<!\\)\\\)", re.S)
BLOCK_MATH_RE = re.compile(r"(?<!\\)\\\[(.+?)(?<!\\)\\\]", re.S)
# PyMuPDF renders a mathematical symbol (U+1D400 to U+1D7FF) stripped of its plane: "𝑝" (U+1D45D)
# becomes "푝" (U+D45D), a Korean syllable. Seen in the LS-DYNA manuals.
CUT_MATH_RE = re.compile("[\uD400-\uD7FF]")
MATH_RE = re.compile("[\U0001D400-\U0001D7FF]")
# Real Korean text also uses the rest of Hangul: its presence forbids the repair.
HANGUL_RE = re.compile("[\u1100-\u11FF\u3130-\u318F\uAC00-\uD3FF]")


@dataclasses.dataclass
class Page:
    number: int
    text: str = ""
    reader: str = "pdf"  # "pdf", the name of a model, or UNREAD
    reason: str = ""  # why a model must read the page
    formula_boxes: dict = dataclasses.field(default_factory=dict)  # box index → zone to cut out
    # A formula box that also holds lines of text: box index → its parts, top to bottom,
    # ("formula", zone to cut out) or ("text", the line as the PDF gives it).
    formula_parts: dict = dataclasses.field(default_factory=dict)
    # The layout's boxes of text that reach into a formula's zone: the page's text already gives
    # their words, so a formula's reading need not hold them.
    text_boxes: list = dataclasses.field(default_factory=list)
    # Tables that carry formulas: box index → (zone, table as read in the PDF,
    # words the PDF carries there).
    table_boxes: dict = dataclasses.field(default_factory=dict)
    expected: collections.Counter | None = None  # words the page carries, None if it has no text
    notes: list = dataclasses.field(default_factory=list)
    missing: list = dataclasses.field(default_factory=list)  # PDF words absent from the converted text
    added: list = dataclasses.field(default_factory=list)  # words of a model's whole reading the page does not carry
    failed: bool = False  # a model should have read it and did not answer
    ocr_layer: bool = False  # its text is the invisible OCR layer of a scan, not the PDF's own


@dataclasses.dataclass
class Section:
    bookmark: int | None  # index of the bookmark that opens the section, None before the first
    page: int
    items: list = dataclasses.field(default_factory=list)  # (page, line or bookmark index)
    filename: str = ""


@dataclasses.dataclass
class Report:
    out: pathlib.Path
    pages: int = 0
    files: int = 0
    images: int = 0
    bookmarks: int = 0  # bookmarks of the converted pages
    toc: int = 0  # bookmarks of the whole PDF
    misplaced: list = dataclasses.field(default_factory=list)  # (title, page)
    by_model: list = dataclasses.field(default_factory=list)  # (page, model, reason)
    unread: list = dataclasses.field(default_factory=list)
    failed: list = dataclasses.field(default_factory=list)  # pages whose reading by a model failed
    notes: list = dataclasses.field(default_factory=list)  # (page, message)
    reread: list = dataclasses.field(default_factory=list)  # pages a reading of the whole page may mend

    @property
    def code(self):
        """2: pages left unread; 3: readings by a model failed, those pages keep the PDF text."""
        return 2 if self.unread else 3 if self.failed else 0

    def lines(self):
        out = [f"{self.pages} pages, {self.files} files, {self.images} images"]
        if self.bookmarks:
            found = self.bookmarks - len(self.misplaced)
            out.append(f"Structure: {self.bookmarks} bookmarks, {found} found in the text")
            for title, page in self.misplaced:
                out.append(f"  bookmark placed at the top of its page, no matching heading found: \"{title}\" (p. {page})")
        elif self.toc:
            out.append(f"Structure: none of the PDF's {self.toc} bookmarks falls on the converted pages, "
                       "headings are those the layout suggests")
        else:
            out.append("Structure: the PDF has no bookmarks, headings are those the layout suggests")
        if self.failed:
            # Up front: with a model down, every page keeps the PDF text; the conversion exits 3.
            out.append(f"Readings by a model that failed: p. {spans(self.failed)}. The notes say why; "
                       "the same command reads them again, the others come from the cache")
        if self.by_model:
            groups = collections.defaultdict(list)  # otherwise a scanned PDF would make one line per page
            for page, model, reason in self.by_model:
                groups[model, reason].append(page)
            out.append("Pages read by a model, to review first: " + "; ".join(
                f"{model} ({reason}) p. {spans(pages)}" for (model, reason), pages in groups.items()))
        if self.unread:
            out.append(f"Unread pages: p. {spans(self.unread)}")
        out += [f"p. {page}: {message}" for page, message in self.notes]
        if self.reread:
            out.append(f"Pages that lose {REREAD_WORDS} PDF words of three letters or more, for a model to read whole: "
                       f"--ocr-pages {spans(self.reread).replace(', ', ',')}")
        return out


# Words of three letters or more lost from a page: a line of inline mathematics has often swallowed
# the words that follow it (Adams, Rotating Machinery Vibration, p. 33 and 54). Shorter ones are mostly
# a subscript the direct reading set apart from its letter ("F o", "ax ay"): not worth a minute of a
# model per page, and they made 40 of the first 120 pages of a physics textbook.
REREAD_WORDS = 3


def document_title(title, stem):
    """The title of the entry note: the PDF's own, unless it is a production code or a file's name.

    Adams, Rotating Machinery Vibration, calls itself "K10362_C013", a production code; others
    carry "Microsoft Word - guide.docx". The PDF's file name says more.
    """
    title = " ".join((title or "").split())
    code = " " not in title and re.search(r"[\d_]", title)
    named = re.search(r"\.(?:docx?|dvi|tex|indd|pdf|rtf|odt)$", title, re.I)
    return stem if not title or code or named or title.startswith("Microsoft Word - ") else title


def spans(numbers):
    """[3, 4, 5, 9] becomes "3-5, 9"."""
    out = []
    for number in sorted(numbers):
        if out and number == out[-1][1] + 1:
            out[-1][1] = number
        else:
            out.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def norm(text):
    """Reduces a text to its letters and digits, to compare two lines."""
    return re.sub(r"[\W_]+", "", text.lower())


def similarity(a, b):
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def safe_name(text, limit=120, max_bytes=200):
    """File name valid on Windows as on Linux, and in an Obsidian link."""
    text = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]', " ", text)
    text = " ".join(text.split())[:limit]
    # Linux limits a name to 255 bytes, not characters: 120 accented or CJK characters go
    # past it once the number, " (section)" and ".md" are added. A character cut in two is dropped.
    text = text.encode()[:max_bytes].decode(errors="ignore")
    return text.strip(" .") or "Untitled"


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "doc"


def parse_pages(spec, count):
    """"1-40,78" becomes the sorted list of page numbers, bounded to the document."""
    numbers = set()
    for part in spec.split(","):
        first, _, last = part.strip().partition("-")
        try:
            first, last = int(first), int(last or first)
        except ValueError:
            raise ValueError(f"invalid page number: \"{part.strip()}\"") from None
        # Bounded before enumerating: "1-1000000000" must not build a billion pages.
        numbers.update(range(max(first, 1), min(last, count) + 1))
    return sorted(numbers)


# --- direct reading ----------------------------------------------------------------


def relink_images(text, slug, sources):
    """Points images to "images/" under a name without spaces, and notes where to copy them from."""

    def replace(match):
        base = re.split(r"[/\\]", urllib.parse.unquote(match.group(2)))[-1]
        tail = re.search(r"-(\d+)-(\d+)\.(\w+)$", base)
        name = f"{slug}-p{int(tail.group(1)):04d}-{int(tail.group(2)):02d}.{tail.group(3)}" if tail else slugify(base)
        sources[name] = base
        return f"![{match.group(1)}](images/{name})"

    return RAW_IMAGE_RE.sub(replace, text)


def repair_math(text):
    """Makes the PDF's mathematical symbols readable: "푝" and "𝑝" become "p".

    The plain letter reads on any device and is found by a search; mathematical
    italics bring nothing to a note.
    """
    if CUT_MATH_RE.search(text) and not HANGUL_RE.search(text):
        text = CUT_MATH_RE.sub(lambda m: chr(ord(m.group()) + 0x10000), text)
    return MATH_RE.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)


def all_words(text):
    """Words of a text, image links and figure text excluded.

    Every check goes through this one split, so that the PDF's text, the direct
    reading and a model's reading compare word for word.
    """
    text = PICTURE_TEXT_RE.sub(" ", IMAGE_RE.sub(" ", text))
    # NFKC: a PDF ligature ("ﬁ") counts as the letters the direct reading writes ("fi").
    text = unicodedata.normalize("NFKC", repair_math(text))
    text = POWER_RE.sub(lambda match: match.group(1) + "".join(group or "" for group in match.groups()[1:]), text)
    text = LATEX_GREEK_RE.sub(lambda match: GREEK[match.group(1).lower()], text)
    # Each Greek letter is a word: the PDF sticks the symbol to its subscript ("ρref"), the
    # model separates them ("\rho_{ref}"). A text in Greek is then compared letter by letter.
    # "υ" counts as "v": some math fonts encode their italic "v" that way (LS-DYNA
    # manuals), and every model then reads a "v" where the PDF says upsilon.
    text = GREEK_RE.sub(lambda match: f" {match.group()} ", text).replace("υ", "v")
    text = BOUNDARY_RE.sub(" ", TAG_RE.sub(" ", text))
    # "ς" is only the final form of "σ".
    return re.findall(r"[^\W_]+", text.lower().replace("ς", "σ"))


def wraps(before, after):
    """Whether a word starts the next line after another: a hyphen there cuts a word in two.

    In a table, "atto-" and the "a" of the next cell sit on the same row: they stay two words.
    """
    # The next line: its middle below the bottom half of the word, and its start further left.
    return (before is not None and (after[1] + after[3]) / 2 > before[3] - (before[3] - before[1]) / 4
            and after[0] < before[0])


# Fonts of mathematics: their letters stand apart on purpose ("MP a", "D AB").
MATH_FONT_RE = re.compile(r"CMMI|CMSY|CMEX|Math|MTMI|MTSY|MTEX|STIX|Symbol|MSAM|MSBM", re.I)
GLUED_GAP = 0.1  # in em: a gap this wide between two letters of a word is a space the PDF does not write
TIGHT_GAP = 0.05  # in em: the other gaps of a glued word, letters set side by side


def word_boundary(before, after):
    """Whether a wide gap between `before` and `after` can be a space: "pair.|The", "Figure|2.16".

    A number joins a word of two letters or more, never a lone letter: "4|m2R2" is a product.
    """
    if re.search(r"[A-Za-z,.;:)’”]$", before) and re.match(r"[A-Za-z(‘“]", after):
        return True
    return bool(re.search(r"[A-Za-z]{2}$", before) and re.match(r"\d", after)
                or re.search(r"\d$", before) and re.match(r"[A-Za-z]{2}", after))


def glued_words(pdf_page):
    """The page's words that a tight justification glued together, and their spaced form.

    A PDF made by TeX writes no space character between two words: it moves the next one
    along, and in a tight justified line the move falls under what MuPDF takes for a space.
    Adams, Rotating Machinery Vibration, gave "asimultaneouspair.Thestiffnessanddamping"
    (1.5 pt between the words, none within them, in 9.96-point type), which no search finds.
    A word is cut only between two letters, or a punctuation mark and a letter, in a text
    font, and only if every other gap within a span is tight, and the tight gaps twice as
    many as the cuts. Kept on the document: each page is measured once.
    """
    # PyMuPDF's Document takes no weak reference, and passing a cache down to every caller of
    # `pdf_words` would thread it through eight functions. Should a version refuse attributes,
    # each page is measured again rather than failing.
    try:
        cache = pdf_page.parent.__dict__.setdefault("_pdf2md_glued", {})
    except (AttributeError, TypeError):
        cache = {}
    if pdf_page.number in cache:
        return cache[pdf_page.number]
    found = {}
    for block in pdf_page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            chars = [(char, span) for span in line["spans"] for char in span["chars"]]
            token = []
            for item in chars + [None]:
                if item is not None and not item[0]["c"].isspace():
                    token.append(item)
                    continue
                gaps = [(right[0]["bbox"][0] - left[0]["bbox"][2]) / max(left[1]["size"], 1)
                        for left, right in zip(token, token[1:])]
                word = "".join(char["c"] for char, _ in token)
                cuts = {i for i, gap in enumerate(gaps)
                        if gap >= GLUED_GAP
                        and not MATH_FONT_RE.search(token[i][1]["font"] + token[i + 1][1]["font"])
                        and word_boundary(word[:i + 1], word[i + 1:])}
                # Where the font changes (an italic word, a symbol), the gap is the font's business.
                loose = [i for i, gap in enumerate(gaps) if i not in cuts and gap > TIGHT_GAP
                         and token[i][1] is token[i + 1][1]]
                # A heading set with wide letter spacing ("C H A P T E R") has no tight gap: it stays whole.
                if cuts and not loose and len(gaps) - len(cuts) >= 2 * len(cuts):
                    found[word] = "".join(c + (" " if i in cuts else "") for i, c in enumerate(word))
                token = []
    cache[pdf_page.number] = found
    return found


def with_space(marks, before):
    """The marks the layout put where two words were glued, with the space they lack.

    The space goes after what closes ("_pair._ The", "</sup> ") and before what opens
    ("pair. _The_", " <sub>"). An emphasis mark opens when the line before it holds an even
    number of the same mark: "**" is one mark, not two ("**Equation 2.4** into"), and "****"
    two, a bold that closes where the next opens.
    """
    if not marks:
        return " "
    closing, opening = "", ""
    line = before[before.rfind("\n") + 1:]
    for token in re.findall(r"</?su[bp]>|\*+|_+", marks):
        closes = token.startswith("</") or (
            token[0] in "*_" and (line + closing).count("**" if token[0] == "*" else "_") % 2 == 1)
        if closes and not opening:
            closing += token
        else:
            opening += token
    return f"{closing} {opening}"


def respace(text, glued):
    """Puts back in a page's text the spaces `glued_words` found, through the marks the layout added."""
    for word, spaced in glued.items():
        pieces = [unicodedata.normalize("NFKC", piece) for piece in spaced.split(" ")]
        # A word cut by a hyphen at the end of its line goes on in the text: its start is enough.
        if pieces[-1].endswith("-") and len(pieces[-1]) > 1:
            pieces[-1] = pieces[-1][:-1]
        chars, cuts = "".join(pieces), set(itertools.accumulate(len(piece) for piece in pieces[:-1]))
        # Between two letters, the text may hold what the layout added where the font changes:
        # emphasis, a space, a superscript's tags.
        pattern = "".join(re.escape(c) + (r"((?:\s|[_*]|</?su[bp]>)*)" if i < len(chars) - 1 else "")
                          for i, c in enumerate(chars))

        def spaced_match(match):
            out = []
            for i, c in enumerate(chars):
                out.append(c)
                if i < len(chars) - 1:
                    between = match.group(i + 1)
                    cut = i + 1 in cuts and not re.search(r"\s", between)
                    out.append(with_space(between, match.string[:match.start(i + 1)]) if cut else between)
            return "".join(out)

        # Anywhere, even inside a longer word: a line that starts with the end of a hyphenated
        # word ("ably the tasks…" after "consider-") is joined to that word in the text.
        text = re.sub(pattern, spaced_match, text)
    return text


# MuPDF measures a line from its first span. When that is a subscript set lower ("D" then "AB"),
# the text after it sits above that baseline and is marked superscript; pymupdf4llm then writes it
# as such and glues its words, whose spaces are spans of their own: "<sup>becausethesetwovectors
# havedifferentdirections:</sup>" (OpenStax, University Physics: 193 superscripts on 18 of 114 pages).
# A superscript proper is set smaller: 0.84 of the text in that book, 0.89 in one of its boxes, 0.7 in TeX.
LIFT_SIZE = 0.92
SUP_RUN_RE = re.compile(r"(?:<sup>(?:(?!</?sup>).)*</sup>)+")


def body_size(blocks):
    """The size most of a page's text is set in, from the blocks of `get_text("dict")`; None without text."""
    sizes = collections.Counter()
    for line in (line for block in blocks for line in block.get("lines", [])):
        for span in line["spans"]:
            sizes[round(span["size"], 1)] += len(span["text"].strip())
    return max(sizes, key=sizes.get) if sizes else None


def lifted_runs(pdf_page):
    """The page's runs of text marked superscript that are not, as the direct reading glues them.

    Such a run is set as large as the page's text and sits on the baseline that most of its
    line sits on. Each maps to its text as the PDF spaces it, and whether a space comes before
    it. A run that a superscript proper of the page also spells is left out: it could be either.
    """
    blocks = [block for block in pdf_page.get_text("dict")["blocks"] if block.get("lines")]
    body = body_size(blocks)
    if body is None:
        return {}
    lifted, proper = {}, set()

    def keep(text, space_before):
        if text.strip():
            lifted.setdefault("".join(text.split()), (" ".join(text.split()), space_before))

    for block in blocks:
        chain = None  # a run that ends a line, with the runs it continues: the direct reading joins them
        for line in block["lines"]:
            bases = collections.Counter()
            for span in line["spans"]:
                bases[round(span["origin"][1])] += len(span["text"].strip())
            base = max(bases, key=bases.get)
            groups = []  # spans side by side of one kind: text, lifted, or a superscript proper
            for span in line["spans"]:
                kind = "text"
                if span["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT:
                    kind = "lifted" if not span["text"].strip() or (
                        span["size"] >= LIFT_SIZE * body and round(span["origin"][1]) == base) else "proper"
                if groups and groups[-1][0] == kind:
                    groups[-1][1].append(span)
                else:
                    groups.append((kind, [span]))
            ends = None
            for index, (kind, group) in enumerate(groups):
                text = "".join(span["text"] for span in group)
                if kind == "proper":
                    proper.add("".join(text.split()))
                if kind != "lifted":
                    continue
                space_before = not index or groups[index - 1][1][-1]["text"][-1:].isspace() or text[:1].isspace()
                keep(text, space_before)
                if not index and chain:
                    head = chain[0].rstrip()
                    # As the direct reading does, a word hyphenated at the end of the line is joined back.
                    hyphenated = head.endswith("-") and len(head.split()[-1]) > 2
                    text, space_before = (head[:-1] if hyphenated else head + " ") + text.lstrip(), chain[1]
                    keep(text, space_before)
                if index == len(groups) - 1:
                    ends = (text, space_before)
            chain = ends
    return {bare: value for bare, value in lifted.items() if bare not in proper}


def spaced_like(marked, spaced, before):
    """`marked`, a text whose spaces were lost between its emphasis marks, with the spaces of `spaced`.

    None if the two are not the same text.
    """
    chars = [c for c in spaced if not c.isspace()]
    cuts, count = set(), 0
    for c in spaced:
        if c.isspace():
            cuts.add(count)
        else:
            count += 1
    out, marks, k, gap = [], "", 0, False
    for c in marked:
        if c.isspace():
            out.append(marks + c)
            marks, gap = "", True
        elif k < len(chars) and c == chars[k]:
            cut = k in cuts and k > 0 and not gap
            out.append(with_space(marks, before + "".join(out)) if cut else marks)
            out.append(c)
            marks, gap, k = "", False, k + 1
        elif c in "*_":
            marks += c
        else:
            return None
    return "".join(out) + marks if k == len(chars) else None


def unlift(text, lifted):
    """Text the direct reading wrote as superscripts put back as text, with the PDF's spaces.

    The direct reading runs superscripts side by side into one: the lifted text and the arrow
    of the vector after it (",whereeachvectoris" then "→"). The longest runs of them that the
    PDF lifted are taken, the rest stays as it is.
    """
    if not lifted:
        return text
    out, last = [], 0
    for match in SUP_RUN_RE.finditer(text):
        elements = re.findall(r"<sup>(?:(?!</?sup>).)*</sup>", match.group())
        out.append(text[last:match.start()])
        last, i = match.end(), 0
        while i < len(elements):
            for j in range(len(elements), i, -1):
                inner = re.sub(r"</?sup>", "", "".join(elements[i:j]))
                found = lifted.get(re.sub(r"\s|[*_]", "", inner))
                head = "".join(out)
                mended_run = found and spaced_like(inner, found[0], head)
                if mended_run:
                    if found[1] and head and not head[-1].isspace():
                        out.append(" ")
                    out.append(mended_run)
                    i = j
                    break
            else:
                out.append(elements[i])
                i += 1
    return "".join(out) + text[last:]


def page_words(page):
    """The page's words as `get_text("words")` gives them, glued words cut apart."""
    glued = glued_words(page)
    if not glued:
        return page.get_text("words")
    return [(*word[:4], glued.get(word[4], word[4]), *word[5:]) for word in page.get_text("words")]


def pdf_words(page, kept):
    """Words the page carries where `kept(x, y)` holds for their middle, as the PDF gives them.

    A word hyphenated at the end of a line is joined back, as the direct reading does.
    """
    text, previous, previous_box = "", None, None
    for x0, y0, x1, y1, word, block, line, _ in page_words(page):
        if not kept((x0 + x1) / 2, (y0 + y1) / 2):
            continue
        if text.endswith("-") and previous != (block, line) and wraps(previous_box, (x0, y0, x1, y1)):
            text = text[:-1] + word
        else:
            text += " " + word
        previous, previous_box = (block, line), (x0, y0, x1, y1)
    return collections.Counter(all_words(text))


def box_words(page, bbox):
    """Words the page carries in a box, as the PDF gives them.

    The direct reading of a table sticks words together ("ParameterZin") and keeps the end-of-line
    hyphenation ("com- plete"): measuring it against itself would refuse a model that reads right.
    """
    a, b, c, d = bbox
    return pdf_words(page, lambda x, y: a <= x < c and b <= y < d)


def text_lines(words):
    """The words of a zone, arranged in lines from top to bottom: [(top, [word…])]."""
    lines = []
    for word in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        middle = (word[1] + word[3]) / 2
        if lines and abs(middle - lines[-1][0]) <= LINE_TOLERANCE:
            lines[-1][1].append(word)
        else:
            lines.append((middle, [word]))
    return [(middle, sorted(line, key=lambda w: w[0])) for middle, line in lines]


def markdown_table(rows):
    cells = [[cell.strip().replace("|", r"\|") for cell in row] for row in rows]
    lines = ["|" + "|".join(row) + "|" for row in cells]
    return "\n".join([lines[0], "|" + "---|" * len(cells[0]), *lines[1:]])


def grid_table(page, rect, drawings):
    """A table drawn with rules (a keyword card): its columns are its vertical rules.

    A Markdown table cannot span a cell over two columns. When the body rows span
    theirs (five variables under ten numbers), the columns are the body's, and the
    header gives the span: "1–2".
    """
    edges = {}  # abscissa of the rule → its segments, from top to bottom
    for drawing in drawings:
        for item in drawing["items"]:  # a rule is a line, or a very narrow rectangle
            r = item[1] if item[0] == "re" else pymupdf.Rect(item[1], item[2]).normalize() if item[0] == "l" else None
            if r is None or r.width >= 2 or r.height <= 8 or r.y1 <= rect.y0 or r.y0 >= rect.y1:
                continue
            x = next((x for x in edges if abs(r.x0 - x) < 3), r.x0)
            edges.setdefault(x, []).append((r.y0, r.y1))
    lines = text_lines(page.get_text("words", clip=rect))
    if len(edges) < 3 or len(lines) < 2:
        return None

    def crossing(middle):
        return {x for x, spans in edges.items() if any(top - 1 <= middle <= bottom + 1 for top, bottom in spans)}

    # The rules all body rows share; failing two columns, all the rules.
    shared = set.intersection(*(crossing(middle) for middle, _ in lines[1:]))
    columns = sorted(shared) if len(shared) >= 3 else sorted(edges)
    rows = []
    for _, words in lines:
        row = [""] * (len(columns) - 1)
        for word in words:
            middle = (word[0] + word[2]) / 2
            column = max(0, min(len(row) - 1, sum(middle >= x for x in columns) - 1))
            row[column] = f"{row[column]} {word[4]}".strip()
        rows.append(row)
    # Two column numbers above a spanning cell: "1 2" reads "1–2".
    rows[0] = [f"{cell.split()[0]}–{cell.split()[-1]}" if len(cell.split()) > 1 and cell.replace(" ", "").isdigit()
               else cell for cell in rows[0]]
    # A column nothing occupies is dropped.
    used = [k for k in range(len(columns) - 1) if any(row[k] for row in rows)]
    return markdown_table([[row[k] for k in used] for row in rows]) if len(used) >= 2 else None


def list_table(page, rect):
    """A "name, description" list without rules: two columns, separated by a vertical blank."""
    words = page.get_text("words", clip=rect)
    spans = []
    for x0, x1 in sorted((word[0], word[2]) for word in words):
        if spans and x0 - spans[-1][1] < COLUMN_GAP:
            spans[-1][1] = max(spans[-1][1], x1)
        else:
            spans.append([x0, x1])
    if len(spans) != 2:
        return None
    split = (spans[0][1] + spans[1][0]) / 2
    lines = text_lines(words)
    steps = [below - above for (above, _), (below, _) in zip(lines, lines[1:])]
    step = min(steps, default=0)  # the line spacing; a new table row is further away
    rows, previous = [], None
    for middle, line in lines:
        name = " ".join(word[4] for word in line if word[0] < split)
        text = " ".join(word[4] for word in line if word[0] >= split)
        close = previous is not None and middle - previous <= 1.3 * step
        previous = middle
        if name and not text and close and rows:
            rows[-1][0] = f"{rows[-1][0]} {name}"  # a name on two lines: "C, Si," then "GAMMA0"
        elif name or not rows:
            rows.append([name, text])
        elif rows[-1][1].endswith("-"):  # a word hyphenated at the end of a line is joined back
            rows[-1][1] = rows[-1][1][:-1] + text
        else:
            rows[-1][1] = f"{rows[-1][1]} {text}"
    return markdown_table(rows) if len(rows) >= 2 else None


def split_table(page, box):
    """The tables a "table" box wrongly merges: [(rectangle, Markdown)], or None.

    The layout often takes for a single table two keyword cards and the list of
    variables that follows them (one box in three, over sixty pages of an LS-DYNA manual);
    the direct reading comes out chopped. The page's rules tell where each one starts.
    """
    rect = pymupdf.Rect(box["bbox"])
    # The layout box often stops just short of the frame: rules are searched for with some slack.
    drawings = [drawing for drawing in page.get_drawings()
                if drawing["rect"].y1 >= rect.y0 and drawing["rect"].y0 <= rect.y1
                and drawing["rect"].x1 >= rect.x0 - 20 and drawing["rect"].x0 <= rect.x1 + 20]
    spans = []
    for top, bottom in sorted((max(d["rect"].y0, rect.y0), min(d["rect"].y1, rect.y1)) for d in drawings):
        if spans and top <= spans[-1][1] + 2:
            spans[-1][1] = max(spans[-1][1], bottom)
        else:
            spans.append([top, bottom])
    grids = [(top, bottom) for top, bottom in spans if bottom - top >= MIN_GRID]
    if not grids:
        return None
    parts, cursor = [], rect.y0
    for top, bottom in [*grids, (rect.y1, rect.y1)]:
        between = pymupdf.Rect(rect.x0 - 3, cursor, rect.x1 + 15, top)
        if between.height > MIN_GRID and page.get_text("words", clip=between):
            parts.append((between, list_table(page, between)))
        if bottom > top:
            grid = pymupdf.Rect(rect.x0 - 3, top - 1, rect.x1 + 15, bottom + 1)
            parts.append((grid, grid_table(page, grid, drawings)))
        cursor = bottom
    if len(parts) < 2 or any(markdown is None for _, markdown in parts):
        return None
    return parts


class Glossary:
    """The words the PDF gives in a box, to mend the direct reading of a table against them."""

    def __init__(self, words, expected, lines=()):
        self.raw = set(words)
        self.normal = set(expected)  # words hyphenated at the end of a line joined back
        self.lines = list(lines)  # the box's lines, as `text_lines` gives them

    def __contains__(self, token):
        return token in self.raw or bool(all_words(token)) and all(w in self.normal for w in all_words(token))


def unglue(token, known):
    """A token of the direct reading cut back into the PDF words it runs together, or itself.

    Where the font changes inside a table cell, the direct reading drops the space:
    "seeMaterial", "SeeRemark".
    """
    # A word the PDF hyphenates at the end of a line ("be-", "fore") is a word: "before".
    if len(token) < 2 or token in known.raw or token.lower() in known.normal:
        return token
    cuts = {0: []}  # end → the fewest PDF words that make up the token up to there
    for end in range(1, len(token) + 1):
        options = [cuts[start] + [token[start:end]] for start in range(end)
                   if start in cuts and token[start:end] in known.raw]
        if options:
            cuts[end] = min(options, key=len)
    return " ".join(cuts[len(token)]) if len(token) in cuts else token


def rejoin(cell, known):
    """A cell where a word hyphenated at the end of one of its lines is whole again: "speci-<br>fied"."""
    pieces = cell.split("<br>")
    out = [pieces[0]]
    for piece in pieces[1:]:
        left, right = out[-1].split(" ")[-1], piece.split(" ")[0]
        if len(left) > 1 and left.endswith("-") and right[:1].isalpha() and left[:-1] + right in known:
            out[-1] = out[-1][:-1] + piece
        else:
            out.append(piece)
    return "<br>".join(out)


def mend_row(cells, known):
    """The cells of a table row, where a line of text the columns cut mid-word is one cell again.

    A full-width line of a keyword card comes out cut at the columns of the card:
    "|Card 2.T|his card is r|equired.|". A boundary that cuts a word shows that the row
    is a single line of text: it goes whole into the first cell, and the row keeps its
    number of cells.
    """
    text, cut = cells[0], False
    for cell in cells[1:]:
        left, right = text.split(" ")[-1], cell.split(" ")[0]
        parts = unglue(left + right, known).split(" ")
        # A boundary between two words run together ("ZSURF", "Globalz-coordinate") cuts nothing.
        ends = set(itertools.accumulate(len(part) for part in parts))
        if (left and right and not (left in known and right in known) and len(left) not in ends
                and all(part in known for part in parts)):
            text, cut = text + cell, True
        else:
            text = " ".join(part for part in (text, cell) if part)
    return [text] + [""] * (len(cells) - 1) if cut else cells


def characters(text):
    """The letters and digits of a text, markup aside: what two cuttings of the same text share."""
    return collections.Counter(char for char in unicodedata.normalize("NFKC", re.sub(r"<[^>]+>", "", text))
                               if char.isalnum())


def row_lines(cells, lines):
    """The lines of the PDF a table row is made of: the one run of consecutive lines of its box
    whose letters and digits are the row's. None if no run, or several, are."""
    target, runs = characters("".join(cells)), []
    for start in range(len(lines)):
        found = collections.Counter()
        for end in range(start, len(lines)):
            found += characters(" ".join(w[4] for w in lines[end][1]))
            if found == target:
                runs.append(lines[start:end + 1])
            if found == target or any(found[char] > target[char] for char in found):
                break
    return runs[0] if len(runs) == 1 else None


def rebuild_row(cells, lines, known):
    """The rows a table row of several lines is made of, rebuilt from the lines of the PDF; None
    if a word of the PDF has no cell.

    A line whose words follow each other closely is a line of text: it goes in the first cell,
    and the lines of text that follow it join it; a name set apart before it ("HEAT   Switch to
    activate…") keeps the first cell, and the text goes in the cell where the direct reading
    started it. A line of words set apart is a row of values: each word goes in the cell where
    the direct reading put it, left to right.
    """
    tokens = [set(cell.replace("<br>", " ").split()) for cell in cells]
    rows, name, text, column = [], "", "", 0

    def flush():
        nonlocal name, text, column
        if name or text:
            row = [""] * len(cells)
            row[0], row[column] = name, text
            rows.append(row)
        name, text, column = "", "", 0

    for _, words in lines:
        gaps = [b[0] - a[2] for a, b in zip(words, words[1:])]
        # A word alone on its line goes on a sentence the line above left unfinished ("…if Card 9 is",
        # "included."), not after one that ended ("…option is used.", "GMOD3").
        if (sorted(gaps)[len(gaps) // 2] < COLUMN_GAP) if gaps else (words[0][4] in tokens[column]
                                                                     and text and not text.endswith((".", ":", ";"))):
            if not text and gaps and gaps[0] >= COLUMN_GAP and words[0][4] in tokens[0]:
                start = next((k for k in range(1, len(cells)) if words[1][4] in tokens[k]), None)
                if start is not None:
                    name, column, words = words[0][4], start, words[1:]
            line = " ".join(w[4] for w in words)
            last = text.split(" ")[-1]
            if last.endswith("-") and line[:1].isalpha() and last[:-1] + line.split(" ")[0] in known:
                text = text[:-1] + line
            else:
                text = f"{text} {line}".strip()
            continue
        flush()
        row, at = [""] * len(cells), 0
        for word in words:
            at = next((k for k in range(at, len(cells)) if word[4] in tokens[k]), None)
            if at is None:
                return None
            row[at] = f"{row[at]} {word[4]}".strip()
        rows.append(row)
    flush()
    return rows


def mend_table(markdown, known):
    """A table of the direct reading, its cells mended against the words the PDF gives in its box.

    A row whose cells hold several lines ("|Card 5.T<br>RHOCPR|his card is r<br>TEMPRF|") and
    where a boundary cuts a word is rebuilt from the lines of the PDF it is made of: which line
    of a cell goes with which line of the next is not in the text.
    """
    out = []
    for line in markdown.split("\n"):
        if not (line.startswith("|") and line.endswith("|")) or set(line) <= set("|-: "):
            out.append(line)
            continue
        cells = [rejoin(cell, known) for cell in line[1:-1].split("|")]
        rows = [cells]
        if not any("<br>" in cell for cell in cells):
            rows = [mend_row(cells, known)]
        else:
            pieces = [cell.split("<br>") for cell in cells]
            levels = [[piece[k] if k < len(piece) else "" for piece in pieces] for k in range(max(map(len, pieces)))]
            if any(mend_row(level, known) != level for level in levels):
                lines = row_lines(cells, known.lines)
                rows = (lines and rebuild_row(cells, lines, known)) or rows
        for row in rows:
            out.append("|" + "|".join("<br>".join(" ".join(unglue(token, known) for token in piece.split(" "))
                                                   for piece in cell.split("<br>")) for cell in row) + "|")
    return "\n".join(out)


def join_cut_words(markdown, words):
    """A table of the direct reading where a word the columns cut in two is whole again.

    A value centred over two columns is cut at their boundary: "|6|.5|", "|0.016-|0.062|"
    (MMPDS, where each thickness heads an A and a B column). The word check cannot see it:
    "6.5" and "6 .5" are the same words to it. Two pieces are joined when the PDF gives the
    word they make more often than the table does; the word goes into the first cell. Two
    cells of as many lines join line by line: "|0.0<br>0.0|15-<br>79|" is "0.015-<br>0.079".
    `words` counts the PDF's words in the table's box, as PyMuPDF cuts them.
    """
    rows = [line[1:-1].split("|") if line.startswith("|") and line.endswith("|") and not set(line) <= set("|-: ")
            else None for line in markdown.split("\n")]
    found = collections.Counter(token for cells in rows if cells for cell in cells
                                for token in cell.replace("<br>", " ").split())
    out = []
    for line, cells in zip(markdown.split("\n"), rows):
        if cells:
            for k in range(len(cells) - 1):
                lefts, rights = cells[k].split("<br>"), cells[k + 1].split("<br>")
                if len(lefts) != len(rights) or any(not l.strip() or not r.strip() or " " in r.strip()
                                                    for l, r in zip(lefts, rights)):
                    continue
                pairs = [(l.split()[-1], r.strip()) for l, r in zip(lefts, rights)]
                joined = collections.Counter(l + r for l, r in pairs)
                if all(words[word] >= found[word] + n for word, n in joined.items()):
                    found += joined
                    found -= collections.Counter(piece for pair in pairs for piece in pair)
                    cells[k] = "<br>".join(l.rstrip() + r.strip() for l, r in zip(lefts, rights))
                    cells[k + 1] = ""
            line = "|" + "|".join(cells) + "|"
        out.append(line)
    return "\n".join(out)


def monospaced_lines(page, bbox):
    """The lines of a zone, spaces kept, if all its text is in a monospaced font; else None."""
    rect, lines = pymupdf.Rect(bbox), []
    for block in page.get_text("dict", clip=rect)["blocks"]:
        for line in block.get("lines", []):
            x0, y0, x1, y1 = line["bbox"]
            if not rect.contains(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)):
                continue
            spans = [span for span in line["spans"] if span["text"].strip()]
            if any(not span["flags"] & pymupdf.TEXT_FONT_MONOSPACED and not MONO_FONT_RE.search(span["font"])
                   for span in spans):
                return None
            if spans:
                lines.append((y0, "".join(span["text"] for span in line["spans"]).rstrip()))
    return [text for _, text in sorted(lines)] or None


def fence_code(page, chunk):
    """The page text where a listing the layout took for list items is code again.

    The layout takes the lines of a listing that start with "$" (comments of an LS-DYNA
    input deck) for list items: they came out as bullets, several lines run into one, out
    of the code block around them (three times in an LS-DYNA manual, 2026-12-07). A list
    item all in a monospaced font is code. Returns the text and the boxes, with their
    positions in the text moved to match.
    """
    text, boxes = chunk["text"], [dict(box) for box in chunk["page_boxes"]]
    for box in sorted(boxes, key=lambda box: box["pos"][0], reverse=True):
        lines = monospaced_lines(page, box["bbox"]) if box["class"] == "list-item" else None
        if not lines:
            continue
        start, end = box["pos"]
        code = "```\n" + "\n".join(lines) + "\n```\n\n"
        text = text[:start] + code + text[end:]
        for other in boxes:
            if other["pos"][0] >= end:
                other["pos"] = (other["pos"][0] + len(code) - (end - start), other["pos"][1] + len(code) - (end - start))
        box["pos"] = (start, start + len(code))
    return text, boxes


# What closes a sentence, past the marks and brackets that may follow it ("**Solution**", "engineer.)").
CLOSED_RE = re.compile(r"[.:;!?](?:\*+|_+|</su[bp]>|[)\]\"'’”»]|\s)*$")


def opens_lower(text):
    """Whether a box's text starts with a small letter, past the marks and symbols before it.

    A term in bold opens an entry of a glossary ("**dot product** the result of"), not the
    rest of a sentence: it does not count, unless it is a lone letter, a unit vector ("**j**").
    Nor does a letter that numbers a question or a part of a figure ("a. From the functional
    form", "(b) 3D elements"), nor a glyph the PDF maps to no character ("\ufffd").
    """
    for token in text.split()[:4]:
        token = re.sub(r"</?[A-Za-z][A-Za-z0-9]*>", "", token)
        if "\ufffd" in token:
            return False
        letters = [c for c in token if c.isalpha()]
        if not letters:
            continue
        if token.startswith("**") and sum(c.isalpha() for c in token.split("**")[1]) > 1:
            return False
        return letters[0].islower() and not re.fullmatch(r"\(?[a-z][.)]", token)
    return False


def join_paragraphs(page, text, boxes):
    """The page text where a paragraph the layout cut into boxes is whole again.

    The layout cuts a paragraph where a line holds taller marks, the arrows of vectors set
    above their letters: "as shown" ends a box, "in Figure 2.3, the vector" opens the next
    (OpenStax, University Physics, 28 times in 114 pages). Two boxes of text that follow
    each other are one paragraph when the first stops without closing its sentence and the
    second goes on with a small letter, right below it in the same column. Returns the
    text and the boxes, with their positions in the text moved to match.
    """
    boxes = [dict(box) for box in boxes]
    placed = sorted((box for box in boxes if box["pos"][1] > box["pos"][0]), key=lambda box: box["pos"][0])
    size = body_size(page.get_text("dict")["blocks"]) or 10
    for first, second in reversed(list(zip(placed, placed[1:]))):
        if first["class"] != "text" or second["class"] != "text" or first["pos"][1] != second["pos"][0]:
            continue
        head, tail = text[first["pos"][0]:first["pos"][1]], text[second["pos"][0]:second["pos"][1]]
        above, below = pymupdf.Rect(first["bbox"]), pymupdf.Rect(second["bbox"])
        overlap = min(above.x1, below.x1) - max(above.x0, below.x0)
        if (not head.strip() or CLOSED_RE.search(head) or head.rstrip().endswith("-")
                or re.fullmatch(r"\s*\*\*[^*]+\*\*\s*", head) or not opens_lower(tail)
                or not -2 <= below.y0 - above.y1 <= size or overlap < 0.5 * min(above.width, below.width)):
            continue
        end, start = first["pos"][0] + len(head.rstrip()), second["pos"][0]
        # A box whose first line opens with a mark lifted like a superscript, the arrow of a
        # vector, is written as a footnote, in a quote: inside a paragraph, it is none.
        quote = 2 if tail.startswith("> ") else 0
        shift = end + 1 - start - quote
        text = text[:end] + " " + text[start + quote:]
        first["pos"] = (first["pos"][0], end + 1)
        for box in boxes:
            if box is not first and box["pos"][0] >= start:
                box["pos"] = (max(box["pos"][0] + shift, end + 1), box["pos"][1] + shift)
    return text, boxes


def join_code_blocks(text):
    """Code blocks that only blank lines separate, joined into one.

    The layout cuts a listing into as many boxes as it finds groups of lines: one
    function of nineteen evenly spaced lines came out as seven code blocks.
    """
    out, in_code, held = [], False, None
    for line in text.split("\n"):
        fence = line.strip() == "```"
        if held is not None:  # a block just closed: drop the fences if another opens after blank lines
            if not line.strip():
                held.append(line)
                continue
            if fence:
                in_code, held = True, None
                continue
            out += held
            held = None
        if line.lstrip().startswith("```"):
            if in_code and fence:
                held, in_code = [line], False
                continue
            in_code = not in_code
        out.append(line)
    return "\n".join(out + (held or []))


def separate_tables(page, chunk):
    """The text of a page where wrongly merged tables are separated, and its tables.

    Returns (text, [(zone to cut out, Markdown, box)]). A separation is kept only if
    it gives back at least as many PDF words as the merged table, and no fewer numbers.
    """
    text, tables = chunk["text"], []
    boxes = [box for box in chunk["page_boxes"] if box["class"] == "table"]
    for box in sorted(boxes, key=lambda box: box["pos"][0], reverse=True):
        start, end = box["pos"]
        raw, parts = text[start:end], split_table(page, box)
        if parts:
            expected = box_words(page, box["bbox"])
            lost = [sorted((expected - collections.Counter(all_words(repair_math(candidate)))).elements())
                    for candidate in (raw, "\n".join(markdown for _, markdown in parts))]
            numbers = [sum(word.isdigit() for word in missing) for missing in lost]
            if len(lost[1]) > len(lost[0]) or numbers[1] > numbers[0]:
                parts = None
        if parts:
            text = text[:start] + "\n\n".join(markdown for _, markdown in parts) + "\n\n" + text[end:]
            tables += [(tuple(rect & page.rect), markdown, tuple(rect)) for rect, markdown in parts]
        else:
            expected = box_words(page, box["bbox"])
            words = [w for w in page.get_text("words") if in_boxes(w, [box["bbox"]])]
            known = Glossary([w[4] for w in words], expected, text_lines(words))
            whole = join_cut_words(raw, collections.Counter(w[4] for w in words))
            mended = mend_table(whole, known)
            if mended != whole:
                lost = [sum((expected - collections.Counter(all_words(repair_math(candidate)))).values())
                        for candidate in (whole, mended)]
                if lost[1] < lost[0]:
                    whole = mended
            if whole != raw:
                text, raw = text[:start] + whole + text[end:], whole
            tables.append((formula_zone(box, chunk["page_boxes"], page.rect), raw, box["bbox"]))
    return text, tables


def source_words(page, boxes):
    """Words the page carries outside header, footer and figures.

    That is what the conversion must give back: the final comparison is measured against
    it, to flag lost or cut content that no consistency check would see.
    """
    # Plain numbers rather than Rect.contains: it was a quarter of pdf2md's own time. Same
    # rule as pymupdf, which treats a rectangle as half-open.
    skipped = [tuple(box["bbox"]) for box in boxes if box["class"] in SKIPPED_BOXES]
    return pdf_words(page, lambda x, y: not any(a <= x < c and b <= y < d for a, b, c, d in skipped))


def line_key(line):
    """A line reduced so as to recognise it from one page to the next, page number removed."""
    return re.sub(r"\d+", "", norm(line))


def is_page_number(key):
    return not key or re.fullmatch(r"[ivxlcdm]{1,6}", key) is not None


def repeated_lines(doc):
    """Lines that recur on at least three pages of the PDF: headers and footers."""
    seen = collections.Counter()
    for pdf_page in doc:
        seen.update({line_key(line) for line in pdf_page.get_text().split("\n")})
    return {key for key, count in seen.items() if count >= 3}


def rescue_text(page, pdf_page, boxes, repeated):
    """Takes back as is the text of a page the layout emptied.

    pymupdf4llm takes the lone line of a page (a part heading, "Part II") for a
    footer, and discards it. A page that has nothing else would thus lose all its
    text, and silently, since the word check discards the same box. Real headers
    and footers, those that repeat from page to page, stay discarded, as do page
    numbers.
    """
    figures = [pymupdf.Rect(box["bbox"]) for box in boxes if box["class"] in {"picture", "formula"}]
    kept = []
    for block in pdf_page.get_text("blocks"):
        if block[6] != 0 or any(rect.contains(pymupdf.Rect(block[:4])) for rect in figures):
            continue
        lines = [" ".join(line.split()) for line in block[4].split("\n")]
        lines = [line for line in lines if not is_page_number(line_key(line)) and line_key(line) not in repeated]
        if lines:
            kept.append(" ".join(lines))
    text = repair_math("\n\n".join(kept))
    if not text:
        return
    page.text = "\n\n".join(part for part in (page.text.strip(), text) if part)
    page.expected = collections.Counter(all_words(text))
    page.notes.append("text taken back as is: the layout had discarded it as a header or footer")


def drawn_underscores(pdf_page):
    """The pairs of words that a drawn rule joins into one name: {("linear", "elastic")}.

    LaTeX draws the underscore of a text font as a rule, not as a character: the PDF's text
    then reads "linear elastic", with a space where the rule lies at the foot of the line,
    and the direct reading takes the rule for a strikethrough, "linear ~~e~~ lastic" (z-mat
    manual: 38 names cut in 35 pages, bookmarks no longer found).
    """
    rules = [d["rect"] for d in pdf_page.get_drawings() if d["rect"].height <= 1 and 1 < d["rect"].width < 12]
    if not rules:
        return set()
    pairs = set()
    for block in pdf_page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            chars = [char for span in line["spans"] for char in span["chars"]]
            text = "".join(char["c"] for char in chars)
            for i, char in enumerate(chars):
                if char["c"] != " ":
                    continue
                x0, y0, x1, y1 = char["bbox"]
                # At the foot of the line, under the space: not an overline, not a table's rule.
                if not any(rule.x0 < x1 and rule.x1 > x0 and min(rule.x1, x1) - max(rule.x0, x0) >= (x1 - x0) / 2
                           and (y0 + y1) / 2 <= rule.y0 <= y1 + 1 for rule in rules):
                    continue
                # NFKC: the direct reading unfolds a ligature, "coeﬃcient" is "coefficient" there.
                before = re.search(r"[A-Za-z0-9]+$", unicodedata.normalize("NFKC", text[:i]))
                after = re.match(r"[A-Za-z0-9]+", unicodedata.normalize("NFKC", text[i + 1:]))
                if before and after:
                    pairs.add((before.group(), after.group()))
    return pairs


def restore_underscores(text, pairs):
    """Puts back the underscore of each pair of `drawn_underscores`, where the text has it struck out.

    Only the struck form is mended: "linear elastic" in a sentence stays two words. What the
    layout set between the two parts (code spans, emphasis) goes, so that the name is one again:
    "`THERMAL` ~~`S`~~ `TRAIN ]`" becomes "`THERMAL_STRAIN ]`".
    """
    marks = r"[\s`_*]*"
    # A lone letter after the rule cannot be told from the struck letter of a longer name.
    pairs = [(before, after) for before, after in pairs if len(after) > 1]
    # A name of three parts, "mechanical_step_phase", is mended one rule after the other: the
    # second part is whole only once the first rule is mended.
    for _ in range(len(pairs)):
        mended = text
        for before, after in pairs:
            # The strikethrough covers the first letter after the rule; the rest of the word follows it.
            pattern = (rf"(?<![A-Za-z0-9]){re.escape(before)}{marks}~~[`_*]*{re.escape(after[0])}[`_*]*~~"
                       rf"{marks}{re.escape(after[1:])}(?![A-Za-z0-9])")
            mended = re.sub(pattern, f"{before}_{after}", mended)
        if mended == text:
            break
        text = mended
    return text


def margin_text(pdf_page, boxes, repeated, body, titles=frozenset()):
    """Text of the page's header and footer boxes that is not a running header or footer.

    The layout takes for a footer whatever ends a page: on 18/12/2026 the captions of two figures
    set at the foot of their page (Adams, Rotating Machinery Vibration) were dropped, and
    silently, since the word check skips the same boxes. A box is let go only if each of its
    lines recurs on at least three pages, is a page number, is already in the page's text `body`,
    or ends a bookmark's title of `titles` (keys of `line_key`): a running header names the current
    section, and a section of one or two pages does not make it recur. Returns the text to put
    above the page's text and the text to put below it.
    """

    def running(line):
        key = line_key(line)
        return (is_page_number(key) or key in repeated or norm(line) in known
                or len(key) >= 8 and any(title.endswith(key) for title in titles))

    words = page_words(pdf_page)
    known = norm(body)
    above, below = [], []
    for box in boxes:
        if box["class"] not in {"page-header", "page-footer"}:
            continue
        a, b, c, d = box["bbox"]
        lines = {}
        for x0, y0, x1, y1, word, block, line, _ in words:
            if a <= (x0 + x1) / 2 < c and b <= (y0 + y1) / 2 < d:
                lines.setdefault((block, line), []).append(word)
        lines = [" ".join(line) for line in lines.values()]
        # A long running title wraps: its lines are only known together.
        if running(" ".join(lines)) or all(running(line) for line in lines):
            continue
        (above if box["class"] == "page-header" else below).append(repair_math(" ".join(lines)))
    return "\n\n".join(above), "\n\n".join(below)


def mended(text, glued, rules, lifted=None):
    """The repairs of a page's direct reading, the same for its text and for the tables set apart from it.

    `read_tables` finds a table in the page's text by its exact text: kept without a repair the
    text had (a struck root, words a justification glued, a drawn underscore), it was found no
    more, and its formulas were not reread.
    """
    text = unlift(text, lifted)
    text = join_code_blocks(LEADERS_RE.sub(" … ", STRUCK_ROOT_RE.sub("√", repair_math(text))))
    return restore_underscores(respace(text, glued), rules)


def read_native(doc, numbers, image_dir, slug, dpi, log):
    """Reads the pages that have text. Returns the pages and the image → original file table."""
    import pymupdf4llm  # late import: it loads the layout model

    pages, sources = {}, {}
    repeated = None  # computed at the first page to take back, and for this document only
    titles = {line_key(entry[1]) for entry in doc.get_toc()}
    for start in range(0, len(numbers), BATCH):
        batch = numbers[start:start + BATCH]
        chunks = pymupdf4llm.to_markdown(
            doc, pages=[n - 1 for n in batch], page_chunks=True, write_images=True,
            image_path=str(image_dir), image_format="png", dpi=dpi,
            header=False, footer=False, use_ocr=False,
        )
        if len(chunks) != len(batch):  # a shift would assign one page's text to another
            raise RuntimeError(f"pymupdf4llm returned {len(chunks)} pages instead of {len(batch)}")
        for number, chunk in zip(batch, chunks):
            text, boxes = fence_code(doc[number - 1], chunk)
            text, boxes = join_paragraphs(doc[number - 1], text, boxes)
            text, tables = separate_tables(doc[number - 1], {**chunk, "text": text, "page_boxes": boxes})
            glued, rules = glued_words(doc[number - 1]), drawn_underscores(doc[number - 1])
            lifted = lifted_runs(doc[number - 1])
            page = Page(number, relink_images(mended(text, glued, rules, lifted), slug, sources))
            page.expected = source_words(doc[number - 1], chunk["page_boxes"])
            page.formula_boxes = {box["index"]: formula_zone(box, chunk["page_boxes"], doc[number - 1].rect)
                                  for box in chunk["page_boxes"] if box["class"] == "formula"}
            page.text_boxes = [tuple(box["bbox"]) for box in chunk["page_boxes"] if box["class"] in TEXT_CLASSES
                               and any(pymupdf.Rect(box["bbox"]).intersects(zone) for zone in page.formula_boxes.values())]
            for box in chunk["page_boxes"]:
                if box["class"] == "formula":
                    zone = page.formula_boxes[box["index"]]
                    parts = (formula_parts(doc[number - 1], box["bbox"], zone)
                             or given_parts(doc[number - 1], box["bbox"], zone, page.text_boxes))
                    if parts:
                        page.formula_parts[box["index"]] = parts
                        # The word check skips formula boxes: the lines of text they hold must come back.
                        # A given line is already in the page's text, and among the expected words.
                        page.expected += collections.Counter(all_words(
                            " ".join(part for kind, part in parts if kind == "text")))
            for key, (zone, raw, bbox) in enumerate(tables):
                # Only a table that carries formulas is worth rereading: the direct reading
                # flattens its fractions. A table of words, it already gets right. A model reads
                # a table of values (MMPDS) with merged cells, which are refused: eleven tables of
                # sixty pages, read for nothing because "ω" names the density.
                if repair_math(raw) != raw or MATH_GREEK_RE.search(raw):
                    page.table_boxes[key] = (zone, relink_images(mended(raw, glued, rules, lifted), slug, sources).strip(),
                                             box_words(doc[number - 1], bbox))
            margins = any(box["class"] in {"page-header", "page-footer"} for box in chunk["page_boxes"])
            if repeated is None and (margins or not all_words(page.text)):
                repeated = repeated_lines(doc)
            if not all_words(page.text):
                rescue_text(page, doc[number - 1], chunk["page_boxes"], repeated)
            elif margins:
                above, below = margin_text(doc[number - 1], chunk["page_boxes"], repeated, page.text, titles)
                if above or below:
                    page.text = "\n\n".join(part for part in (above, page.text.strip(), below) if part)
                    page.expected += collections.Counter(all_words(f"{above} {below}"))
            pages[number] = page
        log(f"  direct reading: {min(start + BATCH, len(numbers))}/{len(numbers)} pages")
    return pages, sources


# --- reading by a model ------------------------------------------------------------


def formula_zone(box, boxes, page_rect):
    """Zone to cut out to read a lone formula: its box, widened without biting into its neighbours."""
    x0, y0, x1, y1 = box["bbox"]
    left, right = x0 - ZONE_MARGIN, x1 + ZONE_MARGIN
    top, bottom = y0 - ZONE_MARGIN, y1 + ZONE_MARGIN
    for other in boxes:
        a, b, c, d = other["bbox"]
        if other is box or c <= left or a >= right:
            continue
        if d <= y0:
            top = max(top, d)
        elif b >= y1:
            bottom = min(bottom, b)
    return tuple(pymupdf.Rect(left, top, right, bottom) & page_rect)


def word_bands(words):
    """Words grouped in bands that do not overlap vertically: a line and its subscripts and
    superscripts stay together. Each band is (top, bottom, its words left to right)."""
    bands = []
    for word in sorted(words, key=lambda w: w[1]):
        if bands and word[1] < bands[-1][1] - 1:
            top, bottom, members = bands[-1]
            bands[-1] = (top, max(bottom, word[3]), members + [word])
        else:
            bands.append((word[1], word[3], [word]))
    return [(top, bottom, sorted(members, key=lambda w: w[0])) for top, bottom, members in bands]


def is_prose(words, body):
    """A line of sentence, not of formula: mostly words of two letters or more, in the body's size,
    on a single baseline.

    "Now, we can sum all torques τ′k = r′k × Fk of all external forces" is one. "dv = adt, ∫ dv = …"
    or "a. ∑Fx = msystem ax and ∑Fx = 820.0t, so" are not, nor "Iparallel-axis = Icenter of mass",
    whose words are subscripts. Neither is a band where a tall formula interleaves two lines of a
    definition list: read left to right, its words would come out shuffled.
    """
    plain = [w for w in words if PROSE_WORD_RE.fullmatch(w[4]) and abs((w[3] - w[1]) - body) <= 0.15 * body]
    if not (len(plain) >= 4 and len(plain) >= len(words) / 2
            and max(w[3] for w in plain) - min(w[3] for w in plain) <= 2):
        return False
    # A formula above or below the line, in the same band, sits over its words.
    return not any(min(w[2], o[2]) - max(w[0], o[0]) > 0.3 * min(w[2] - w[0], o[2] - o[0])
                   and abs((w[1] + w[3]) - (o[1] + o[3])) / 2 > 2 for w in plain for o in words if o is not w)


def formula_parts(pdf_page, bbox, zone):
    """Splits a formula box at the lines of text it holds, which the layout sometimes swallows.

    Returns [] for a box of formulas alone. Otherwise its parts top to bottom: ("text", line)
    for a line of sentence, given by the PDF, and ("formula", zone) for what lies between.
    """
    words = [w for w in pdf_page.get_text("words") if in_boxes(w, [bbox])]
    if not words:
        return []
    body = body_height(pdf_page)
    bands = word_bands(words)
    prose = [is_prose(members, body) for _, _, members in bands]
    if not any(prose):
        return []
    parts, top, pending = [], zone[1], False
    for (band_top, band_bottom, members), sentence in zip(bands, prose):
        if sentence:
            if pending:
                parts.append(("formula", (zone[0], top, zone[2], band_top)))
            parts.append(("text", repair_math(" ".join(w[4] for w in members))))
            top, pending = band_bottom, False
        else:
            pending = True
    if pending:
        parts.append(("formula", (zone[0], top, zone[2], zone[3])))
    # Text alone: the layout was right to see a formula there, or wrong in a way better left alone.
    return parts if any(kind == "formula" for kind, _ in parts) else []


def given_parts(pdf_page, bbox, zone, text_boxes):
    """Splits a formula box at the text boxes of the page that lie between its rows.

    Seen on 2026-12-08 in an LS-DYNA manual: "From the differential of W, we have", a text box
    of its own between two equations that the layout boxed as one formula. The page's text
    gives that line after the formula, and `formula_parts` cannot see it: the subscript of the
    equation above reaches into its band. Returns [] when no text box lies between rows of
    formula. Otherwise its parts top to bottom: ("given", the line as the PDF prints it) for
    a text box, ("formula", zone) for what lies between; the line then leaves its place in the
    page's text (`without_given_line`).
    """
    a, b, c, d = bbox
    page_words = pdf_page.get_text("words")
    formula = [w for w in page_words if in_boxes(w, [bbox]) and not in_boxes(w, text_boxes)]
    parts, top, last = [], zone[1], b
    for box in sorted(text_boxes, key=lambda box: box[1]):
        x0, y0, x1, y1 = box
        if x1 <= a or x0 >= c or not b < (y0 + y1) / 2 < d:
            continue
        above = [w for w in formula if last <= (w[1] + w[3]) / 2 < y0]
        if not above or not any((w[1] + w[3]) / 2 > y1 for w in formula):
            continue
        # A subscript of the row above may reach into the line's top, a letter of the line into the row.
        bottom = max(w[3] for w in above)
        parts.append(("formula", (zone[0], top, zone[2], (y0 + min(bottom, (y0 + y1) / 2)) / 2 if bottom > y0 else y0)))
        # In the PDF's order: the lines of a paragraph overlap too much for bands.
        line = sorted((w for w in page_words if in_boxes(w, [box])), key=lambda w: w[5:8])
        parts.append(("given", repair_math(" ".join(w[4] for w in line))))
        below = min((w[1] for w in formula if (w[1] + w[3]) / 2 > y1), default=y1)
        top = (y1 + max(below, (y0 + y1) / 2)) / 2 if below < y1 else y1
        last = y1
    if not parts:
        return []
    parts.append(("formula", (zone[0], top, zone[2], zone[3])))
    return parts


def without_given_line(text, line):
    """The page's text without the paragraph that gives `line`, and that paragraph; None if no
    single one gives it.

    pymupdf4llm may garble such a line, repeating the part of it that lies in the formula's
    box: "From the differential of W, we have , we have". A paragraph gives the line when it
    holds nearly all its letters, in order, and no word the line does not: removing it loses
    nothing. A paragraph that holds the line's letters exactly, and its markup (an index in
    <sup>), stays as it is; a garbled one gives way to the PDF's line.
    """
    def plain(text):
        return unicodedata.normalize("NFKC", re.sub(r"<[^>]+>", "", text))

    target, vocabulary = letters(plain(line)), {w.lower() for w in re.findall(r"[A-Za-z]+", plain(line))}
    if not target:
        return None

    def gives(paragraph):
        if paragraph.startswith(("<!--", "$$")) or "<br>" in paragraph:
            return False
        read = letters(plain(paragraph))
        if len(target) < 6:  # a short line, "Here,", only as it is
            return read == target
        if not {w.lower() for w in re.findall(r"[A-Za-z]+", plain(paragraph))} <= vocabulary:
            return False
        blocks = difflib.SequenceMatcher(None, read, target, autojunk=False).get_matching_blocks()
        return sum(block.size for block in blocks) >= 0.9 * len(target)

    lines = text.split("\n")
    found = [i for i, paragraph in enumerate(lines) if gives(paragraph)]
    if len(found) != 1:
        return None
    paragraph = lines.pop(found[0])
    return "\n".join(lines), paragraph.strip() if letters(plain(paragraph)) == target else line


def formula_png(pdf_page, zone, dpi=ZONE_DPI):
    """The image of a formula, laid on a white background that extends beyond it."""
    inner = pdf_page.get_pixmap(dpi=dpi, clip=pymupdf.Rect(zone), colorspace=pymupdf.csRGB, alpha=False)
    pad = round(ZONE_PAD * dpi / 72)
    canvas = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, inner.width + 2 * pad, inner.height + 2 * pad), False)
    canvas.clear_with(255)
    inner.set_origin(pad, pad)
    canvas.copy(inner, inner.irect)
    return canvas.tobytes("png")


def prompt_for(model, formula=False):
    # "z-ai/glm-ocr" at a service is Ollama's "glm-ocr": only the name counts.
    name = model.rsplit("/", 1)[-1]
    if formula == TABLE:
        prompts, default = TABLE_PROMPTS, DEFAULT_TABLE_PROMPT
    else:
        prompts, default = (FORMULA_PROMPTS, DEFAULT_FORMULA_PROMPT) if formula else (PROMPTS, DEFAULT_PROMPT)
    return next((prompt for start, prompt in prompts.items() if name.startswith(start)), default)


def ask_ollama(url, model, png, timeout=1800, formula=False):
    """Submits the image of a page, or of a lone formula, to a model. Returns its text, and whether it was truncated."""
    prompt = prompt_for(model, formula)
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(png).decode()]}],
        "stream": False,
        "think": THINK,
        "options": {"temperature": 0, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT},
    }

    def post():
        request = urllib.request.Request(
            url.rstrip("/") + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)

    attempt = 0
    while True:
        attempt += 1
        try:
            reply = post()
            break
        except urllib.error.HTTPError as error:
            if error.code == 400 and "think" in body:
                del body["think"]  # a model without reasoning refuses this field
                attempt -= 1
                continue
            # A runner that crashed or is reloading answers 5xx: the next attempt often gets through.
            if error.code < 500 or attempt >= API_TRIES:
                raise
            time.sleep(wait_before_retry(error, attempt))
        except ConnectionResetError as error:
            # Ollama restarting its runner drops the connection. A timeout or a refused connection
            # is not retried: it stops the reading, as each page would wait for nothing.
            if attempt >= API_TRIES:
                raise
            time.sleep(wait_before_retry(error, attempt))
    return reply["message"]["content"], reply.get("done_reason") == "length"


def ask_api(url, key, model, png, timeout=600, formula=False):
    """Like `ask_ollama`, with a service that speaks OpenAI's API."""
    image = "data:image/png;base64," + base64.b64encode(png).decode()
    body = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt_for(model, formula)},
            {"type": "image_url", "image_url": {"url": image}}]}],
        "temperature": 0,
        "max_tokens": NUM_PREDICT,
        # A reasoning model spends its answer thinking and returns an empty page (seen
        # at Scaleway with qwen3.6 and gemma-4: 8000 reasoning tokens, no text).
        "reasoning_effort": "none",
    }
    optional = ["reasoning_effort", "max_tokens"]
    # Without a "User-Agent" of its own, urllib's is refused (403) by some services.
    headers = {"Content-Type": "application/json", "User-Agent": f"pdf2md/{__version__}"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    attempt = 0
    while True:
        attempt += 1
        request = urllib.request.Request(url.rstrip("/") + "/chat/completions", json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                reply = json.load(response)
            break
        except urllib.error.HTTPError as error:
            detail = api_error(error)
            if error.code == 400 and optional:
                # A model refuses a field it does not know (lightonocr: "max_completion_tokens
                # is not supported"): the one the service names is removed, otherwise all of them.
                named = [field for field in optional if field.replace("max_", "max_completion_") in detail
                         or field in detail]
                for field in named or list(optional):
                    optional.remove(field)
                    del body[field]
                attempt -= 1
                continue
            # An exhausted quota also arrives as a 429 (OpenCode: "Free usage limit reached"):
            # waiting changes nothing.
            spent = error.code == 429 and QUOTA_RE.search(detail)
            if attempt < API_TRIES and not spent and (error.code == 429 or error.code >= 500):
                time.sleep(wait_before_retry(error, attempt))
                continue
            # The service's reason ("model not found", "insufficient credits") says what to fix.
            message = f"HTTP {error.code}" + (f": {detail}" if detail else "")
            # Key refused, credit or quota exhausted, a 429 that lasts despite the waits: no
            # following page will get through, and each would cost the same waits. PermissionError
            # is an OSError, which stops the reading as for an unreachable server.
            raise (PermissionError if error.code in (401, 402, 403, 429) else RuntimeError)(message) from error
    if reply.get("error"):  # some services announce the failure in a 200 response
        raise RuntimeError(error_message(reply))
    choice = reply["choices"][0]
    return choice["message"].get("content") or "", choice.get("finish_reason") == "length"


def error_message(reply):
    error = reply.get("error") if isinstance(reply, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    return " ".join(str(message or "").split())[:200]


def api_error(error):
    try:
        return error_message(json.loads(error.read()))
    except (ValueError, OSError):
        return ""


def wait_before_retry(error, attempt):
    try:
        asked = float(error.headers.get("Retry-After", ""))
    except (AttributeError, TypeError, ValueError):  # no headers: a connection cut
        asked = 5 * 2 ** (attempt - 1)
    return min(max(asked, 1), MAX_WAIT)


def cache_folder(environ=None):
    """Where to keep the models' readings: never in the output folder, which may be a vault."""
    environ = os.environ if environ is None else environ
    if environ.get("PDF2MD_CACHE"):
        return pathlib.Path(environ["PDF2MD_CACHE"])
    base = (os.name == "nt" and environ.get("LOCALAPPDATA")) or environ.get("XDG_CACHE_HOME")
    return pathlib.Path(base) / "pdf2md" if base else pathlib.Path.home() / ".cache" / "pdf2md"


def without_credentials(address):
    """"https://user:pass@host/v1" becomes "https://host/v1"; a service name is left as is."""
    parts = urllib.parse.urlsplit(address)
    if not parts.netloc or "@" not in parts.netloc:
        return address
    return urllib.parse.urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))


class Cached:
    """Keeps on disk each successful reading by a model.

    An interrupted conversion then resumes where it stopped: on 03/12/2026, stopping
    a conversion lost 231 pages already read, more than eight hours of GPU time,
    because nothing is written before the end. The key covers the very image of the
    page, the model, its address and its prompt: changing any of them rereads the page.
    """

    def __init__(self, ocr, folder, origin, log=None):
        # Written in every reading kept: a password in the address must not end up there.
        self.ocr, self.folder, self.origin = ocr, pathlib.Path(folder), without_credentials(origin)
        self.hits = 0
        self.log, self.unwritable = log, False

    def path(self, model, png, formula=False):
        digest = hashlib.sha256()
        for part in (CACHE_VERSION, self.origin, model, prompt_for(model, formula), NUM_CTX, NUM_PREDICT):
            digest.update(f"{part}\0".encode())
        digest.update(png)
        key = digest.hexdigest()
        return self.folder / key[:2] / f"{key}.json"

    def __call__(self, model, png, formula=False):
        path = self.path(model, png, formula)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            text, truncated = saved["text"], saved["truncated"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        else:
            self.hits += 1
            return text, truncated
        # A failure is not kept: the page will be read again.
        text, truncated = self.ocr(model, png, formula) if formula else self.ocr(model, png)
        record = {"text": text, "truncated": truncated, "model": model, "origin": self.origin,
                  "version": __version__, "date": datetime.datetime.now().isoformat(timespec="seconds")}
        partial = path.with_name(f"{path.stem}.{os.getpid()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Written aside then renamed: a stop in mid-write does not leave a truncated reading.
            partial.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            partial.replace(path)
        except OSError as error:
            # Without a cache the conversion still goes to the end, but it must say so: on
            # 18/12/2026 the cache's disk was full, and a stopped conversion would have read
            # every page again where its user counted on resuming.
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass
            if not self.unwritable and self.log:
                self.log(f"  warning: readings cannot be kept in {self.folder} ({error.strerror or error}); "
                         "an interrupted conversion will read them again (--cache DIR to keep them elsewhere)")
            self.unwritable = True
        return text, truncated


def clean_model_output(text):
    text = re.sub(r"<\|[^|>]*\|>", "", text or "").strip()
    # mistral-small-3.2 fences a lone formula as LaTeX code: the fence would stay in the note.
    fenced = re.fullmatch(r"```(?:markdown|md|latex|tex)?[ \t]*\n(.*?)\n?```", text, re.S)
    text = (fenced.group(1) if fenced else text).strip()
    # Obsidian only renders formulas between dollars: delimited the LaTeX way, they
    # would stay raw text there (seen with nemotron-3.5-super-vl).
    text = BLOCK_MATH_RE.sub(lambda match: f"$${match.group(1).strip()}$$", text)
    return INLINE_MATH_RE.sub(lambda match: f"${match.group(1).strip()}$", text)


def unfaithful(missing, total, check_numbers=True):
    """Why a reading that lacks the PDF words `missing`, out of `total`, cannot replace the PDF's text.

    Returns (kind, reason), or ("", "") if it can. A number cannot be lost: a wrong value costs
    only one word in two hundred, ".42788" read as "4.2788", and would pass under the threshold.
    Against an OCR layer (`check_numbers` false), a lost number does not count: the layer's numbers
    are its misreadings ("7" for "I") as often as the page's.
    """
    numbers = [word for word in missing if word.isdigit()] if check_numbers else []
    if numbers:
        return "unfaithful", "it lacks " + ("the numbers " if len(numbers) > 1 else "the number ") + " ".join(numbers[:6])
    if total and len(missing) / total > MAX_LOSS:
        return "incomplete", f"it lacks {len(missing)} words out of {total}"
    return "", ""


def lost_words(native, model_text):
    """PDF words absent from the model's reading, and the number of PDF words.

    The PDF's text is exact: a model that rereads the page for its formulas must give
    it back in full. What it loses measures how far it can be trusted.
    """
    expected = collections.Counter(all_words(native))
    missing = expected - collections.Counter(all_words(model_text))
    return sorted(missing.elements()), sum(expected.values())


# Markup is no word of the page: the target of a link ("![…](image)"), an HTML tag and its
# attributes, the name of a LaTeX environment and the columns of an array ("\begin{array}{rcl}").
# A tag's name is followed by a space or its end: "$a<b$ and $c>d$" holds none.
MARKUP_RE = re.compile(r"\]\([^()\s]*\)|<!--.*?-->|</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>"
                       r"|\\(?:begin|end)\s*\{[^{}]*\}(?:\s*\{[lcr|\s]*\})?", re.S)
MATH_SPAN_RE = re.compile(r"(?<!\\)\$\$.+?\$\$|(?<!\\)\$[^$]+\$", re.S)


def carried_words(pdf_page):
    """Every word the page carries, its running heads, captions and figure text included.

    Each in every form the PDF gives it: as written, glued words cut apart, a word hyphenated
    at the end of a line joined back. A reading may give any of them.
    """
    return (collections.Counter(all_words(" ".join(word[4] for word in pdf_page.get_text("words"))))
            | collections.Counter(all_words(" ".join(word[4] for word in page_words(pdf_page))))
            | pdf_words(pdf_page, lambda x, y: True))


def near(a, b):
    """Whether two words are one word read two ways: a letter misread ("dog" for "deg"), a subscript
    glued on ("fmax" for "F_{max}")."""
    short, longer = sorted((a, b), key=len)
    if len(longer) - len(short) <= 2 and (longer.startswith(short) or longer.endswith(short)):
        return True
    # One letter in four is already a ratio of 0.75: the ratio alone would part short words.
    if len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1:
        return True
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.8


def halves(word, pool):
    """The two words of `pool` that `word` is when written apart, None if there are none.

    An OCR layer cuts words in two on one line ("induct ance"), or puts the end of a word
    hyphenated at the end of a line in another block ("equa-" and "tion").
    """
    for cut in range(1, len(word)):
        pair = collections.Counter((word[:cut], word[cut:]))
        if not pair - pool:
            return pair
    return None


def added_words(text, pdf_page, ocr_layer=False):
    """Words of three letters or more that a model's reading holds and the page does not carry.

    The word check counted only what a reading loses: a sentence added to glm-ocr's reading of
    OpenStax p. 60 passed without a word (19 of its 21 are counted here), and so would a
    paragraph read twice (22 of 23). The measure is every word of the page, so that a reading
    of its running head or of a caption adds nothing. A word the reading writes otherwise than the PDF
    is not counted: near a word the reading lacks, or two of them written apart.
    Against an OCR layer (`ocr_layer`), formulas are left out: the layer reads them as letters.
    """
    if ocr_layer:
        text = MATH_SPAN_RE.sub(" ", text)
    read = collections.Counter(all_words(without_commands(MARKUP_RE.sub(" ", text))))
    carried = carried_words(pdf_page)
    lacking = carried - read
    added = []
    for word in long_words(sorted((read - carried).elements())):
        other = next((other for other in lacking if lacking[other] > 0 and near(word, other)), None)
        pair = None if other else halves(word, lacking)
        if other:
            lacking[other] -= 1
        elif pair:
            lacking -= pair
        else:
            added.append(word)
    return added


def running_lines(pdf_page, missing):
    """The words of the page's first and last lines when a reading lacks the whole line.

    A model leaves out the running head and the folio ("42 ONE DEGREE OF FREEDOM"); against an
    OCR layer, where nothing marks them as such, they would count as lost words.
    """
    lines = text_lines(pdf_page.get_text("words"))
    lacking, out = collections.Counter(missing), collections.Counter()
    for _, line in lines[:1] + lines[-1:]:
        words = collections.Counter(all_words(" ".join(word[4] for word in line)))
        if words and not words - lacking:
            out |= words
    return out


def drop_unknown_images(page, sources):
    """Replaces by its text a link to a figure the direct reading did not extract.

    A model may write "![](images/…)" on its own, or a link to the figure it sees,
    "![Figure 3.30](image)" (glm-ocr, OpenStax p. 154): either leads nowhere. Its text was
    read on the page, the number of the figure or its caption: it stays. The PDF's own text
    keeps its other links: it may be a guide to Markdown.
    """
    unknown, kept = [], []

    def keep(match):
        text, target = match.group(1).strip(), match.group(2).strip()
        if target.startswith("images/"):
            if target.removeprefix("images/") in sources:
                return match.group(0)
        elif page.reader == "pdf":
            return match.group(0)
        unknown.append(target.removeprefix("images/"))
        kept.extend([text] if text else [])
        return text

    page.text = LINK_RE.sub(keep, page.text)
    if unknown:
        page.notes.append("link to a missing figure removed: " + ", ".join(unknown)
                          + ("; its text kept: " + " / ".join(kept) if kept else ""))


def image_index(name):
    tail = re.search(r"-(\d+)\.\w+$", name)
    return int(tail.group(1)) if tail else -1


def anchor_images(model_text, native, dropped):
    """Puts back into a model's text the figures extracted by the direct reading.

    Each figure follows the model's line that most resembles the one that preceded it
    in the PDF. Returns the text, and the number of figures put at the end of the page
    for want of an anchor. Images of the `dropped` boxes (the formulas) are left out.
    """
    units, anchor = [], ""
    lines = native.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        match = IMAGE_RE.search(line)
        if match:
            unit = [line]
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].startswith("<!-- Start of picture text"):
                end = j
                while end < len(lines) - 1 and "End of picture text" not in lines[end]:
                    end += 1
                unit += lines[j:end + 1]
                i = end
            if image_index(match.group(1)) not in dropped:
                units.append((norm(anchor), unit))
        elif line.strip() and not line.startswith("<!--"):
            anchor = line
        i += 1

    out = model_text.split("\n")
    keys = [norm(line) for line in out]
    # The model's own links to the figures it sees ("![Figure 3.30](image)") say where they stand:
    # as many as the figures to put back, they take them in order. On OpenStax p. 154 the line
    # before the figure is a formula, which the model writes in LaTeX: the figure went above it.
    marks = [i for i, line in enumerate(out) for _ in LINK_RE.finditer(line)]
    after = collections.defaultdict(list)
    orphans = 0
    for index, (key, unit) in enumerate(units):
        if len(marks) == len(units):
            after[marks[index] - 1].append(unit)  # just above the link, which gives way to its text
            continue
        if not key:
            after[-1].append(unit)
            continue
        best = max((i for i, k in enumerate(keys) if k), key=lambda i: similarity(key, keys[i]), default=None)
        if best is not None and similarity(key, keys[best]) >= 0.6:
            after[best].append(unit)
        else:
            after[len(out) - 1].append(unit)
            orphans += 1
    result = [line for unit in after[-1] for line in (*unit, "")]
    for i, line in enumerate(out):
        result.append(line)
        for unit in after[i]:
            result += ["", *unit, ""]
    return "\n".join(result), orphans


def duration(seconds):
    if seconds < 60:
        return "less than a minute"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def remaining(durations, models_left):
    """Time left, from the pages each model has already read."""
    estimate, unknown = 0, collections.Counter()
    for model in models_left:
        # The first call loads the model (2 min against 30 s for glm-ocr): set aside as
        # soon as other measurements exist.
        known = durations[model][1:] if len(durations[model]) > 1 else durations[model]
        if known:
            estimate += sum(known) / len(known)
        else:
            unknown[model] += 1
    text = f"remaining ≈ {duration(estimate)} ({len(models_left)} p.)"
    for model, count in unknown.items():
        text += f", including {count} p. for {model}, not measured yet"
    return text


def kept(ocr, model, png, formula=False):
    return hasattr(ocr, "path") and ocr.path(model, png, formula).exists()


def space_words(latex):
    """Gives back to the words of a formula the spaces math mode swallows.

    glm-ocr writes "\\mathrm {i f} V": the formula displays "ifV". A space therefore follows and
    precedes a lowercase word, unless it is on its own a subscript, a superscript or an argument
    ("\\sigma_{\\mathrm{max}}"), and precedes a remark in parentheses ("= 0 (Arrhenius)").
    """
    def spaced(match):
        if match.group(1).replace(" ", "") in OPERATORS:
            return match.group(0)
        before, after = latex[:match.start()].rstrip(), latex[match.end():].lstrip()
        lead = "" if not before or before.endswith(("{", "&", "(", "\\\\", "\\ ")) else "\\ "
        trail = "" if not after or after.startswith(("}", "&", ")", ",", ".", ";", "\\\\", "\\ ")) else "\\ "
        return lead + match.group(0) + trail

    latex = WORD_RE.sub(spaced, latex)
    return REMARK_RE.sub(r"\\ (", latex)


# A word of a sentence: lowercase letters, or a capital and two more ("Rx", "By" are symbols).
PROSE_WORD_RE = re.compile(r"(?:[a-z]{2,}|[A-Z][a-z]{2,})(?:-[a-z]+)*[,.;:]?")
# A word that a sentence written in a formula can be given back with: letters, a closing punctuation.
PLAIN_RE = re.compile(r"\(?[A-Za-z][A-Za-z'-]*[,.;:]?\)?[,.;:]?")
# A label set beside a formula: "where", "Here,", "EQ.0.0:", "GT.0.02:".
LABEL_RE = re.compile(r"[A-Za-z][A-Za-z0-9.'-]*[,.;:)]?")
# Text in a formula, where a model writes a sentence it read in the formula's zone.
PROSE_GROUP_RE = re.compile(r"\\(?:mathrm|text|textrm|textnormal|mathit|textit|operatorname)\s*\{([^{}]*)\}")
# A dozen letters one by one: words that math mode prints run together.
RUN_TOGETHER_RE = re.compile(r"\\(?:mathrm|mathit|operatorname)\s*\{\s*(?:[A-Za-z][,.:;]?\s+){11,}[A-Za-z]")
# A word of a sentence, standing alone: a reading made of them is text, not a formula.
SENTENCE_WORD_RE = re.compile(r"(?<![A-Za-z])(?:[a-z]{3,}|[A-Z][a-z]{2,})(?![A-Za-z])")
# In an array, MathJax sets each cell in text style: the limits of a sum move beside it, fractions shrink.
ARRAY_RE = re.compile(r"(\\begin\s*\{(?:array|cases)\}(?:\s*\{[^{}]*\})?)(.*?)(\\end\s*\{(?:array|cases)\})", re.S)
LARGE_RE = re.compile(r"\\(?:sum|prod|int|oint|frac|lim)(?![A-Za-z])")
# A long arrow over a single letter is wider than the letter and overhangs the "d" before it.
ARROW_RE = re.compile(r"\\overrightarrow\s*\{\s*(\\mathbf\s*\{\s*[A-Za-z0-9]\s*\}|\\[A-Za-z]+|[A-Za-z0-9])\s*\}")
# Even the short arrow leans left over an upright letter and touches a differential "d" glued to it.
DIFFERENTIAL_RE = re.compile(r"(?<![\\A-Za-z])d\s*(?=\\vec(?![A-Za-z]))")
# Several models write the equation number beside the block, "$$...$$ (2.25)" or "(2.25) $$...$$".
NUMBERED_RE = re.compile(r"\s*(?:\((?P<before>\d+(?:\.\d+)*[a-z]?)\)\s*)?\$\$(?P<latex>.+?)\$\$"
                         r"\s*(?:\((?P<after>\d+(?:\.\d+)*[a-z]?)\))?\s*", re.S)


# A formula line followed by an equation number read apart, as its own formula: "$$(1. 1 5)$$".
LONE_TAG_RE = re.compile(r"(?m)^(\$\$(?:(?!\$\$|\n[ \t]*\n).)+?)\$\$[ \t]*\n\s*^\$\$\s*\(\s*(\d[\d \t.]*?[a-z]?)\s*\)\s*\$\$[ \t]*$", re.S)
TAG_WORD_RE = re.compile(r"\((\d+(?:\.\d+)*[a-z]?)\)")
DISPLAY_RE = re.compile(r"\$\$.+?\$\$", re.S)
# An equation number a model writes as text just after its formula: on the same line, or alone on the next.
TEXT_TAG_RE = re.compile(r"(\$\$(?:(?!\$\$).)+?)\$\$[ \t]*(?:\n[ \t]*){0,2}"
                         r"\(\s*(\d+(?:\s*\.\s*\d+)*[a-z]?)\s*\)[ \t]*(?=\n|$)", re.S)


def attach_lone_tags(text):
    """An equation number the layout boxed apart becomes the tag of the formula above it."""

    def attach(match):
        if "\\tag" in match.group(1):
            return match.group(0)
        # Out of the f-string: a backslash inside its braces is only allowed from Python 3.12 on.
        tag = re.sub(r"\s+", "", match.group(2))
        return f"{match.group(1)} \\tag{{{tag}}}$$"

    return LONE_TAG_RE.sub(attach, text)


def pdf_tags(pdf_page, zones):
    """The equation numbers the PDF prints in the formulas' zones, top to bottom: "1.20"."""
    tags = []
    for x0, y0, x1, y1, word, *_ in sorted(pdf_page.get_text("words"), key=lambda w: (w[1], w[0])):
        match = TAG_WORD_RE.fullmatch(word)
        if match and any(a <= (x0 + x1) / 2 < c and b <= (y0 + y1) / 2 < d for a, b, c, d in zones):
            tags.append(match.group(1))
    return tags


def restore_tags(text, tags):
    """Puts back the equation numbers a reading of the whole page lost.

    On 18/12/2026 glm-ocr read a page of Adams without its "(1.20)" and "(1.21)", which the
    text goes on to cite; the word check could not see it, as it leaves formulas out. The
    displayed formulas are grouped as the model wrote them, one group per run of "$$" blocks
    with nothing between them. A number is put back only when the groups are as many as the
    numbers the PDF prints: otherwise nothing says which formula it belongs to. Returns the
    text and the numbers still lost.
    """

    def holds(part, tag):
        number = r"\s*\.\s*".join(map(re.escape, tag.split(".")))
        return re.search(r"(?:\\tag\s*\{|\()\s*" + number + r"\s*[)}]", part) is not None

    # A number the model wrote beside its formula, "$$a = b$$ (1.20)", is held: adding it would double it.
    displays = " ".join(match.group() for regex in (DISPLAY_RE, TEXT_TAG_RE) for match in regex.finditer(text))
    lost = [tag for tag in tags if not holds(displays, tag)]
    if not lost:
        return text, []
    groups, end = [], None
    for match in DISPLAY_RE.finditer(text):
        if end is not None and not text[end:match.start()].strip():
            groups[-1].append(match)
        else:
            groups.append([match])
        end = match.end()
    if len(groups) != len(tags):
        return text, lost
    for group, tag in reversed(list(zip(groups, tags))):
        if tag not in lost or any("\\tag" in match.group() for match in group):
            continue
        last = group[-1]
        text = f"{text[:last.end() - 2]} \\tag{{{tag}}}$${text[last.end():]}"
        lost.remove(tag)
    return text, lost


def displayed(latex):
    """A formula's LaTeX, displayed as the PDF prints it: large operators in arrays, short arrows."""
    latex = DIFFERENTIAL_RE.sub(r"d \\, ", ARROW_RE.sub(r"\\vec {\1}", latex))

    def cells(match):
        body = match.group(2)
        if not LARGE_RE.search(body) or r"\displaystyle" in body:
            return match.group(0)
        # The space asked between two rows, "\\[6pt]", stays with the break: after the style it would print.
        body = re.sub(r"\\\\(\s*\[[^\]]*\])?(?!\s*(?:\[[^\]]*\]\s*)?$)\s*", r"\\\\\1 \\displaystyle ", body)
        body = re.sub(r"(?<!\\)&\s*", r"& \\displaystyle ", body)
        # A rule opens its row: the style goes after it.
        body = re.sub(r"\\displaystyle (\\hline|\\cline\s*\{[^{}]*\})\s*", r"\1 \\displaystyle ", body)
        return f"{match.group(1)} \\displaystyle {body.lstrip()}{match.group(3)}"

    return ARRAY_RE.sub(cells, latex)


def block_formula(text):
    """A model's answer to a lone formula, between "$$". Empty if it is unusable."""
    text = clean_model_output(text)
    numbered = NUMBERED_RE.fullmatch(text)
    # The number is the formula's tag, unless it already has one or the "block" spans several.
    if numbered and bool(numbered["before"]) != bool(numbered["after"]) and not re.search(r"\\tag|\$", numbered["latex"]):
        text = f"$${numbered['latex'].strip()} \\tag{{{numbered['before'] or numbered['after']}}}$$"
    # Two equations in the same box sometimes come back as two blocks: they are kept as they are.
    blocks = re.findall(r"\$\$(.+?)\$\$", text, re.S)
    if len(blocks) > 1 and not re.sub(r"\$\$.+?\$\$", "", text, flags=re.S).strip():
        blocks = [displayed(space_words(" ".join(block.split()))) for block in blocks]
        return "" if any(not block or "$" in block for block in blocks) else "\n\n".join(f"$${b}$$" for b in blocks)
    inner = re.fullmatch(r"\${1,2}(.+?)\${1,2}", text, re.S)
    inner = space_words(" ".join((inner.group(1) if inner else text).split()))
    # A dollar left over: several formulas, or text around them. Nothing safe to draw from it.
    return "" if not inner or "$" in inner else f"$${displayed(inner)}$$"


def place_formulas(text, formulas):
    """Replaces in the PDF's text the image of each formula, and its broken text, with its LaTeX.

    `formulas` maps the box index to its LaTeX. Returns None if a formula did not find
    its place: better then to reread the whole page than to lose it.
    """
    lines, out, placed = text.split("\n"), [], set()
    i = 0
    while i < len(lines):
        line = lines[i]
        match = IMAGE_RE.search(line)
        index = image_index(match.group(1)) if match else None
        if index in formulas and index not in placed:
            formula = formulas[index]
            if line.strip() != match.group(0):
                # Inside a line (a sentence, a table row) a comment line would cut it: the report keeps the note.
                formula = REVIEW_COMMENT_RE.sub("", formula)
            out.append(line.replace(match.group(0), formula))
            placed.add(index)
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].startswith("<!-- Start of picture text"):
                while j < len(lines) - 1 and "End of picture text" not in lines[j]:
                    j += 1
                i = j
        else:
            out.append(line)
        i += 1
    return "\n".join(out) if placed == set(formulas) else None


def formula_pieces(page):
    """Box index → its parts: the box itself, or its formulas and the lines of text between them."""
    return {index: page.formula_parts.get(index, [("formula", zone)]) for index, zone in page.formula_boxes.items()}


def in_boxes(word, boxes):
    """Whether the middle of a word lies in one of `boxes`, its right and bottom edges excluded, as
    pymupdf reads a rectangle: every zone of pdf2md counts its words this way."""
    x, y = (word[0] + word[2]) / 2, (word[1] + word[3]) / 2
    return any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in boxes)


def text_line(words, body):
    """The words of a zone if they are a line of text the layout took for a formula, else "".

    Seen on 2026-12-07 in an LS-DYNA manual: "EQ.2.0: Linear hardening", the label of a case,
    boxed as a formula and read "L i n e a r h a d d e n i n g". One line, in the body's size,
    of plain words with at least one of a sentence: no symbol, no subscript.
    """
    if len(words) < 2 or not any(PROSE_WORD_RE.fullmatch(w[4]) for w in words):
        return ""
    if not all(LABEL_RE.fullmatch(w[4]) and abs((w[3] - w[1]) - body) <= 0.15 * body for w in words):
        return ""
    if max(w[3] for w in words) - min(w[3] for w in words) > 2:
        return ""
    return " ".join(w[4] for w in sorted(words, key=lambda w: w[0]))


# What frames the rows of a formula, and stays when a row goes.
FRAME_RE = re.compile(r"\$\$|\\begin\{array\}\{[^}]*\}|\\end\{array\}")
# A row of words: once the commands are gone, letters and punctuation only.
WORDS_ROW_RE = re.compile(r"[A-Za-z\s{},.;:()'~\\-]*")


def drop_given_lines(latex, words):
    """A reading without the rows that repeat a line of text the page's text already gives.

    Seen on 2026-12-07 in an LS-DYNA manual: a line of text between two rows of a formula,
    given by the page, came back inside the formula as well, misspelt ("\\mathrm {o r}\\
    \\mathrm {s o l i d s} …" for "For solids …"), or cut ("\\mathrm {e n t i a l}\\ W, \\mathrm
    {w e h a v e}" for "From the differential of W, we have"). A row of words only, most of
    whose letters come in order in one of those lines (`words`, the PDF's), goes.
    """
    lines = [letters(" ".join(w[4] for w in line)) for _, _, line in word_bands(words)]
    lines = [line for line in lines if len(line) >= 6]
    if not lines:
        return latex

    def given(row):
        bare = without_commands(FRAME_RE.sub(" ", row))
        read = letters(bare)
        if len(read) < 6 or not WORDS_ROW_RE.fullmatch(bare):
            return False
        for line in lines:
            blocks = difflib.SequenceMatcher(None, read, line, autojunk=False).get_matching_blocks()
            if sum(block.size for block in blocks) >= 0.8 * len(read) and len(read) >= 0.3 * len(line):
                return True
        return False

    parts = re.split(r"(\\\\)", latex)  # rows, and the "\\" between them
    for i in range(0, len(parts), 2):
        if given(parts[i]):
            parts[i] = "".join(FRAME_RE.findall(parts[i]))
            # The row's own "\\" goes with it: the one after it, or before it for the last row.
            if i + 1 < len(parts):
                parts[i + 1] = ""
            elif i > 0:
                parts[i - 1] = ""
    return "".join(parts)


# The symbols counted in a formula, beside its words and digits: a lost dot or prime changes a
# quantity, a misread letter another (seen on 2026-12-08 in an LS-DYNA manual: J2' read J2 at
# 150 dpi, the dot of a strain rate lost, xi read zeta, nu read v). Greek letters, primes, dots
# of time derivatives, bars, partials. Left out: the capitals that print as Latin ones ("K" for
# Kappa), and upsilon, which the LS-DYNA manuals print for a "v" (relative volume).
GREEK_COMMANDS = {name: unicodedata.lookup(f"GREEK {case} LETTER {name.upper().replace('LAMBDA', 'LAMDA')}")
                  for case, names in (("SMALL", "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu "
                                                "xi pi rho sigma tau phi chi psi omega"),
                                      ("CAPITAL", "Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega"))
                  for name in names.split()}
GREEK_COMMANDS |= {"var" + name: GREEK_COMMANDS[name.lower() if name.islower() else name]
                   for name in ("epsilon theta phi rho pi sigma kappa Gamma Delta Theta Lambda Xi Pi Sigma Phi "
                                "Psi Omega").split()}
# Bars too: on 2026-12-08 a reading at 400 dpi found the dot of a strain rate the 300 dpi one
# had lost, but dropped the bar of an effective strain, and nothing told the two apart.
SYMBOL_COMMANDS = {"prime": "′", "dot": "˙", "ddot": "˙˙", "partial": "∂", "bar": "¯", "overline": "¯"}
# Signs too: on 2026-12-08, of 505 readings of an LS-DYNA manual, three lost a term whose digits
# and letters were all elsewhere in the formula, and only a "−" or a "+" told it.
COUNTED_SYMBOLS = set(GREEK_COMMANDS.values()) | {"′", "˙", "∂", "¯", "−", "+"}


def formula_symbols(text):
    """The symbols a text counts for, as the PDF prints them: Greek letters, primes, dots, bars,
    partials, signs."""
    # A dotted "i" may print as a dotless one and a dot. "Ḋ" is a "D" and a dot: decomposed.
    text = unicodedata.normalize("NFKC", text).replace("\u0131\u0307", "i").replace("\u0237\u0307", "j")
    text = unicodedata.normalize("NFD", text)
    # An umlaut in a word is no second derivative ("naïve", "Möller"); "ü" alone, or "üi", is one.
    text = re.sub(r"[A-Za-z\u0308]+", lambda word: word.group(0) if len(word.group(0).replace("\u0308", "")) < 3
                  else re.sub(r"(?<=[aeiouyAEIOUY])\u0308", "", word.group(0)), text)
    text = text.replace("\u0307", "˙").replace("\u0308", "˙˙")
    # A wide bar prints as overlines stacked on one letter, one per width step ("σ̅̅̅̅̅"): one bar.
    text = re.sub("[\u0304\u0305]+", "¯", text)
    text = text.replace("\u2206", "Δ").replace("ς", "σ")
    return collections.Counter(char for char in text if char in COUNTED_SYMBOLS)


def read_symbols(latex):
    """The symbols a reading counts for, its commands written as the PDF prints them."""
    names = re.findall(r"\\([A-Za-z]+)", latex)
    written = "".join(GREEK_COMMANDS.get(name) or SYMBOL_COMMANDS.get(name, "") for name in names)
    # A prime is also an apostrophe: "J_2'".
    # A minus is a hyphen in LaTeX: "a - b".
    bare = re.sub(r"\\[A-Za-z]+", " ", latex).replace("-", "−")
    return formula_symbols(written + "′" * latex.count("'")) + formula_symbols(bare)


def formula_losses(pdf_page, zone, latex, given=()):
    """What the PDF prints in a formula's zone and its reading lacks: words of three letters or more,
    digits, symbols.

    The word check skips formula zones, whose PDF text is unreadable as such. But the layout
    sometimes takes a whole table for a formula: on 2026-12-05, the "PDDT | Damage Tensor"
    table of an LS-DYNA manual lost its header and its row numbers, and one of its 6x6
    matrices came back 5x5, without a word in the report. Letters, digits and the symbols of
    `formula_symbols` survive the PDF's broken math text, so they are compared; a command name
    counts as read (\\max reads "max"). Returns the words lacking, the digits lacking with their
    counts, how many digits the PDF prints, and the symbols lacking with their counts. The words
    of the `given` boxes, which the page's text gives, are not looked for.
    """
    printed = " ".join(word[4] for word in pdf_page.get_text("words")
                       if in_boxes(word, [zone]) and not in_boxes(word, given))
    symbols = formula_symbols(repair_math(printed)) - read_symbols(latex)
    printed = unicodedata.normalize("NFKC", printed)  # "diﬀerential" is not "di" and "erential"
    read = re.sub(r"[^A-Za-z0-9]", "", latex).lower()
    # Read with and without its commands: \mathrm {T M A X} _ {\mathrm {U B C}} reads "TMAXUBC" too.
    spelt = read + " " + re.sub(r"[^A-Za-z0-9]", "", without_commands(latex)).lower()
    words = [word for word in dict.fromkeys(re.findall(r"[A-Za-z]{3,}", printed)) if word.lower() not in spelt]
    digits = collections.Counter(char for char in printed if char.isdigit())
    total = sum(digits.values())
    digits.subtract(char for char in read if char.isdigit())
    return words, {digit: count for digit, count in sorted(digits.items()) if count > 0}, total, dict(symbols)


def line_above(pdf_page, zone, count=6):
    """The last words of the line the PDF prints just above a zone: where to find it on the page."""
    x0, y0, x1, y1 = zone
    above = [word for word in pdf_page.get_text("words")
             if (word[1] + word[3]) / 2 < y0 and word[2] > x0 - 50 and word[0] < x1 + 50]
    if not above:
        return ""
    bottom = max(word[3] for word in above)
    line = sorted((word for word in above if word[3] > bottom - 4), key=lambda word: word[0])
    return " ".join(repair_math(word[4]) for word in line[-count:])


def losses_note(model, words, digits, total, symbols, context=""):
    """The note that sends a formula whose reading lacks what the PDF prints to the review.

    It says what share is lacking, and where the formula is: "the digits 1 2 3x2" alone
    did not tell a reader that two terms of nine were gone (2026-12-07).
    """
    lacks = []
    if digits:
        lost = sum(digits.values())
        detail = " ".join(digit if count == 1 else f"{digit}×{count}" for digit, count in digits.items())
        lacks.append(f"{lost} of the {total} digits the PDF prints in it ({detail})")
    if words:
        lacks.append("the words " + ", ".join(words[:8]) + (" …" if len(words) > 8 else ""))
    if symbols:
        lacks.append("the symbols " + " ".join(sym if count == 1 else f"{sym}×{count}" for sym, count in symbols.items()))
    where = f", after “{context}”" if context else ""
    return f"formula read by {model} may have lost terms or a line{where}: it lacks " + " and ".join(lacks)


def zone_words(pdf_page, zone):
    """The PDF's words in a zone, in the PDF's order, mathematical letters repaired: (x0, y0, x1, y1, word)."""
    return [(*word[:4], repair_math(word[4])) for word in pdf_page.get_text("words") if in_boxes(word, [zone])]


def body_height(pdf_page):
    """The height of the body's words: the most frequent on the page."""
    heights = collections.Counter(round(w[3] - w[1], 1) for w in pdf_page.get_text("words"))
    return heights.most_common(1)[0][0] if heights else 0


def letters(text):
    return re.sub(r"[^A-Za-z]", "", text).lower()


def without_commands(latex):
    """LaTeX without its command names: "\\theta" does not hold "the", "K_{\\mathrm{eq}}" reads "Keq"."""
    return re.sub(r"\\[A-Za-z]+", " ", latex)


def restore_prose(latex, words):
    """Gives back in the PDF's words a sentence a model wrote in a formula as a run of letters.

    glm-ocr writes a line of text that a formula's zone took in as "\\mathrm {w h e r e i t h a s}":
    math mode drops the spaces and prints "whereithas", and the model adds misspellings of its
    own ("uniaxil", "stranin"). Seen 47 times in an LS-DYNA manual on 2026-12-07. The letters are
    matched against the runs of plain words the PDF prints (`words`, in its order); the closest
    run, if close enough, replaces them.
    """
    plain = [PLAIN_RE.fullmatch(word) is not None for word in words]
    spelled = [letters(word) for word in words]

    def replace(match):
        read = letters(match.group(1))
        if len(read) < 6:
            return match.group(0)
        best, run = 0.0, None
        for i in range(len(words)):
            joined = ""
            for j in range(i, len(words)):
                if not plain[j] or len(joined) > 1.3 * len(read):
                    break
                joined += spelled[j]
                ratio = difflib.SequenceMatcher(None, read, joined, autojunk=False).ratio()
                if ratio > best:
                    best, run = ratio, (i, j + 1)
        # A lone word is only corrected when misspelt, and only a word of a sentence: a symbol's
        # name in the PDF carries its subscript glued to it ("FADEXPi" for FADEXP_i).
        if run is None or best < 0.8 or (run[1] - run[0] == 1 and (
                spelled[run[0]] == read or not re.fullmatch(r"[a-z]{4,}[,.;:]?", words[run[0]]))):
            return match.group(0)
        # Plain words only: nothing in them that LaTeX would take for a command. The model sets
        # the brackets around the run outside the text, "(\\mathrm {n o r m a l i z e d})".
        text = " ".join(words[run[0]:run[1]])
        if text.startswith("(") and not match.group(1).lstrip().startswith("("):
            text = text[1:]
        if text.endswith(")") and not match.group(1).rstrip().endswith(")"):
            text = text[:-1]
        return "\\text{" + text + "}"

    return PROSE_GROUP_RE.sub(replace, latex)


# A "\text{…}" group of a formula, its braces two levels deep at most: "\text{vector $\vec{D}_{DB}$}".
TEXT_GROUP_RE = re.compile(r"\\text\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}")
TAG_ONLY_RE = re.compile(r"\\tag\s*\{[^{}]*\}")


def prose_out_of_displays(text):
    """Puts back in the text a sentence a model wrote inside a displayed formula.

    Reading OpenStax p. 60 whole, glm-ocr wrote the sentence after an equation inside it:
    "$$\\vec{D}_{AB} = … \\text{ (see Figure 2.6(c)). This means his displacement vector
    $\\vec{D}_{DB}$ is the difference of two vectors:}$$", a centred line of the formula. A
    "\\text{…}" that holds a formula of its own is a sentence: it goes out, and the formula keeps
    the rest. Returns the text and the number of displayed formulas left holding a "$".
    """
    left = 0

    def split(match):
        nonlocal left
        inner = match.group(0)[2:-2]
        # Formula, sentence, formula…: the pieces at odd places are the sentences.
        pieces, start = [], 0
        for group in TEXT_GROUP_RE.finditer(inner):
            if "$" in group.group(1):
                pieces += [inner[start:group.start()], group.group(1)]
                start = group.end()
        pieces = [piece.strip() for piece in pieces + [inner[start:]]]
        formulas = [i for i in range(0, len(pieces) - 1, 2) if pieces[i]]
        if len(pieces) == 1 or (TAG_ONLY_RE.fullmatch(pieces[-1]) and not formulas):
            left += "$" in inner
            return match.group(0)
        # The number of the equation, set after the sentence, stays with its formula.
        if TAG_ONLY_RE.fullmatch(pieces[-1]):
            pieces[formulas[-1]] += " " + pieces.pop()
        out = []
        for i, piece in enumerate(pieces):
            if piece and i % 2 == 0:
                left += "$" in piece
                piece = f"$${piece}$$"
            out += [piece] if piece else []
        return "\n".join(out)

    return DISPLAY_RE.sub(split, text), left


def edge_labels(words, latex, body):
    """The words left and right of a formula, apart from it, that its reading lacks.

    The layout gives a formula's box its label, "EQ.0.0:", "where", "Here," set left of it, and
    glm-ocr reads the formula alone: on 2026-12-07 an LS-DYNA manual lost the conditions of its
    piecewise definitions that way, which changes their meaning. A label is plain words, one
    beside the other, in the body's size (a subscript is no label), that no other word of their
    line comes close to. A label beside the second row of a formula belongs to that row, not to
    the formula: it is left to the note.
    """
    read = re.sub(r"[^a-z0-9]", "", without_commands(latex).lower())

    def beside(a, b):
        return min(a[3], b[3]) - max(a[1], b[1]) > 0

    def label(ordered, outer):
        """The label at the end of the line of `ordered[0]`, read from it inward, if no word of its
        column lies beyond its line (`outer` tells which: above it for a label before, below for
        one after). A fraction's terms above the label's line are no such words: they stand aside."""
        taken = []
        for word in (w for w in ordered if beside(w, ordered[0])):
            if not LABEL_RE.fullmatch(word[4]) or word[3] - word[1] < 0.85 * body:
                break
            taken.append(word)
        while taken:
            others = [w for w in words if w not in taken and any(beside(w, t) for t in taken)]
            left, right = min(t[0] for t in taken), max(t[2] for t in taken)
            if all(w[0] >= right + 2 or w[2] <= left - 2 for w in others):
                break
            taken.pop()
        if taken and any(outer(w, taken) and min(w[2], max(t[2] for t in taken)) > max(w[0], min(t[0] for t in taken))
                         for w in words):
            return ""
        # Word by word: the reading may have kept the label, run together with the next one.
        found = [re.sub(r"[^a-z0-9]", "", t[4].lower()) in read for t in taken if len(letters(t[4])) >= 2]
        if not found or sum(found) > len(found) / 2:
            return ""
        return " ".join(t[4] for t in sorted(taken, key=lambda t: t[0]))

    if not words:
        return "", ""
    before = label(sorted(words, key=lambda w: w[0]), lambda w, taken: w[3] <= min(t[1] for t in taken))
    after = label(sorted(words, key=lambda w: -w[2]), lambda w, taken: w[1] >= max(t[3] for t in taken))
    return before, after if after != before else ""


def lost_prose(words, text, body):
    """Words of a sentence, in the body's size, that a reading lacks: more than two, a sentence is lost.

    Counted: "the" printed twice and read once is one lost.
    """
    read = letters(without_commands(text))
    printed = collections.Counter(letters(w[4]) for w in words
                                  if re.fullmatch(r"[a-z]{3,}[,.;:]?", w[4]) and w[3] - w[1] >= 0.85 * body)
    return [word for word, count in printed.items() for _ in range(count - read.count(word))]


def faithful_formula(latex, words, body):
    """A formula's reading made to keep what the PDF prints around it in its zone. None if unusable.

    The sentence written as a run of letters comes back in the PDF's words, the labels beside it
    as text. A reading of nothing but text is text. A reading that still lacks a sentence is
    unusable: the whole page is then read, and checked word by word.
    """
    latex = restore_prose(latex, [w[4] for w in words])
    inner = latex[2:-2] if latex.startswith("$$") else latex
    if not re.search(r"[\\$]", inner) and len(SENTENCE_WORD_RE.findall(inner)) >= 2:
        return inner.strip()
    before, after = edge_labels(words, latex, body)
    text = "\n\n".join(part for part in (before, latex, after) if part)
    return None if len(lost_prose(words, text, body)) > 2 else text


def lacking(losses):
    """What a reading lacks, as (terms, symbols): the order in which two readings compare.

    A lost word or digit is a lost term; a lost symbol, a damaged one: it only decides between
    readings that lose as many terms (seen on 2026-12-08: equations lost at 300 dpi, all there
    at 400 dpi but with their dots).
    """
    words, digits, _, symbols = losses
    return len(words) + sum(digits.values()), sum(symbols.values())


def best_reading(pdf_page, zone, latex, reading, given):
    """The reading of a formula that lacks least of what the PDF prints in its zone.

    A reading that lacks something is read again at the resolutions of `REREAD_DPIS`, by
    `reading(png, zone)`. Returns (LaTeX, its losses as `formula_losses` gives them, its resolution).
    """
    losses, kept_dpi = formula_losses(pdf_page, zone, latex, given), ZONE_DPI
    for dpi in REREAD_DPIS:
        if not any(lacking(losses)):
            break
        # Unusable at another resolution: the first reading stands.
        other = reading(formula_png(pdf_page, zone, dpi), zone)
        other_losses = formula_losses(pdf_page, zone, other, given) if other is not None else losses
        # Only a reading that lacks strictly less: on a tie, the measured resolution wins.
        if lacking(other_losses) < lacking(losses):
            latex, losses, kept_dpi = other, other_losses, dpi
    return latex, losses, kept_dpi


def move_given_lines(page):
    """The page's text without the paragraphs that give a line between two formulas, and those
    paragraphs by line. Where a line is not found once in the text, it stays where it is."""
    text, moved = page.text, {}
    for parts in formula_pieces(page).values():
        for kind, part in parts:
            if kind == "given" and (without := without_given_line(text, part)) is not None:
                text, moved[part] = without
    return text, moved


def read_formulas(page, pngs, model, ocr, pdf_page=None):
    """Has the formulas of a page read one by one. Returns its text, or None, and the number of calls.

    `pngs` are the images of the formulas of `formula_pieces`, in order. The PDF's text does not
    go through the model: it can be neither lost nor rewritten. And a lone formula reads in a
    few seconds, where the whole page takes a hundred. With `pdf_page`, a reading that lacks
    words or digits the PDF prints in its zone is read again at other resolutions, and the
    reading that lacks least is kept; one that still lacks something is noted for review.
    """
    formulas, calls, images, notes = {}, 0, iter(pngs), []
    body = body_height(pdf_page) if pdf_page is not None else 0
    given = page.text_boxes

    def reading(png, zone):
        # None if unusable; empty if the reading only repeats lines the page's text gives.
        nonlocal calls
        calls += 1
        text, truncated = ocr(model, png, True)
        latex = None if truncated else block_formula(text) or None
        if latex and pdf_page is not None:
            words = zone_words(pdf_page, zone)
            latex = drop_given_lines(latex, [w for w in words if in_boxes(w, given)])
            if not FRAME_RE.sub("", latex).strip():
                return ""
            latex = faithful_formula(latex, [w for w in words if not in_boxes(w, given)], body)
        return latex

    text, moved = move_given_lines(page)
    for index, parts in formula_pieces(page).items():
        read = []
        for kind, part in parts:
            if kind == "text":
                read.append(part)
                continue
            if kind == "given":
                if part in moved:
                    read.append(moved[part])
                continue
            png = next(images)
            line = text_line(zone_words(pdf_page, part), body) if pdf_page is not None else ""
            if line:
                # The PDF's text wins: no model to read it.
                read.append(line)
                continue
            latex = reading(png, part)
            if latex is None:
                return None, calls
            if pdf_page is not None:
                latex, (words, digits, total, symbols), kept_dpi = best_reading(pdf_page, part, latex, reading, given)
                if RUN_TOGETHER_RE.search(latex):
                    notes.append(f"formula read by {model} holds words run together, as a model wrote them")
                if kept_dpi != ZONE_DPI and not (words or digits or symbols):
                    notes.append(f"formula read by {model} again at {kept_dpi} dpi, where it lacks less of "
                                 f"what the PDF prints than at {ZONE_DPI} dpi")
                if words or digits or symbols:
                    # One note per formula: the resolution kept goes into the one that flags it.
                    reader = model if kept_dpi == ZONE_DPI else f"{model} at {kept_dpi} dpi"
                    note = losses_note(reader, words, digits, total, symbols, line_above(pdf_page, part))
                    notes.append(note)
                    # Also beside the formula, where the reader of the note will be.
                    read.append(f"<!-- pdf2md: {note.replace('--', '–')}; check it against the PDF -->")
            if latex:
                read.append(latex)
        formulas[index] = "\n\n".join(read)
    placed = place_formulas(text, formulas)
    if placed is not None:
        # A page whose formulas find no place is read whole: the notes of these readings would not hold.
        page.notes.extend(notes)
    return placed, calls


class TableReader(html.parser.HTMLParser):
    """The rows of a simple HTML table, as glm-ocr renders it."""

    def __init__(self):
        super().__init__()
        self.rows, self.cell, self.merged = [], None, False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self.cell = []
            # A merged cell has no equivalent in a Markdown table.
            self.merged |= any(name in ("rowspan", "colspan") and value not in (None, "1") for name, value in attrs)
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.rows[-1].append(" ".join("".join(self.cell).split()))
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def table_cells(line):
    return re.split(r"(?<!\\)\|", line.strip().strip("|"))


def table_shape(markdown):
    """Number of rows, rule excluded, and of columns of a Markdown table."""
    rows = [line for line in markdown.splitlines()
            if line.strip().startswith("|") and not TABLE_RULE_RE.fullmatch(line.strip())]
    return len(rows), len(table_cells(rows[0])) if rows else 0


def table_markdown(text):
    """The Markdown table a model's answer to a lone table carries. Empty if it is unusable."""
    text = clean_model_output(text)
    if "<table" in text.lower():
        reader = TableReader()
        reader.feed(text)
        rows = [row for row in reader.rows if row]
        if reader.merged or len(rows) < 2 or len({len(row) for row in rows}) != 1:
            return ""
        return markdown_table(rows)
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith("|")]
    return "\n".join(lines) if len(lines) >= 3 else ""


def table_refusal(native, table, expected=None):
    """Why a model's reading of a table does not replace the PDF's; empty if it does.

    The word count is not enough: a model can slide a cell from one row to another
    without losing a single word (seen with Mistral on 04/12/2026). The shape must stay the same.
    """
    if not table:
        return "unusable"
    if table_shape(table) != table_shape(native):
        (rows, columns), (found_rows, found_columns) = table_shape(native), table_shape(table)
        return f"of a different shape ({found_rows} rows × {found_columns} columns instead of {rows} × {columns})"
    expected = collections.Counter(all_words(native)) if expected is None else expected
    missing = sorted((expected - collections.Counter(all_words(table))).elements())
    kind, reason = unfaithful(missing, sum(expected.values()))
    return f"{kind}, {reason}" if kind else ""


def halfwidth(text):
    """Text where the full-width punctuation a model writes ("$\\beta$，material") is the Latin one."""
    text = re.sub(r"[ \t]*([，：；）])[ \t]*(?=(\|)?)",
                  lambda match: unicodedata.normalize("NFKC", match.group(1)) + ("" if match.group(2) else " "), text)
    return re.sub(r"[ \t]*（[ \t]*", " (", text)


def rows_with_formulas(native, table):
    """The PDF's table, where each row a model reread with its formulas takes that reading.

    A model that reads a table whole often reshapes it: it runs a row whose first cell is
    empty ("EQ.0: Free") into the row above (27 tables of 105 in an LS-DYNA manual, 2026-12-08),
    or loses a sentence in one cell. Its rows with formulas can still be right. A row is taken
    when its first cell names it once in each table, it has as many cells, and it holds LaTeX;
    outside its LaTeX, it holds no word the PDF row does not, and each word of the PDF row it
    does not hold there is spelt by its LaTeX ("Ea", "$E_a$"). Returns the table, the number
    of rows taken, and the PDF words their LaTeX spells, which the word check cannot see.
    """
    def key(line):
        return norm(table_cells(line)[0]) if line.strip().startswith("|") else ""

    read = collections.defaultdict(list)
    for line in table.splitlines():
        read[key(line)].append(line)
    names = collections.Counter(key(line) for line in native.split("\n"))
    out, taken, spelt = [], 0, collections.Counter()
    for line in native.split("\n"):
        name, other = key(line), read.get(key(line), [""])[-1]
        if (name and names[name] == 1 and len(read[name]) == 1 and "$" in other
                and len(table_cells(other)) == len(table_cells(line))):
            prose = collections.Counter(all_words(re.sub(r"\$[^$]*\$", " ", other)))
            math = "".join(all_words(" ".join(re.findall(r"\$[^$]*\$", other))))
            lacking = collections.Counter(all_words(line)) - prose
            if not prose - collections.Counter(all_words(line)) and all(word in math for word in lacking):
                out.append(other.strip())
                taken += 1
                spelt += lacking
                continue
        out.append(line)
    return "\n".join(out), taken, spelt


def read_tables(pdf_page, page, text, model, ocr):
    """Has the tables with formulas of a page reread. Returns the text, the number of calls and of tables replaced.

    The direct reading flattens a fraction in a cell ("υr= υ<br>υ0"); a model gives it back
    in LaTeX. Its reading replaces the PDF's table only if it keeps its shape and its words.
    """
    calls = replaced = 0
    for zone, native, expected in page.table_boxes.values():
        if text.count(native) != 1:
            page.notes.append("table with formulas not found in the text: left as read in the PDF")
            continue
        calls += 1
        answer, truncated = ocr(model, formula_png(pdf_page, zone), TABLE)
        table = "" if truncated else table_markdown(answer)
        refusal = table_refusal(native, table, expected)
        if refusal:
            table, taken, spelt = rows_with_formulas(native, table) if table else (native, 0, None)
            if taken and page.expected is not None:
                page.expected -= spelt
            if not taken:
                page.notes.append(f"table with formulas left as read in the PDF: reading by {model} {refusal}")
                continue
            page.notes.append(f"table with formulas partly reread: {taken} row(s) with formulas taken from "
                              f"the reading by {model}, the others left as read in the PDF; the whole reading "
                              f"was {refusal}")
        text = text.replace(native, halfwidth(table))
        replaced += 1
    return text, calls, replaced


class ModelError(Exception):
    """A call to a model that failed: network, missing model, unreadable answer."""


def read_with_models(doc, pages, models, ocr, dpi, log, zones=True, tables=True):
    """Has a model read the pages without text, and the formulas or the pages that carry them."""

    def ask(*args):
        # Only a failure of the model leaves the page as read in the PDF, with a note. A fault of
        # pdf2md itself must stop the conversion rather than pass for a model that did not answer:
        # the cache keeps the readings already made.
        try:
            return ocr(*args)
        except Exception as error:
            raise ModelError() from error

    todo = [page for page in pages if page.reason]
    chosen = [models["scan" if page.reader == UNREAD else "formulas"] for page in todo]
    if ocr is not None and todo:
        log(f"  {len(todo)} pages to read by a model: "
            + ", ".join(f"{count} by {model}" for model, count in collections.Counter(chosen).items()))
    durations = collections.defaultdict(list)
    unreachable = False
    reused = 0
    for done, (page, model) in enumerate(zip(todo, chosen), 1):
        scan = page.reader == UNREAD
        if ocr is None or unreachable:
            page.failed = unreachable
            if not scan:
                page.notes.append(f"{page.reason}: page left as read in the PDF, without a model")
            continue
        started = time.monotonic()
        hits, calls = getattr(ocr, "hits", 0), 0
        pdf_page = doc[page.number - 1]
        try:
            zoned, replaced = None, 0
            if zones and page.reason in ("formulas", "tables with formulas"):
                pngs = [formula_png(pdf_page, zone) for parts in formula_pieces(page).values()
                        for kind, zone in parts if kind == "formula"]
                boxes = page.table_boxes if tables else {}
                first = ((pngs[0], True) if pngs else
                         (formula_png(pdf_page, next(iter(boxes.values()))[0]), TABLE) if boxes else None)
                if first and not kept(ocr, model, *first):
                    what = " and ".join(f"{count} {name}" for count, name in ((len(pngs), "formula(s)"),
                                                                              (len(boxes), "table(s)")) if count)
                    log(f"  {model}: reading {what} on p. {page.number} ({done}/{len(todo)})…")
                zoned, calls = (read_formulas(page, pngs, model, ask, pdf_page) if page.formula_boxes
                                else (page.text, 0))
                if zoned is None:
                    page.notes.append("a formula read alone is unusable: whole page sent to the model")
                elif boxes:
                    zoned, more, replaced = read_tables(pdf_page, page, zoned, model, ask)
                    calls += more
            if zoned is None:
                png = pdf_page.get_pixmap(dpi=dpi).tobytes("png")
                if not kept(ocr, model, png):
                    log(f"  {model}: reading p. {page.number} ({done}/{len(todo)})…")
                calls += 1
                text, truncated = ask(model, png)
                # A sentence the model wrote as a run of letters comes back in the words of the page,
                # and one it wrote inside a formula goes back to the text.
                text, nested = prose_out_of_displays(restore_prose(
                    clean_model_output(text), [repair_math(w[4]) for w in pdf_page.get_text("words")]))
                # The zone path refuses a formula that holds a "$" (block_formula): here the whole
                # page would be lost for it, so the reading stays and the report points to it.
                strays = [f"{nested} formula(s) of the reading by {model} hold a stray \"$\": "
                          "check how they display"] if nested else []
        except ModelError as failure:
            error = failure.__cause__
            page.failed = True
            page.notes.append(f"reading by {model} failed ({error})")
            # Server unreachable or frozen (timeout, TimeoutError): no point waiting a timeout
            # per remaining page. An HTTP error (missing model…) only applies to this page.
            unreachable = isinstance(error, OSError) and not isinstance(error, urllib.error.HTTPError)
            continue
        # No call at all when the page's only table was not found in its text.
        if calls and getattr(ocr, "hits", 0) - hits == calls:
            # A reused reading says nothing about a model's time: it stays out of the estimate.
            reused += 1
            log(f"  {model}: p. {page.number} taken from an earlier reading ({done}/{len(todo)})")
        elif calls:
            durations[model].append(time.monotonic() - started)
            left = f"; {remaining(durations, chosen[done:])}" if done < len(todo) else ""
            log(f"  {model}: p. {page.number} read in {durations[model][-1]:.0f} s{left}")
        if zoned is not None:
            # The text stays the PDF's: only the formulas come from the model, nothing to compare.
            if page.formula_boxes:
                page.text, page.reader, page.reason = attach_lone_tags(zoned), model, "formulas, read one by one"
            elif replaced:
                page.text, page.reader, page.reason = zoned, model, "tables with formulas, read one by one"
            continue  # otherwise the page stays as read in the PDF, and its notes say why
        if truncated:
            page.notes.append(f"answer from {model} truncated, the end of the page may be missing")
        if scan:
            if text:
                page.text, page.reader = text, model
                page.notes += strays
            continue
        if page.expected is None:
            missing, total = lost_words(page.text, text)
        else:
            # Measured on the words the PDF carries, as a table is (box_words), not on the direct
            # reading: that one writes the indices of an inline formula as a number ("v 20" for
            # v₀², OpenStax p. 140), which no reading in LaTeX gives back. A faithful reading was
            # rejected for "the number 20".
            lacking = page.expected - collections.Counter(all_words(text))
            missing, total = sorted(lacking.elements()), sum(page.expected.values())
            if page.ocr_layer:
                # The direct reading of an OCR layer runs its words together ("intheshaftk"), which
                # no reading can give back: the measure is the layer's own words, those of three
                # letters or more. The shorter ones are mostly its reading of formulas as letters
                # ("cot" for "ωt", "mx"), which a model writes in LaTeX.
                running = running_lines(pdf_page, list(lacking.elements()))
                missing = long_words((lacking - running).elements())
                total = len(long_words((page.expected - running).elements()))
        kind, reason = unfaithful(missing, total, check_numbers=not page.ocr_layer)
        if kind:
            page.notes.append(f"reading by {model} rejected, {reason}: PDF text kept")
            continue
        page.notes += strays
        # Flagged, not refused: a model may rightly read what the PDF holds only as an image, the
        # text of a figure or a line an OCR layer lost (Den Hartog, Mechanical Vibrations, p. 200).
        page.added = added_words(text, pdf_page, page.ocr_layer)
        if page.added:
            page.notes.append(f"{len(page.added)} word(s) of the reading by {model} that the PDF does not carry: "
                              + " ".join(page.added[:12]) + (" …" if len(page.added) > 12 else ""))
        text, lost = restore_tags(attach_lone_tags(text), pdf_tags(pdf_page, page.formula_boxes.values()))
        if lost:
            page.notes.append(f"equation number(s) the reading by {model} lost: "
                              + ", ".join(f"({tag})" for tag in lost))
        page.text, orphans = anchor_images(text, page.text, page.formula_boxes)
        page.reader = model
        if orphans:
            page.notes.append(f"{orphans} figure(s) put at the end of the page for want of an anchor")
    if reused:
        log(f"  {reused} page(s) taken from earlier readings, without calling the model")


# --- structure ---------------------------------------------------------------------


def code_lines(lines):
    """The indices of the lines of a code block, its fences included."""
    inside, in_code = set(), False
    for i, line in enumerate(lines):
        fence = isinstance(line, str) and line.lstrip().startswith("```")
        if in_code or fence:
            inside.add(i)
        if fence:
            in_code = not in_code
    return inside


def find_title(lines, title, start):
    """Looks for a bookmark's title from line `start` on. Returns (start, end) or None.

    The lines from start to end are the title; an empty range is where a title run into its
    paragraph begins.
    """
    key = norm(title)
    if not key:
        return None
    code = code_lines(lines)
    texts = [(i, norm(line)) for i, line in enumerate(lines)
             if i >= start and i not in code and isinstance(line, str) and line.strip()
             and not NOT_A_TITLE_RE.match(line)]
    # A line set as a heading wins over an identical line of running text.
    for headings_only in (True, False):
        for n, (i, text) in enumerate(texts):
            if headings_only and not HEADING_RE.match(lines[i]):
                continue
            if text == key:
                return i, i + 1
            # A long title is cut over two lines by the layout: "*MAT_003", then "*MAT_PLASTIC_KINEMATIC".
            if n + 1 < len(texts) and key.startswith(text) and text + texts[n + 1][1] == key:
                return i, texts[n + 1][0] + 1
    # A bookmark "*MAT_006/*MAT_VISCOELASTIC" names its heading by one of its names, and the
    # heading of a keyword adds its options: "*MAT_ADD_FATIGUE_{OPTION}", "*MAT_CONSTRAINED_OPTION".
    # A name may hold a slash itself: "*MAT_181/*MAT_SIMPLIFIED_RUBBER/FOAM".
    parts = [norm(part) for part in title.split("/")]
    names = {"".join(parts[a:b]) for a in range(len(parts)) for b in range(a + 1, len(parts) + 1)} - {""}
    for i, _ in texts:
        if HEADING_RE.match(lines[i]):
            bare = norm(re.sub(r"\{[^}]*\}", "", lines[i]))
            if any(bare == name or bare.startswith(name + "option") for name in names):
                return i, i + 1
    # The heading of a section adds a word before the bookmark's title: "***behavior umat" for "umat".
    wanted = re.findall(r"[^\W_]+", title.lower())
    for i, _ in texts:
        words = re.findall(r"[^\W_]+", lines[i].lower())
        if (wanted and HEADING_RE.match(lines[i]) and words[-len(wanted):] == wanted
                and len(words) - len(wanted) <= 1):
            return i, i + 1
    # A heading run into its paragraph: "4.1.7 OBSOLETE ALLOYS, TEMPERS, AND PRODUCT FORMS – Table
    # 4.1.7 includes…" (MMPDS). The bookmark goes before the paragraph, which stays whole: (i, i).
    run_in = re.compile(r"[*_\s]*" + r"\s+".join(map(re.escape, title.split())) + r"[*_]*(?:\s*[—–:]|\s+-\s)", re.I)
    for i, _ in texts:
        if run_in.match(lines[i]):
            return i, i
    near = [(similarity(key, text), i) for i, text in texts if 0.7 < len(text) / len(key) < 1.4]
    if near and max(near)[0] >= 0.85:
        return max(near)[1], max(near)[1] + 1
    return None


def demote(line):
    """Turns back into bold a heading the bookmarks do not know ("Note:", caption, step)."""
    match = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
    if not match:
        return line
    text = match.group(1).replace("**", "").strip()
    return f"**{text}**" if text else ""


def mark_headings(text, bookmarks):
    """Replaces in a page the title of each bookmark with the bookmark's index.

    `bookmarks` lists the (index, title) of the page's bookmarks, in order. A bookmark
    whose title cannot be found is placed where the search had got to. Returns the
    lines — text, or bookmark index — and the indices of the bookmarks not found.
    """
    lines = text.split("\n")
    position, missing = 0, []
    for index, title in bookmarks:
        found = find_title(lines, title, position)
        if found:
            lines[found[0]:found[1]] = [index]
            position = found[0] + 1
        else:
            lines.insert(position, index)
            missing.append(index)
            position += 1
    code = code_lines(lines)
    return [line if isinstance(line, int) or i in code else demote(line) for i, line in enumerate(lines)], missing


def split_sections(stream, toc, level, first_page):
    """Opens a section at each bookmark of level `level` or less."""
    sections = [Section(None, first_page)]
    for page, line in stream:
        if isinstance(line, int) and toc[line][0] <= level:
            sections.append(Section(line, page))
        sections[-1].items.append((page, line))
    return sections


PAGE_MARKER_RE = re.compile(r"<!-- p\. (\d+) -->")
# A line that opens a block of its own: list, quote, table, heading, image, HTML, formula, code.
BLOCK_RE = re.compile(r"\s*(?:[-*+]\s|>|\||#|!\[|<|\$\$|```|~~~|\d+[.)]\s)")


def runs_on(before, after):
    """Whether the sentence that ends a page goes on in the line that opens the next.

    The text of a picture ends with a comment and its lines with "<br>": it stays a block.
    """
    return bool(before.strip() and after.strip() and not BLOCK_RE.match(before) and not BLOCK_RE.match(after)
                and not CLOSED_RE.search(before) and not before.rstrip().endswith(("-", "-->"))
                and "<br>" not in before and opens_lower(after))


def render(section, toc):
    """Text of a section: headings at the level relative to the one that opens it, page markers."""
    base = toc[section.bookmark][0] if section.bookmark is not None else 1
    out, current, follows = [], None, set()
    for page, line in section.items:
        if page != current and current is not None and page == current + 1:
            follows.add(page)  # the pages that go on from the one before, none being left out
        new_page, current = page != current, page
        marker = [f"<!-- p. {page} -->", ""] if new_page else []
        if isinstance(line, int):
            depth = min(max(toc[line][0] - base + 1, 1), 6)
            out += ["", "#" * depth + " " + " ".join(toc[line][1].split()), "", *marker]
        else:
            out += [*marker, line.rstrip()]
    # Blank lines merge into one, except in a code block, where they count.
    kept, in_code = [], False
    for line in out:
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if in_code or line or (kept and kept[-1]):
            kept.append(line)
    # A sentence that runs on from one page to the next stays one paragraph: its marker goes
    # at the end of the line the page cuts, where it ends nothing. On a line of its own, it
    # ends the paragraph (fifteen sentences cut in two in 114 pages of OpenStax, University Physics).
    joined, in_code, i = [], False, 0
    while i < len(kept):
        line = kept[i]
        if line.lstrip().startswith("```"):
            in_code = not in_code
        marker = None if in_code else PAGE_MARKER_RE.fullmatch(line)
        if marker and int(marker.group(1)) in follows:
            back = 2 if len(joined) > 1 and not joined[-1] else 1  # a page's text may end without a blank line
            ahead = i + 2 if i + 1 < len(kept) and not kept[i + 1] else i + 1
            if len(joined) >= back and ahead < len(kept) and runs_on(joined[-back], kept[ahead]):
                joined[-back:] = [f"{joined[-back]} {line}", kept[ahead]]
                i = ahead + 1
                continue
        joined.append(line)
        i += 1
    return "\n".join(joined).strip("\n") + "\n"


def fold_preamble(sections):
    """Puts under the first heading what precedes it on its page (a cover logo)."""
    if len(sections) > 1 and sections[0].bookmark is None:
        first, second = sections[:2]
        if all(page == second.page for page, _ in first.items):
            second.items[1:1] = first.items
            del sections[0]
    return sections


def has_text(section):
    return any(isinstance(line, int) or line.strip() for _, line in section.items)


def link(filename, label):
    # A lone bracket in a bookmark title ("Note] end") would close the link's label.
    label = re.sub(r"([\\\[\]])", r"\\\1", label)
    return f"[{label}]({urllib.parse.quote(filename)})"


def index_note(title, pdf, sections, toc, marked, report):
    """The entry note: contents linked to the files, and the conversion report."""
    opened = {section.bookmark: section for section in sections}
    lines = [f"# {title}", "", "## Contents", ""]
    if None in opened:
        section = opened[None]
        lines.append(f"- {link(section.filename, pathlib.Path(section.filename).stem)} — p. {section.page}")
    base, level = min((toc[index][0] for index in marked), default=1), -1
    for index in sorted(marked):
        depth, name, page = toc[index][:3]
        name = " ".join(name.split())
        label = link(opened[index].filename, name) if index in opened else name
        # From the shallowest bookmark listed, one step at most below the line above. Four spaces
        # after the blank line, or six under an item, make a code block, whose links are no
        # longer links: the contents of "--pages 3-4 --level 3" began with one.
        level = min(depth - base, level + 1)
        lines.append(f"{'  ' * level}- {label} — p. {page}")
    today = datetime.date.today().isoformat()
    lines += ["", "## Conversion", "",
              f"- Source: `{pdf.name}`, converted on {today} by pdf2md {__version__}"]
    lines += [("  " if line.startswith("  ") else "") + "- " + line.strip() for line in report.lines()]
    return "\n".join(lines) + "\n"


# --- review ------------------------------------------------------------------------

REVIEW_STYLE = """
body { font: 15px/1.5 system-ui, sans-serif; margin: 2rem; color: #1c1c1c; background: #fafafa; }
h1 { font-size: 1.4rem; } h2 { font-size: 1.1rem; margin: 0 0 .4rem; }
.summary, section { background: #fff; border: 1px solid #ddd; border-radius: 6px; padding: 1rem; margin: 0 0 1.2rem; }
.sides { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 1rem; align-items: start; }
.sides img { width: 100%; border: 1px solid #ccc; }
.text { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14px; }
.notes { margin: .2rem 0 .8rem; padding-left: 1.2rem; color: #8a3b00; }
.missing { color: #a00000; }
.added { color: #5b2a86; }
@media (max-width: 900px) { .sides { grid-template-columns: 1fr; } }
"""
# Formulas are displayed if the browser reaches this script; otherwise their LaTeX stays readable as is.
# Rendered as SVG: in CHTML, horizontal braces depend on a font that not every browser
# loads, and they disappeared (seen on 04/12/2026).
REVIEW_MATH = """<script>window.MathJax = {tex: {inlineMath: [['$', '$']]}};</script>
<script async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-svg.js"></script>"""


def write_review(doc, pdf, pages, sections, report, files, folder):
    """Writes the report for a program, and the review of the flagged pages for an eye.

    A word check does not see a badly closed root or a lost sign: only the page next
    to its converted text shows it, without reopening the PDF.
    """
    by_page = collections.defaultdict(list)
    for section in sections:
        for number in dict.fromkeys(number for number, _ in section.items):
            by_page[number].append(section.filename)
    flagged = [page for page in pages if page.reader != "pdf" or page.missing
               or any(note != "blank page" for note in page.notes)]
    (folder / "pages").mkdir(parents=True, exist_ok=True)
    data = {
        "pdf2md": __version__, "pdf": str(pdf), "output": str(report.out),
        "date": datetime.datetime.now().isoformat(timespec="seconds"),
        "code": report.code, "pages": report.pages, "files": files, "images": report.images,
        "bookmarks": report.bookmarks, "pdf_bookmarks": report.toc,
        "misplaced_bookmarks": [{"title": title, "page": number} for title, number in report.misplaced],
        "unread_pages": report.unread, "failed_readings": report.failed, "flagged_pages": [page.number for page in flagged],
        "to_read_whole": report.reread,
        "details": [{"page": page.number, "reader": page.reader, "reason": page.reason, "notes": page.notes,
                     "missing_words": page.missing, "added_words": page.added,
                     "files": by_page[page.number]} for page in pages],
    }
    (folder / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                                        encoding="utf-8", newline="\n")
    escape = html.escape
    body = [f"<h1>Review of {escape(pdf.name)}</h1>",
            '<div class="summary">' + "<br>".join(escape(line) for line in report.lines()[:4])
            + f"<br>{len(flagged)} page(s) to review out of {report.pages}.</div>"]
    for page in flagged:
        name = f"pages/p{page.number:04d}.jpg"
        (folder / name).write_bytes(doc[page.number - 1].get_pixmap(dpi=REVIEW_DPI).tobytes("jpeg", jpg_quality=75))
        reader = page.reader if page.reader in ("pdf", UNREAD) else f"{page.reader} ({page.reason})"
        body.append(f'<section id="p{page.number}"><h2>p. {page.number} — {escape(reader)}'
                    f' — {escape(", ".join(by_page[page.number]))}</h2>')
        if page.notes:
            body.append('<ul class="notes">' + "".join(f"<li>{escape(note)}</li>" for note in page.notes) + "</ul>")
        if page.missing:
            body.append(f'<p class="missing">PDF words missing: {escape(" ".join(page.missing))}</p>')
        if page.added:
            body.append(f'<p class="added">Words the PDF does not carry: {escape(" ".join(page.added))}</p>')
        body.append(f'<div class="sides"><img loading="lazy" src="{name}" alt="page {page.number}">'
                    f'<div class="text">{escape(page.text)}</div></div></section>')
    page_html = (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
                 f"<title>Review of {escape(pdf.name)}</title><style>{REVIEW_STYLE}</style>\n{REVIEW_MATH}</head>\n"
                 "<body>\n" + "\n".join(body) + "\n</body></html>\n")
    (folder / "review.html").write_text(page_html, encoding="utf-8", newline="\n")


# --- conversion --------------------------------------------------------------------


def convert(pdf, out=None, level=1, pages=None, ocr_pages=None, ocr=None, models=None,
            dpi=150, overwrite=False, log=print, zones=True, review=None, tables=True):
    """Converts `pdf` into the folder `out`. `ocr(model, png)` returns (text, truncated), or None.

    With `zones`, formulas are read one by one: `ocr(model, png, True)` then receives
    the image of a lone formula.
    """
    pdf = pathlib.Path(pdf)
    out = pathlib.Path(out) if out else pdf.with_suffix("")
    models = models or MODELS
    if out.exists() and not out.is_dir():
        raise NotADirectoryError(f"{out} is a file: the output must be a folder")
    if out.exists() and any(out.iterdir()) and not overwrite:
        raise FileExistsError(f"{out} exists and is not empty (--overwrite to write over it)")

    doc = pymupdf.open(pdf)
    try:
        return convert_document(doc, pdf, out, level, pages, ocr_pages, ocr, models, dpi, log, zones, review, tables)
    finally:
        doc.close()


def ocr_layer(pdf_page):
    """Whether the page's text is the OCR layer of a scan: invisible text over a picture of the page.

    Such a text is only an old reading of the image (Den Hartog, Mechanical Vibrations: "7" for
    every "I", "cot" for "ωt"), not what the page prints.
    """
    traces = pdf_page.get_texttrace()
    chars = sum(len(trace["chars"]) for trace in traces)
    hidden = sum(len(trace["chars"]) for trace in traces if trace["type"] == 3)  # 3: render mode "invisible"
    covered = max((abs(pymupdf.Rect(info["bbox"]) & pdf_page.rect) for info in pdf_page.get_image_info()), default=0)
    return bool(chars) and hidden >= OCR_HIDDEN * chars and covered >= SCAN_COVER * abs(pdf_page.rect)


def union_area(rects):
    """The area the rectangles cover together: two images laid one over the other count once."""
    rects = [rect for rect in rects if not rect.is_empty]
    xs, area = sorted({x for rect in rects for x in (rect.x0, rect.x1)}), 0.0
    for left, right in zip(xs, xs[1:]):
        top = bottom = None
        for y0, y1 in sorted((rect.y0, rect.y1) for rect in rects if rect.x0 <= left and rect.x1 >= right):
            if bottom is None or y0 > bottom:
                area += (bottom - top) * (right - left) if bottom is not None else 0
                top, bottom = y0, y1
            else:
                bottom = max(bottom, y1)
        area += (bottom - top) * (right - left) if bottom is not None else 0
    return area


def classify(pdf_page):
    """"text", "scan" (a large image, barely any text) or "blank"."""
    if len(pdf_page.get_text().strip()) >= MIN_CHARS:
        return "text"
    area = abs(pdf_page.rect)
    covered = union_area([pymupdf.Rect(info["bbox"]) & pdf_page.rect for info in pdf_page.get_image_info()])
    if area and covered / area >= SCAN_COVER:
        return "scan"
    if pdf_page.get_text().strip():
        return "text"  # a few lone words, "Part II": they are kept
    if pdf_page.get_image_info() or pdf_page.get_drawings():
        return "scan"  # a figure without text: only a model can read it
    return "blank"


def long_words(words):
    """The words of three letters or more: shorter ones are mostly an OCR's or a layout's noise."""
    return [word for word in words if len(re.sub(r"[\W\d_]", "", word)) >= 3]


def garbled(page):
    """Whether the direct reading of a page loses words enough for a model to read it whole."""
    missing = page.expected - collections.Counter(all_words(page.text))
    return len(long_words(missing.elements())) >= REREAD_WORDS


def convert_document(doc, pdf, out, level, pages, ocr_pages, ocr, models, dpi, log, zones=True, review=None, tables=True):
    numbers = parse_pages(pages, doc.page_count) if pages else list(range(1, doc.page_count + 1))
    if not numbers:
        raise ValueError(f"no page to convert: the PDF has {doc.page_count}, --pages asks for \"{pages}\"")
    forced = set(parse_pages(ocr_pages, doc.page_count)) if ocr_pages else set()
    if ocr_pages and not forced & set(numbers):
        raise ValueError(f"--ocr-pages \"{ocr_pages}\" selects no converted page")
    toc = doc.get_toc()
    slug = slugify(pdf.stem)
    report = Report(out, pages=len(numbers))

    with tempfile.TemporaryDirectory() as tmp:
        # Images go through a temporary folder: only those the final text cites
        # are copied, and nothing has to be deleted in the output folder.
        kinds = {n: classify(doc[n - 1]) for n in numbers}
        scans = [n for n in numbers if kinds[n] == "scan"]
        blanks = [n for n in numbers if kinds[n] == "blank"]
        log(f"{pdf.name}: {len(numbers)} pages, of which {len(scans)} without text and {len(blanks)} blank; "
            f"{len(toc)} bookmarks")
        by_number, sources = read_native(doc, [n for n in numbers if kinds[n] == "text"], tmp, slug, dpi, log)
        for number in scans:
            by_number[number] = Page(number, f"*Page {number}: image without text, not converted.*",
                                     reader=UNREAD, reason="page without text")
        for number in blanks:  # nothing to read: neither a model, nor "unread"
            by_number[number] = Page(number, "", notes=["blank page"])
        ordered = [by_number[n] for n in numbers]
        for page in ordered:
            if page.reader == "pdf" and page.expected is not None:
                page.ocr_layer = ocr_layer(doc[page.number - 1])
            # The request comes before detected formulas: it is the one that gets the whole page,
            # the only way to catch an inline formula the layout did not see.
            if page.reader == "pdf" and page.number in forced and kinds[page.number] != "blank":
                # On a blank page, a model can only invent: it stays flagged, nothing more.
                page.reason = "reading requested"
            elif page.reader == "pdf" and page.ocr_layer and garbled(page):
                # The direct reading of an OCR layer runs words together and lifts them into
                # superscripts; a model reads the image itself.
                page.reason = OCR_LAYER
            elif page.reader == "pdf" and page.formula_boxes:
                page.reason = "formulas"
            elif page.reader == "pdf" and page.table_boxes and zones and tables:
                page.reason = "tables with formulas"
        read_with_models(doc, ordered, models, ocr, dpi, log, zones, tables)
        for page in ordered:
            drop_unknown_images(page, sources)
        for page in ordered:
            if page.expected is None or page.reader == UNREAD:
                continue
            missing = page.missing = sorted((page.expected - collections.Counter(all_words(page.text))).elements())
            if missing:
                page.notes.append(f"{len(missing)} PDF word(s) missing from the converted text: "
                                  + " ".join(missing[:12]) + (" …" if len(missing) > 12 else ""))
            # A page already read whole by a model, or whose whole reading was rejected, would
            # only be read the same way again.
            # Nor would a page whose model did not answer: the report says so on its own.
            if len(long_words(missing)) >= REREAD_WORDS and page.reason not in ("reading requested", OCR_LAYER) and (
                    not page.failed and (page.reader == "pdf" or page.reason.endswith("read one by one"))):
                report.reread.append(page.number)

        on_page = collections.defaultdict(list)
        for index, (_, title, number, *_) in enumerate(toc):
            on_page[number].append((index, title))
        stream, marked = [], set()
        # Without a bookmark on the converted pages, the headings of the layout are kept.
        bookmarked = any(page.number in on_page for page in ordered)
        for page in ordered:
            if bookmarked:
                lines, missing = mark_headings(page.text, on_page[page.number])
                marked.update(index for index, _ in on_page[page.number])
                report.misplaced += [(" ".join(toc[i][1].split()), page.number) for i in missing]
            else:
                lines = page.text.split("\n")
            stream += [(page.number, line) for line in lines]
            if page.reader == UNREAD:
                report.unread.append(page.number)
            elif page.reader != "pdf":
                report.by_model.append((page.number, page.reader, page.reason))
            if page.failed:
                report.failed.append(page.number)
            report.notes += [(page.number, note) for note in page.notes]
        report.bookmarks, report.toc = len(marked), len(toc)

        sections = [s for s in fold_preamble(split_sections(stream, toc, level, numbers[0])) if has_text(s)]
        width = len(str(len(sections)))
        index_name = f"{safe_name(out.name)}.md"
        for order, section in enumerate(sections, 0 if sections and sections[0].bookmark is None else 1):
            if section.bookmark is None and not toc:
                name = pdf.stem
            elif section.bookmark is None:
                # "Front matter" only suits an extract that starts at the beginning of the PDF.
                name = "Front matter" if section.page == 1 else "Start of the extract"
            else:
                name = toc[section.bookmark][1]
            section.filename = f"{order:0{width}d} - {safe_name(name)}.md"
            # A folder named like a section ("3 - Installation") would give its name to the
            # entry note, which would overwrite the section; case matters for Windows.
            if section.filename.casefold() == index_name.casefold():
                section.filename = f"{order:0{width}d} - {safe_name(name)} (section).md"

        title = document_title(doc.metadata.get("title"), pdf.stem)
        texts = {section.filename: render(section, toc) for section in sections}
        cited = sorted({name for text in texts.values() for name in IMAGE_RE.findall(text) if name in sources})
        report.files, report.images = len(texts) + 1, len(cited)
        texts[index_name] = index_note(title, pdf, sections, toc, marked, report)

        out.mkdir(parents=True, exist_ok=True)
        if cited:
            (out / "images").mkdir(exist_ok=True)
        for name in cited:
            shutil.copyfile(pathlib.Path(tmp) / sources[name], out / "images" / name)
        for filename, text in texts.items():
            (out / filename).write_text(text, encoding="utf-8", newline="\n")
        if review:
            write_review(doc, pdf, ordered, sections, report, sorted(texts), pathlib.Path(review))
    return report


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"a positive integer is expected, not {value}")
    return number


def resolution(value):
    # A US page at 1500 dpi already weighs 630 MB in memory; above 600, nothing reads better.
    number = positive(value)
    if number > MAX_DPI:
        raise argparse.ArgumentTypeError(f"at most {MAX_DPI} dpi, not {value}")
    return number


def reader(args, environ=None):
    """The reader the command line asks for: (ocr, models, notice)."""
    environ = os.environ if environ is None else environ
    given = {"formulas": args.formula_model, "scan": args.scan_model}
    if not args.api:
        url = args.ollama if "://" in args.ollama else "http://" + args.ollama
        models = {role: given[role] or MODELS[role] for role in MODELS}
        ocr = ((lambda model, png, formula=False: ask_ollama(url, model, png, formula=formula))
               if args.ocr == "auto" else None)
        return ocr, models, ""
    if args.ocr != "auto":
        return None, MODELS, ""
    url, variable = SERVICES.get(args.api.lower(), (args.api, API_KEY_VARIABLE))
    if "://" not in url:
        raise ValueError(f"--api \"{args.api}\" is neither an address nor a known service ({', '.join(SERVICES)})")
    # The default models are Ollama's: a service does not know them under that name.
    only = given["formulas"] or given["scan"]
    if not only:
        raise ValueError("with --api, name the model with --formula-model or --scan-model "
                         "(one is enough for both)")
    key = environ.get(variable, "").strip()
    if not key and args.api.lower() in SERVICES:
        raise ValueError(f"the key for {args.api} is expected in the environment variable {variable}")
    models = {role: given[role] or only for role in MODELS}
    host = urllib.parse.urlsplit(url).hostname
    notice = f"Pages to be read by a model are sent to {host}: they leave this machine."
    return (lambda model, png, formula=False: ask_api(url, key, model, png, formula=formula)), models, notice


class Parser(argparse.ArgumentParser):
    """An argparse that exits with 1: codes 2 and 3 are reserved for a conversion done with gaps."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, f"Error: {message}\n")


# The French options of versions up to 0.8 stay accepted for a while, hidden from --help.
DEPRECATED_OPTIONS = {
    "--sortie": "--output", "--niveau": "--level", "--pages-ocr": "--ocr-pages", "--formules": "--formulas",
    "--tableaux": "--tables", "--modele-formules": "--formula-model", "--modele-scan": "--scan-model",
    "--ecraser": "--overwrite", "--revue": "--review", "--sans-cache": "--no-cache",
}
DEPRECATED_VALUES = {("--ocr", "non"): "no"}


def modernise(argv, warn):
    """Rewrites the French options of `argv` into their English names, and warns once for each."""
    out, warned, previous = [], set(), None
    for k, arg in enumerate(argv):
        if arg == "--":  # what follows is positional, even if it looks like an option
            return out + argv[k:]
        name, equals, value = arg.partition("=")
        if name in DEPRECATED_OPTIONS:
            new = DEPRECATED_OPTIONS[name]
            if name not in warned:
                warn(f"pdf2md: {name} is deprecated, use {new}")
                warned.add(name)
            arg, name = new + equals + value, new
        if equals and (name, value) in DEPRECATED_VALUES:
            old, value = value, DEPRECATED_VALUES[name, value]
            warn(f"pdf2md: {name} {old} is deprecated, use {name} {value}")
            arg = f"{name}={value}"
        elif (previous, arg) in DEPRECATED_VALUES:
            old, arg = arg, DEPRECATED_VALUES[previous, arg]
            warn(f"pdf2md: {previous} {old} is deprecated, use {previous} {arg}")
        out.append(arg)
        previous = name if not equals else None
    return out


def main(argv=None):
    # The Windows console is not UTF-8 by default: to set before argparse, which writes
    # the help and its errors.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = modernise(sys.argv[1:] if argv is None else list(argv), lambda message: print(message, file=sys.stderr))
    parser = Parser(
        description="Converts a PDF into a folder of Markdown notes, images included.")
    parser.add_argument("pdf", type=pathlib.Path)
    parser.add_argument("-o", "--output", type=pathlib.Path,
                        help="output folder (default: next to the PDF, named after it)")
    parser.add_argument("--level", type=positive, default=1,
                        help="bookmark level that opens a new file (default: 1, one file per chapter)")
    parser.add_argument("--pages", help="pages to convert, for example 1-40,78 (default: all)")
    parser.add_argument("--ocr", choices=["auto", "no"], default="auto",
                        help="auto: a model reads the pages without text and the pages with formulas; no: never")
    parser.add_argument("--ocr-pages", help="pages to send whole to the model, even without a detected formula")
    parser.add_argument("--formulas", choices=["zones", "page"], default="zones",
                        help="zones: the model reads each formula alone, the text stays the PDF's; "
                             "page: it rereads the whole page (default: zones)")
    parser.add_argument("--tables", choices=["zones", "pdf"], default="zones",
                        help="zones: the model rereads on their own the tables that carry formulas, and its reading "
                             "is kept only if it has the shape and the words of the table; pdf: never "
                             "(default: zones)")
    parser.add_argument("--ollama", default=os.environ.get("OLLAMA_HOST") or "http://localhost:11434",
                        help="address of the Ollama server (default: $OLLAMA_HOST, otherwise localhost)")
    parser.add_argument("--api", metavar="SERVICE|URL",
                        help="reads through a remote service rather than Ollama: "
                             + ", ".join(SERVICES) + ", or the address of an OpenAI-compatible API. "
                             "The key is given through the environment, never as an argument")
    parser.add_argument("--formula-model",
                        help=f"model for the pages with formulas (default: {MODELS['formulas']} with Ollama)")
    parser.add_argument("--scan-model",
                        help=f"model for the pages without text (default: {MODELS['scan']} with Ollama)")
    parser.add_argument("--dpi", type=resolution, default=150, help="resolution of the figures and of the pages sent to the model")
    parser.add_argument("--overwrite", action="store_true",
                        help="writes over an existing folder, without deleting anything in it")
    parser.add_argument("--cache", type=pathlib.Path,
                        help="folder where the models' readings are kept, to resume a conversion "
                             f"(default: $PDF2MD_CACHE, otherwise {cache_folder()})")
    parser.add_argument("--review", type=pathlib.Path, metavar="DIR",
                        help="writes into this folder, to choose outside a synchronised vault, report.json "
                             "(the report for a program) and review.html (each flagged page, "
                             "its image next to the converted text)")
    parser.add_argument("--no-cache", action="store_true",
                        help="neither reuse nor keep a reading: each page is read again by the model")
    parser.add_argument("--version", action="version", version=f"pdf2md {__version__}")
    args = parser.parse_args(argv)

    # pymupdf4llm writes its messages to standard output, which an agent reads: they go to standard error.
    pymupdf.set_messages(stream=sys.stderr)
    try:
        ocr, models, notice = reader(args)
    except ValueError as error:
        parser.error(str(error))
    if notice:
        print(notice, flush=True)
    if ocr is not None and not args.no_cache:
        ocr = Cached(ocr, args.cache or cache_folder(), args.api.lower() if args.api else args.ollama,
                     log=lambda message: print(message, file=sys.stderr, flush=True))
    try:
        report = convert(
            args.pdf, args.output, level=args.level, pages=args.pages, ocr_pages=args.ocr_pages, ocr=ocr,
            models=models,
            dpi=args.dpi, overwrite=args.overwrite, log=lambda message: print(message, flush=True),
            zones=args.formulas == "zones", review=args.review, tables=args.tables == "zones",
        )
    except (OSError, ValueError, RuntimeError, pymupdf.FileDataError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except MemoryError:
        print("Error: not enough memory (try a lower --dpi)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Conversion interrupted.", file=sys.stderr)
        return 130
    print(f"Written to {report.out}")
    if args.review:
        print(f"Review of the flagged pages: {args.review / 'review.html'}; report: {args.review / 'report.json'}")
    for line in report.lines():
        print(line)
    return report.code


if __name__ == "__main__":
    sys.exit(main())
