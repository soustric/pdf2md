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
    python pdf2md.py guide.pdf --api mistral --jobs 4

The result is written next to the PDF, in a folder named after it. Nothing is ever
deleted there: the folder may sit in a synchronised vault.
"""
from __future__ import annotations

import argparse
import base64
import bisect
import collections
import concurrent.futures
import copy
import dataclasses
import datetime
import difflib
import hashlib
import html
import html.parser
import itertools
import json
import math
import os
import pathlib
import queue
import re
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import pymupdf

__version__ = "0.9.79"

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
    # Mistral commits to no place for the first address; the second keeps the pages in the
    # European Union, at 1.1 times the price (its documentation, read on 22/12/2026).
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "mistral-eu": ("https://api.eu.mistral.ai/v1", "MISTRAL_API_KEY"),
}
# The model of a service when none is named: only where one is made for reading documents.
SERVICE_MODELS = {"mistral": "mistral-ocr-latest", "mistral-eu": "mistral-ocr-latest"}
# Mistral's OCR models are not asked like the others: an address of their own ("/ocr"), the image
# alone, and the page's Markdown for an answer.
OCR_MODEL = "mistral-ocr"
API_KEY_VARIABLE = "PDF2MD_API_KEY"  # key for an address given in full
API_TRIES = 4  # a shared service refuses at times (429, 5xx), an Ollama runner restarts: the page is asked again
MAX_WAIT = 60
QUOTA_RE = re.compile(r"usage limit|quota|insufficient", re.I)  # a 429 that no waiting lifts
# To change when a kept reading is no longer valid: new prompt, new cleanup…
CACHE_VERSION = 1
# Layout boxes whose text is not expected in the conversion.
SKIPPED_BOXES = {"page-header", "page-footer", "picture", "formula"}
# Only ambiguous, explicitly numbered folios need this geometric hint. Exact recurrence keeps
# the proven 0.9.42 behavior, including headers whose position alternates between pages.
MARGIN_EDGE = 0.20  # share of the page height considered a header or footer zone

# Prompt specific to a model, recognised by the start of its name. An empty one sends the image
# alone: lightonocr, as Scaleway serves it, refuses any text (HTTP 400, 22/12/2026). In small
# letters, the name is the service's: the LightOnOCR of Ollama keeps the prompts it was measured with.
PROMPTS = {"glm-ocr": "Text Recognition:", "lightonocr": ""}
# Prompt for a lone formula, cut out of its page.
FORMULA_PROMPTS = {"glm-ocr": "Formula Recognition:", "lightonocr": ""}
DEFAULT_FORMULA_PROMPT = "Convert this formula to LaTeX. Output only the LaTeX, between $$ delimiters."
# Prompt for a lone table. glm-ocr answers in HTML, the others in Markdown.
TABLE_PROMPTS = {"glm-ocr": "Table Recognition:", "lightonocr": ""}
DEFAULT_TABLE_PROMPT = (
    "Convert this table to a Markdown table. Keep every word and number exactly as printed, and keep "
    "every row and column. Write formulas and symbols as LaTeX between $ delimiters. "
    "Output only the Markdown table."
)
TABLE = "table"  # third argument of the reader for a lone table; True for a lone formula
# What the direct reading writes of the style of a word: bold, italics, scripts, a link, a formula, code.
STYLED_RE = re.compile(r"\*\*|(?<![^\W_])_[^_|\s][^_|]*_(?![^\W_])|<su[bp]>|\]\(|\$|`")
TABLE_GAP = 8  # in points: rows this close are one table, no line of text fits between them (a double rule)
MAX_SENTENCE_LINES = 3  # between two tables of a zone, what is no list is a sentence or two, no longer
TABLE_RULE_RE = re.compile(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?")  # the "|---|---|" line
# Style and spacing commands do not change a cell's mathematical content. Other known commands
# are normalized to symbols below and checked separately; unknown commands are refused.
TABLE_STYLE_COMMANDS = frozenset(
    "left right middle mathrm mathbf mathit mathsf mathtt mathcal mathbb mathfrak text textbf "
    "textit emph displaystyle limits nolimits hspace vspace quad qquad boldsymbol bm boldmath "
    "textrm textup textsf texttt textnormal textstyle scriptstyle scriptsize small large bf rm it sf mathop".split())
TABLE_FRACTION_COMMANDS = frozenset("frac dfrac tfrac".split())
TABLE_LATEX_OPERATOR_SYMBOLS = {
    "neq": "≠", "ne": "≠", "eq": "=", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
    "pm": "±", "mp": "∓", "times": "×", "cdot": "·", "div": "÷", "sqrt": "√",
    "infty": "∞", "sum": "∑", "int": "∫", "vec": "→", "overrightarrow": "→",
    "hat": "̂", "widehat": "̂", "tilde": "̃", "widetilde": "̃",
    "dot": "˙", "ddot": "˙˙", "bar": "¯", "overline": "¯", "partial": "∂", "prime": "′",
    "circ": "∘", "dots": "…", "ldots": "…", "cdots": "…", "ln": "ln", "sin": "sin",
}
TABLE_LATEX_OPERATOR_RE = re.compile(
    r"(?<!\\)\\(" + "|".join(sorted(TABLE_LATEX_OPERATOR_SYMBOLS, key=len, reverse=True)) + r")(?![A-Za-z])", re.I)
TABLE_LATEX_IGNORED_RE = re.compile(
    r"(?<!\\)\\(?:" + "|".join(sorted(TABLE_STYLE_COMMANDS | TABLE_FRACTION_COMMANDS | {"operatorname"},
                                       key=len, reverse=True)) + r")(?![A-Za-z])", re.I)
TABLE_LATEX_COMMAND_RE = re.compile(r"(?<!\\)\\([A-Za-z]+)(?![A-Za-z])")
TABLE_EXTRA_SYMBOLS = frozenset("=≠<>≤≥±∓×·÷√∞∑∫→̂̃∘…")
TABLE_FORMULA_RE = re.compile(r"\$|</?(?:sup|sub)\b", re.I)
# These are comparison-only repairs: the accepted Markdown keeps the model's own notation.
TABLE_HYPHENATION_RE = re.compile(r"([A-Za-z]{2,})-\s*<br\s*/?>\s*([A-Za-z]+)", re.I)
TABLE_DEGREE_O_RE = re.compile(r"(?<=\d)\s*<sup>\s*o\s*</sup>")
TABLE_DOTS_RE = re.compile(r"(?<!\.)\.\.\.(?!\.)")
TABLE_BAR_DASH_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<base>[A-Za-z\u0370-\u03FF])_?<sup>\s*–\s*</sup>", re.I)
TABLE_PROSE_APOSTROPHE_RE = re.compile(r"[A-Za-z]+(?:[’'][A-Za-z]+)+")
TABLE_CANONICAL_COMMANDS = frozenset("circ dots ldots cdots ln".split())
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
# What the word check does not see, no word being missing. The rules of a page show the first three,
# drawn tables its conversion did not give as drawn (`drawn_structure`): on a manual of keyword cards,
# one note in two. The text of the page shows the others, once final (`displayable`, `unreadable`).
STRUCTURE = {
    "picture": "Drawn tables left as pictures, their cells not converted",
    "text": "Drawn tables written as plain text",
    "cells": "Tables whose written cells are not the drawn ones",
    "row": "Table rows longer than their header, their last cells joined",
    "open": "Code blocks or formulas left open, closed at the end of their page",
    "signs": "Pages with unreadable characters (\"\ufffd\" or a private code)",
    "bars": "Letters written without the bar the PDF draws over them",
}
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
# So is a letter by its bar, "~~σ~~", unless the bar passes for the underline of what is above it.
STRUCK_LETTER_RE = re.compile(r"~~([^\W_])~~|<u>([^\W_])</u>")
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
# becomes "푝" (U+D45D), a Korean syllable. The cut range overlaps real Hangul, so a character
# in it is not, by itself, evidence of mathematics.
CUT_MATH_RE = re.compile("[\uD400-\uD7FF]")
CUT_PLANE = range(0xD400, 0xD800)
MATH_RE = re.compile("[\U0001D400-\U0001D7FF]")
# A named Korean text font is negative evidence. Unknown font names remain ambiguous: a subset
# or a custom math font may not say « Math ».
KOREAN_FONT_RE = re.compile(r"CJK|Korean|Hangul|Nanum|Batang|Gulim|Dotum|Gungseo|Myungjo|Baekmuk", re.I)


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
    # Every margin decision, including certain drops: margin boxes are outside the word check.
    margin_lines: list = dataclasses.field(default_factory=list)
    structure: list = dataclasses.field(default_factory=list)  # a key of STRUCTURE per defect the word check misses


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
    margin_lines: list = dataclasses.field(default_factory=list)  # every dropped or ambiguous margin line
    structure: list = dataclasses.field(default_factory=list)  # (page, key of STRUCTURE), one per defect
    placed: list = dataclasses.field(default_factory=list)  # letters of the fonts read by their place (`letters_once`)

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
                       "the same command asks again for the pages the model did not answer, the others "
                       "come from the cache")
        if self.by_model:
            groups = collections.defaultdict(list)  # otherwise a scanned PDF would make one line per page
            for page, model, reason in self.by_model:
                groups[model, reason].append(page)
            out.append("Pages read by a model, to review first: " + "; ".join(
                f"{model} ({reason}) p. {spans(pages)}" for (model, reason), pages in groups.items()))
        if self.unread:
            out.append(f"Unread pages: p. {spans(self.unread)}")
        out += margin_summary(self.margin_lines)
        if self.placed:
            out.append("Letters of formulas the PDF gives as others, read by their place in the font: "
                       + " ".join(sorted(set(unicodedata.normalize("NFKC", "".join(self.placed))))))
        for kind, label in STRUCTURE.items():
            pages = [page for page, found in self.structure if found == kind]
            if pages:
                out.append(f"{label}: {len(pages)} on p. {spans(set(pages))}")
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
        # Only "7" or "7-12": int() would take "1--2" for 1 to -2, and suggest writing "-2-1".
        match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not match:
            raise ValueError(f"invalid page range: \"{part.strip()}\", write \"7\" or \"7-12\"")
        first, last = int(match.group(1)), int(match.group(2) or match.group(1))
        if first < 1 or last < 1:
            raise ValueError(f"invalid page range: \"{part.strip()}\", pages are counted from 1")
        # A reversed range would select nothing without a word: --ocr-pages would then read none.
        if first > last:
            raise ValueError(f"reversed page range: \"{part.strip()}\", write \"{last}-{first}\"")
        # Bounded before enumerating: "1-1000000000" must not build a billion pages.
        numbers.update(range(max(first, 1), min(last, count) + 1))
    return sorted(numbers)


# --- fonts without Unicode ---------------------------------------------------------

# What the glyphs of some symbol fonts draw, whose PDF gives them no character, or a wrong one: the name
# of the glyph in the PDF, then its sign. The fonts named "Adv…" are those of the 3B2 typesetter, which
# only numbers its glyphs: "AdvP4C4E74", "51", "59" and "46" are TeX's symbols, italic, roman and extension.
# WordPerfect's ("WP…") are named by the key they stand on, "dollar" for "≥". Each sign was read on its page,
# in Boyce's Gas Turbine Engineering Handbook or in MMPDS-08 (2026-12-23): look at it there before adding
# one. Two arrows are left out on purpose, C32 of "AdvP4C4E74" and C231 of "AdvZap": the book draws them
# turned, its "↓" is the glyph of "←". "\u2060", a character without width, stands for a glyph that draws no
# sign: the bar of a radical is a stroke, which other PDFs keep out of their text; it leaves the page at the end.
SYMBOL_FONTS = {family: dict(glyph.split(":", 1) for glyph in glyphs.split()) for family, glyphs in {
    "AdvP4C4E74": "C0:− C2:× C3:∗ C6:± C14:° C17:≡ C20:≤ C21:≥ C25:≈ C28:≪ C29:≫ C33:→ C34:↑ C35:↓ C36:↔ "
                  "C48:′ C49:∞ C54:\u0338 C102:{ C103:} C106:| C112:√ C133:( C134:) C135:+ C136:= C137:[ C138:]",
    "AdvP4C4E51": "C11:α C12:β C13:γ C14:δ C15:ϵ C16:ζ C17:η C18:θ C22:μ C23:ν C24:ξ C25:π C26:ρ C27:σ C28:τ C30:ϕ "
                  "C32:ψ C33:ω C42:⇀ C58:. C59:, C60:< C61:/ C62:> C64:∂",
    "AdvP4C4E59": "C0:Γ C1:Δ C2:Θ C6:Σ C10:Ω C22:¯ C35:# C37:% C46:. C58:: C95:˙ C127:¨",
    "AdvP4C4E46": "C0:( C1:) C2:[ C3:] C16:( C17:) C18:( C19:) C20:[ C21:] C26:{ C27:} C30:/ C34:[ C35:] C40:{ C41:} "
                  "C46:/ C48:⎛ C49:⎞ C50:⎡ C51:⎤ C52:⎣ C53:⎦ C54:⎢ C55:⎥ C56:⎧ C57:⎫ C58:⎩ C59:⎭ C60:⎨ C61:⎬ C62:⎪ "
                  "C64:⎝ C65:⎠ C66:⎜ C67:⎟ C80:∑ C82:∫ C88:∑ C90:∫ C104:[ C105:] C112:√ C113:√ C114:√ C115:√ C129:\u2060",
    "AdvPi1": "C46:• C56:° C68:Δ C109:μ", "AdvPi3": "C35:©", "AdvSymb": "C61:= C68:Δ C104:η C176:° C227:©",
    "AdvP9725": "C50:2", "AdvP9794": "C78:N",
    "WPMathA": "numbersign:≤ dollar:≥ period:≈ four:∞ at:· E:° F:μ N:′ tilde:≺ ellipsis:≠",
    "WPMathB": "percent:+ ampersand:− quotesingle:=", "WPMathExtendedA": "percent:√ o:√ ampersand:\u2060 j:∑",
    "WPIconicSymbolsA": "slash:√", "WPTypographicSymbols": "A:“ at:”", "WPGreekCentury": "g:ε",
    "WPPhonetic": "three:´",
}.items()}
# The text fonts of 3B2 number their glyphs as Adobe's standard encoding does: ASCII but for the quotes, then
# a few signs. The last one draws nothing: it stands between a word and the en dash that follows it.
TEXT_GLYPHS = {f"C{code}": chr(code) for code in range(33, 127)} | {
    "C39": "’", "C96": "‘", "C137": "½", "C164": "⁄", "C177": "–", "C208": "—", "C194": "\u2060"}
# In the table of a font, a mathematical letter (U+1D400 to U+1D7FF) twice for one glyph: "<D835DF0CD835DF0C>",
# "𝜌𝜌". A plain letter twice is a ligature, "ff".
LETTER_TWICE_RE = re.compile(rb"<(D835D[C-F][0-9A-F]{2})\1>", re.I)
TOLD_LETTER_RE = re.compile(rb"(<([0-9A-F]+)>\s*<)(D835D[C-F][0-9A-F]{2})(?=>)", re.I)
# The same letter, written in the page beside a glyph the table tells otherwise: "nnnnnnn" for "necking".
LETTER_BESIDE_RE = re.compile(rb"/ActualText\s*<FEFF(D835D[C-F][0-9A-F]{2})\1+>", re.I)
MIN_IN_ORDER = 4  # letters set in a font as in Unicode, for a glyph among them to be told by its place
# In a damaged PDF, PyMuPDF may stumble on the name of a font and still read the pages.
FONT_ERRORS = (RuntimeError, TypeError, ValueError, pymupdf.mupdf.FzErrorBase)
# The font of tall signs of Elsevier's articles is that of 3B2, "AdvP4C4E46", with a table. It tells the piece of the bar
# of a radical as the overline of a letter: "=" and seven overlines before the root of "3J₂" (Li 2022, K418, p. 3). It
# is told "\u034f" instead, which draws nothing and is taken out of the text. MuPDF joins it to the character before, as
# it did the overline: the lines of the page stay as they are, and the bar is in the trace of the page (`radical_bars`).
RADICAL_FONT, RADICAL_BAR, RADICAL_PIECE = "TeX_CM_Maths_Extension", 0x81, "\u034f"


# By default, MuPDF gives a character its font does not tell as its bare code, which passes for another
# one: "0.5 6 0.1" for "0.5 ± 0.1". What goes into the note is read with these flags: it is "\ufffd".
NOTE_FLAGS = pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE


def glyph_names(doc, xref):
    """{code: name} of the glyphs a font names in the PDF; nothing if the PDF gives their Unicode."""
    if doc.xref_get_key(xref, "ToUnicode")[0] != "null":
        return {}
    kind, value = doc.xref_get_key(xref, "Encoding/Differences")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]))
    names, code = {}, 0
    for token in re.findall(r"/[^\s/\[\]]+|\d+", value):  # "[ 36 /dollar /percent 52 /four ]"
        if token[0] == "/":
            names[code] = token[1:]
            code += 1
        else:
            code = int(token)
    return names


def places_told(letters):
    """What the place of a glyph tells of its letter, in a font whose glyphs follow the order of Unicode.

    From {code: letter}, a function that gives for a code the letter its place would have if the order went on from
    the last glyph in order before it, then from the next one after it. MIN_IN_ORDER glyphs as far from their letters
    as each other are in order.
    """
    steps = collections.Counter(letter - code for code, letter in letters.items())
    ordered = sorted(code for code, letter in letters.items() if steps[letter - code] >= MIN_IN_ORDER)

    def places(code):
        after = bisect.bisect(ordered, code)
        return [code + letters[near] - near for near in ordered[max(after - 1, 0):after + 1]]

    return places


def letter_at(place):
    """The mathematical letter of a place in Unicode, nothing where these fonts have none."""
    letter = "ℎ" if place == 0x1D455 else chr(place)  # Unicode has no italic h among the others
    name = unicodedata.name(letter, "")
    return letter if name and "FINAL SIGMA" not in name else ""  # nor do these fonts have a final sigma


def letters_once(table):
    """The ToUnicode table of a font, each mathematical letter it tells twice for one glyph told once.

    Acrobat writes such a table from Word, and tells there a letter it first meets inside a word as the first
    of the word: "𝑣𝑏𝑏" for "𝑣𝑏𝑙" (Park 2020, p. 23). The glyphs of the font follow the order of Unicode: of the
    glyphs told as one letter, the one that breaks that order is the letter of its place. Returns the table, and
    the letters read so.
    """
    once, placed = LETTER_TWICE_RE.sub(rb"<\1>", table), []
    if once == table:
        return table, placed
    lists = re.compile(rb"beginbfchar.*?endbfchar", re.S)
    told = {int(code, 16): ord(bytes.fromhex(letter.decode()).decode("utf-16-be"))
            for entries in lists.findall(once) for _, code, letter in TOLD_LETTER_RE.findall(entries)}
    glyphs, places_of = collections.Counter(told.values()), places_told(told)

    def one_alphabet(letter, other):
        return max(letter, other) < 0x1D6A4 and (letter - 0x1D400) // 26 == (other - 0x1D400) // 26

    def mended(entry):
        code = int(entry[2], 16)
        letter, places = told[code], places_of(code)
        if glyphs[letter] == 1:
            return entry[0]
        if len(places) == 2 and places[0] == places[1]:
            place = places[0]
        else:
            # Past the last glyph in order, nothing tells that the order goes on, unless the letter told has its
            # glyph there and the letter of the place is of the same alphabet.
            place = next((other for other in places
                          if told.get(letter + code - other) == letter and one_alphabet(letter, other)), letter)
        read = letter_at(place)
        if place == letter or not read:
            return entry[0]
        placed.append(read)
        return entry[1] + read.encode("utf-16-be").hex().upper().encode()

    return lists.sub(lambda entries: TOLD_LETTER_RE.sub(mended, entries[0]), once), placed


def characters_told(table):
    """{code: characters} of a ToUnicode table, with its runs, "<0372> <0373> <0030>", and its lists."""
    def characters(digits):
        return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode()).decode("utf-16-be", "replace")

    told, sign = {}, rb"<([0-9A-Fa-f]+)>"
    for kind, entries in re.findall(rb"beginbf(char|range)(.*?)endbf", table, re.S):
        if kind == b"char":
            told |= {int(code, 16): characters(digits) for code, digits in re.findall(sign + rb"\s*" + sign, entries)}
            continue
        for first, last, listed, start in re.findall(sign + rb"\s*" + sign + rb"\s*(?:\[(.*?)\]|" + sign + b")",
                                                     entries, re.S):
            codes = range(int(first, 16), min(int(last, 16), int(first, 16) + 0xFFFF) + 1)
            if start:
                run = characters(start)
                told |= {code: run[:-1] + chr(min(ord(run[-1]) + step, sys.maxunicode)) for step, code in enumerate(codes)}
            else:
                told |= zip(codes, map(characters, re.findall(sign, listed)))
    return told


def own_characters(program, told):
    """{glyph: character} of the table an embedded font holds itself, where it agrees with the PDF's, `told`.

    Where it does not, the codes of the PDF are not the glyphs of the font, and its table says nothing of them.
    """
    if not program:  # PyMuPDF would give a font of its own
        return {}
    try:
        font = pymupdf.Font(fontbuffer=program)
        own = {font.has_glyph(point): chr(point) for point in sorted(font.valid_codepoints(), reverse=True)}
    except (RuntimeError, ValueError, pymupdf.mupdf.FzErrorBase):
        return {}
    agreed = [unicodedata.normalize("NFKC", own[code]) == unicodedata.normalize("NFKC", told[code])
              for code in own.keys() & told.keys() if told[code].strip()]
    return own if sum(agreed) >= max(MIN_IN_ORDER, len(agreed) / 2) else {}


def characters_added(table, told, digits):
    """A ToUnicode table that tells some glyphs, {code: character}, as given: MuPDF keeps the last one told of a code."""
    rows = "\n".join(f"<{code:0{digits}X}> <{sign.encode('utf-16-be').hex().upper()}>" for code, sign in told.items())
    entries = f"{len(told)} beginbfchar\n{rows}\nendbfchar\n".encode()
    return re.sub(rb"(?=endcmap|\Z)", lambda _: entries, table, count=1)


def spaces_read(table, program):
    """The ToUnicode table of a font, each sign it tells as a space told as what it is.

    Word tells so some signs of a formula: "0.015" read "0.01", and nothing said it (Wehrel 2024, p. 13). The font,
    `program`, may hold a table of its own that names them. It leaves out the letters drawn for an index: these are
    read by their place, where the glyphs on both sides agree on it. Returns the table, and the letters read so.
    """
    told = characters_told(table)
    blank = [code for code, characters in told.items() if characters and not characters.strip()]
    if not blank:
        return table, []
    own, signs, placed = own_characters(program, told), {}, []
    places_of = places_told({code: ord(letter) for code, letter in told.items()
                             if len(letter) == 1 and 0x1D400 <= ord(letter) <= 0x1D7FF})
    for code in blank:
        places = places_of(code)
        if code in own:
            if unicodedata.category(own[code])[0] not in "CZ":  # the space of the font is told right
                signs[code] = own[code]
        elif len(places) == 2 and places[0] == places[1] and letter_at(places[0]):
            signs[code] = letter_at(places[0])
            placed.append(signs[code])
    if not signs:
        return table, []
    return characters_added(table, signs, 4), placed


def mend_fonts(doc):
    """Gives their characters to the fonts whose PDF gives none, or wrong ones, before anything is read.

    3B2 only numbers its glyphs ("C65" for "A"), and a whole book read "\ufffd\ufffd\ufffd": 802 pages
    of 816, without a word in the report (Boyce). The symbols of WordPerfect read as the key they
    stand on, "≥ 0.5" as "$ 0.5" (MMPDS-08). The table a PDF may hold to tell them, ToUnicode, is
    written in the open document: whatever reads its text finds the characters, the pages are drawn
    as before, and the file is not touched. A glyph nothing is known of is "\ufffd", never a guess.
    A table that tells mathematical letters twice, or wrong, is mended too (`letters_once`), and the
    letters written so in the pages are taken out: MuPDF would read them rather than the table. So is
    one that tells signs as spaces (`spaces_read`), or the bar of a radical as an accent. Returns the letters
    read by their place in a font.
    """
    listed = {font[0]: font for number in range(doc.page_count if doc.is_pdf else 0)
              for font in doc.get_page_fonts(number) if font[0]}
    fonts = [(xref, font[3].split("+")[-1].split("-")[0], glyphs) for xref, font in listed.items()
             if (glyphs := glyph_names(doc, xref))]
    numbered = collections.defaultdict(set)  # the glyphs of a family that only numbers them, all its styles together
    for _, family, glyphs in fonts:
        if all(re.fullmatch(r"C\d+", glyph) for glyph in glyphs.values()):
            numbered[family].update(glyphs.values())
    for xref, family, glyphs in fonts:
        if family in SYMBOL_FONTS:
            signs = SYMBOL_FONTS[family]
        elif numbered[family].issuperset(glyphs.values()):
            # A text has all of these letters. A font of Greek ones, numbered alike, has no i and no o:
            # iota and omicron are in no formula. Glyphs numbered as they come, from C1 on, follow no encoding.
            text = (numbered[family].issuperset(f"C{ord(letter)}" for letter in "aeinors")
                    and numbered[family].isdisjoint(f"C{code}" for code in range(33)))
            signs = TEXT_GLYPHS if text else {}
        else:
            continue
        rows = "\n".join(f"<{code:02X}> <{signs.get(glyph, chr(0xFFFD)).encode('utf-16-be').hex()}>"
                         for code, glyph in glyphs.items())
        table = doc.get_new_xref()
        doc.update_object(table, "<<>>")
        doc.update_stream(table, (f"begincmap 1 begincodespacerange <00> <FF> endcodespacerange {len(glyphs)} "
                                  f"beginbfchar\n{rows}\nendbfchar endcmap").encode())
        doc.xref_set_key(xref, "ToUnicode", f"{table} 0 R")
    twice, placed, tables = False, [], {}
    for xref in listed:
        kind, value = doc.xref_get_key(xref, "ToUnicode")
        if kind == "xref":
            tables.setdefault(int(value.split()[0]), xref)  # each table once
    for table, xref in tables.items():
        told = doc.xref_stream(table) or b""
        mended, letters = letters_once(told)
        twice |= mended != told
        if listed[xref][3].endswith(RADICAL_FONT) and characters_told(told).get(RADICAL_BAR) == "\u0305":
            mended = characters_added(mended, {RADICAL_BAR: RADICAL_PIECE}, 2)
        if listed[xref][2] == "Type0":  # the codes of the others are not their glyphs
            mended, more = spaces_read(mended, doc.extract_font(xref)[3])
            letters += more
        if mended != told:
            doc.update_stream(table, mended)
            placed += letters
    for xref in {xref for page in doc for xref in page.get_contents()} if twice else ():
        drawn = doc.xref_stream(xref) or b""
        if LETTER_BESIDE_RE.search(drawn):
            doc.update_stream(xref, LETTER_BESIDE_RE.sub(b"", drawn))
    return placed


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


def _context_value(context, name, default=None):
    """A value from a raw span or from the derived context carried by a Glyph."""
    if isinstance(context, dict):
        return context.get(name, default)
    return getattr(context, name, default)


def _math_context(context):
    """Whether a span certainly is mathematical, certainly is not, or is ambiguous."""
    if context is None:
        return None
    if isinstance(context, bool):
        return context
    if isinstance(context, str):
        if KOREAN_FONT_RE.search(context):
            return False
        return True if MATH_FONT_RE.search(context) else None
    font = _context_value(context, "font", "") or ""
    # The font name is more specific than the derived boolean on a Glyph. In particular,
    # an unknown font must stay unknown instead of becoming a certain non-math context.
    if KOREAN_FONT_RE.search(font):
        return False
    if MATH_FONT_RE.search(font):
        return True
    explicit = _context_value(context, "math")
    if explicit is True or explicit is False:
        return explicit
    # Italic and bold flags alone are not positive evidence: Korean text can have them too.
    return None


def _math_restoration(c):
    """The assigned mathematical character restored from a cut-plane codepoint, if any."""
    if ord(c) not in CUT_PLANE:
        return None
    restored = chr(ord(c) + 0x10000)
    return restored if unicodedata.name(restored, "").startswith("MATHEMATICAL ") else None


def _cut_math(c, context=None):
    """Return (character to use, whether its context is unresolved) for one character."""
    restored = _math_restoration(c)
    if ord(c) not in CUT_PLANE:
        return c, False
    decision = _math_context(context)
    if restored is not None and decision is True:
        return restored, False
    # A known non-math font needs no warning. Unknown, conflicting, and unassigned
    # restorations stay as printed and are reported by the document context.
    return c, decision is not False and (decision is None or restored is None)


def _context_at(context, index, char):
    """The span context for one character; a callable allows mixed-span text."""
    return context(index, char) if callable(context) else context


def _repair_cut_text(text, context=None, ambiguous=None):
    """Repair only cut-plane characters, leaving every other character untouched."""
    if not CUT_MATH_RE.search(text):
        return text
    repaired = []
    for index, char in enumerate(text):
        if ord(char) not in CUT_PLANE:
            repaired.append(char)
            continue
        c, unknown = _cut_math(char, _context_at(context, index, char))
        if unknown and ambiguous is not None:
            ambiguous.append(char)
        repaired.append(c)
    return "".join(repaired)


def repair_math(text, context=None, ambiguous=None):
    """Make mathematical symbols readable without guessing at real Hangul.

    Existing mathematical-plane characters always normalize through NFKC. A cut-plane
    character is restored only with positive mathematical context; otherwise it stays
    as printed and can be collected through `ambiguous`.
    """
    text = _repair_cut_text(text, context, ambiguous)
    return MATH_RE.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)


def all_words(text, context=None, ambiguous=None):
    """Words of a text, image links and figure text excluded.

    Every check goes through this one split, so that the PDF's text, the direct
    reading and a model's reading compare word for word.
    """
    text = PICTURE_TEXT_RE.sub(" ", IMAGE_RE.sub(" ", text))
    # NFKC: a PDF ligature ("ﬁ") counts as the letters the direct reading writes ("fi").
    text = unicodedata.normalize("NFKC", repair_math(text, context, ambiguous))
    text = POWER_RE.sub(lambda match: match.group(1) + "".join(group or "" for group in match.groups()[1:]), text)
    text = LATEX_GREEK_RE.sub(lambda match: GREEK[match.group(1).lower()], text)
    # Each Greek letter is a word: the PDF sticks the symbol to its subscript ("ρref"), the
    # model separates them ("\rho_{ref}"). A text in Greek is then compared letter by letter.
    # "υ" counts as "v": some math fonts encode their italic "v" that way (LS-DYNA
    # manuals), and every model then reads a "v" where the PDF says upsilon.
    text = GREEK_RE.sub(lambda match: f" {match.group()} ", text).replace("υ", "v")
    text = BOUNDARY_RE.sub(" ", TAG_RE.sub(" ", text))
    # "ς" is only the final form of "σ".
    words = re.findall(r"[^\W_]+", text.lower().replace("ς", "σ"))
    # A letter alone with an accent is a variable, "ṫ" (LS-DYNA): LaTeX sets the accent apart,
    # "\dot{t}". It counts without it, whoever reads it.
    return [unaccented(word) if len(word) == 1 else word for word in words]


def unaccented(word):
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))


def wraps(before, after):
    """Whether a word starts the next line after another: a hyphen there cuts a word in two.

    In a table, "atto-" and the "a" of the next cell sit on the same row: they stay two words.
    """
    # The next line: its middle below the bottom half of the word, and its start further left.
    return (before is not None and (after[1] + after[3]) / 2 > before[3] - (before[3] - before[1]) / 4
            and after[0] < before[0])


# Fonts of mathematics: their letters stand apart on purpose ("MP a", "D AB").
MATH_FONT_RE = re.compile(r"CMMI|CMSY|CMEX|Math|MTMI|MTSY|MTEX|MTGU|STIX|Symbol|MSAM|MSBM|Euclid", re.I)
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


def char_key(char):
    """Where a character stands, the same in every extraction of the page: its text and origin."""
    return char["c"], round(char["origin"][0], 2), round(char["origin"][1], 2)


def _raw_word_lines(pdf_page):
    """Raw lines containing a cut-plane character, keyed as `get_text("words")` keys them."""
    try:
        cache = pdf_page.parent.__dict__.setdefault("_pdf2md_cut_lines", {})
        number = pdf_page.number
    except (AttributeError, TypeError):
        cache, number = {}, None
    if number in cache:
        return cache[number]
    try:
        raw = pdf_page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_WORDS)
    except TypeError:  # small fake pages in tests may not accept flags
        try:
            raw = pdf_page.get_text("rawdict")
        except (AttributeError, TypeError, ValueError):
            raw = None
    except (AttributeError, ValueError):
        raw = None
    lines = {}
    if isinstance(raw, dict):
        for b, block in enumerate(raw.get("blocks", [])):
            for l, line in enumerate(block.get("lines", [])):
                chars = [(char, span) for span in line["spans"] for char in span["chars"]]
                if any(ord(char["c"]) in CUT_PLANE for char, _ in chars):
                    lines[b, l] = chars
    if number is not None:
        cache[number] = lines
    return lines


def _raw_word_records(line):
    """Split a raw line into words, retaining each character's span."""
    words, current = [], []
    for char, span in line + [({"c": " "}, None)]:
        if char["c"].isspace():
            if current:
                words.append(current)
            current = []
        else:
            current.append((char, span))
    return words


class PageMathContext:
    """The compatible math decision for each cut codepoint on the current page.

    A codepoint is repaired only when every occurrence on the page has the same
    positive math context. A conflict or an unknown font makes it ambiguous on that
    page: flattened text then keeps the character instead of guessing its provenance.
    """

    def __init__(self, pdf_page):
        decisions = collections.defaultdict(set)
        for chars in _raw_word_lines(pdf_page).values():
            for char, span in chars:
                decisions[char["c"]].add(_math_context(span))
        self.decisions = {char: next(iter(found)) if len(found) == 1 else None
                          for char, found in decisions.items()}

    def __call__(self, index, char):
        return self.decisions.get(char)

    def ambiguous_in(self, text):
        """The distinct cut characters that cannot be repaired safely in `text`."""
        found = []
        for char in text:
            if ord(char) not in CUT_PLANE:
                continue
            decision = self.decisions.get(char)
            if decision is not False and (decision is None or _math_restoration(char) is None):
                found.append(char)
        return list(dict.fromkeys(found))

    def note(self, text):
        return ambiguous_note(self.ambiguous_in(text))


def page_math_context(pdf_page):
    """The cached current-page context, computed only when a cut character needs it."""
    try:
        cache = pdf_page.parent.__dict__.setdefault("_pdf2md_page_math_context", {})
        number = pdf_page.number
    except (AttributeError, TypeError):
        return PageMathContext(pdf_page)
    if number not in cache:
        cache[number] = PageMathContext(pdf_page)
    return cache[number]


def repair_page_text(pdf_page, text, cut_only=False):
    """Repair flattened text with the current-page context, never by guessed provenance."""
    if not CUT_MATH_RE.search(text):
        return text if cut_only else repair_math(text)
    repair = _repair_cut_text if cut_only else repair_math
    return repair(text, page_math_context(pdf_page))


def repair_words(pdf_page, words):
    """Repair PDF words from an exact raw-word match or the current-page context."""
    words = list(words)
    if not any(CUT_MATH_RE.search(word[4]) or MATH_RE.search(word[4]) for word in words):
        return words
    needs_context = any(CUT_MATH_RE.search(word[4]) for word in words)
    context = None
    lines = _raw_word_lines(pdf_page) if needs_context else {}
    out = []
    for word in words:
        text = word[4]
        if not CUT_MATH_RE.search(text):
            out.append((*word[:4], repair_math(text), *word[5:]))
            continue
        if len(word) > 7 and (word[5], word[6]) in lines:
            raw_words = _raw_word_records(lines[word[5], word[6]])
            number = word[7]
            if (number < len(raw_words)
                    and "".join(char["c"] for char, _ in raw_words[number]) == text
                    and all(_char_in_box(char, word[:4]) for char, _ in raw_words[number])):
                spans = iter(span for char, span in raw_words[number] if ord(char["c"]) in CUT_PLANE)

                def span_context(index, char, spans=spans):
                    return next(spans, None)

                out.append((*word[:4], repair_math(text, span_context), *word[5:]))
                continue
        # No exact raw-word match: only a context compatible across the current page
        # can authorize a repair. Otherwise the character stays and is reported.
        if context is None:
            context = page_math_context(pdf_page)
        out.append((*word[:4], repair_math(text, context), *word[5:]))
    return out


def _char_in_box(char, bbox):
    """Whether a raw character's middle lies in a PDF rectangle."""
    x0, y0, x1, y1 = char["bbox"]
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    a, b, c, d = bbox
    return a <= x < c and b <= y < d


def ambiguous_note(characters):
    """The report line for cut-plane characters whose context stayed ambiguous."""
    unique = list(dict.fromkeys(characters))
    if not unique:
        return ""
    return (f"ambiguous Hangul/math characters kept as printed ({len(unique)} distinct): "
            + " ".join(unique[:12]) + (" …" if len(unique) > 12 else ""))


def report_ambiguity(page, pdf_page):
    """Add the document context's ambiguity note once to a converted page."""
    text = pdf_page.get_text("text")
    if not CUT_MATH_RE.search(text):
        return
    note = page_math_context(pdf_page).note(text)
    if note and note not in page.notes:
        page.notes.append(note)


def table_math_evidence(pdf_page, raw, bbox):
    """Whether a table carries math: True, False, or None for real ambiguity."""
    if not CUT_MATH_RE.search(raw):
        return True if MATH_RE.search(raw) or MATH_GREEK_RE.search(raw) else False
    context = page_math_context(pdf_page)
    # A local exact match or an existing plane character must not hide another
    # unresolved codepoint in the same table. Global ambiguity wins first.
    if context.ambiguous_in(raw):
        return None
    words = [word for word in pdf_page.get_text("words") if in_boxes(word, [bbox])]
    repaired = repair_words(pdf_page, words)
    if any(new[4] != old[4] for new, old in zip(repaired, words)):
        return True
    if MATH_RE.search(raw) or MATH_GREEK_RE.search(raw):
        return True
    decisions = [context.decisions.get(char) for char in raw if ord(char) in CUT_PLANE]
    return True if any(decision is True for decision in decisions) else False


def glued_tokens(pdf_page):
    """The page's words that a tight justification glued together: [(word, cuts, keys)], `cuts`
    the indices of the characters a space follows, `keys` the `char_key` of each character.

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
    found = []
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
                    found.append((word, frozenset(cuts), tuple(char_key(char) for char, _ in token)))
                token = []
    cache[pdf_page.number] = found
    return found


def glued_words(pdf_page, taken=frozenset()):
    """{word: spaced form} of `glued_tokens`.

    A formula written in LaTeX by `inline_formulas` takes its characters (`taken`, `char_key`)
    out of such a word: what is left of the word on either side of it is spaced too.
    "roots(eigenvalues)forω2.Theseeigenvaluesarereal" left "Theseeigenvaluesarereal" when
    "ω2." became "$\\omega^{2}$." (Adams, p. 49).
    """
    found = {}
    for word, cuts, keys in glued_tokens(pdf_page):
        found[word] = spaced_piece(word, cuts, 0, len(word))
    for word, cuts, keys in glued_tokens(pdf_page) if taken else ():
        start = 0
        for end in range(len(word) + 1):
            if end < len(word) and keys[end] not in taken:
                continue
            if 0 < end - start < len(word) and any(start <= i < end - 1 for i in cuts):
                found.setdefault(word[start:end], spaced_piece(word, cuts, start, end))
            start = end + 1
    return found


def spaced_piece(word, cuts, start, end):
    return "".join(word[i] + (" " if i in cuts and i < end - 1 else "") for i in range(start, end))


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


def page_words(page, repair=False, flags=None):
    """The page's words, glued words cut apart and cut math repaired from its context."""
    words = page.get_text("words", flags=flags)
    glued = glued_words(page)
    if glued:
        words = [(*word[:4], glued.get(word[4], word[4]), *word[5:]) for word in words]
    return repair_words(page, words) if repair else words


def marked_words(page, taken=frozenset()):
    """`page_words`, each script inside a word marked as a reading marks it: "D<sub>AB</sub>", "10<sup>12</sup>".

    The PDF writes an index against its base, "DAB" for D with the index AB, and the readings
    set it apart: the direct one as a span of its own ("D AB"), LaTeX as "D_{AB}". Counted as
    the PDF writes them, these words were missing wherever there was one: on OpenStax pp. 53-166
    (2026-12-19), 24 of the 89 words of three letters or more found missing ("dab", "xtotal"),
    and 4 of the 12 pages proposed for `--ocr-pages`. A script is set smaller than the character
    before it and off its baseline, and only one the readings set apart is marked: one a formula
    took (`taken`, `char_key`), which LaTeX writes apart, "q_{i}" for q with the index i in the
    italic of the text (Adams), or one `set_apart` finds. A power stays one word in `all_words`
    ("10<sup>12</sup>" is 1012), as it did. Kept on the document, as `glued_tokens`, when no
    formula took anything.
    """
    try:
        cache = page.parent.__dict__.setdefault("_pdf2md_marked", {}) if not taken else {}
    except (AttributeError, TypeError):
        cache = {}
    if page.number in cache:
        return cache[page.number]
    blocks = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_WORDS)["blocks"]
    out = []
    for word in page_words(page, repair=False):
        text, block, line, number = word[4], word[5], word[6], word[7]
        try:
            chars = [(char, span) for span in blocks[block]["lines"][line]["spans"] for char in span["chars"]]
        except (IndexError, KeyError):
            out.append(word)
            continue
        words = _raw_word_records(chars)
        if number >= len(words) or "".join(char["c"] for char, _ in words[number]) != text:
            out.append(word)  # cut apart by `glued_words`, or not the same characters: as it is
            continue
        marked, state, base, previous, kinds = [], None, words[number][0], None, {}
        for char, span in words[number]:
            if id(span) not in kinds:  # a span is all base or all script: decided at its first character
                y, kind = char["origin"][1], None
                shift = abs(y - base[0]["origin"][1])
                if (char is not base[0] and span["size"] < SCRIPT_SIZE * base[1]["size"]
                        and shift > SCRIPT_SHIFT * base[1]["size"]
                        and (char_key(char) in taken or set_apart(previous, (char, span)))):
                    kind = "sup" if y < base[0]["origin"][1] else "sub"
                kinds[id(span)] = kind
            kind = kinds[id(span)]
            previous = (char, span)
            if kind != state:
                marked.append((f"</{state}>" if state else "") + (f"<{kind}>" if kind else ""))
                state = kind
            if kind is None:
                base = (char, span)
            marked.append(char["c"])
        marked.append(f"</{state}>" if state else "")
        out.append((*word[:4], "".join(marked), *word[5:]))
    cache[page.number] = out
    return out


def set_apart(before, after):
    """Whether the readings write apart two characters of a word, each (char, span), the second
    starting a span: a formula's LaTeX does, if it is set in a math font; pymupdf4llm does unless
    the two spans touch and have the same flags (`sanitize_spans` of its `get_text_lines`). The
    indices of the ANSYS manuals, in the font of the text, stay glued: "cx" for c with the index x."""
    (char0, span0), (char1, span1) = before, after
    if MATH_FONT_RE.search(span1["font"]):
        return True
    return ((span0["flags"], span0["char_flags"] & ~2) != (span1["flags"], span1["char_flags"] & ~2)
            or char0["bbox"][2] + 0.1 * span1["size"] < char1["bbox"][0])


def pdf_words(page, kept, glued_in=(), taken=frozenset()):
    """Words the page carries where `kept(x, y)` holds for their middle, as the PDF gives them.

    A word hyphenated at the end of a line is joined back, as the direct reading does, but not
    two numbers: their hyphen is no cut (`cut_ranges`). A script
    inside a word is set apart (`marked_words`), except in the boxes `glued_in`: the direct
    reading of a table glues it to its base, as the PDF does ("stressmax", ANSYS Verification
    Manual). `taken`: see `source_words`.
    """
    text, previous, previous_box = "", None, None
    plain = page_words(page) if glued_in else None
    for k, (x0, y0, x1, y1, word, block, line, _) in enumerate(marked_words(page, taken)):
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if not kept(x, y):
            continue
        if plain and any(a <= x < c and b <= y < d for a, b, c, d in glued_in):
            word = plain[k][4]
        if text.endswith("-") and previous != (block, line) and wraps(previous_box, (x0, y0, x1, y1)):
            text = (text if text[-2:-1].isdigit() and word[:1].isdigit() else text[:-1]) + word
        else:
            text += " " + word
        previous, previous_box = (block, line), (x0, y0, x1, y1)
    return collections.Counter(all_words(repair_page_text(page, text)))


def box_words(page, bbox):
    """Words the page carries in a box, as the PDF gives them.

    The direct reading of a table sticks words together ("ParameterZin") and keeps the end-of-line
    hyphenation ("com- plete"): measuring it against itself would refuse a model that reads right.
    """
    a, b, c, d = bbox
    return pdf_words(page, lambda x, y: a <= x < c and b <= y < d, [(a, b, c, d)])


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


@dataclasses.dataclass
class Grid:
    """What the rules drawn over a zone make of its words."""
    cells: dict  # (left, right, top, bottom) → the words the cell holds
    outside: list  # the words of the zone no cell holds
    edges: dict  # abscissa of a vertical rule → its segments, as (top, bottom)
    closed: bool  # a horizontal rule runs from a vertical rule to the next: a table, not strokes on a line


def drawn_cells(page, rect, drawings):
    """The grid ruled over a zone, or None when fewer than three vertical rules reach into it.

    A cell is closed on each side by the nearest vertical rule that crosses the line of its words,
    above and below by the nearest horizontal rule that runs from the one to the other, failing
    which by the ends of these two rules: a keyword card parts its rows by cutting its vertical
    rules, and draws no horizontal one between them.

    The strokes of two radicals on a line of formulas, next to the bar of a framed example, are
    three vertical rules and close nothing (OpenStax, University Physics, p. 84): `closed` tells.
    """
    rules = [r for drawing in drawings for item in drawing["items"]  # a rule is a line, or a very narrow rectangle
             for r in [item[1] if item[0] == "re" else pymupdf.Rect(item[1], item[2]).normalize() if item[0] == "l" else None]
             if r is not None and min(r.width, r.height) < 2]
    vertical = [r for r in rules if r.width < 2 and r.height > 8 and r.y1 > rect.y0 and r.y0 < rect.y1]
    # The layout's box often stops just short of the frame: a rule only has to reach into it.
    x0, x1 = rect.x0 - 20, rect.x1 + 20
    near = [r for r in vertical if x0 < r.x0 < x1]
    if not near:
        return None
    top, bottom = min(r.y0 for r in near) - 1, max(r.y1 for r in near) + 1
    horizontal = [r for r in rules if r.height < 2 and r.width > 8 and top <= r.y0 and r.y1 <= bottom]
    # A card whose last fields are empty runs far past its last word: its grid goes as far as
    # the horizontal rules that leave the zone, drawn in one stroke or cell by cell.
    for r in sorted(horizontal, key=lambda r: r.x0):
        if x0 < r.x1 and r.x0 <= x1 + 3:
            x1 = max(x1, r.x1 + 3)
    for r in sorted(horizontal, key=lambda r: -r.x1):
        if r.x0 < x1 and r.x1 >= x0 - 3:
            x0 = min(x0, r.x0 - 3)
    vertical = [r for r in vertical if x0 < r.x0 < x1]
    edges = {}
    for r in sorted(vertical, key=lambda r: r.x0):
        edges.setdefault(next((x for x in edges if r.x0 - x < 3), r.x0), []).append((r.y0, r.y1))
    if len(edges) < 3:
        return None
    grid = Grid({}, [], edges, False)
    zone = tuple(rect + (-3, -1, 3, 1))
    for word in page.get_text("words", flags=NOTE_FLAGS):
        if not in_boxes(word, [zone]):  # whole words: a clip would cut "Card" down to "ard"
            continue
        x, y = (word[0] + word[2]) / 2, (word[1] + word[3]) / 2
        across = [r for r in vertical if r.y0 - 1 <= y <= r.y1 + 1]
        left = max((r for r in across if r.x0 <= x), key=lambda r: r.x0, default=None)
        right = min((r for r in across if r.x0 > x), key=lambda r: r.x0, default=None)
        if left is None or right is None:
            grid.outside.append(word)
            continue
        # A rule shorter than the cell is an underline or the bar of a fraction: it parts nothing.
        closing = [r for r in horizontal if r.x0 <= left.x1 + 3 and r.x1 >= right.x0 - 3
                   and max(left.y0, right.y0) - 1 <= r.y0 and r.y1 <= min(left.y1, right.y1) + 1]
        grid.closed = grid.closed or bool(closing)
        above = max([left.y0, right.y0] + [r.y0 for r in closing if r.y0 <= y])
        below = min([left.y1, right.y1] + [r.y1 for r in closing if r.y1 >= y])
        grid.cells.setdefault((left.x0, right.x0, above, below), []).append(word)
    return grid


def inked(text):
    """The letters and digits of a text, in a fixed order: what a cell holds, however it is cut or styled."""
    return "".join(sorted(characters(text).elements()))


def bare(text):
    """A line of a table without its markup and its spaces: the same from the PDF and from the direct reading."""
    text = re.sub(r"</?(?:sup|sub|u|mark)>|\*\*|~~|[_`]|\\(?=[\W_])", "", text)
    return "".join(unicodedata.normalize("NFKC", text).split())


def as_drawn(grid, markdown):
    """Whether a table writes each cell its grid closes, with the same letters and digits.

    A table of values often rules its columns and not its rows, or the reverse: the grid then
    closes a whole column around its lines, a whole row around its words. Written one cell
    for each, such a column or row is as drawn (MMPDS, sixty pages of them).
    """
    written = [cell for row in table_rows(markdown) for cell in row]
    spare = collections.Counter(map(inked, written))
    # "1–2" is how `grid_tables` writes the two column numbers above a cell that spans them.
    for first, last in (map(int, span.groups()) for span in map(re.compile(r"(\d+)–(\d+)").fullmatch, written) if span):
        spare.update(inked(str(number)) for number in range(first, min(last, first + 9) + 1))
    missing = 0
    for cell in grid.cells.values():
        whole = inked(" ".join(word[4] for word in cell))
        lines = [" ".join(word[4] for word in line) for _, line in text_lines(cell)]
        pieces = lines if len(lines) > 1 else lines[0].split()
        if spare[whole]:
            spare[whole] -= 1
        elif len(pieces) < 4 or any(not spare[inked(piece)] for piece in pieces):
            missing += 1
    # A cell whose formula was written again in LaTeX no longer has the letters of the PDF.
    return missing <= sum("$" in cell for cell in written)


def sketched(drawings, rect):
    """Whether a zone holds a curve or an oblique stroke: a figure has them, with its axes and its
    frame, and no table does."""
    return any(item[0] in ("c", "qu") or item[0] == "l" and min(abs(item[1].x - item[2].x), abs(item[1].y - item[2].y)) > 1
               for drawing in drawings if drawing["rect"].intersects(rect) for item in drawing["items"])


def drawn_structure(page, boxes, tables):
    """The drawn tables of a page that its conversion does not give as drawn: a key of STRUCTURE each.

    `tables` are those of `separate_tables`. Each cell a grid closes around words must be a
    written cell of its table (`as_drawn`); a picture or a box of text that holds a grid is a
    table the layout did not see, unless it is a figure (`sketched`).
    """
    drawings, found = page.get_drawings(), []
    for box in boxes:
        if box["class"] != "picture" and box["class"] not in TEXT_CLASSES:
            continue
        rect = pymupdf.Rect(box["bbox"])
        grid = drawn_cells(page, rect, drawings)
        if not grid or not grid.closed or len(grid.cells) < 2:
            continue
        if box["class"] != "picture" or not sketched(drawings, rect):
            found.append("picture" if box["class"] == "picture" else "text")
    for _, markdown, bbox in tables:
        grid = drawn_cells(page, pymupdf.Rect(bbox), drawings)
        if grid and grid.closed and not as_drawn(grid, markdown):
            found.append("cells")
    return found


def grid_tables(grid, written=None):
    """The tables of a grid, from top to bottom: [(top, bottom, Markdown)], Markdown being None
    for rows that make no table. Rows that touch are one table.

    A row is what the rules close, whatever its lines of text: "ALIAS or" over "RE" is one cell
    of a keyword card, its lines parted by "<br>" as the direct reading writes them. Only
    where the lines of its cells fall on the same lines, in a table that rules no row at all
    or in a row of four lines and more that holds most of the table, are the lines rows the
    rules do not part: a column of values, which a table of materials rules on its sides only.
    Words that stand apart in a cell as columns do are columns the rules do not part: the grid
    is not the table, and nothing is written from it (MMPDS, two stress ratios under one heading).

    A Markdown table cannot span a cell over two columns. When the body rows span theirs (five
    variables under ten numbers), the columns are the body's, and the header gives the span: "1–2".

    `written` gives a line of a cell as the direct reading wrote it, or None if it did not:
    no table is then made of these rows.
    """
    bands = []  # [top, bottom, [(cell, its lines)]], a band being the cells that start on the same rule
    for cell, words in sorted(grid.cells.items(), key=lambda item: (item[0][2], item[0][0])):
        if bands and cell[2] - bands[-1][0] < 3:
            bands[-1][1] = max(bands[-1][1], cell[3])
        else:
            bands.append([cell[2], cell[3], []])
        bands[-1][2].append((cell, text_lines(words)))
    groups = []
    for band in bands:
        if groups and band[0] <= groups[-1][-1][1] + TABLE_GAP:
            groups[-1].append(band)
        else:
            groups.append([band])

    def text(line):
        plain = " ".join(word[4] for word in line)
        return written(plain) if written else plain

    def crossing(middle):
        return {x for x, spans in grid.edges.items() if any(top - 1 <= middle <= bottom + 1 for top, bottom in spans)}

    tables = []
    for group in groups:
        rows = []  # (ordinate, [(abscissa, text)])
        height = sum(max(len(lines) for _, lines in held) for _, _, held in group)
        for top, bottom, held in group:
            marks = [middle for middle, _ in max((lines for _, lines in held), key=len)]
            aligned = sum(len(lines) > 1 for _, lines in held) > 1 and all(
                any(abs(middle - mark) <= LINE_TOLERANCE for mark in marks) for _, lines in held for middle, _ in lines)
            if aligned and (len(group) == 1 or len(marks) >= 4 and 2 * len(marks) > height):
                rows += [(mark, [((cell[0] + cell[1]) / 2, [text(line)]) for cell, lines in held for middle, line in lines
                                 if abs(middle - mark) <= LINE_TOLERANCE]) for mark in marks]
            else:
                rows.append(((top + bottom) / 2, [((cell[0] + cell[1]) / 2, [text(line) for _, line in lines])
                                                  for cell, lines in held]))
        # The rules all body rows share; failing two columns, all the rules.
        shared = set.intersection(*(crossing(middle) for middle, _ in rows[1:] or rows))
        columns = sorted(shared) if len(shared) >= 3 else sorted(set.union(*(crossing(middle) for middle, _ in rows)))
        apart = any(right[0] - left[2] >= COLUMN_GAP for _, _, held in group for _, lines in held
                    for _, line in lines for left, right in zip(line, line[1:]))
        if len(columns) < 3 or apart or any(piece is None for _, entries in rows for _, pieces in entries for piece in pieces):
            tables.append((group[0][0], group[-1][1], None))
            continue
        cells = []
        for _, entries in rows:
            cells.append([""] * (len(columns) - 1))
            for x, pieces in sorted(entries):
                column = max(0, min(len(columns) - 2, sum(x >= edge for edge in columns) - 1))
                cells[-1][column] = f"{cells[-1][column]} {'<br>'.join(pieces)}".strip()
        # Two column numbers above a spanning cell: "1 2" reads "1–2".
        cells[0] = [f"{cell.split()[0]}–{cell.split()[-1]}" if len(cell.split()) > 1 and cell.replace(" ", "").isdigit()
                    else cell for cell in cells[0]]
        if len(shared) < 3:  # among all the rules, a column nothing occupies is only the half of a span
            used = [k for k in range(len(columns) - 1) if any(row[k] for row in cells)]
            cells = [[row[k] for k in used] for row in cells]
        tables.append((group[0][0], group[-1][1], markdown_table(cells) if len(cells[0]) >= 2 else None))
    return tables


def grid_table(page, rect, drawings):
    """A table drawn with rules (a keyword card), as its rules cut it: `grid_tables`.

    None unless the zone is one table and nothing else: a word outside its cells would be lost.
    """
    grid = drawn_cells(page, rect, drawings)
    tables = grid_tables(grid) if grid and grid.cells and not grid.outside else []
    return tables[0][2] if len(tables) == 1 else None


def redrawn(page, box, raw):
    """A lone table written again cell for cell as its rules cut it, or None.

    The direct reading writes a card of one row as two cells, its fields stacked
    ("MID<br>RO<br>E|DB<br>K"), and a cell of two lines as two rows. The rules say which
    lines make a cell; the lines themselves stay those the reading wrote, bold, scripts and
    escapes included. If one line of a cell is not one it wrote (a formula it set in LaTeX,
    words it ran together, a sign it set apart), the table stays as read.
    """
    if any(line.strip() and not line.lstrip().startswith("|") for line in raw.splitlines()):
        return None  # the box also holds a line that is not of the table
    grid = drawn_cells(page, pymupdf.Rect(box["bbox"]), page.get_drawings())
    if not grid or not grid.closed or grid.outside or as_drawn(grid, raw):
        return None
    pieces = collections.defaultdict(list)
    for row in table_rows(raw):
        for cell in row:
            for piece in cell.split("<br>"):
                pieces[bare(piece)].append(piece.strip().replace(r"\|", "|"))

    def written(line):
        # Signs and order count: "#10" is not "+1.0" (LS-DYNA Vol. I, p. 3759).
        return line if not bare(line) else pieces[bare(line)].pop(0) if pieces[bare(line)] else None

    tables = grid_tables(grid, written)
    # A line the reading wrote and no cell holds, were it a lone sign: it sets the bar of "r_bore/r_rim" on a line
    # of its own (Wehrel 2024, p. 8).
    left = any(found for line, found in pieces.items() if line)
    return tables[0][2] if len(tables) == 1 and not left else None


def ruled_parts(page, rect, drawings, theirs=()):
    """What a zone holds from top to bottom, when rules draw tables in it: [(rectangle, Markdown,
    whether a table)], or None.

    The layout takes for one picture, or one table, the cards of a keyword and the sentences
    between them ("Card 2. The flag of the first card calls for this one."). The cells come
    from the rules, the rest from the words no cell holds: a list of names and descriptions
    (`list_table`), or a sentence or two. Words beside a table, in none of its cells, have no
    place, and a longer text that is no list is not known to be sentences: nothing is made of
    the zone.
    """
    grid = drawn_cells(page, rect, drawings)
    if not grid or not grid.closed or len(grid.cells) < 2:
        return None
    # `theirs`: the boxes of text that lie over the zone, whose words the reading writes for them.
    tables, lines = grid_tables(grid), text_lines([word for word in grid.outside if not in_boxes(word, theirs)])
    if any(markdown is None for _, _, markdown in tables) or any(
            top - 1 <= middle <= bottom + 1 for middle, _ in lines for top, bottom, _ in tables):
        return None
    words = [word for word in page.get_text("words") if in_boxes(word, [tuple(rect)])]
    known = Glossary([word[4] for word in words], box_words(page, tuple(rect)))
    # As in a table of the direct reading, a word hyphenated at the end of a line of its cell is whole again.
    parts = [(top, bottom, "\n".join(
        line if set(line) <= set("|-: ") else "|" + "|".join(rejoin(cell, known) for cell in line[1:-1].split("|")) + "|"
        for line in markdown.split("\n")), True) for top, bottom, markdown in tables]
    runs = []  # the lines no table parts
    for middle, line in lines:
        if runs and not any(runs[-1][-1][0] < top < middle for top, _, _ in tables):
            runs[-1].append((middle, line))
        else:
            runs.append([(middle, line)])
    for run in runs:
        top, bottom = min(word[1] for _, line in run for word in line), max(word[3] for _, line in run for word in line)
        zone = pymupdf.Rect(rect.x0 - 3, top - 1, rect.x1 + 3, bottom + 1)
        # `list_table` reads the words of its zone itself: none there may be another box's.
        alone = not any(zone.intersects(pymupdf.Rect(other)) for other in theirs)
        listed = list_table(page, zone) if len(run) > 1 and alone else None
        if listed:
            parts.append((top, bottom, listed, True))
            continue
        if len(run) > MAX_SENTENCE_LINES:
            return None
        step = min((below - above for (above, _), (below, _) in zip(run, run[1:])), default=0)  # the line spacing
        sentences = []  # [top, bottom, text]
        for middle, line in run:
            piece, last = literal(" ".join(word[4] for word in line)), sentences[-1] if sentences else None
            if last and middle - last[1] <= 1.3 * step:
                # A word cut at the end of a line is joined back, two numbers keep their hyphen (`pdf_words`).
                cut = last[2].endswith("-") and not (last[2][-2:-1].isdigit() and piece[:1].isdigit())
                last[1:] = middle, last[2][:-1] + piece if cut else last[2] + ("" if last[2].endswith("-") else " ") + piece
            else:
                sentences.append([middle, middle, piece])
        parts += [(top, bottom, text, False) for top, bottom, text in sentences]
    return [(pymupdf.Rect(rect.x0, top, rect.x1, bottom), text, table) for top, bottom, text, table in sorted(parts)]


def list_table(page, rect):
    """A "name, description" list without rules: two columns, separated by a vertical blank."""
    words = page.get_text("words", clip=rect, flags=NOTE_FLAGS)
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
    """The lines of a zone, spaces kept, if all its text is in a monospaced font; else None.

    The dots that stand for lines left out of a listing are set in another font: they are its
    own all the same."""
    rect, lines = pymupdf.Rect(bbox), []
    for block in page.get_text("dict", clip=rect, flags=NOTE_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            x0, y0, x1, y1 = line["bbox"]
            if not rect.contains(pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)):
                continue
            spans = [span for span in line["spans"] if span["text"].strip()]
            if any(not span["flags"] & pymupdf.TEXT_FONT_MONOSPACED and not MONO_FONT_RE.search(span["font"])
                   and span["text"].strip(" \u22ee\u22ef\u2026.") for span in spans):
                return None
            if spans:
                lines.append((y0, "".join(span["text"] for span in line["spans"]).rstrip()))
    return [text for _, text in sorted(lines)] or None


def drawn_over(page, bbox):
    """Whether a zone holds an image, or a drawing other than a straight rule or a frame."""
    rect = pymupdf.Rect(bbox)
    if any(pymupdf.Rect(image["bbox"]).intersects(rect) for image in page.get_image_info()):
        return True
    for drawing in page.get_drawings():
        if pymupdf.Rect(drawing["rect"]).intersects(rect) and any(item[0] not in ("l", "re") for item in drawing["items"]):
            return True
    return False


# The boxes a listing may come in, besides those of text, which the direct reading already fences;
# and those its first or last line may come in, alone, taken for a heading or a caption.
LISTING_CLASSES = ("list-item", "table", "picture")
LISTING_LINE_CLASSES = ("section-header", "caption")


def fence_code(page, chunk, fenced=None):
    """The page text where a listing the layout took for something else is code again.

    The layout takes the lines of a listing that start with "$" (comments of an LS-DYNA
    input deck) for list items: they came out as bullets, several lines run into one, out
    of the code block around them (three times in an LS-DYNA manual, 2026-12-07). It takes
    a listing whose columns line up for a table, its lines cut into cells, and a short one
    for a picture, its lines joined by "<br>" under an image of them (eight pages of the same
    manual, 2026-12-23). A box all in a monospaced font is code; a picture, only if nothing
    is drawn there but rules. A line of a listing that opens with stars comes out as a heading:
    a heading all in a monospaced font is code where it stands against a code block, not
    elsewhere, where it may be the title of a command. Returns the text and the boxes, with
    their positions in the text moved to match; `fenced` receives the index of each table,
    picture or heading written as code.
    """
    text, boxes = chunk["text"], [dict(box) for box in chunk["page_boxes"]]

    def write(box, lines):
        nonlocal text
        start, end = box["pos"]
        code = "```\n" + "\n".join(lines) + "\n```\n\n"
        text = text[:start] + code + text[end:]
        for other in boxes:
            if other["pos"][0] >= end:
                other["pos"] = (other["pos"][0] + len(code) - (end - start), other["pos"][1] + len(code) - (end - start))
        box["pos"] = (start, start + len(code))
        if box["class"] != "list-item":
            box["class"] = "text"
            if fenced is not None:
                fenced.append(box["index"])

    for box in sorted(boxes, key=lambda box: box["pos"][0], reverse=True):
        lines = (monospaced_lines(page, box["bbox"])
                 if box["class"] in LISTING_CLASSES and box["pos"][1] > box["pos"][0] else None)
        if lines and not (box["class"] == "picture" and drawn_over(page, box["bbox"])):
            write(box, lines)
    placed = sorted((box for box in boxes if box["pos"][1] > box["pos"][0]), key=lambda box: box["pos"][0])
    reach = None
    for order in (placed, placed[::-1]):  # down from the block above, then up from the block below
        for first, second in zip(order, order[1:]):
            if second["class"] not in LISTING_LINE_CLASSES or not text[slice(*first["pos"])].lstrip().startswith("```"):
                continue
            above, below = sorted((first["bbox"], second["bbox"]), key=lambda bbox: bbox[1])
            reach = reach or 2 * (body_size(page.get_text("dict")["blocks"]) or 10)
            lines = monospaced_lines(page, second["bbox"]) if -2 <= below[1] - above[3] <= reach else None
            if lines:
                write(second, lines)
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
        # A listing is no part of a sentence. Its boxes are joined as code blocks (`join_code_blocks`), and
        # a fence that no longer opens its line is none: the code then read as text, and the text after it
        # as code, down to the next listing (Z-mat manual, 44 pages, 2026-12-23).
        if (not head.strip() or head.rstrip().endswith("```") or tail.lstrip().startswith("```")
                or CLOSED_RE.search(head) or head.rstrip().endswith("-")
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


def separate_tables(page, chunk, rewritten=None):
    """The text of a page where wrongly merged tables are separated, and its tables.

    Returns (text, [(zone to cut out, Markdown, box)]). A separation is kept only if
    it gives back at least as many PDF words as the merged table, and no fewer numbers.

    A picture, a paragraph or a caption in which rules draw tables is written again part by part
    (`ruled_parts`), if every word of the PDF is there; `rewritten` receives the index of its box.
    """
    text, tables = chunk["text"], []
    drawings = None
    edits, changed = [], set()  # (offset in the chunk's text, shift) of each change, and the boxes changed

    def beside(box):
        """The boxes of text that lie over this one: the layout frames the sentence between two
        cards once with them and once alone, and the direct reading writes it for the second."""
        x0, y0, x1, y1 = box["bbox"]
        return [other for other in chunk["page_boxes"] if other is not box and other["class"] in TEXT_CLASSES
                and other["bbox"][0] < x1 and other["bbox"][2] > x0 and other["bbox"][1] < y1 and other["bbox"][3] > y0]

    def lost(box, parts, written=None):
        """The words of a box that its parts, or another text, do not give back. Outside the tables
        of these parts, the words of the boxes that lie over this one are left aside: theirs."""
        (x0, y0, x1, y1), theirs = box["bbox"], [other["bbox"] for other in beside(box)]
        cells = [tuple(rect) for rect, _, table in parts if table]
        expected = pdf_words(page, lambda x, y: x0 <= x < x1 and y0 <= y < y1 and (
            in_boxes((x, y, x, y), cells) or not in_boxes((x, y, x, y), theirs)), [box["bbox"]])
        written = "\n\n".join(markdown for _, markdown, _ in parts) if written is None else written
        return sorted((expected - collections.Counter(all_words(repair_page_text(page, written)))).elements())

    def kept(box, raw, parts):
        """Whether its parts give back the words of a box as well as the direct reading did."""
        missing = [lost(box, parts, raw), lost(box, parts)]
        numbers = [sum(word.isdigit() for word in words) for words in missing]
        return len(missing[1]) <= len(missing[0]) and numbers[1] <= numbers[0]

    def write(box, parts, lead=""):
        """Writes the parts of a box in its place. A paragraph of another box that stands between
        two of them, and that the reading wrote after the box, comes back between them."""
        nonlocal text, tables
        (start, end), parts = box["pos"], list(parts)
        top, bottom = min(rect.y0 for rect, _, _ in parts), max(rect.y1 for rect, _, _ in parts)
        for other in beside(box):
            first, last = other["pos"]
            if (other["class"] not in ("text", "caption", "list-item") or first < end or other["index"] in changed
                    or not top < (other["bbox"][1] + other["bbox"][3]) / 2 < bottom):
                continue
            # Every change so far was made further down the text than this box: those before the
            # paragraph have shifted it.
            at = first + sum(shift for where, shift in edits if where < first)
            parts.append((pymupdf.Rect(other["bbox"]), text[at:at + last - first].strip(), False))
            text = text[:at] + text[at + last - first:]
            edits.append((first, first - last))
            changed.add(other["index"])
        parts.sort(key=lambda part: part[0].y0)
        new = lead + "\n\n".join(markdown for _, markdown, _ in parts) + "\n\n"
        text = text[:start] + new + text[end:]
        edits.append((start, len(new) - (end - start)))
        changed.add(box["index"])
        tables += [(tuple(rect & page.rect), markdown, tuple(rect)) for rect, markdown, table in parts if table]

    boxes = [box for box in chunk["page_boxes"] if box["class"] in ("table", "picture", "text", "caption", "list-item")]
    for box in sorted(boxes, key=lambda box: box["pos"][0], reverse=True):
        start, end = box["pos"]
        if box["index"] in changed:  # a paragraph already moved between two tables
            continue
        if box["class"] != "table":
            if drawings is None:
                drawings = page.get_drawings()
            rect, raw = pymupdf.Rect(box["bbox"]), text[start:end]
            # The rules give back cells and sentences, not what the reading knows of the words: a
            # paragraph with bold, scripts, a link or a formula stays as read. So does a figure.
            if STYLED_RE.search(PICTURE_TEXT_RE.sub("", RAW_IMAGE_RE.sub("", raw))) or (
                    box["class"] == "picture" and sketched(drawings, rect)):
                continue
            parts = ruled_parts(page, rect, drawings, [other["bbox"] for other in beside(box)])
            if not parts:
                continue
            new = "\n\n".join(markdown for _, markdown, _ in parts)
            # A picture shows its formulas as they are set; their words, written in a row, do not.
            if box["class"] == "picture" and table_math_evidence(page, new, box["bbox"]) is not False:
                continue
            # The text of a picture is not counted as text: there, not a word may be missing.
            if lost(box, parts) if box["class"] == "picture" else not kept(box, raw, parts):
                continue
            write(box, parts, "\n" if box["class"] == "picture" else "")
            if rewritten is not None:
                rewritten.append(box["index"])
            continue
        raw, parts = text[start:end], None
        expected = box_words(page, box["bbox"])
        words = [w for w in page.get_text("words") if in_boxes(w, [box["bbox"]])]
        known = Glossary([w[4] for w in words], expected, text_lines(words))
        whole = join_cut_words(raw, collections.Counter(w[4] for w in words))
        mended = mend_table(whole, known)
        if mended != whole:
            fewer = [sum((expected - collections.Counter(all_words(repair_page_text(page, candidate)))).values())
                     for candidate in (whole, mended)]
            if fewer[1] < fewer[0]:
                whole = mended
        split = split_table(page, box)
        # Failing tables only, the cards and the sentences between them — from the words of the PDF,
        # which do not give back the style the reading wrote.
        for candidate in ([(rect, markdown, True) for rect, markdown in split] if split else None,
                          None if STYLED_RE.search(raw) else "ruled"):
            if candidate == "ruled":
                if drawings is None:
                    drawings = page.get_drawings()
                candidate = ruled_parts(page, pymupdf.Rect(box["bbox"]), drawings, [other["bbox"] for other in beside(box)])
                if candidate and len(candidate) < 2:  # a lone table keeps the lines the reading wrote: `redrawn`
                    candidate = None
            if not candidate or parts:
                continue
            # Against the table as it would be written otherwise, once mended.
            if kept(box, whole, candidate):
                parts = candidate
        if parts:
            write(box, parts)
        else:
            # Once mended: the words the reading ran together are apart again in its lines.
            drawn = redrawn(page, box, whole)
            if drawn:
                whole = drawn + "\n\n"
            if whole != raw:
                text = text[:start] + whole + text[end:]
                edits.append((start, len(whole) - (end - start)))
                changed.add(box["index"])
            tables.append((formula_zone(box, chunk["page_boxes"], page.rect), drawn or whole, box["bbox"]))
    return text, tables


def source_words(page, boxes, taken=frozenset()):
    """Words the page carries outside header, footer and figures, the characters `taken` by
    the formulas of `inline_formulas` counted as their LaTeX writes them (`marked_words`).

    That is what the conversion must give back: the final comparison is measured against
    it, to flag lost or cut content that no consistency check would see.
    """
    # Plain numbers rather than Rect.contains: it was a quarter of pdf2md's own time. Same
    # rule as pymupdf, which treats a rectangle as half-open.
    skipped = [tuple(box["bbox"]) for box in boxes if box["class"] in SKIPPED_BOXES]
    tables = [tuple(box["bbox"]) for box in boxes if box["class"] == "table"]
    return pdf_words(page, lambda x, y: not any(a <= x < c and b <= y < d for a, b, c, d in skipped), tables,
                     taken)


def line_key(line):
    """A line reduced so as to recognise it from one page to the next, page number removed."""
    return re.sub(r"\d+", "", norm(line))


def is_page_number(key):
    return not key or re.fullmatch(r"[ivxlcdm]{1,6}", key) is not None


# A caption the layout takes for a footer when it ends its page: "Figure 2 caption", "Figure 3 caption"
# on the next pages differ only by their numbers, as "Page 2", "Page 3" do. Never let go as a running
# line, whatever the pages that follow it. The word is matched in any case, the Roman number only in capitals.
CAPTION_RE = re.compile(r"^\W*(?i:fig(?:ure)?|table|tab|tableau|tabelle|abb(?:ildung)?)\.?\s*(?:\d|[IVXLC]+\b)")
PAGE_LINE_RE = re.compile(r"^\s*(?:page|p\.?)\s+\d+(?:\s*(?:of|sur|/)\s*\d+)?\s*$", re.I)


class RunningLines(set):
    """Baseline running keys, with reasons and ambiguous numbered lines kept aside."""

    def __init__(self, placements, seen):
        self.reasons, self.ambiguous = {}, {}
        running = set()
        for key, counts in seen.items():
            exact = any(mark[0] == "as is" and count >= 3 for mark, count in counts.items())
            following = any(mark[0] == "page" and count >= 3 for mark, count in counts.items())
            if exact or following:
                running.add(key)
                self.reasons[key] = "exactly repeated line" if exact else "page-following number"
        for key, occurrences in placements.items():
            if key in running:
                continue
            # Position is only a hint for an explicit folio whose numbers do not follow the PDF
            # pages. It is deliberately not a global position, font, or frequency threshold.
            pages = {page for page, side, text in occurrences
                     if side != "body" and PAGE_LINE_RE.match(text)}
            if len(pages) >= 3:
                running.add(key)
                self.reasons[key] = "explicit page folio in margin"
                continue
            texts = [text for _, _, text in occurrences]
            if len({norm(text) for text in texts}) > 1 or any(re.search(r"\d", text) for text in texts):
                if any(CAPTION_RE.match(text) for text in texts):
                    reason = "caption-like line"
                else:
                    reason = "changing numbers without enough folio evidence"
                self.ambiguous[key] = reason
        super().__init__(running)


def repeated_lines(doc):
    """Restore page-following numbers and explicit, non-linear margin folios."""
    seen = collections.defaultdict(collections.Counter)
    placements = collections.defaultdict(list)
    for index, pdf_page in enumerate(doc):
        marks = collections.defaultdict(set)
        for line in pdf_page.get_text().split("\n"):
            numbers = tuple(int(number) for number in re.findall(r"\d+", line))
            marks[line_key(line)].add(("as is", numbers))
            marks[line_key(line)].update(
                ("page", position, number - index) for position, number in enumerate(numbers))
        for key, found in marks.items():
            seen[key].update(found)
        rect = pdf_page.rect
        height = rect.height or 1
        for block in pdf_page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                text = " ".join("".join(span.get("text", "") for span in line.get("spans", [])).split())
                if not text:
                    continue
                y = ((line["bbox"][1] + line["bbox"][3]) / 2 - rect.y0) / height
                side = "header" if y <= MARGIN_EDGE else "footer" if y >= 1 - MARGIN_EDGE else "body"
                placements[line_key(text)].append((index + 1, side, text))
    return RunningLines(placements, seen)


def margin_decision(line, repeated):
    """Return (drop, reason, ambiguous) for one line in a layout margin or a rescued block."""
    if CAPTION_RE.match(line):
        return False, "caption-like line", False
    key = line_key(line)
    if not key and "\ufffd" in line:  # what nothing can read is neither a page number nor a line seen before
        return False, "unreadable line", False
    if is_page_number(key):
        return True, "page number", False
    if key in repeated:
        reason = repeated.reasons.get(key, "repeated margin line") if isinstance(repeated, RunningLines) \
            else "repeated margin line"
        # No keyword blacklist: any numbered line removed by the page-offset rule is
        # flagged for review, whether it is a folio, a caption, or something else.
        ambiguous = reason == "page-following number" and bool(re.search(r"\d", line)) \
            and not PAGE_LINE_RE.match(line)
        return True, reason, ambiguous
    if isinstance(repeated, RunningLines) and key in repeated.ambiguous:
        return False, repeated.ambiguous[key], True
    return False, "no running-line evidence", True


def running_line(line, repeated):
    """Whether a line is a running header or footer, using the conservative decision above."""
    return margin_decision(line, repeated)[0]


def record_margin(page, line, action, reason, box, ambiguous=False):
    """Record occurrences for report.json; Markdown gets only grouped summaries."""
    page.margin_lines.append({"page": page.number, "text": line, "key": line_key(line),
                              "action": action, "reason": reason, "box": box, "ambiguous": ambiguous})


def rescue_text(page, pdf_page, boxes, repeated):
    """Take back text the layout emptied, and audit every line the running rules drop."""
    figures = [pymupdf.Rect(box["bbox"]) for box in boxes if box["class"] in {"picture", "formula"}]
    kept = []
    rect = pdf_page.rect
    height = rect.height or 1
    for block in pdf_page.get_text("blocks", flags=NOTE_FLAGS):
        if block[6] != 0 or any(rect.contains(pymupdf.Rect(block[:4])) for rect in figures):
            continue
        lines = [" ".join(line.split()) for line in block[4].split("\n")]
        x, y = (block[0] + block[2]) / 2, (block[1] + block[3]) / 2
        in_margin = (y - rect.y0) / height <= MARGIN_EDGE or (y - rect.y0) / height >= 1 - MARGIN_EDGE
        in_margin = in_margin or any(
            box["class"] in {"page-header", "page-footer"}
            and box["bbox"][0] <= x < box["bbox"][2] and box["bbox"][1] <= y < box["bbox"][3]
            for box in boxes)
        kept_lines = []
        for line in lines:
            drop, reason, ambiguous = margin_decision(line, repeated)
            if drop:
                record_margin(page, line, "dropped", reason, "rescued margin" if in_margin else "rescued text",
                              ambiguous)
                continue
            kept_lines.append(line)
            if in_margin:
                record_margin(page, line, "kept", reason, "rescued margin", ambiguous)
        if kept_lines:
            kept.append(" ".join(kept_lines))
    text = repair_page_text(pdf_page, "\n\n".join(kept))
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


def margin_text(pdf_page, boxes, repeated, body, titles=frozenset(), page=None):
    """Keep 0.9.42's box-level decisions and add an occurrence-level margin audit."""
    def running(line):
        key = line_key(line)
        return (margin_decision(line, repeated)[0] or norm(line) in known
                or len(key) >= 8 and not CAPTION_RE.match(line)
                and any(title.endswith(key) for title in titles))

    def detail(line):
        drop, reason, _ = margin_decision(line, repeated)
        if drop:
            return reason
        if norm(line) in known:
            return "already present in the page text"
        return "running bookmark title"

    def lines_in(words, bbox):
        a, b, c, d = bbox
        grouped = {}
        for x0, y0, x1, y1, word, block, line, _ in words:
            if a <= (x0 + x1) / 2 < c and b <= (y0 + y1) / 2 < d:
                grouped.setdefault((block, line), []).append(word)
        return [" ".join(line) for line in grouped.values()]

    # A running line is known by its codes, the same from page to page, even where nothing tells its characters.
    words, told = page_words(pdf_page), page_words(pdf_page, flags=NOTE_FLAGS)
    known = norm(body)
    above, below = [], []
    for box in boxes:
        if box["class"] not in {"page-header", "page-footer"}:
            continue
        lines = lines_in(words, box["bbox"])
        if not lines:
            continue
        # A long running title wraps: its lines are only known together. As in 0.9.42, a mixed
        # box is kept whole rather than risking the loss of its ambiguous line.
        if running(" ".join(lines)) or all(running(line) for line in lines):
            if page is not None:
                for line in lines:
                    record_margin(page, line, "dropped", detail(line), box["class"],
                                  margin_decision(line, repeated)[2])
            continue
        if page is not None:
            for line in lines:
                drop, reason, ambiguous = margin_decision(line, repeated)
                if not drop and norm(line) in known:
                    reason, ambiguous = "already present in the page text", False
                elif not drop and running(line):
                    reason, ambiguous = "running bookmark title", False
                elif drop:
                    reason, ambiguous = "mixed margin box", True
                record_margin(page, line, "kept", reason, box["class"], ambiguous)
        (above if box["class"] == "page-header" else below).append(
            repair_page_text(pdf_page, " ".join(lines_in(told, box["bbox"]))))
    return "\n\n".join(above), "\n\n".join(below)


def margin_summary(records):
    """Group common decisions by reason, never by page; report.json keeps every occurrence."""
    groups = collections.defaultdict(list)
    for record in records:
        if record["action"] == "dropped" or record.get("ambiguous"):
            groups[record["action"], record["reason"]].append(record)
    out = []
    for (action, reason), items in sorted(groups.items()):
        examples = list(dict.fromkeys(item["text"] for item in items))[:3]
        detail = ", ".join(json.dumps(text, ensure_ascii=False) for text in examples)
        if len({item["text"] for item in items}) > len(examples):
            detail += ", …"
        label = "Margin lines dropped" if action == "dropped" else "Ambiguous margin lines kept"
        out.append(f"{label} ({reason}): {len(items)} line(s) on p. "
                   f"{spans({item['page'] for item in items})}; {detail}")
    return out


# --- inline formulas ---------------------------------------------------------------

# A formula set inside a paragraph has no box of its own: the layout sees text, and pymupdf4llm
# writes its glyphs as they come, a fraction as two lines ("<u>Δx</u> ~~Δt~~"), an index as a
# word of its own ("D AB"), a vector's arrow out of its place. The glyphs say what the formula
# is: a script is smaller and off its line, a fraction has a rule between two rows, a radical a
# stroke that climbs to its bar, an accent sits above its letter. From that geometry alone,
# without a model, the formula is written again in LaTeX, and the paragraph rendered again by
# pymupdf4llm's own functions around it (OpenStax, University Physics: 967 formulas on 114
# pages, 2026-12-19).
MATH_ACCENTS = {"→": r"\vec", "⃗": r"\vec", "^": r"\hat", "ˆ": r"\hat", "–": r"\bar", "‾": r"\bar", "¯": r"\bar",
                "−": r"\bar", "-": r"\bar", "˙": r"\dot", "·": r"\dot", "¨": r"\ddot", "~": r"\tilde",
                "˜": r"\tilde"}
# Accents set as combining characters after their letter, at its origin (Word's equations).
MATH_COMBINING = {"̅": r"\bar", "̄": r"\bar", "̇": r"\dot", "̈": r"\ddot", "̂": r"\hat",
                  "̃": r"\tilde", "⃗": r"\vec", "̆": r"\breve", "̌": r"\check",
                  "́": r"\acute", "̀": r"\grave"}
WIDE_ACCENTS = {r"\bar": r"\overline", r"\hat": r"\widehat", r"\tilde": r"\widetilde", r"\vec": r"\overrightarrow"}
NOT_SIGN = "\u0338"  # the stroke TeX draws through the "=" of "≠"
TEX_GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "varepsilon", "ϵ": "epsilon",
             "ζ": "zeta", "η": "eta", "θ": "theta", "ϑ": "vartheta", "ι": "iota", "κ": "kappa",
             "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho", "σ": "sigma",
             "ς": "varsigma", "τ": "tau", "υ": "upsilon", "φ": "varphi", "ϕ": "phi", "χ": "chi", "ψ": "psi",
             "ω": "omega", "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi", "Π": "Pi",
             "Σ": "Sigma", "Υ": "Upsilon", "Φ": "Phi", "Ψ": "Psi", "Ω": "Omega"}
# Operators and relations: TeX spaces them itself.
MATH_RELATIONS = {"=": "=", "<": "<", ">": ">", "+": "+", "−": "-", "-": "-", "×": r"\times", "·": r"\cdot",
                  "⋅": r"\cdot", "→": r"\to", "←": r"\leftarrow", "±": r"\pm", "∓": r"\mp", "≈": r"\approx",
                  "≠": r"\neq", "≤": r"\le", "≥": r"\ge", "∝": r"\propto", "∈": r"\in", "≡": r"\equiv",
                  "∼": r"\sim", "⊥": r"\perp", "÷": r"\div", "∘": r"\circ", "∗": "*", "*": "*",
                  "⊂": r"\subset", "⊃": r"\supset", "⊆": r"\subseteq", "⊇": r"\supseteq", "∪": r"\cup",
                  "∩": r"\cap", "⊗": r"\otimes", "⊕": r"\oplus", "∧": r"\wedge", "∨": r"\vee",
                  "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow", "↔": r"\leftrightarrow", "≪": r"\ll",
                  "≫": r"\gg", "∖": r"\setminus", "≅": r"\cong", "≃": r"\simeq", "⟂": r"\perp", "∉": r"\notin",
                  "↦": r"\mapsto"}
# "∥" is TeX's norm bar far more often than "parallel to": \| reads right in both.
MATH_SYMBOLS = {"∞": r"\infty", "°": r"^{\circ}", "′": "'", "″": "''", "∑": r"\sum", "∫": r"\int",
                "∂": r"\partial", "∇": r"\nabla", "∠": r"\angle", "‖": r"\|", "∥": r"\|", "{": r"\{", "}": r"\}",
                "%": r"\%", "#": r"\#", "&": r"\&", "ℓ": r"\ell", "ħ": r"\hbar", "⟨": r"\langle", "⟩": r"\rangle",
                "…": r"\ldots", "⋯": r"\cdots", "∣": "|", "|": "|", "/": "/", "∕": "/", "⁄": "/", "(": "(",
                ")": ")", "[": "[", "]": "]", ",": ",", ";": ";", ":": ":", ".": ".", "!": "!", "'": "'", "?": "?",
                "∀": r"\forall", "∃": r"\exists", "∅": r"\emptyset", "∏": r"\prod", "∮": r"\oint",
                "†": r"\dagger", "⋆": r"\star", "∙": r"\bullet", "∴": r"\therefore", "∵": r"\because",
                "⊤": r"\top", "ℵ": r"\aleph"}
TEX_OPERATORS = frozenset("lim sin cos tan cot sec csc log ln exp max min det sinh cosh tanh arcsin arccos arctan "
                          "sup inf".split())
# Pieces of a delimiter too tall for one glyph: one delimiter stands for a stack of them.
MATH_PIECES = {"⌠": r"\int", "⌡": r"\int", "⎮": r"\int", "⎛": "(", "⎜": "(", "⎝": "(", "⎡": "[", "⎢": "[",
               "⎣": "[", "⎧": r"\{", "⎨": r"\{", "⎩": r"\{", "⎞": ")", "⎟": ")", "⎠": ")", "⎤": "]", "⎥": "]",
               "⎦": "]", "⎫": r"\}", "⎬": r"\}", "⎭": r"\}", "⎪": None}
BIG_OPERATORS = frozenset("∑∫∏∮⋃⋂")
# A script is set this much smaller than its base, or less (0.8 in OpenStax, 0.7 in TeX, 0.71 in
# Word), and off its baseline by this share of an em, or more: OpenStax lowers an index by 0.18 em.
SCRIPT_SIZE = 0.88
SCRIPT_SHIFT = 0.1
# What may stand between the parts of a formula: digits, brackets, operators.
MATH_NEUTRAL = frozenset("0123456789.,;:()[]{}|'/") | frozenset(MATH_RELATIONS)
MATH_STYLES = (("DOUBLE-STRUCK", r"\mathbb"), ("FRAKTUR", r"\mathfrak"), ("BLACK-LETTER", r"\mathfrak"),
               ("SCRIPT", r"\mathcal"), ("BOLD", "bold"))
STRUCTURES = ("frac", "sqrt", "bar")  # the kinds of atom that hold others
# The classes of box whose text runs as a paragraph: rendered again with their formulas.
INLINE_CLASSES = ("text", "caption", "footnote", "list-item")


class Glyph:
    """A character of the page, as `extractRAWDICT` gives it, with what the formulas need of its span."""
    __slots__ = ("c", "x0", "y0", "x1", "y1", "oy", "size", "bold", "italic", "math", "key", "pieces", "after", "bar",
                 "accents")

    def __init__(self, char, span, key, after=""):
        self.c = char["c"]
        self.x0, self.y0, self.x1, self.y1 = char["bbox"]
        self.oy = char["origin"][1]
        self.size = span["size"]
        self.bold = bool(span["flags"] & pymupdf.TEXT_FONT_BOLD) or "Bold" in span["font"]
        self.italic = (bool(span["flags"] & pymupdf.TEXT_FONT_ITALIC) or "Italic" in span["font"]
                       or "Oblique" in span["font"])
        self.math = _math_context(span)
        self.key = key  # (block, line, span, char): where to take it out of the page
        self.pieces = ()  # the other pieces of a tall delimiter
        self.after = after  # the next character of its span
        # The bar drawn over it, or under it, and over others: (its height over a letter, how many glyphs it covers, its ends, commands).
        self.bar = None
        self.accents = ()  # the commands of the accents hung on it; None for an accent that stands over nothing

    @property
    def xc(self):
        return (self.x0 + self.x1) / 2

    def letter(self):
        return self.c.isascii() and self.c.isalpha()


class Atom:
    """A glyph with what hangs on it (accents, scripts), a fraction, a radical, what a bar covers, or a space."""

    def __init__(self, kind, glyph=None, x0=0.0, x1=0.0):
        self.kind = kind  # "glyph", "frac", "sqrt", "bar", "space"
        self.base = glyph
        self.x0 = glyph.x0 if glyph else x0
        self.x1 = glyph.x1 if glyph else x1
        self.accents, self.accent_glyph = (), None  # the commands of its accents, from the letter up
        self.sub, self.sup, self.num, self.den = [], [], [], []  # `den` is the index of a radical
        self.size = glyph.size if glyph else 10.0
        self.line = None  # of a fraction or a radical: the baseline of the row it stands on
        self.top = self.bottom = None  # of a radical: its bar, the foot of its sign
        self.spaces = []  # the spaces inside a radicand or under a bar, on the row: they go with it

    def glyphs(self):
        out = [g for g in (self.base, self.accent_glyph) if g is not None]
        if self.base is not None:
            out += list(self.base.pieces)
        for part in (self.sub, self.sup, self.num, self.den):
            for atom in part:
                out += atom.glyphs()
        return out

    def plain(self):
        """The glyph's character when nothing hangs on it, else None."""
        if self.kind == "glyph" and not (self.sub or self.sup or self.accents):
            return self.base.c
        return None


def radical_bars(pdf_page):
    """The bars of radicals that a font sets as a row of pieces, `RADICAL_PIECE`: [(y, x0, x1)]."""
    try:
        fonts = pdf_page.get_fonts()
    except FONT_ERRORS:  # `mend_fonts` stumbled too: no piece is told
        return []
    # The trace of a turned page is that of the page before it is turned.
    if pdf_page.rotation or not any(font[3].endswith(RADICAL_FONT) for font in fonts):
        return []
    bars = []
    for span in pdf_page.get_texttrace():
        for char, _, (_, y), (x0, _, x1, _) in span["chars"]:
            if chr(char) == RADICAL_PIECE:
                if bars and abs(bars[-1][0] - y) < 0.1 and abs(bars[-1][2] - x0) < x1 - x0:
                    bars[-1] = y, bars[-1][1], x1  # the last piece goes back, to end where the bar does
                else:
                    bars.append((y, x0, x1))
    return bars


def math_strokes(pdf_page):
    """The page's thin horizontal strokes (y, x0, x1), and the tops of its steep strokes
    (x, y, length): a fraction's rule, a radical's bar and the stroke that climbs to it. Less the arrows."""
    rules, steep, points = radical_bars(pdf_page), [], collections.defaultdict(list)
    for drawing in pdf_page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                p, q = item[1], item[2]
                if abs(p.y - q.y) < 0.3 and abs(p.x - q.x) > 2:
                    rules.append(((p.y + q.y) / 2, min(p.x, q.x), max(p.x, q.x)))
                # The long stroke of a short radical: 8.4 high for 2.2 wide (OpenStax p. 111).
                elif abs(q.y - p.y) > max(2.5 * abs(q.x - p.x), 4):
                    top, bottom = (p, q) if p.y < q.y else (q, p)
                    if bottom.x < top.x:  # a radical's long stroke climbs to the right
                        steep.append((top.x, top.y, bottom.y - top.y))
                elif 0.3 < abs(q.x - p.x) < 4:  # one side of the head of an arrow
                    for x, y in (p, q):
                        points[x // 4, y // 4].append((x, y))
            elif item[0] == "re":
                rect = item[1]
                if rect.height <= 1.2 and rect.width > 2:
                    rules.append(((rect.y0 + rect.y1) / 2, rect.x0, rect.x1))

    def is_arrow(y, x0, x1):
        """Whether a stroke ends in a head: a tip on its line, and what comes back from it on either side."""
        near = [(a, b - y) for i in (-1, 0, 1) for j in (-1, 0, 1) for a, b in points.get((x1 // 4 + i, y // 4 + j), ())
                if abs(a - x1) < 3 and abs(b - y) < 3]
        tip, off = max(near, default=(0, 9))
        sides = [b for a, b in near if a < tip - 0.5]
        return tip > x1 - 0.5 and abs(off) < 0.6 and max(sides, default=0) > abs(off) + 0.2 and min(sides, default=0) < -abs(off) - 0.2

    return [rule for rule in rules if not (points and is_arrow(*rule))], steep


def traced_accents(pdf_page):
    """The combining accents of the page's horizontal text, the pieces of a bar made one:
    [[sign, end of the character drawn before it, x, y, x0, x1, size, how many pieces]]."""
    accents, pen = [], None
    for span in pdf_page.get_texttrace():
        for code, _, (x, y), (x0, _, x1, _) in span["chars"]:
            sign = chr(code)
            if unicodedata.category(sign) != "Mn":
                pen = x1, y
            elif (accents and accents[-1][:2] == [sign, pen] and abs(accents[-1][3] - y) < 0.1
                    and x0 - accents[-1][5] < 0.1 * span["size"]):
                accents[-1][5] = x1
                accents[-1][7] += 1
            elif (sign in MATH_COMBINING or sign == NOT_SIGN) and abs(span["dir"][0] - 1) < 1e-3:
                accents.append([sign, pen, x, y, x0, x1, span["size"], 1])
    return accents


def drawn_accents(pdf_page, blocks):
    """The combining accents of raw blocks and what the page draws each over, from the letters up:
    [(sign, places of its characters, places of what it covers)], a place being (block, line, span, character).

    MuPDF sets such a character at the end of the one drawn before it, whatever its place, and PyMuPDF drops those that end
    a line. But TeX draws the arrow of a vector before its letter, Word the dot of "ε̇₀" after its index, and a bar in pieces
    over all it covers. Only the trace of the page says where they stand.
    """
    traced = [] if pdf_page.rotation else traced_accents(pdf_page)  # a turned page is traced as it was before
    if not traced:
        return []
    chars = [((b, l, s, i), char, span["size"]) for b, block in enumerate(blocks) for l, line in enumerate(block["lines"])
             if abs(line["dir"][0] - 1) < 1e-3 for s, span in enumerate(line["spans"]) for i, char in enumerate(span["chars"])]
    marks = [(place, char["c"], char["origin"]) for place, char, _ in chars
             if char["c"] in MATH_COMBINING or char["c"] == NOT_SIGN]
    inked = sorted((char["origin"][1], char["bbox"][0], char["bbox"][2], char["c"], size, place) for place, char, size in chars
                   if char["c"].strip() and unicodedata.category(char["c"]) != "Mn")

    def covered(sign, x, y, x0, x1, size, pieces):
        """The places of what an accent stands over, left to right."""
        rows = bisect.bisect_left(inked, (y - 0.3 * size,)), bisect.bisect_left(inked, (y + 0.8 * size,))
        # Above the accent, an exponent may be under it, and another accent is over it.
        near = sorted((a, b, c, high, place) for level, a, b, c, high, place in inked[slice(*rows)]
                      if level > y - 0.1 or c not in MATH_ACCENTS)
        if sign == NOT_SIGN:
            return [place for a, _, c, _, place in near
                    if abs(a - x) < 0.1 * size and len(unicodedata.normalize("NFC", c + sign)) == 1]
        under = [item for item in near if x0 <= (item[0] + item[1]) / 2 <= x1]
        # An arrow of TeX's, half an em wide, may reach the index of a narrow letter: it is that of a letter, and of its dot.
        most = 1 + sum(item[2] in MATH_ACCENTS for item in under) if pieces == 1 and x1 - x0 < 0.6 * size else len(under)
        if (1 < len(under) <= most and abs(under[0][0] - x0) < 0.2 * size
                and abs(max(item[1] for item in under) - x1) < 0.2 * size):
            return [item[-1] for item in under]
        # One letter, then: the ink of an accent without a width is left of its origin.
        middle = (x0 + x1) / 2 if x1 - x0 > 0.1 else x - 0.3 * size
        letters = [(abs((a + b) / 2 - middle), place) for a, b, c, high, place in near
                   if high >= SCRIPT_SIZE * size and (c.isalnum() or c == "∇")]
        return [place for off, place in [min(letters)] if off < 0.35 * size] if letters else []

    found = []
    for sign, pen, x, y, x0, x1, size, pieces in sorted(traced, key=lambda accent: -accent[3]):
        # One that opens a line of MuPDF's keeps its own place.
        own = [place for place, c, (a, b) in marks
               if c == sign and any(abs(a - left) + abs(b - level) < 0.1 for left, level in (pen or (x, y), (x, y)))]
        letters = covered(sign, x, y, x0, x1, size, pieces)
        # A text struck twice, to look bold, has one accent: two bars, "χ̅̅", stand further apart.
        twin = next((other for other in found if (other[0], other[2]) == (sign, letters) and other[3] - y < 0.1 * size), None)
        if twin:
            twin[1].extend(own)
        else:
            found.append((sign, own, letters, y))
    return [accent[:3] for accent in found]


def accented_text(blocks, accents, places):
    """What the accents change in the text of raw blocks, at `places`: {place: text}. A letter is followed by its accents, "u⃗"
    for the "⃗u" of MuPDF, and an accent is no more where MuPDF set it, be it at the end of the paragraph before."""
    told = {}
    for sign, marks, letters in accents:
        if not letters:
            continue
        told.update((place, "") for place in marks if place in places)
        if letters[-1] in places:
            b, l, s, i = letters[-1]
            told[letters[-1]] = told.get(letters[-1], blocks[b]["lines"][l]["spans"][s]["chars"][i]["c"]) + sign
    return told


def box_glyphs(blocks, rect):
    """The glyphs and the spaces of the raw blocks that the renderer puts in `rect`; horizontal text only.

    `get_raw_lines` takes a span whose box, as high as its line, lies mostly in the layout box: a
    glyph's own middle would leave out the index under the last line's letters, which the renderer
    still writes with the box, as text then (Adams, p. 33).
    """
    from pymupdf4llm.helpers.utils import almost_in_bbox

    glyphs, spaces = [], []
    for b, block in enumerate(blocks):
        for l, line in enumerate(block["lines"]):
            if abs(line["dir"][0] - 1) > 1e-3:
                continue
            for s, span in enumerate(line["spans"]):
                box = (span["bbox"][0], line["bbox"][1], span["bbox"][2], line["bbox"][3])
                if not almost_in_bbox(box, rect, portion=0.51):
                    continue
                chars = span["chars"]
                for i, char in enumerate(chars):
                    if char["c"] == RADICAL_PIECE:
                        continue
                    glyph = Glyph(char, span, (b, l, s, i), chars[i + 1]["c"] if i + 1 < len(chars) else "")
                    (glyphs if char["c"].strip() else spaces).append(glyph)
    return glyphs, spaces


def stack_pieces(glyphs):
    """The glyphs, each stack of a tall delimiter's pieces as one glyph that holds the others."""
    stacks = []
    for g in sorted((g for g in glyphs if g.c in MATH_PIECES), key=lambda g: g.oy):
        for stack in stacks:
            lead = stack[0]
            kinds = {MATH_PIECES[x.c] for x in stack} | {MATH_PIECES[g.c]}
            if min(lead.x1, g.x1) - max(lead.x0, g.x0) > 0.5 * (g.x1 - g.x0) and len(kinds - {None}) <= 1:
                stack.append(g)
                break
        else:
            stacks.append([g])
    leads = []
    for stack in stacks:
        lead = next((g for g in stack if MATH_PIECES[g.c] is not None), stack[0])
        lead.pieces = tuple(g for g in stack if g is not lead)
        lead.oy = max(g.oy for g in stack)
        leads.append(lead)
    return [g for g in glyphs if g.c not in MATH_PIECES] + leads


def hang_accents(glyphs, accents):
    """The glyphs less the `accents` that the page draws over others (`drawn_accents`), hung on them: on a letter, or on all
    that a wide one covers. One that stands over nothing stays, and no formula is made of it."""
    own, groups = {g.key: g for g in glyphs}, []
    for sign, marks, letters in accents:
        if not letters:
            for place in marks:
                if place in own:
                    own[place].accents = None
            continue
        for place in marks:
            own.pop(place, None)
        under = [own[place] for place in letters if place in own]
        if not under:
            continue
        command = MATH_COMBINING.get(sign)
        group = next((group for group in groups if any(g in group[0] for g in under)), None)
        if command is None:
            under[0].c = unicodedata.normalize("NFC", under[0].c + sign)
        elif group:  # above the accent of several letters, it is that of them all, and no formula says it is that of others too
            group[1] = group[1] + (command,) if set(under) <= set(group[0]) else (None,)
        elif len(under) > 1:
            single = sum(g.c not in MATH_ACCENTS for g in under) == 1  # a letter and its dot
            groups.append([under, (command if single else WIDE_ACCENTS.get(command),)])
        else:
            under[0].accents += (command,)
    for under, commands in groups:
        for g in under:
            g.bar = None, len(under), under[0].x0, under[-1].x1, commands
    return list(own.values())


def common_size(glyphs):
    sizes = collections.Counter(round(g.size, 1) for g in glyphs if g.c not in MATH_PIECES)
    return sizes.most_common(1)[0][0] if sizes else 10.0


def main_size(glyphs):
    """The size of a part's base glyphs: the largest in use, a large operator or delimiter aside.

    Not the commonest: a line of small indices would make its own base look large.
    """
    common = common_size(glyphs)
    sizes = [g.size for g in glyphs if g.c not in MATH_PIECES and g.c not in BIG_OPERATORS and g.size <= 1.3 * common]
    return max(sizes) if sizes else common


def letter_size(glyphs):
    """The size of a part's largest letter or figure, however many smaller ones hang on it: for `main_size`,
    the "l" of "l₀" is a delimiter over its index, and five scripts for two letters set the size of "√(δI² + δII²)"."""
    return max((g.size for g in glyphs if plain_letters(g.c)), default=main_size(glyphs))


def baseline_of(glyphs, size):
    lines = collections.Counter(round(g.oy, 1) for g in glyphs if g.size >= SCRIPT_SIZE * size)
    return lines.most_common(1)[0][0] if lines else None


def without_text_rows(part, everything, x0, x1, size, beside=()):
    """The glyphs of `part` that are not on a line of text running on past the rule: the line above
    a fraction, set close, is no numerator, nor is the line an underline or a radical's bar is under.

    `part` may hold radicals too, on the baseline of their row. The parts of the fractions
    `beside`, rules at the same height, are no such line: two fractions side by side have their numerators
    on one baseline (OpenStax p. 122). Nor is an exponent, which may stand as high as a numerator (p. 946).
    """
    def row(item):
        return round(item.line if isinstance(item, Atom) else item.oy, 1)

    rows = {}
    for item in part:
        rows[row(item)] = max(rows.get(row(item), 0), item.size)
    text = {round(g.oy, 1) for g in everything
            if g.size >= SCRIPT_SIZE * rows.get(round(g.oy, 1), math.inf)
            and (g.x1 < x0 - 0.8 * size or g.x0 > x1 + 0.8 * size)
            and not any(a - 0.5 <= g.xc <= b + 0.5 for _, a, b in beside)}
    return [item for item in part if row(item) not in text]


def find_structures(glyphs, rules, steep, used, everything):
    """Fractions and radicals among the glyphs: a rule with a numerator above it and a denominator
    below, or a radicand under a bar that a radical's stroke, or a "√", reaches.

    A radical holds all that stands between its bar and its foot, fractions included, and is read first:
    a fraction read before it took its glyphs, and "√(F/μ)" came out "√F/μ" (OpenStax p. 817), "√(½ D:D)"
    "√(D:D) ½" (LS-DYNA Vol. II, p. 2150). A fraction holds the radicals that stand in its parts.
    """
    found = []
    free = [g for g in glyphs if g not in used]
    ink = [(g.c, (g.x0, g.y0, g.x1, g.y1), g.oy, g.size) for g in free]
    everywhere = (-math.inf, -math.inf, math.inf, math.inf)
    roots = drawn_roots(ink, (rules, steep), everywhere)
    for (y, x0, x1, foot), sign in sorted(roots, key=lambda root: root[0][1] - root[0][2]):  # the widest first
        under = [g for g in glyphs if g not in used and x0 - 0.5 <= g.xc <= x1 + 0.5
                 and y < g.oy <= foot + 0.2 * g.size]
        size = letter_size(under)
        # The tallest root of the corpus is four times its letters (LS-DYNA Vol. I, p. 427): beyond, it is the frame
        # of a chart, whose side touches its top.
        if not under or foot - y > 4.5 * size:
            continue
        inner = [r for r in rules if y + 1.5 < r[0] < foot and x0 - 2 <= r[1] and r[2] <= x1 + 2]  # less its bar
        signs = [free[i] for i in sign]
        used.update(under + signs)
        atom = Atom("sqrt", x0=min((g.x0 for g in signs), default=x0 - 0.5 * size), x1=x1)
        if signs:
            atom.base, *pieces = signs
            atom.base.pieces = tuple(pieces)
            # The index of a root, "∛", stands over its sign, and may start before it. It ends in the upper half of
            # the sign, below the bar (LS-DYNA Vol. I, p. 3565; Peterson, p. 474): a script of the line above does not.
            small = [g for g in glyphs if g not in used and g.size < SCRIPT_SIZE * size and g.x1 <= atom.base.x1
                     and y < g.oy < y + 0.55 * (foot - y)]
            index = [g for g in small if g.xc > atom.base.x0]
            while index and (more := [g for g in small if g not in index
                                      and g.x1 > min(i.x0 for i in index) - 0.15 * size]):
                index += more
            if index:
                used.update(index)
                atom.x0, atom.den = min([atom.x0] + [g.x0 for g in index]), parse_part(index, [], [], size)
        atom.num = parse_part(under, inner, steep, size)
        atom.top, atom.bottom, atom.size = y, foot, size
        atom.line = baseline_of([part.base for part in atom.num if part.kind == "glyph"], size)
        if atom.line is None:  # a fraction alone, or another radical
            atom.line = next((part.line for part in atom.num if part.line is not None), y + 0.7 * size)
        found.append(atom)
    for y, x0, x1 in sorted(rules, key=lambda r: r[2] - r[1]):
        others = [r for r in rules if r != (y, x0, x1)]  # a part is read without the rule that framed it
        inside = [g for g in glyphs if g not in used and x0 - 0.5 <= g.xc <= x1 + 0.5]
        # A radical drawn with strokes starts half an em before its bar, or a little after.
        held = [s for s in found if s.kind == "sqrt" and x0 - 0.25 * s.size <= s.x0 and s.x1 <= x1 + 0.5]
        if not inside and not held:
            continue
        size = main_size(inside) if inside else max(s.size for s in held)
        if any(g.oy - 0.55 * g.size < y < g.oy - 0.05 * g.size for g in inside):
            continue  # struck through

        def parts(size):
            """What stands above the rule, and below it, within the reach of letters of this size."""
            beside = [r for r in others if abs(r[0] - y) < 0.3 * size]
            return [without_text_rows(part, everything, x0, x1, size, beside) for part in (
                [g for g in inside if y - 1.2 * size < g.oy < y - 0.05 * size]
                + [s for s in held if y - 0.6 * size < s.bottom < y + 0.1 * size],
                [g for g in inside if y + 0.3 * g.size < g.oy < y + 1.6 * size]
                + [s for s in held if y - 0.1 * size < s.top < y + 0.6 * size])]

        above, below = parts(size)
        if not above or not below:
            continue
        # The indices of its letters may outnumber them, and hang lower than their size reaches:
        # "m_tracked m_reference" (LS-DYNA Vol. I, p. 2139).
        letters = letter_size([part for part in above + below if isinstance(part, Glyph)] or inside)
        if letters > size and all(wider := parts(letters)):
            size, (above, below) = letters, wider
        left, right = min(part.x0 for part in above + below), max(part.x1 for part in above + below)
        if left > x0 + 0.6 * size or right < x1 - 0.6 * size:
            continue  # the rule is longer than what it would divide: a table's, a figure's
        found = [s for s in found if s not in above and s not in below]
        used.update(part for part in above + below if isinstance(part, Glyph))
        atom = Atom("frac", x0=x0, x1=x1)
        atom.num = parse_part(above, others, steep, size)
        atom.den = parse_part(below, others, steep, size)
        atom.line, atom.size = y + 0.3 * size, size
        found.append(atom)
    return found


def lowered_after(b, glyphs):
    """Whether `b` is an index: set lower than a larger glyph just left of it. What stands above
    it is then that glyph's superscript, "φ⁻ₛ" (Adams, p. 33), and no accent of `b`'s."""
    return any(p.size > 1.2 * b.size and -0.5 < b.x0 - p.x1 < 0.3 * p.size and 0.1 * p.size < b.oy - p.oy < 0.75 * p.size
               for p in glyphs)


def letter_before_script(accent, glyphs):
    """The letter of an accent that Word sets after its index, in the size of the letter: "ε₀", then "˙".

    None when no script ends where the accent stands; when the accent is not alone, a dot over a bar or
    a bar in pieces; and when a letter follows, as TeX sets an accent before its letter.
    """
    near = [g for g in glyphs if g is not accent and abs(g.oy - accent.oy) < 0.75 * accent.size]
    large = [g for g in near if g.size >= SCRIPT_SIZE * accent.size]
    if (any(g.c in MATH_COMBINING and abs(g.x0 - accent.x0) < accent.size for g in near)
            or any(0 <= g.x0 - accent.x0 < 0.3 * accent.size and (g.c.isalnum() or g.c in TEX_GREEK) for g in large)
            or not any(g not in large and abs(g.oy - accent.oy) < 0.2 * g.size
                       and abs(accent.x0 - g.x1) < 0.3 * g.size for g in near)):
        return None
    return max((g for g in large if g.x1 < accent.x0), key=lambda g: g.x1, default=None)


def over_bar(accent, letter):
    """Whether an accent stands over the bar drawn over a letter, as the dot of a rate: its ink does, when the bar moved it
    away from where the accent of a letter is looked for."""
    if letter.bar is None or letter.bar[0] is None or letter.bar[1] > 1:
        return False
    y, _, x0, x1, _ = letter.bar
    reach = 0.1 * letter.size
    return -reach < y - accent.y1 < 3 * reach and x0 - reach < accent.xc < x1 + reach


def find_accents(glyphs, used):
    """{letter: accent}: a combining accent after its letter, or an accent set above one, or above its bar."""
    marks = {}
    bases = [g for g in glyphs if g not in used and (g.c.isalnum() or g.c in TEX_GREEK)]
    for g in glyphs:
        if g in used or g.c not in MATH_COMBINING or g.accents is None:
            continue
        before = [b for b in bases if b not in marks and (over_bar(g, b) or abs(b.oy - g.oy) < 0.2 * b.size
                                                          and b.x0 < g.x0 + 0.01 and g.x0 - b.x1 < 0.3 * b.size)]
        letter = letter_before_script(g, glyphs)
        if letter in bases and letter not in marks:
            before = [letter]
        if before:
            marks[max(before, key=lambda b: b.x1)] = g
            used.add(g)
    for g in glyphs:
        if g in used or g.c not in MATH_ACCENTS:
            continue
        if g.c in "−-–" and g.after.isalnum():
            continue  # the minus of a script, "−1" above an index (LS-DYNA manuals)
        if g.c == "→" and any(h.c.isalnum() and abs(h.oy - g.oy) < 0.1 and abs(g.x0 - h.x1) < 0.3 * g.size for h in glyphs):
            continue  # the arrow of an index, "s→t", above a letter of the next line (LS-DYNA Vol. II, p. 212)
        under = [b for b in bases if b is not g and b not in marks and (over_bar(g, b) or 0.35 * b.size < b.oy - g.oy < 1.0 * b.size
                 and min(b.x1, g.x1) - max(b.x0, g.x0) >= 0.5 * min(g.x1 - g.x0, b.x1 - b.x0)
                 and not lowered_after(b, glyphs))]
        if under:
            marks[min(under, key=lambda b: abs(b.xc - g.xc))] = g
            used.add(g)
    return marks


def parse_part(part, rules, steep, size):
    """The atoms of a numerator, a denominator or a radicand: one row. `part` holds its glyphs, and the
    radicals already read."""
    inner, glyphs = set(), [g for g in part if isinstance(g, Glyph)]
    structures = find_structures(glyphs, rules, steep, inner, glyphs) + [s for s in part if isinstance(s, Atom)]
    rest = [g for g in glyphs if g not in inner]
    marks = find_accents(rest, inner)
    rest = [g for g in rest if g not in inner]
    main = letter_size(rest) if rest else size
    return row_atoms(rest, structures, marks, baseline_of(rest, main), main)


def under_bars(atoms):
    """The atoms of a row, those that one bar covers made one: "σ_h" under its bar (Xie 2023, p. 5).

    A script the bar stops before is that of the whole. A bar that covers something else than whole atoms has nothing under
    it: `latex_of` writes no formula, rather than one without its bar, and the report counts it (`barred_letters`).
    """
    out = []
    for bar, group in itertools.groupby(atoms, key=lambda atom: atom.base.bar if atom.kind == "glyph" else None):
        group = list(group)
        if bar is None or bar[1] == 1:
            out += group
            continue
        whole, last = Atom("bar", x0=group[0].x0, x1=group[-1].x1), group[-1]
        whole.size, whole.accents = max(atom.size for atom in group), bar[4]
        for side in ("sub", "sup"):
            script = getattr(last, side)
            beyond = [atom for atom in script if not any(g.bar == bar for g in atom.glyphs())]
            # Under a vector and its index, the bar ends before the index of both: "f̲ᵢ₀" (Maziere 2009, p. 3).
            if len(beyond) == len(script) or r"\underline" in bar[4]:
                setattr(whole, side, beyond)
                setattr(last, side, [atom for atom in script if atom not in beyond])
        if sum(len(atom.glyphs()) for atom in group) == bar[1]:
            whole.num = group
        out.append(whole)
    return out


def row_atoms(glyphs, structures, marks, baseline, main, scripts=None):
    """The atoms of a row, left to right, each script hung on the atom before it.

    `scripts`, {script: the glyph it is set on}; without it, a glyph smaller than its base and off
    the row's baseline is one.
    """
    atoms = list(structures)
    for g in glyphs:
        atom = Atom("glyph", g)
        atom.accents = (g.bar[4] if g.bar and g.bar[1] == 1 else ()) + (g.accents or ())
        if g in marks:
            atom.accents += (MATH_ACCENTS.get(marks[g].c) or MATH_COMBINING[marks[g].c],)
            atom.accent_glyph = marks[g]
            atom.x1 = max(atom.x1, marks[g].x1)
        atoms.append(atom)
    atoms.sort(key=lambda a: a.x0)
    out = []
    if scripts is not None:
        placed, hung = {atom.base: atom for atom in atoms if atom.kind == "glyph"}, {}
        for atom in atoms:
            on = scripts.get(atom.base) if atom.kind == "glyph" else None
            # On the line itself, what starts just before it: a "∇" set over "σ" was measured on the comma before "σ".
            host = placed.get(on) if on in scripts else out[-1] if on and out else None
            if host is None:
                out.append(atom)
                continue
            (host.sub if atom.base.oy > on.oy else host.sup).append(atom)
            hung[atom] = host
            while host is not None:
                host.x1 = max(host.x1, atom.x1)
                host = hung.get(host)
        return under_bars(out)
    for atom in atoms:
        g = atom.base if atom.kind == "glyph" else None
        host = out[-1] if out else None
        # Measured against the base, but no larger than the row's text: a large operator does
        # not make what follows it a script.
        size = (host.base.size if host is not None and host.kind == "glyph" and host.base.size <= 1.3 * main
                and host.base.c not in BIG_OPERATORS else main)
        script = (g is not None and baseline is not None and g.c not in MATH_PIECES
                  and g.size < SCRIPT_SIZE * size and abs(g.oy - baseline) > SCRIPT_SHIFT * size)
        if script and host is not None and baseline is not None:
            # The script of a script, smaller again and off its line, hangs on it: "p" over "ε", "n" over "p".
            inner = max(host.sub + host.sup, key=lambda a: a.x1, default=None)
            if (inner is not None and inner.kind == "glyph" and g.c not in ".,;:" and g.size < SCRIPT_SIZE * inner.base.size
                    and abs(g.oy - inner.base.oy) > SCRIPT_SHIFT * inner.base.size):
                (inner.sub if g.oy > inner.base.oy else inner.sup).append(atom)
                inner.x1 = max(inner.x1, atom.x1)
            else:
                (host.sub if g.oy > baseline else host.sup).append(atom)
            host.x1 = max(host.x1, atom.x1)
            continue
        out.append(atom)
    return under_bars(out)


def glyph_band(g):
    """The height a glyph takes on its line, from its origin: its box may be loose or tight."""
    return g.oy - 0.7 * g.size, g.oy + 0.25 * g.size


def slanted_fractions(glyphs):
    """[(slash, signs)] of the fractions Word slants, "1⁄2": their head stands above the line of the slash, their foot below.

    The slash is a copy that starts where the head does: the fraction is measured on it, as one sign. A head that holds
    an operation is left out: "k-1/k" would not say that k divides both."""
    fractions = []
    for slash in (g for g in glyphs if g.c == "⁄"):
        near = [g for g in glyphs if abs(g.size - slash.size) < 0.5 and abs(g.oy - slash.oy) < 0.6 * g.size]
        head = [g for g in near if g.oy < slash.oy and slash.x0 - 0.2 * g.size < g.x1 < slash.x1]
        for g in head:  # it grows on the way: "10⁄3"
            head += [h for h in near if h not in head and abs(h.oy - g.oy) < 0.1 * g.size and abs(g.x0 - h.x1) < 0.2 * g.size]
        foot = [g for g in near if g.oy > slash.oy and slash.x0 < g.x0 < slash.x1 + 0.2 * g.size]
        if head and foot and all(g.c.isalnum() for g in head):
            whole = copy.copy(slash)
            whole.x0 = min(g.x0 for g in head)
            fractions.append((whole, [slash, *head, *foot]))
    return fractions


def scripts_of(glyphs, spaces=(), marks=None):
    """The glyphs set as scripts, {script: the glyph it is set on}: smaller than the glyph just left of
    them on their line, off its baseline and close to it, or following such a script on its baseline.

    Measured glyph by glyph rather than against a line's baseline: a caption's text is smaller than
    its formulas (9 points, then 10), and a tall bar sits below its line. A space ends a script
    set in the font of the text.

    Three more have another neighbour: an index set under a letter that leans over it, the
    exponent of a letter that already has an index, or the reverse, "S_ij^n+1", and what a script
    goes on with past its own index, "e^-DC|v_rel|".
    """
    marks = marks or {}
    body = common_size(glyphs)
    # A tall delimiter hosts no script: what follows it is on the line.
    order = sorted((g for g in glyphs if g.size <= 1.25 * body), key=lambda g: g.x1)
    ends = [g.x1 for g in order]
    underlined = [g for g in order if g.bar and r"\underline" in g.bar[4]]
    gaps = sorted((s.xc, s.oy) for s in spaces)

    def spaced(a, b):
        """Whether a space of their line stands between a and b."""
        i = bisect.bisect_left(gaps, (a.x1 - 0.5,))
        while i < len(gaps) and gaps[i][0] <= b.x0 + 0.5:
            if min(abs(gaps[i][1] - a.oy), abs(gaps[i][1] - b.oy)) < 0.5 * a.size:
                return True
            i += 1
        return False

    base = {}  # {script: the glyph it is set on}

    def host_of(g):
        """The glyph that `g` is set on, None on the line."""
        # Word slides an index under a letter that leans, "𝜎" then "𝑦": their boxes overlap. What is set under
        # "max" is further down.
        over = next((h for h in order[bisect.bisect_right(ends, g.x0 + 0.5):bisect.bisect_right(ends, g.x0 + g.size)]
                     if h.math and h.c not in BIG_OPERATORS and h.c not in MATH_PIECES and h.xc < g.x0
                     and g.size < SCRIPT_SIZE * h.size and SCRIPT_SHIFT * h.size < abs(g.oy - h.oy) < 0.5 * h.size), None)
        if over is None:
            # Past the bar under a letter, TeX sets an index lower, as near to the next line: "f̲ᵢ" (Maziere 2007, p. 31).
            over = min((h for h in underlined if -0.1 * h.size < g.x0 - h.bar[3] < 0.3 * h.size and g.size < SCRIPT_SIZE * h.size
                        and SCRIPT_SHIFT * h.size < abs(g.oy - h.oy) < 0.75 * h.size), key=lambda h: abs(g.oy - h.oy), default=None)
        if over is not None:
            return over
        top, bottom = glyph_band(g)
        left = None
        for h in order[bisect.bisect_left(ends, g.x0 - 1.2 * g.size / SCRIPT_SIZE):
                       bisect.bisect_right(ends, g.x0 + 0.5)]:
            if h is g or h.x0 >= g.x0 - 0.1:
                continue
            h_top, h_bottom = glyph_band(h)
            if min(bottom, h_bottom) - max(top, h_top) > 0 and (left is None or h.x1 > left.x1):
                left = h
        # A space ends a script, unless the script is set in a math font: MuPDF writes a space into
        # the gap a vector's arrow leaves before its index. Nor does it under one bar.
        if left is None or spaced(left, g) and not g.math and (g.bar is None or g.bar != left.bar):
            return None
        if left in base:
            if (abs(left.oy - g.oy) < 0.15 * g.size and abs(left.size - g.size) < 0.5
                    and g.x0 - left.x1 < 0.4 * g.size):
                return base[left]
            # The script of a script: smaller again, off the line of the first and against it.
            if (g.c not in ".,;:" and g.size < SCRIPT_SIZE * left.size and g.x0 - left.x1 < 0.4 * left.size
                    and SCRIPT_SHIFT * left.size < abs(g.oy - left.oy) < 0.75 * left.size):
                return left
            script, host = left, base[left] if g.x0 - left.x1 < 0.4 * g.size else None
            while host is not None:
                # Past its own index, the script goes on.
                if host in base and abs(host.oy - g.oy) < 0.15 * g.size and abs(host.size - g.size) < 0.5:
                    return base[host]
                # The other script of the same letter. A comma in the font of the text is the sentence's: "J₂, the".
                if ((g.math or g.c not in ".,;:") and g.size < SCRIPT_SIZE * host.size
                        and (script is left or abs(script.size - g.size) < 0.5)
                        and SCRIPT_SHIFT * host.size < abs(g.oy - host.oy) < 0.75 * host.size):
                    return host
                script, host = host, base.get(host)
            return None
        # OpenStax sets a vector's index half an em after its arrow.
        edge = max(left.x1, marks[left].x1) if left in marks else left.x1
        if (left.c not in BIG_OPERATORS and g.size < SCRIPT_SIZE * left.size and g.x0 - edge < 0.6 * left.size
                and SCRIPT_SHIFT * left.size < abs(g.oy - left.oy) < 0.75 * left.size):
            return left
        return None

    # The signs of a slanted fraction go together, "n+1⁄2": one by one, the first is too high for a script and the last too low.
    fractions = slanted_fractions(glyphs)
    slanted = {g for _, signs in fractions for g in signs}
    alone = [(g, [g]) for g in glyphs if g not in slanted and g.c not in MATH_PIECES]
    for g, signs in sorted(alone + fractions, key=lambda unit: unit[0].x0):
        host = host_of(g)
        if host is not None:
            base.update(dict.fromkeys(signs, host))
    return base


def is_term(underlined, glyphs):
    """Whether underlined glyphs are a term of a formula: set in a math font, or one letter in italic or in bold, or the null vector, "0̲".
    A text is underlined too, its words, a figure that is a link, or the first letter of a word."""
    size = max((g.size for g in underlined), default=0)
    letters = [g for g in underlined if g.size >= SCRIPT_SIZE * size]
    if len(letters) != 1 or letters[0].math:
        return any(g.math for g in letters)
    letter = letters[0]
    return (letter.c == "0" or letter.c.isalpha() and (letter.italic or letter.bold)) and not any(
        g is not letter and g.c.isalnum() and (g.italic, g.bold) == (letter.italic, letter.bold)
        and abs(g.oy - letter.oy) < 0.1 and max(g.x0 - letter.x1, letter.x0 - g.x1) < 0.15 * size for g in glyphs)


def box_rows(blocks, rect, strokes, accents=()):
    """The rows of a layout box that holds mathematics: [(baseline, atoms)], spaces as atoms."""
    rules, steep = strokes
    glyphs, spaces = box_glyphs(blocks, rect)
    maths = any(g.math for g in glyphs)
    glyphs = hang_accents(stack_pieces(glyphs), accents)
    used = set()
    near = [r for r in rules if rect.y0 - 2 <= r[0] <= rect.y1 + 2 and r[1] >= rect.x0 - 2 and r[2] <= rect.x1 + 2]
    wide = rect + (-2, -5, 2, 5)  # a bar stands over the letters the box is drawn around, or under them
    if any(wide.y0 <= y <= wide.y1 and x0 < wide.x1 and x1 > wide.x0 for y, x0, x1 in rules):
        # A bar is no rule: that of a denominator would divide it from the numerator above both, "ε̄ₚ/ε̄_f" (Li 2022, p. 4).
        marks, own = text_ink(blocks), {g.key: g for g in glyphs}
        ink = [mark for _, mark in marks]
        over = drawn_bars(ink, strokes, wide)
        for bar, covered in over:
            near = [r for r in near if r not in bar]
            command = r"\bar" if len(covered) == 1 else r"\overline"
            for i in covered:
                if marks[i][0] in own:
                    own[marks[i][0]].bar = (bar[0][0], len(covered), *bar[0][1:], (command,))
        for bar, covered in drawn_underlines(ink, strokes, wide, over):
            under = [own[marks[i][0]] for i in covered if marks[i][0] in own]
            if not is_term(under, glyphs):
                continue
            near = [r for r in near if r not in bar]
            for g in under:
                g.bar = (None, len(covered), *bar[0][1:], (*(g.bar[4] if g.bar else ()), r"\underline"))
    if not maths and not any(g.bar for g in glyphs):
        return []
    structures = find_structures(glyphs, near, steep, used, glyphs)
    marks = find_accents(glyphs, used)
    rest = [g for g in glyphs if g not in used]
    scripts = scripts_of(rest, spaces, marks)
    bases = [g for g in rest if g not in scripts and g.c not in MATH_PIECES and g.c not in BIG_OPERATORS]
    if not bases:
        return []
    body = common_size(bases)
    # Lines are found from glyphs of the text's size: a tall delimiter's origin sits below its line.
    bases = [g for g in bases if 0.95 * body <= g.size <= 1.3 * body] or bases
    rows = []
    for y in sorted({round(g.oy, 1) for g in bases}):
        if rows and y - rows[-1][-1] < 0.3 * body:
            rows[-1].append(y)
        else:
            rows.append([y])
    baselines = [collections.Counter(round(g.oy, 1) for g in bases if row[0] <= round(g.oy, 1) <= row[-1])
                 .most_common(1)[0][0] for row in rows]
    members = collections.defaultdict(list)
    for g in rest + spaces:
        # A script goes with the letter it hangs on in the end: the exponent of an exponent is halfway to the line above,
        # an index may be nearer to a line set just lower.
        foot = g
        while foot in scripts:
            foot = scripts[foot]
        # An exponent climbs higher than an index goes down.
        deep = 1.5 if foot.size < 0.9 * body else 1
        nearest = min(baselines, key=lambda b: (foot.oy - b) * deep if foot.oy > b else b - foot.oy)
        if abs(foot.oy - nearest) <= 0.8 * body:
            members[nearest].append(g)
    framed = collections.defaultdict(list)
    for structure in structures:
        framed[min(baselines, key=lambda b: abs(structure.line - b))].append(structure)
    out = []
    for b in baselines:
        inked = [g for g in members[b] if g.c.strip()]
        main = main_size([g for g in inked if g not in scripts]) if inked else body
        atoms = row_atoms(inked, framed[b], marks, b, main, scripts)
        for g in members[b]:
            if not g.c.strip():
                inside = next((s for s in atoms if s.kind in STRUCTURES and s.x0 <= g.x0 and g.x1 <= s.x1), None)
                if inside is not None:
                    inside.spaces.append(g)
                else:
                    atoms.append(Atom("space", g))
        atoms.sort(key=lambda a: (a.x0, a.kind != "space"))
        out.append((b, atoms))
    return out


def plain_letter(c, context=None, ambiguous=None):
    """A mathematical letter or digit as its plain character, its style and whether it is italic:
    "𝑎" is an italic "a", "ℰ" a calligraphic "E". Cut-plane characters need positive context."""
    c, unknown = _cut_math(c, context)
    if unknown and ambiguous is not None:
        ambiguous.append(c)
    if (0x1D400 <= ord(c) <= 0x1D7FF or 0x2100 <= ord(c) <= 0x214F or c in "µΩ∆") and c not in MATH_SYMBOLS:
        name = unicodedata.name(c, "")
        plain = {"µ": "μ", "Ω": "Ω", "∆": "Δ"}.get(c) or unicodedata.normalize("NFKC", c)
        if len(plain) != 1:
            return c, None, False
        style = next((style for key, style in MATH_STYLES if key in name), None)
        if style in (r"\mathcal", r"\mathbb", r"\mathfrak") and not plain.isupper():
            style = None
        return plain, style, "ITALIC" in name
    return c, None, False


def is_math(atom):
    """Whether an atom is mathematics wherever it stands: set in a math font, or an italic letter
    that carries a script."""
    if atom.kind in STRUCTURES or atom.accents:
        return True
    if atom.kind != "glyph":
        return False
    g = atom.base
    return g.math or bool((atom.sub or atom.sup) and g.italic and (g.c.isalpha() or g.c in TEX_GREEK))


def word_at(atoms, i):
    """The end of the upright word that starts at `i`, or `i - 1` if none starts there."""
    j = i - 1
    while (j + 1 < len(atoms) and atoms[j + 1].kind == "glyph" and atoms[j + 1].base.letter()
           and not atoms[j + 1].base.italic and not atoms[j + 1].accents
           and (j < i or not atoms[j].sub and not atoms[j].sup)
           and (j < i or atoms[j + 1].base.bold == atoms[i].base.bold)):
        j += 1
    return j


def split_words(run):
    """The run cut at its upright words of three letters or more, which are prose: "3.0 units"."""
    parts, current, i = [], [], 0
    while i < len(run):
        j = word_at(run, i)
        if j >= i:
            word = "".join(a.base.c for a in run[i:j + 1])
            if len(word) >= 3 and word not in TEX_OPERATORS and not run[j].sub and not run[j].sup:
                if current:
                    parts.append(current)
                current, i = [], j + 1
                continue
            current += run[i:j + 1]
            i = j + 1
            continue
        current.append(run[i])
        i += 1
    if current:
        parts.append(current)
    return parts


def split_gaps(run):
    """The run cut where two terms stand wide apart, neither a relation: two formulas side by side,
    "mg – kδst = 0" then "F = –kx" 0.8 em further (Adams, p. 31), read as one "…= 0F =…"."""
    parts, current, last = [], [], None
    for atom in run:
        if atom.kind != "space":
            if (last is not None and atom.x0 - last.x1 > 0.6 * atom_size(last)
                    and last.plain() not in MATH_RELATIONS and atom.plain() not in MATH_RELATIONS):
                parts.append(current)
                current = []
            last = atom
        current.append(atom)
    return parts + [current] if current else parts


def trimmed_run(run):
    """The run without what belongs to the prose around it: spaces, punctuation at either end,
    a bracket left open, a last upright word that is no unit."""
    while True:
        while run and run[-1].kind == "space":
            run = run[:-1]
        while run and run[0].kind == "space":
            run = run[1:]
        if not run:
            return run
        first, last = run[0].plain(), run[-1].plain()
        if last is not None and last in ".,;:?!([{":
            run = run[:-1]
            continue
        if first is not None and first in ",;:.)]}":
            run = run[1:]
            continue
        # A bracket left open is the prose's: "+247° (23° below the axis)" keeps "(23°" out.
        stack, closing = [], None
        for k, atom in enumerate(run):
            if atom.plain() in ("(", "[", "{"):
                stack.append(k)
            elif atom.plain() in (")", "]", "}"):
                if stack:
                    stack.pop()
                elif closing is None:
                    closing = k
        if stack:
            run = run[:stack[-1]] if stack[-1] else run[1:]
            continue
        if closing is not None:
            run = run[closing + 1:] if closing < len(run) - 1 else run[:-1]
            continue
        # A last upright word of two letters is a unit after a number, a "/" or another unit: else prose.
        k = len(run) - 1
        while k >= 0 and run[k].kind == "glyph" and run[k].base.letter() and not run[k].base.italic and run[k].plain():
            k -= 1
        if len(run) - 1 - k >= 2:
            before = next((a for a in reversed(run[:k + 1]) if a.kind != "space"), None)
            mark = before.plain() if before is not None else None
            if mark is None or not (mark.isdigit() or mark in "/·⋅"):
                run = run[:k + 1]
                continue
        return run


def atom_kind(atoms, i):
    """"math", "neutral" (may stand in a formula), "space" or "prose"."""
    atom = atoms[i]
    if atom.kind == "space":
        return "space"
    previous = atoms[i - 1] if i else None
    if is_math(atom):
        # An italic word that ends on a note's call is prose: "_et al._³". A letter before it that
        # carries a script is a variable: "m₁v₁²" (Adams, p. 73), and one under an arrow too: "ma⃗" (p. 246).
        if (not atom.base.math if atom.kind == "glyph" else False) and r"\vec" not in atom.accents and previous is not None \
                and previous.kind == "glyph" and previous.plain() is not None and previous.base.c.isalpha() \
                and previous.x1 > atom.x0 - 0.15 * atom.size:
            return "prose"
        return "math"
    c = atom.plain()
    if c is None:
        return "prose"
    following = atoms[i + 1] if i + 1 < len(atoms) else None
    # A comma or a semicolon of the text's font, then a space, ends a formula: "$x$, $y$".
    if c in ",;" and not atom.base.math and following is not None and following.kind == "space":
        return "prose"
    if c in MATH_NEUTRAL or c in MATH_PIECES or c in TEX_GREEK:
        return "neutral"
    if (atom.base.italic or atom.base.bold) and c.isalpha():
        # A lone italic or bold letter is a variable; one inside a word is prose.
        glued = [a for a in (previous, following) if a is not None and a.kind == "glyph"
                 and a.base.c.isalpha() and not is_math(a)]
        return "prose" if glued else "neutral"
    # An upright letter set against the symbol after it is the formula's: the imaginary unit of
    # "α ± iωd" (Adams, p. 32). Against a letter before it, it ends a word: "forω²".
    if (c.isalpha() and following is not None and is_math(following)
            and following.x0 - atom.x1 < 0.15 * atom.size
            and not (previous is not None and previous.kind == "glyph" and previous.base.c.isalpha()
                     and atom.x0 - previous.x1 < 0.15 * atom.size)):
        return "neutral"
    return "prose"


def atom_size(atom):
    return atom.base.size if atom.base is not None else atom.size


def formula_runs(atoms):
    """The formulas of a row, each a list of atoms."""
    segments, current = [], []
    for i, atom in enumerate(atoms):
        kind = atom_kind(atoms, i)
        if kind == "prose":
            if current:
                segments.append(current)
            current = []
        else:
            current.append((atom, kind))
    if current:
        segments.append(current)
    out = []
    for segment in segments:
        maths = [i for i, (_, kind) in enumerate(segment) if kind == "math"]
        if not maths:
            continue
        # Glued neutrals join the formula on either side: "(x", "x)"; across a space only next to an
        # operator: "1 + x", "x + 1"; never across a wide gap, as before an equation's number.
        start, k = maths[0], maths[0] - 1
        while k >= 0:
            atom, kind = segment[k]
            if kind == "space":
                k -= 1
                continue
            edge = segment[start][0]
            gap = edge.x0 - atom.x1
            spaced = k + 1 < start or gap > 0.25 * atom_size(atom)
            if gap > atom_size(atom) or spaced and not (atom.plain() in MATH_RELATIONS
                                                         or edge.plain() in MATH_RELATIONS):
                break
            start, k = k, k - 1
        end, k = maths[-1], maths[-1] + 1
        while k < len(segment):
            atom, kind = segment[k]
            if kind == "space":
                k += 1
                continue
            edge = segment[end][0]
            gap = atom.x0 - edge.x1
            spaced = k - 1 > end or gap > 0.25 * atom_size(atom)
            if gap > atom_size(atom) or spaced and not (atom.plain() in MATH_RELATIONS
                                                         or edge.plain() in MATH_RELATIONS):
                break
            end, k = k, k + 1
        for part in (piece for word in split_words([atom for atom, _ in segment[start:end + 1]])
                     for piece in split_gaps(word)):
            part = trimmed_run(part)
            # Only what the text cannot say is rebuilt: digits, or a Greek letter alone, read as well
            # in the PDF's characters ("37°", "10 μm").
            if any(a.kind in STRUCTURES or a.accents or a.sub or a.sup
                   or a.kind == "glyph" and is_math(a) and (plain_letter(a.base.c, a.base)[0].isascii()
                                                            and plain_letter(a.base.c, a.base)[0].isalpha()
                                                            or plain_letter(a.base.c, a.base)[1] is not None)
                   for a in part):
                out.append(part)
    return out


def spaced_word(atoms, i, j):
    """The letters of atoms i to j, with a space where the glyphs leave one."""
    text = atoms[i].base.c
    for a, b in zip(atoms[i:j], atoms[i + 1:j + 1]):
        if b.base.x0 - a.base.x1 > 0.15 * a.base.size:
            text += " "
        text += b.base.c
    return text


def latex_of(atoms, nested=False):
    """The LaTeX of a run of atoms, or None if a glyph has no LaTeX this knows to be right."""
    pieces, i, last = [], 0, None
    previous = None  # "number", "unit", "operator", "other": what decides the space before a unit
    while i < len(atoms):
        atom = atoms[i]
        if atom.kind == "space":
            following = next((a for a in atoms[i + 1:] if a.kind != "space"), None)
            unit = (following is not None and following.kind == "glyph" and following.base.letter()
                    and not following.base.italic and not following.base.bold)
            # Two letters or numbers the PDF sets apart: "trace E", "det F" (z-mat), "5 2" where a
            # radical stood between them.
            apart = (last is not None and following is not None and last.kind == following.kind == "glyph"
                     and plain_letter(last.base.c, last.base)[0].isalnum()
                     and plain_letter(following.base.c, following.base)[0].isalnum())
            if previous == "number" and unit or apart or previous == "unit" and following is not None and not (
                    following.kind == "glyph" and following.base.c in MATH_RELATIONS):
                pieces.append(r"\ ")  # "0.25 m", "5.00 N · m": math mode would glue them
            i += 1
            continue
        if atom.kind == "frac":
            num, den = latex_of(atom.num, True), latex_of(atom.den, True)
            if not num or not den:
                return None
            piece, previous = rf"\frac{{{num}}}{{{den}}}", "other"
            i += 1
        elif atom.kind == "sqrt":
            inner, index = latex_of(atom.num, True), latex_of(atom.den, True) if atom.den else ""
            if not inner or index is None:
                return None
            piece, previous = rf"\sqrt[{index}]{{{inner}}}" if index else rf"\sqrt{{{inner}}}", "other"
            i += 1
        elif atom.kind == "bar":
            inner = latex_of(atom.num, True)
            if not inner or None in atom.accents:
                return None
            piece, previous = inner, "other"
            for accent in atom.accents:
                piece = rf"{accent}{{{piece}}}"
            i += 1
        else:
            g = atom.base
            c, style, italic = plain_letter(g.c, g)
            j = word_at(atoms, i) if not atom.accents else i - 1
            if j >= i:
                word = spaced_word(atoms, i, j)
                if word in TEX_OPERATORS and not g.bold:
                    piece, previous = "\\" + word, "operator"
                elif " " in word or (nested and len(word) >= 3 and not g.bold):
                    piece, previous = r"\text{%s}" % word, "unit"
                else:
                    piece, previous = (r"\mathbf{%s}" if g.bold else r"\mathrm{%s}") % word, (
                        "other" if g.bold else "unit")
                atom, i = atoms[j], j + 1
            else:
                if c in TEX_GREEK:
                    piece, previous = "\\" + TEX_GREEK[c], "other"
                elif c in MATH_RELATIONS:
                    piece, previous = MATH_RELATIONS[c], "operator"
                elif c in MATH_SYMBOLS:
                    piece = MATH_SYMBOLS[c]
                    previous = "number" if c == "." and previous == "number" else "other"
                elif c in MATH_PIECES:
                    piece, previous = MATH_PIECES[c] or "|", "other"
                elif c.isascii() and c.isdigit():
                    piece, previous = (r"\mathbf{%s}" % c if style == "bold" else c), "number"
                elif c.isascii() and c.isalpha():
                    piece, previous = c, "other"
                else:
                    return None
                if style and style != "bold" and c.isascii() and c.isalpha():
                    piece = f"{style}{{{piece}}}"
                elif (g.bold or style == "bold") and (c.isalpha() or c in TEX_GREEK):
                    piece = (r"\boldsymbol{%s}" if g.italic or italic or c in TEX_GREEK else r"\mathbf{%s}") % piece
                for accent in atom.accents:
                    piece = rf"{accent}{{{piece}}}"
                i += 1
        for part, mark in ((atom.sub, "_"), (atom.sup, "^")):
            if part:
                inner = latex_of(part, True)
                # A script that ends with an operator after something lost its end to the other
                # script: "i = 1 − 6" under "k = 1 − 2" read as "i=1" and "k=1−" (z-mat p. 162).
                # A charge, "+" alone, is one.
                ends = [a for a in part if a.kind != "space"]
                if inner is None or len(ends) > 1 and ends[-1].plain() in MATH_RELATIONS:
                    return None
                piece += f"{mark}{{{inner}}}"
                previous = "unit" if previous == "unit" else "other"
        pieces.append(piece)
        last = atom
    out = ""
    for piece in pieces:
        # A command runs into a letter after it: "\neq B", not "\neqB".
        if re.search(r"\\[A-Za-z]+$", out) and piece[:1].isalpha():
            out += " "
        out += piece
    return out.strip()


def raw_text_blocks(pdf_page):
    """The page's text blocks as pymupdf4llm extracts them, with their characters."""
    from pymupdf4llm.helpers import document_layout  # late import: it loads the layout model

    textpage = pdf_page.get_textpage(flags=document_layout.FLAGS, clip=pymupdf.INFINITE_RECT())
    return [block for block in textpage.extractRAWDICT()["blocks"] if block["type"] == 0]


def page_dict(blocks, removed=frozenset(), added=None, escape=False, unlifted=frozenset(), told=None):
    """`extractDICT` blocks made from raw ones: without the characters `removed`, with the spans
    `added` ({(block, line): [span]}) in their lines, with each "$" of the text escaped if
    `escape`, so that only a formula's dollars open one, without the superscript flag of the
    spans `unlifted` ({(block, line, span)}), and with some characters `told` otherwise ({place: text})."""
    added, told = added or {}, told or {}
    out = []
    for b, block in enumerate(blocks):
        lines = []
        for l, line in enumerate(block["lines"]):
            spans, touched, gone = [], False, []
            for s, span in enumerate(line["spans"]):
                pieces, current = [], []
                for i, char in enumerate(span["chars"]):
                    if (b, l, s, i) in removed:
                        touched = True
                        gone.append(char["origin"][1])
                        if current:
                            pieces.append(current)
                        current = []
                    else:
                        current.append((char, told.get((b, l, s, i), char["c"])))
                if current:
                    pieces.append(current)
                for piece in pieces:
                    new = {key: value for key, value in span.items() if key != "chars"}
                    new["text"] = "".join(text for _, text in piece)
                    if escape and not span["flags"] & pymupdf.TEXT_FONT_MONOSPACED:
                        new["text"] = new["text"].replace("$", r"\$")
                    if (b, l, s) in unlifted:
                        new["flags"] = span["flags"] & ~pymupdf.TEXT_FONT_SUPERSCRIPT
                    if len(piece) != len(span["chars"]):
                        new["bbox"] = (min(char["bbox"][0] for char, _ in piece), span["bbox"][1],
                                       max(char["bbox"][2] for char, _ in piece), span["bbox"][3])
                        new["origin"] = piece[0][0]["origin"]
                    spans.append(new)
            extra = added.get((b, l), [])
            if extra:
                touched = True
                spans = sorted(spans + extra, key=lambda span: span["bbox"][0])
            new_line = {key: value for key, value in line.items() if key != "spans"}
            new_line["spans"] = spans
            if touched and spans:
                inked = [span for span in spans if span["text"].strip()] or spans
                heights = [span["bbox"] for span in inked]
                # The "∼" set under a letter stays in the line of that letter: alone, it ties this line to the next one (Maziere 2009, p. 2).
                if not any(re.search(r"\w", span["text"]) or abs(span["origin"][1] - y) < 0.3 * span["size"] for span in inked for y in gone):
                    heights = [line["bbox"]]
                new_line["bbox"] = (min(span["bbox"][0] for span in spans), min(box[1] for box in heights),
                                    max(span["bbox"][2] for span in spans), max(box[3] for box in heights))
            if spans:
                lines.append(new_line)
        out.append({**{key: value for key, value in block.items() if key != "lines"}, "lines": lines})
    return out


def lifted_spans(blocks):
    """The spans MuPDF marks superscript that are text, as `lifted_runs` tells them: as large as the
    page's text and on the baseline most of their line sits on, or blank. {(block, line, span)}"""
    sizes = collections.Counter()
    for block in blocks:
        for line in block["lines"]:
            for span in line["spans"]:
                sizes[round(span["size"], 1)] += sum(1 for char in span["chars"] if not char["c"].isspace())
    if not sizes:
        return set()
    body = max(sizes, key=sizes.get)
    out = set()
    for b, block in enumerate(blocks):
        for l, line in enumerate(block["lines"]):
            # The baseline of the line's text, not of its scripts: a line of MuPDF may hold an
            # index and the full stop lifted after it, "AB" then "." (OpenStax p. 58).
            spans = [span for span in line["spans"] if span["size"] >= LIFT_SIZE * body] or line["spans"]
            bases = collections.Counter()
            for span in spans:
                bases[round(span["origin"][1])] += sum(1 for char in span["chars"] if not char["c"].isspace())
            base = max(bases, key=bases.get) if bases else None
            for s, span in enumerate(line["spans"]):
                if span["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT and (
                        not "".join(char["c"] for char in span["chars"]).strip()
                        or span["size"] >= LIFT_SIZE * body and round(span["origin"][1]) == base):
                    out.add((b, l, s))
    return out


def render_box(blocks, box, level):
    """A box's text as pymupdf4llm writes it, from the given blocks."""
    from pymupdf4llm.helpers import document_layout
    from pymupdf4llm.helpers.get_text_lines import get_raw_lines

    lines = [{"bbox": line[0], "spans": line[1]} for line in get_raw_lines(
        textpage=None, blocks=blocks, clip=pymupdf.Rect(box["bbox"]), ignore_invisible=False)]
    if box["class"] == "list-item":
        return document_layout.list_item_to_md(lines, level)
    if box["class"] == "footnote":
        return document_layout.footnote_to_md(lines)
    return document_layout.text_to_md(lines)


def glued_marks(atoms, run):
    """The brackets and punctuation set against the run on either side, without a space: "(", ")," .

    The renderer puts a space between two spans: they go into the formula's span, as the PDF
    sets them, "$x$, $y$" rather than "$x$ , $y$".
    """
    index = {id(atom): k for k, atom in enumerate(atoms)}
    before, after = [], []
    k = index[id(run[0])] - 1
    while k >= 0 and atoms[k].plain() in ("(", "[") and atoms[k + 1].x0 - atoms[k].x1 < 0.15 * atom_size(atoms[k]):
        before.insert(0, atoms[k])
        k -= 1
    k = index[id(run[-1])] + 1
    while (k < len(atoms) and atoms[k].plain() is not None and atoms[k].plain() in ".,;:!?)]"
           and atoms[k].x0 - atoms[k - 1].x1 < 0.15 * atom_size(atoms[k])):
        after.append(atoms[k])
        k += 1
    return before, after


def anchor_of(run, atoms, baseline):
    """The glyph whose line the formula's span goes into, and takes the height of: one set on the
    row's baseline at the row's size, in the line of MuPDF that holds most of the row, the run's
    own first, the nearest to it.

    The renderer gives a span the height of its line: a tall bar's line reaches below the row
    (its origin sits there), a numerator's is above it, even with a minus sign of the row in it
    (z-mat p. 191), and the formula would come after the next line, or on one of its own.
    """
    size = common_size([atom.base for atom in atoms if atom.kind == "glyph"])

    def on_row(atom):
        return (atom.kind == "glyph" and abs(atom.base.oy - baseline) < 0.1 * size
                and atom.base.size < 1.25 * size and atom.base.c not in MATH_PIECES)

    row = [atom.base for atom in atoms if on_row(atom)]
    if not row:
        return min((g for atom in run for g in atom.glyphs()), key=lambda g: abs(g.oy - baseline))
    lines = collections.Counter(g.key[:2] for g in row)
    own = {id(atom.base) for atom in run if on_row(atom)}

    def distance(g):
        return 0 if id(g) in own else min(abs(g.x1 - run[0].x0), abs(g.x0 - run[-1].x1))

    # `max` keeps the first of equals: the run's leftmost glyph in that line.
    return max(row, key=lambda g: (lines[g.key[:2]], id(g) in own, -distance(g)))


def formula_span(run, latex, blocks, first, before=(), after=()):
    """A plain span that holds the formula, and the marks glued to it, in the line of the glyph `first`."""
    glyphs = [g for atom in run for g in atom.glyphs()]
    b, l, s, _ = first.key
    span = blocks[b]["lines"][l]["spans"][s]
    new = {key: value for key, value in span.items() if key != "chars"}
    marks = [atom.base for atom in (*before, *after)]
    left, right = min(g.x0 for g in glyphs + marks), max(g.x1 for g in glyphs + marks)
    text = "".join(atom.base.c for atom in before) + f"${latex}$" + "".join(atom.base.c for atom in after)
    # No superscript, italic, monospace or bold flag, nor a struck or underlined character: a style
    # would wrap the dollars in its marks.
    new.update(text=text, flags=span["flags"] & ~(pymupdf.TEXT_FONT_SUPERSCRIPT | pymupdf.TEXT_FONT_ITALIC
                                                  | pymupdf.TEXT_FONT_MONOSPACED | pymupdf.TEXT_FONT_BOLD),
               char_flags=0, bbox=(left, span["bbox"][1], right, span["bbox"][3]), origin=(left, first.oy))
    return (b, l), new


def run_keys(run, before=(), after=()):
    """The keys of the characters a formula takes out of the text: its atoms', the spaces between
    them, the marks glued to it."""
    return {g.key for atom in (*before, *run, *after)
            for g in ([atom.base] if atom.kind == "space" else atom.glyphs() + atom.spaces)}


def whole_runs(runs, glyphs):
    """The runs of `inline_formulas` that take all that is theirs out of the box's `glyphs`.

    A glyph left in the text inside a formula's box was not understood: MathTime's radical sign,
    on a line of MuPDF's own, made "ωd = √(ωn² − α²)" "ωd = ωn² − α²" (Adams, p. 33). A formula
    that ends against a digit left in the text cuts a number: "+ 9" before "0°" (same page).
    And what another formula took out of a fraction is missing there: "mg/sin(arctan(½ tan θ))" came
    out without its "½" (University Physics, p. 957). Such a formula stays text, as the PDF gives it.
    """
    keys = [run_keys(run, before, after) for run, _, _, before, after in runs]
    taken = set().union(*keys)
    left = [g for g in glyphs if g.key not in taken]
    kept = []
    for entry, own in zip(runs, keys):
        mine = [g for g in glyphs if g.key in own]
        if mine:
            x0, y0 = min(g.x0 for g in mine), min(g.y0 for g in mine)
            x1, y1 = max(g.x1 for g in mine), max(g.y1 for g in mine)
            if any(x0 < g.xc < x1 and y0 < (g.y0 + g.y1) / 2 < y1 for g in left):
                continue
        run, before, after = entry[0], entry[3], entry[4]
        parts = [(a.x0, a.x1, [g.oy for g in a.glyphs()]) for a in run if a.kind in STRUCTURES]
        if any(x0 < g.xc < x1 and min(feet) < g.oy < max(feet) for x0, x1, feet in parts
               for g in glyphs if g.key not in own):
            continue
        first, last = (before or run)[0], (after or run)[-1]
        if any(g.c.isdigit() and abs(g.oy - edge.base.oy) < 0.2 * edge.base.size
               and -0.5 < gap < 0.15 * edge.base.size
               for edge, side in ((first, -1), (last, 1)) if edge.kind == "glyph" and edge.base.c.isdigit()
               for g in left
               for gap in [g.x0 - edge.base.x1 if side > 0 else edge.base.x0 - g.x1]):
            continue
        kept.append(entry)
    return kept


# The classes of layout boxes a list of names may be set in: its headings, then its lines.
LIST_HEAD_CLASSES = ("text", "list-item", "section-header", "caption")
LIST_BODY_CLASSES = ("text", "list-item")
MIN_NAMES = 1  # a list of names has at least this many: its headings and their rule already tell it


def name_lists(page, boxes):
    """The lists of names facing their descriptions that a page sets as running text:
    [(boxes of the layout, rows)], a row being (rectangle of the name or None, [rectangle of each
    paragraph of the description]) and the first row the two headings.

    A keyword manual describes its variables so: a heading over each column ("VARIABLE",
    "DESCRIPTION"), a rule under the second one only, each name alone left of where that rule
    starts, its description from there on, over as many lines as it takes, its options
    ("EQ.0.0:") a little further in. The layout sees paragraphs and list items, a name in the
    box of its description or of the one before: the reading comes out "RO", then "Mass
    density", or names and descriptions in a row.

    The list is known by its drawing, not by its words: the two headings, the rule that starts
    between them, then lines that keep to the two columns. It stops at the first line that
    does not — a paragraph that fills the width, a name without a description — and at the
    first one a table, a picture or a title of the layout holds. A box of the layout is taken
    whole or the list stops before it. One name is enough, the last of a list at the top of
    its page; lines of description alone, the end of one the page before began, are no list.
    """
    words = [word for word in page.get_text("words") if word[4].strip()]
    if not words:
        return []
    regular = sorted(word[3] - word[1] for word in words)[len(words) // 2]  # the height of a word of the text
    lines, rules, found = [], None, []
    for middle, line in text_lines(words):
        # An index or an exponent stands off the line of its letter: it is of that line, the
        # widest of the two, not a line between two lines.
        if lines and middle - lines[-1][0] < 0.55 * regular:
            above = lines[-1][1]
            wider = sum(w[2] - w[0] for w in above) >= sum(w[2] - w[0] for w in line)
            lines[-1] = (lines[-1][0] if wider else middle, sorted(above + line, key=lambda w: w[0]))
        else:
            lines.append((middle, line))

    def span(line, small):
        """The vertical extent of the words of a line that are of the text, or smaller."""
        kept = [w for w in line if (w[3] - w[1] < 0.8 * regular) == small and w[3] - w[1] <= 1.5 * regular]
        return (min(w[1] for w in kept), max(w[3] for w in kept)) if kept else None

    # Set smaller, its middle is further from that of its line than it stands from it: a line
    # of small words alone is of the line it mostly lies in.
    n = 0
    while n < len(lines):
        small = span(lines[n][1], True) if not span(lines[n][1], False) else None
        best = None
        for other in (n - 1, n + 1) if small else ():
            host = span(lines[other][1], False) if 0 <= other < len(lines) else None
            cover = min(small[1], host[1]) - max(small[0], host[0]) if host else 0
            if host and cover >= 0.5 * (small[1] - small[0]) and (best is None or cover > best[0]):
                best = (cover, other)
        if best:
            lines[best[1]] = (lines[best[1]][0], sorted(lines[best[1]][1] + lines[n][1], key=lambda w: w[0]))
            del lines[n]
        else:
            n += 1

    def groups(line):
        out = [[line[0]]]
        for word in line[1:]:
            (out.append([word]) if word[0] - out[-1][-1][2] > COLUMN_GAP else out[-1].append(word))
        return out

    def held(line, classes):
        """Whether each word of a line lies in a box of these classes, and in no other box."""
        return all((kinds := {box["class"] for box in boxes if in_boxes(word, [box["bbox"]])}) and kinds <= set(classes)
                   for word in line)

    k = 0
    while k < len(lines):
        middle, line = lines[k]
        k += 1
        heads = groups(line)
        if len(heads) != 2 or len(line) > 4 or not held(line, LIST_HEAD_CLASSES):
            continue
        if rules is None:
            rules = [drawing["rect"] for drawing in page.get_drawings()
                     if drawing["rect"].height < 3 and drawing["rect"].width > 100]
        under = [rule for rule in rules if 2 <= rule.y0 - middle <= 12 and heads[0][-1][2] < rule.x0 <= heads[1][0][0] + 2
                 and rule.x1 >= heads[1][-1][2] - 2]
        if not under:
            continue
        edge = min(rule.x0 for rule in under)  # where the descriptions start
        body, opened = [], None  # [(middle, name words, description words)]; the line that last opened an entry
        for below, words_below in lines[k:]:
            name = [word for word in words_below if word[2] < edge - 2]
            text = [word for word in words_below if word[0] >= edge - 3]
            # The layout takes a name for a title now and then: a line that keeps to the two columns
            # is of the list whatever it is called, a lone word left of the descriptions is not.
            kinds = LIST_HEAD_CLASSES if text else LIST_BODY_CLASSES
            if len(name) + len(text) != len(words_below) or not held(words_below, kinds):
                break
            if name and text:
                # The description starts where the rule does, a blank away from the name.
                if text[0][0] > edge + 3 or text[0][0] - name[-1][2] < COLUMN_GAP:
                    break
                opened = below
            elif name:
                # A name over two lines ("C, Si," then "GAMMA0"); any other lone word left of
                # the descriptions is a title or a new paragraph.
                if opened is None or below - opened > 1.5 * regular or body[-1][0] != opened:
                    break
            body.append((below, name, text))
        while body:
            listed = [word for _, name, text in body for word in name + text] + line
            members = [box for box in boxes if box["class"] in LIST_HEAD_CLASSES
                       and any(in_boxes(word, [box["bbox"]]) for word in listed)]
            keys = {word[:4] for word in listed}
            stray = [box for box in members if any(in_boxes(word, [box["bbox"]]) and word[:4] not in keys for word in words)]
            if not stray:
                break
            if any(in_boxes(word, [box["bbox"]]) for box in stray for word in line):
                body = []
                break
            # The list stops before the first line a box holds with other text.
            body = body[:next(n for n, (_, name, text) in enumerate(body)
                              if any(in_boxes(word, [box["bbox"]]) for box in stray for word in name + text))]
        # A name whose second line is cut off from its first is no name any more.
        while body and body[-1][1] and not body[-1][2] and (len(body) < 2 or not body[-2][2]):
            body.pop()
        if not body:
            continue
        step = min((below[0] - above[0] for above, below in zip(body, body[1:])), default=0)  # the line spacing
        right = max(word[2] for _, _, text in body for word in text)  # where a full line ends

        def goes_on(above, below, gap):
            """Whether a line of description goes on with the next: it is no further down than a
            line, it ends on a hyphen or the first word of the next would not have fitted on it,
            and the next does not start further left (an option after the end of another)."""
            return (gap <= 1.2 * step and below[0][0] >= above[0][0] - 3 and (
                above[-1][4].endswith("-") or above[-1][2] + 0.25 * regular + below[0][2] - below[0][0] >= right - 1))

        # [lines of the name, lines of the description], a line being (ordinate, words); whether the last line carried a name
        entries, naming = [], False
        for n, (at, name, text) in enumerate(body):
            # A name over two lines faces a description over two lines: the second pair goes on
            # with the first, where two entries of one line each do not.
            pair = bool(name and text and naming and body[n - 1][2] and body[n - 1][1][-1][4].endswith(("-", ",")))
            if pair and goes_on(body[n - 1][2], text, at - body[n - 1][0]):
                entries[-1][0].append((at, name))
                entries[-1][1].append((at, text))
            elif name and text:
                entries.append([[(at, name)], [(at, text)]])
            elif name:
                entries[-1][0].append((at, name))
            elif entries:
                entries[-1][1].append((at, text))
            else:
                entries.append([[], [(at, text)]])  # the end of a description the page before began
            naming = bool(name)
        if sum(bool(name) for name, _ in entries) < MIN_NAMES:
            continue

        def rect(rows):
            """The zone of some lines, as the renderer needs it: it keeps a span more than half
            inside. A colon after a symbol is a span with its space, wider than the word; a word
            in a math font is as tall as three lines, and its box would bring in those next to
            it: the zone is as high as the text, about the ordinate of each line."""
            return pymupdf.Rect(min(w[0] for _, line in rows for w in line) - 1, rows[0][0] - regular / 2 - 2,
                                max(w[2] for _, line in rows for w in line) + 5, rows[-1][0] + regular / 2 + 2)

        rows = [(rect([(middle, heads[0])]), [rect([(middle, heads[1])])])]
        for name, texts in entries:
            pieces = [[texts[0]]]
            for above, below in zip(texts, texts[1:]):
                if not goes_on(above[1], below[1], below[0] - above[0]):
                    pieces.append([])  # a new paragraph
                pieces[-1].append(below)
            rows.append((rect(name) if name else None, [rect(piece) for piece in pieces]))
        found.append((members, rows))
        k += len(body)
    return found


def set_name_lists(pdf_page, chunk):
    """The page text where each list of names (`name_lists`) is written cell by cell, and its boxes.

    The boxes of the layout the list is set in give way to one box of text for each name and for
    each paragraph of a description, written as pymupdf4llm writes a box, from the same
    characters: `inline_formulas` then finds its formulas there as in any paragraph, the size of
    the text read in the whole column (`around`), and `write_name_lists` makes the table of them.
    Kept only if these cells lose no word of the PDF that the boxes they replace gave.
    """
    text, boxes = chunk["text"], [dict(box) for box in chunk["page_boxes"]]
    lists = name_lists(pdf_page, boxes)
    if not lists:
        return text, boxes
    blocks = page_dict(raw_text_blocks(pdf_page))
    index = max(box["index"] for box in boxes) + 1
    for number, (members, rows) in sorted(enumerate(lists), key=lambda item: -min(box["pos"][0] for box in item[1][0])):
        start, end = min(box["pos"][0] for box in members), max(box["pos"][1] for box in members)
        ids = {box["index"] for box in members}
        # The reading wrote these boxes one after the other, and no other between them.
        if any(box["index"] not in ids and start <= box["pos"][0] < end and box["pos"][1] > box["pos"][0] for box in boxes):
            continue
        # The columns under the headings: with them, the rule would be the bar of a fraction,
        # "DESCRIPTION" over the first line.
        cells, columns = [], {"name": pymupdf.Rect(), "text": pymupdf.Rect()}
        for name, pieces in rows[1:]:
            columns["name"] |= name if name else pymupdf.Rect()
            for piece in pieces:
                columns["text"] |= piece
        for row, (name, pieces) in enumerate(rows):
            for kind, rect in ([("name", name)] if name else []) + [("text", piece) for piece in pieces]:
                cell = {"index": index + len(cells), "class": "text", "bbox": tuple(rect), "list": (number, row, kind),
                        "around": tuple(columns[kind] if row else rect)}
                cells.append((cell, render_box(blocks, cell, 1)))
        if any(not written.strip() for _, written in cells):
            continue
        new, zones = "".join(written for _, written in cells), [tuple(box["bbox"]) for box in members]
        expected = pdf_words(pdf_page, lambda x, y: in_boxes((x, y, x, y), zones), zones)
        lost = [sorted((expected - collections.Counter(all_words(written))).elements()) for written in (text[start:end], new)]
        if collections.Counter(lost[1]) - collections.Counter(lost[0]):  # a word the boxes gave and the cells do not
            continue
        index += len(cells)
        at = start
        for cell, written in cells:
            cell["pos"] = (at, at + len(written))
            at += len(written)
        text = text[:start] + new + text[end:]
        for box in boxes:
            if box["index"] not in ids and box["pos"][0] >= end:
                box["pos"] = (box["pos"][0] + len(new) - (end - start), box["pos"][1] + len(new) - (end - start))
        boxes = [box for box in boxes if box["index"] not in ids] + [cell for cell, _ in cells]
    return text, boxes


def list_cell(written):
    """What a box of text holds, as a cell of a table: on one line, its bars no column boundary."""
    written = written.strip()
    if written.startswith("```"):  # a name all in a monospaced font comes out as a listing
        written = "`" + " ".join(written.strip("`").split()) + "`"
    written = " ".join(re.sub(r"^> ?", "", written, flags=re.M).split())
    out, last = [], 0
    for match in INLINE_FORMULA_RE.finditer(written):
        # In a formula, "\|" is the bar of a norm: an absolute value is written "\vert".
        formula = match[0].replace(r"\|", r"\Vert ").replace("|", r"\vert ")
        formula = re.sub(r"\\([Vv])ert (?![A-Za-z])", r"\\\1ert", formula)
        out += [written[last:match.start()].replace("|", r"\|"), formula]
        last = match.end()
    return "".join(out) + written[last:].replace("|", r"\|")


def write_name_lists(text, boxes):
    """The page text where the cells `set_name_lists` wrote are the tables they make, and its boxes.

    One row for each name, the paragraphs of its description parted by "<br>": its options stay
    one to a line.
    """
    cells = sorted((box for box in boxes if "list" in box), key=lambda box: box["pos"][0])
    for number in sorted({box["list"][0] for box in cells}, key=lambda n: -min(b["pos"][0] for b in cells if b["list"][0] == n)):
        mine = [box for box in cells if box["list"][0] == number]
        start, end = mine[0]["pos"][0], mine[-1]["pos"][1]
        rows = []
        for row in sorted({box["list"][1] for box in mine}):
            name = [list_cell(text[slice(*box["pos"])]) for box in mine if box["list"][1:] == (row, "name")]
            described = [list_cell(text[slice(*box["pos"])]) for box in mine if box["list"][1:] == (row, "text")]
            rows.append("|" + " ".join(name) + "|" + "<br>".join(described) + "|")
        new = "\n".join([rows[0], "|---|---|", *rows[1:]]) + "\n\n"
        text = text[:start] + new + text[end:]
        ids = {box["index"] for box in mine}
        for box in boxes:
            if box["index"] not in ids and box["pos"][0] >= end:
                box["pos"] = (box["pos"][0] + len(new) - (end - start), box["pos"][1] + len(new) - (end - start))
        zone = pymupdf.Rect()
        for box in mine:
            zone |= pymupdf.Rect(box["bbox"])
        # A class of its own: it is neither a paragraph to join to the next nor a table to mend or to read again.
        boxes = [box for box in boxes if box["index"] not in ids] + [
            {"index": mine[0]["index"], "class": "name-list", "bbox": tuple(zone), "pos": (start, start + len(new))}]
    return text, boxes


def inline_formulas(pdf_page, chunk):
    """The page text where each formula set inside a paragraph is LaTeX between dollars.

    The boxes of running text that hold a math font are read again glyph by glyph, and rendered
    again by pymupdf4llm's functions from the same characters, those of each formula written
    whole in LaTeX replaced by a span of it; a formula that is not stays text, each accent after
    its letter (`accented_text`). The renderer must first give back, from the untouched characters,
    exactly what pymupdf4llm wrote: a box it would write otherwise is left as it is. Returns the
    text, the boxes, with their positions in the text moved to match, and the characters the
    formulas took (`char_key`).
    """
    text, boxes = chunk["text"], [dict(box) for box in chunk["page_boxes"]]
    candidates = [box for box in boxes if box["class"] in INLINE_CLASSES]
    if not candidates:
        return text, boxes, frozenset()
    blocks = raw_text_blocks(pdf_page)
    accents = drawn_accents(pdf_page, blocks)
    if not accents and not any(MATH_FONT_RE.search(span["font"]) for block in blocks for line in block["lines"]
                               for span in line["spans"]):
        return text, boxes, frozenset()
    taken = set()
    strokes, lifted = math_strokes(pdf_page), lifted_spans(blocks)
    for box in sorted(candidates, key=lambda box: box["pos"][0], reverse=True):
        runs = []
        glyphs, spaces = box_glyphs(blocks, pymupdf.Rect(box["bbox"]))
        # A cell of a list (`set_name_lists`) may be one line, all of it a formula: the size of
        # the text, which tells an index from a letter, is read in the column it is cut from.
        own = {g.key for g in glyphs + spaces} if "around" in box else None
        for baseline, atoms in box_rows(blocks, pymupdf.Rect(box.get("around", box["bbox"])), strokes, accents):
            for run in formula_runs(atoms):
                latex = latex_of(run)
                marks = glued_marks(atoms, run) if latex else ()
                if latex and (own is None or run_keys(run, *marks) <= own):
                    runs.append((run, latex, anchor_of(run, atoms, baseline), *marks))
        told = accented_text(blocks, accents, {g.key for g in glyphs})
        runs = whole_runs(runs, [g for g in glyphs if told.get(g.key) != ""])
        if not runs and not told:
            continue
        start, end = box["pos"]
        old = text[start:end]
        level = (len(old) - len(old.lstrip(" "))) // 3 + 1
        if render_box(page_dict(blocks), box, level) != old:
            continue
        removed, added = set(), {}
        for run, latex, first, before, after in runs:
            removed.update(run_keys(run, before, after))
            where, span = formula_span(run, latex, blocks, first, before, after)
            added.setdefault(where, []).append(span)
        # Text MuPDF marked superscript after an index set lower is text again here: `unlift`
        # would no longer find it whole, a formula now cutting it.
        new = render_box(page_dict(blocks, removed, added, bool(runs), lifted, told), box, level)
        # The renderer joins two spans side by side with the same flags: two formulas so joined,
        # "$a$$b$", would open a displayed one.
        texts = [span["text"] for spans in added.values() for span in spans]
        for left, right in itertools.product(texts, texts):
            if left.endswith("$") and right.startswith("$") and left + right in new:
                new = new.replace(left + right, f"{left} {right}")
        text = text[:start] + new + text[end:]
        taken.update(char_key(blocks[b]["lines"][l]["spans"][s]["chars"][i]) for b, l, s, i in removed)
        for other in boxes:
            if other["pos"][0] >= end:
                other["pos"] = (other["pos"][0] + len(new) - len(old), other["pos"][1] + len(new) - len(old))
        box["pos"] = (start, start + len(new))
    return text, boxes, frozenset(taken)


def cut_ranges(words):
    """The numbers a line break parts at their hyphen, as (start, end) pairs: "451-" ends a line, "465" starts the next.

    The direct reading takes that hyphen for the cut of a word and drops it: pages "451-465" came
    out "451465", a standard "8110-1" came out "81101" (seen on 22/12/2026 in a manual of 2 200
    pages), and the word check, which joined the two the same way, saw nothing.
    """
    cuts, before = [], None
    for x0, y0, x1, y1, word, block, line, *_ in words:
        if before and before[1] != (block, line) and wraps(before[0], (x0, y0, x1, y1)):
            start, end = re.search(r"(\d+)-$", before[2]), re.match(r"\d+", word)
            if start and end:
                cuts.append((start.group(1), end.group()))
        before = (x0, y0, x1, y1), (block, line), word
    return cuts


def restore_ranges(text, pdf_page):
    """Puts back the hyphen the direct reading dropped between two numbers a line break parts.

    Only where the text holds the run-together number as often as the page cuts it, and the page
    prints it nowhere as one number: otherwise nothing says which is which, the text stays as it
    is, and the word check names the two numbers as missing.
    """
    words = pdf_page.get_text("words")
    printed = " ".join(word[4] for word in words)
    for (start, end), times in collections.Counter(cut_ranges(words)).items():
        # "\x00": the number of a formula set aside by `mended` is not a number of the text.
        glued = re.compile(rf"(?<![\d\x00]){start}(?={end}(?![\d\x00]))")
        if len(glued.findall(text)) == times and not glued.search(printed):
            text = glued.sub(f"{start}-", text)
    return text


def barred_letters(pdf_page, text, boxes, taken):
    """The letters a page's text strikes where the PDF draws a bar over them, and how many bars this text lacks otherwise.

    Those of `taken`, the characters of the formulas of `inline_formulas`, have theirs. What is left is in a table, a
    title, a formula that found no place. A letter the text strikes more often than the PDF bars it stays struck.
    """
    strokes = math_strokes(pdf_page)
    zones = [box["bbox"] for box in boxes if box["class"] == "table" or box["class"] in TEXT_CLASSES]
    if not strokes[0] or not zones:
        return frozenset(), 0
    blocks = raw_text_blocks(pdf_page)
    marks = text_ink(blocks)
    drawn = collections.Counter()
    for _, covered in drawn_bars([mark for _, mark in marks], strokes, tuple(pdf_page.rect)):
        size = max(marks[i][1][3] for i in covered)
        letters = [marks[i] for i in covered if marks[i][1][3] >= SCRIPT_SIZE * size]
        (b, l, s, i), (_, box, _, _) = letters[0]
        if in_boxes(box, zones) and char_key(blocks[b]["lines"][l]["spans"][s]["chars"][i]) not in taken:
            drawn["".join(char for _, (char, *_) in letters)] += 1
    struck = collections.Counter(a or b for a, b in STRUCK_LETTER_RE.findall(PICTURE_TEXT_RE.sub("", text)))
    barred = frozenset(letter for letter, count in struck.items() if count <= drawn[letter])
    return barred, drawn.total() - sum(struck[letter] for letter in barred)


def mended(text, glued, rules, lifted=None, pdf_page=None, barred=frozenset()):
    """The repairs of a page's direct reading, the same for its text and for the tables set apart from it.

    `read_tables` finds a table in the page's text by its exact text: kept without a repair the
    text had (a struck root, words a justification glued, a drawn underscore), it was found no
    more, and its formulas were not reread. The repairs are for the text's words: the formulas of
    `inline_formulas` are set aside while they run, and the links of the images, which hold the name of the PDF:
    "grain", cut in two on a scan, was cut there too, and the image was found no more (Gayda 2002).
    """
    aside = []

    def set_aside(match):
        aside.append(match.group())
        return f"\x00{len(aside) - 1}\x00"

    text = re.sub(f" ?{RADICAL_PIECE}+", "", text)
    text = unlift(re.sub(f"{RAW_IMAGE_RE.pattern}|{INLINE_FORMULA_RE.pattern}", set_aside, text, flags=re.I), lifted)
    text = re.sub("([\u0304\u0305])\\1+", r"\1", text)  # a bar in pieces
    # The stroke of "≠" goes to the letter before it, "ω̸ =0" (Adams, p. 56), which reads as the contrary.
    text = re.sub(f"{NOT_SIGN}([ _*]*)=", r"\1≠", re.sub(f"=([ _*]*){NOT_SIGN}", r"≠\1", text))
    text = STRUCK_LETTER_RE.sub(lambda match: letter + "\u0304" if (letter := match[1] or match[2]) in barred else match[0], text)
    repaired = repair_page_text(pdf_page, restore_ranges(text, pdf_page)) if pdf_page is not None else repair_math(text)
    text = join_code_blocks(LEADERS_RE.sub(" … ", STRUCK_ROOT_RE.sub("√", repaired)))
    text = restore_underscores(respace(text, glued), rules)
    return re.sub("\x00(\\d+)\x00", lambda match: aside[int(match.group(1))], text)


def unreadable(text):
    """How many characters of a page's text stand for nothing, and out of how many: "\ufffd", private codes.

    The text of its pictures is left aside, since they show what it says: on two pages of the
    LS-DYNA manual, 74 and 82 % of the characters are the labels of a flow chart, whose font
    gives no Unicode, and the note is right.
    """
    shown = "".join(PICTURE_TEXT_RE.sub("", IMAGE_RE.sub("", text)).split())
    return sum(char == "\ufffd" or unicodedata.category(char) in ("Cc", "Cn", "Co") for char in shown), len(shown)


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
            text, boxes = set_name_lists(doc[number - 1], chunk)
            text, boxes, taken = inline_formulas(doc[number - 1], {**chunk, "text": text, "page_boxes": boxes})
            text, boxes = write_name_lists(text, boxes)
            fenced = []
            text, boxes = fence_code(doc[number - 1], {**chunk, "text": text, "page_boxes": boxes}, fenced)
            text, boxes = join_paragraphs(doc[number - 1], text, boxes)
            rewritten = []
            text, tables = separate_tables(doc[number - 1], {**chunk, "text": text, "page_boxes": boxes}, rewritten)
            # A picture written again as tables, or as code, is text like any other: its words are counted.
            seen = [{**box, "class": "table"} if box["index"] in rewritten
                    else {**box, "class": "text"} if box["index"] in fenced else box for box in chunk["page_boxes"]]
            glued, rules = glued_words(doc[number - 1], taken), drawn_underscores(doc[number - 1])
            lifted = lifted_runs(doc[number - 1])
            barred, unbarred = barred_letters(doc[number - 1], text, seen, taken)
            page = Page(number, relink_images(mended(text, glued, rules, lifted, doc[number - 1], barred), slug, sources))
            page.expected = source_words(doc[number - 1], seen, taken)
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
                evidence = table_math_evidence(doc[number - 1], raw, bbox)
                if evidence is True:
                    page.table_boxes[key] = (zone, relink_images(
                        mended(raw, glued, rules, lifted, doc[number - 1], barred), slug, sources).strip(),
                                             box_words(doc[number - 1], bbox))
                elif evidence is None:
                    page.notes.append("table with ambiguous Hangul/math characters kept as PDF text; "
                                      "not sent for formula reading without positive math context")
            margins = any(box["class"] in {"page-header", "page-footer"} for box in chunk["page_boxes"])
            # A page left without a word has been emptied by the layout, unless it shows what nothing can read.
            emptied = not all_words(page.text) and not unreadable(page.text)[0]
            if repeated is None and (margins or emptied):
                repeated = repeated_lines(doc)
            if emptied:
                rescue_text(page, doc[number - 1], chunk["page_boxes"], repeated)
            elif margins:
                above, below = margin_text(doc[number - 1], chunk["page_boxes"], repeated, page.text, titles, page)
                if above or below:
                    page.text = "\n\n".join(part for part in (above, page.text.strip(), below) if part)
                    page.expected += collections.Counter(all_words(f"{above} {below}"))
            report_ambiguity(page, doc[number - 1])
            page.structure = drawn_structure(doc[number - 1], seen, tables) + ["bars"] * unbarred
            lost, shown = unreadable(page.text)
            if lost >= MIN_CHARS and lost > shown / 2:
                # Its fonts give no Unicode, and `mend_fonts` does not know them: only a model can read it.
                # Such pages were unreadable at 89 % or more (Boyce), those of twelve other PDFs at 2 % or less.
                page = Page(number, f"*Page {number}: its fonts give no readable text, not converted.*",
                            reader=UNREAD, reason="page without readable text")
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
    words = [w for w in pdf_page.get_text("words", flags=NOTE_FLAGS) if in_boxes(w, [bbox])]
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
            parts.append(("text", repair_page_text(pdf_page, " ".join(w[4] for w in members))))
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
    page_words = pdf_page.get_text("words", flags=NOTE_FLAGS)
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
        parts.append(("given", repair_page_text(pdf_page, " ".join(w[4] for w in line))))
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
        # A formula of `inline_formulas` holds the line's letters, its commands none of them.
        return unicodedata.normalize("NFKC", re.sub(r"<[^>]+>|\\[A-Za-z]+", "", text))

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


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses to follow a redirect: the HTTPError of its 3xx reaches the caller instead.

    urllib follows a 302 to another host with every header of the request, the key's
    "Authorization" included: a service that redirects would hand the key to that host.
    """

    def redirect_request(self, *args):
        return None


API_OPENER = urllib.request.build_opener(NoRedirect)


def post_api(address, key, body, optional=(), timeout=600):
    """Posts `body` to a service and returns its answer. Asks again when the service is busy, and
    without the `optional` fields a model refuses."""
    optional = list(optional)
    # Without a "User-Agent" of its own, urllib's is refused (403) by some services.
    headers = {"Content-Type": "application/json", "User-Agent": f"pdf2md/{__version__}"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    attempt = 0
    while True:
        attempt += 1
        request = urllib.request.Request(address, json.dumps(body).encode(), headers)
        try:
            with API_OPENER.open(request, timeout=timeout) as response:
                reply = json.load(response)
            break
        except urllib.error.HTTPError as error:
            detail = api_error(error)
            if 300 <= error.code < 400:
                # Said without its query, which may carry a token of the service's, since the
                # message goes into the report. A wrong address holds for every page: the reading stops.
                target = urllib.parse.urlsplit(without_credentials(error.headers.get("Location") or ""))
                target = urllib.parse.urlunsplit(target._replace(query="", fragment="")) or "nowhere"
                raise PermissionError(f"HTTP {error.code}: the service redirects to {target}; "
                                      "the key is not sent there, give the address it answers at") from error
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
    if isinstance(reply, dict) and reply.get("error"):  # some services announce the failure in a 200 response
        raise RuntimeError(error_message(reply))
    return reply


def ask_api(url, key, model, png, timeout=600, formula=False):
    """Like `ask_ollama`, with a service that speaks OpenAI's API."""
    image = "data:image/png;base64," + base64.b64encode(png).decode()
    if model.rsplit("/", 1)[-1].startswith(OCR_MODEL):
        return ask_ocr(url, key, model, image, timeout)
    prompt = prompt_for(model, formula)
    body = {
        "model": model,
        # A model made to read a page takes the image alone, and may refuse any text with it.
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}] * bool(prompt) + [
            {"type": "image_url", "image_url": {"url": image}}]}],
        "temperature": 0,
        "max_tokens": NUM_PREDICT,
        # A reasoning model spends its answer thinking and returns an empty page (seen
        # at Scaleway with qwen3.6 and gemma-4: 8000 reasoning tokens, no text).
        "reasoning_effort": "none",
    }
    reply = post_api(url.rstrip("/") + "/chat/completions", key, body, ["reasoning_effort", "max_tokens"], timeout)
    choice = reply["choices"][0]
    return choice["message"].get("content") or "", choice.get("finish_reason") == "length"


def ask_ocr(url, key, model, image, timeout=600):
    """Like `ask_api`, with Mistral's OCR: it takes the image alone, formula, table or page, and
    returns its Markdown, formulas in LaTeX. Nothing says an answer was cut: the checks on the
    reading stand in for it."""
    body = {"model": model, "document": {"type": "image_url", "image_url": image}}
    pages = post_api(url.rstrip("/") + "/ocr", key, body, timeout=timeout).get("pages") or [{}]
    return "\n\n".join(page.get("markdown") or "" for page in pages).strip(), False


def error_message(reply):
    error = reply.get("error") if isinstance(reply, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    return " ".join(str(message or "").split())[:200]


def api_error(error):
    try:
        reply = json.loads(error.read())
    except (ValueError, OSError):
        return ""
    if error_message(reply) or not isinstance(reply, dict):
        return error_message(reply)
    # Mistral gives its reason without an "error": {"message": "Unauthorized"}, or {"detail": […]}
    # for a request it does not accept.
    detail = reply.get("message") or reply.get("detail") or ""
    return " ".join((detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)).split())[:200]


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


def cache_origin(address):
    """The address a reading is kept under: a service's name in lower case, a URL as given but for
    its scheme and host, which carry no case. Its path does: "/v1" and "/V1" may be two services."""
    parts = urllib.parse.urlsplit(address)
    if not parts.netloc:
        return address.lower()
    return urllib.parse.urlunsplit(parts._replace(scheme=parts.scheme.lower(), netloc=parts.netloc.lower()))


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
        # Written in every reading kept: a password in the address must not end up there, nor a
        # token passed in its query. The key, a digest, keeps the whole address but the password.
        self.ocr, self.folder, self.origin = ocr, pathlib.Path(folder), without_credentials(origin)
        # An address may come without its scheme ("localhost:11434?key=…"): urlsplit then sees no
        # host, and would leave the query and a "user:password@" in place.
        shown = self.origin if "://" in self.origin else self.origin.rpartition("@")[2]
        self.shown = re.split(r"[?#]", shown, maxsplit=1)[0]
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
        record = {"text": text, "truncated": truncated, "model": model, "origin": self.shown,
                  "version": __version__, "date": datetime.datetime.now().isoformat(timespec="seconds")}
        partial = path.with_name(f"{path.stem}.{os.getpid()}.tmp")
        try:
            # The readings hold the text of the documents: readable by their owner only.
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Written aside then renamed: a stop in mid-write does not leave a truncated reading.
            with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False))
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


class Ahead:
    """Asks readings before their turn, `jobs` at a time, and hands each one over when its turn comes.

    A remote service answers several requests at once, where the conversion asks them one after the
    other: 3 to 8 s a page, measured on 05/12/2026, is two hours for a manual of a thousand pages.
    Only the waiting is shared out: the pages are still worked on in order, each reading goes
    through the same checks, and the result is the one a conversion without `--jobs` gives.
    """

    def __init__(self, ocr, jobs):
        self.ocr, self.jobs = ocr, jobs
        self.asked, self.waiting, self.started = {}, queue.SimpleQueue(), False

    @staticmethod
    def key(model, png, formula=False):
        return model, hashlib.sha256(png).digest(), formula

    def work(self):
        while True:
            future, args = self.waiting.get()
            if future.cancelled():
                continue
            try:
                future.set_result(self.ocr(*args))
            except BaseException as error:  # handed over as it is, to be raised at the reading's turn
                future.set_exception(error)

    def ask(self, model, png, formula=False):
        """Has a reading asked now, for a later call to find it done or under way."""
        key = self.key(model, png, formula)
        if key in self.asked:
            return
        if not self.started:
            # Daemon threads: a conversion that stops, or is interrupted, does not wait for the
            # answers still on their way.
            for _ in range(self.jobs):
                threading.Thread(target=self.work, daemon=True).start()
            self.started = True
        self.asked[key] = future = concurrent.futures.Future()
        self.waiting.put((future, (model, png, formula) if formula else (model, png)))

    def drop(self):
        """Gives up the readings not started yet: the server no longer answers, or refuses the key."""
        for future in self.asked.values():
            future.cancel()
        self.asked.clear()

    def __call__(self, model, png, formula=False):
        future = self.asked.pop(self.key(model, png, formula), None)
        if future is None:
            # Not foreseen (a formula read again at another resolution): asked now, like any other.
            return self.ocr(model, png, formula) if formula else self.ocr(model, png)
        return future.result()


def ahead_of(ocr):
    """The `Ahead` of a reader, itself or under its cache; None for a reader that asks one reading at a time."""
    return next((reader for reader in (ocr, getattr(ocr, "ocr", None)) if isinstance(reader, Ahead)), None)


def first_readings(pdf_page, page, dpi, zones=True, tables=True):
    """The images `read_with_models` first has read on a page, as (image, kind), in its order.

    A reading that depends on another's answer is not among them: a formula read again at another
    resolution, a whole page after a formula that came back unusable.
    """
    if not (zones and page.reason in ("formulas", "tables with formulas")):
        yield pdf_page.get_pixmap(dpi=dpi).tobytes("png"), False
        return
    body = body_height(pdf_page)
    for parts in formula_pieces(page).values() if page.formula_boxes else ():
        for kind, zone in parts:
            # A line of text the layout took for a formula is the PDF's: `read_formulas` asks no model.
            if kind == "formula" and not text_line(zone_words(pdf_page, zone), body):
                yield formula_png(pdf_page, zone), True
    for zone, native, _ in (page.table_boxes if tables else {}).values():
        if page.text.count(native) == 1:
            yield formula_png(pdf_page, zone), TABLE


# Two dollars on a line with a space inside one of them: "$ \alpha_{11} $", as glm-ocr writes the
# formulas of a table. Obsidian takes neither for a delimiter, and both stay in the text.
# Read pair by pair from the left, as a formula with no space has its own two dollars.
PAIRED_DOLLARS_RE = re.compile(r"(?<![\\$])\$(?!\$)((?:[^$\\\n]|\\.)+?)\$(?!\$)")


def written_math(latex):
    """Whether what stands between two dollars is a formula, not words between two prices or
    two comment marks of a data set ("$ node set $"): a symbol, or LaTeX whose braces close
    and that holds no two words in a row but in a "\text{…}"."""
    latex = latex.strip()
    if re.fullmatch(r"[^\W\d_]\d*|\d+(?:[.,]\d+)*", latex):
        return True
    depth = 0
    for char in re.sub(r"\\.", "", latex):
        depth += (char == "{") - (char == "}")
        if depth < 0:
            return False
    bare = PROSE_GROUP_RE.sub(" ", latex)
    return bool(latex) and depth == 0 and bool(re.search(r"\\[A-Za-z]|[_^=]", latex)) and not re.search(
        r"(?<![\\A-Za-z])[A-Za-z]{2,}[ \t]+[A-Za-z]{2,}", bare)


def clean_model_output(text):
    text = re.sub(r"<\|[^|>]*\|>", "", text or "").strip()
    # mistral-small-3.2 fences a lone formula as LaTeX code: the fence would stay in the note.
    fenced = re.fullmatch(r"```(?:markdown|md|latex|tex)?[ \t]*\n(.*?)\n?```", text, re.S)
    text = (fenced.group(1) if fenced else text).strip()
    # Obsidian only renders formulas between dollars: delimited the LaTeX way, they
    # would stay raw text there (seen with nemotron-3.5-super-vl).
    text = BLOCK_MATH_RE.sub(lambda match: f"$${match.group(1).strip()}$$", text)
    text = INLINE_MATH_RE.sub(lambda match: f"${match.group(1).strip()}$", text)
    return PAIRED_DOLLARS_RE.sub(lambda match: f"${match.group(1).strip()}$" if written_math(match.group(1)) else match.group(), text)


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


# A formula of `inline_formulas`: single dollars, no space inside either one, a dollar of the text escaped.
INLINE_FORMULA_RE = re.compile(r"(?<![\\$])\$(?=[^\s$])(?:[^$\\\n]|\\.)+?(?<=[^\s\\])\$")

# What is no running text on a line: a formula, code, the target of a link, a tag, an address.
NOT_TEXT_RE = re.compile(INLINE_FORMULA_RE.pattern + r"|`[^`\n]*`|\]\([^()\s]*\)|<!--.*?-->|</?[A-Za-z][^<>\n]*>"
                         r"|\b(?:https?://|www\.)\S+")
# "[time]⁻¹": the direct reading takes the bracket for the base of the exponent, "[time $]^{-1}$".
BRACKET_FORMULA_RE = re.compile(r"(\[[^\[\]$\n]*?)[ \t]*\$\]((?:[^$\\\n]|\\.)*)\$")
INNER_UNDERSCORE_RE = re.compile(r"(?<=[^\W_])_(?=[^\W_])")
FORMULA_STAR_RE = re.compile(r"(?<!\\)\*(?=([A-Za-z])?)")


def delimited(text):
    """A page's text whose formulas a Markdown reader takes for formulas.

    Each is valid LaTeX between two dollars, and Obsidian still shows some as text (seen on
    22/12/2026, each rule checked against its rendering there):

    - a formula that closes a bracket the text opened, "[time $]^{-1}$", is none: the bracket
      goes back to the text, "[time]$^{-1}$";
    - a star of the text pairs with the star of a formula of the same paragraph, as the two
      marks of an emphasis: a formula set in a line writes it "\ast", the same sign;
    - so does an underscore inside a word, "INITIAL_STRESS", with the one of an index: in a
      paragraph or a cell that holds an index, those of the text are escaped. Elsewhere they
      stay bare: a search for "MAT_024" reads the file, not what it displays.

    Code, displayed formulas and the text of pictures are left as they are.
    """
    lines = text.split("\n")
    code = code_lines(lines)
    picture = False
    prose = []  # whether each line is running text or the row of a table
    for i, line in enumerate(lines):
        inside = picture or "<!-- Start of picture text -->" in line
        picture = inside and "<!-- End of picture text -->" not in line
        prose.append(bool(line.strip()) and i not in code and not inside and not line.lstrip().startswith(("$$", "<!--")))

    def parts(piece):
        """[(whether it is running text, the characters)] of a line or of a cell."""
        out, last = [], 0
        for match in NOT_TEXT_RE.finditer(piece):
            out += [(True, piece[last:match.start()]), (False, match.group())]
            last = match.end()
        return out + [(True, piece[last:])]

    def indexed(pieces):
        return any(not is_text and chars.startswith("$") and "_" in chars for piece in pieces for is_text, chars in parts(piece))

    def written(piece, escape):
        out = []
        for is_text, chars in parts(piece):
            if is_text and escape:
                chars = INNER_UNDERSCORE_RE.sub(r"\\_", chars)
            elif not is_text and chars.startswith("$"):
                kept = []  # a star in "\text{…}" is a star of the text
                masked = TEXT_GROUP_RE.sub(lambda match: kept.append(match.group()) or "\0", chars)
                masked = FORMULA_STAR_RE.sub(lambda match: r"\ast " if match.group(1) else r"\ast", masked)
                chars = re.sub("\0", lambda match: kept.pop(0), masked)
            out.append(chars)
        return "".join(out)

    i = 0
    while i < len(lines):
        if not prose[i]:
            i += 1
            continue
        end = i
        while end < len(lines) and prose[end]:
            end += 1
        block = [BRACKET_FORMULA_RE.sub(lambda match: match.group(1) + "]" + (f"${match.group(2)}$" if match.group(2).strip() else ""),
                                        line) for line in lines[i:end]]
        # An emphasis does not run from a cell of a table to the next, nor out of its paragraph.
        rows = [n for n, line in enumerate(block) if line.lstrip().startswith("|")]
        escape = indexed([line for n, line in enumerate(block) if n not in rows])
        for n, line in enumerate(block):
            if n in rows:
                cells = re.split(r"((?<!\\)\|)", line)
                block[n] = "".join(written(cell, indexed([cell])) for cell in cells)
            else:
                block[n] = written(line, escape)
        lines[i:end] = block
        i = end
    return "\n".join(lines)


# A block of code, from its opening mark to the one that closes it as CommonMark pairs them, or the lines of a table.
CODE_BLOCK_RE = re.compile(r"^(`{3,}|~{3,})[^`~\n]*\n(?:.*\n)*? {0,3}\1[`~]*[ \t]*$", re.M)
OPEN_BLOCK_RE = re.compile(r"^(`{3,}|~{3,})[^`~\n]*$", re.M)
TABLE_RE = re.compile(CODE_BLOCK_RE.pattern + r"|^\|.*(?:\n\|.*)+", re.M)


def displayable(text):
    """A page's text as a Markdown reader shows it whole, and what was wrong with it: keys of STRUCTURE.

    - The cells a row has beyond its header are not shown. The direct reading leaves the bars of
      the text bare, "|LAW| gives a table…" (as in LS-DYNA, Vol. II, p. 220), and they pass for the edges
      of cells: the cells beyond the last column go back in it, with their bars.
    - A table starts at the row above its rule. `mend_table` may write a head again on several
      rows, the rule under the last one (MMPDS-08, p. 534): the rule goes under the first.
    - A block of code or a formula left open takes in the pages that follow, up to the next mark,
      and turns inside out all those of the note. It is closed with its page.
    """
    found = []

    def whole(match):
        lines = match[0].split("\n")
        rule = next((i for i, line in enumerate(lines) if TABLE_RULE_RE.fullmatch(line.strip())), None)
        if match[1] or rule is None:  # code, or lines of text between bars
            return match[0]
        lines.insert(1, lines.pop(rule))
        width = len(table_cells(lines[1]))
        for i, line in enumerate(lines):
            cells = table_cells(line)
            if len(cells) > width:
                cells[width - 1:] = [r"\|".join(cells[width - 1:])]
                found.append("row")
            elif i == 0:  # a reader wants as many cells above the rule as in it
                cells += [""] * (width - len(cells))
            else:
                continue
            lines[i] = "|" + "|".join(cells) + "|"
        return "\n".join(lines)

    text = TABLE_RE.sub(whole, text)
    prose = CODE_BLOCK_RE.sub("", text)
    left = OPEN_BLOCK_RE.search(prose)
    if left or len(re.findall(r"(?<!\\)\$\$", prose)) % 2:
        text += "\n" + (left[1] if left else "$$")
        found.append("open")
    return text, found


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
    raw = " ".join(word[4] for word in pdf_page.get_text("words"))
    glued = " ".join(word[4] for word in page_words(pdf_page))
    return (collections.Counter(all_words(repair_page_text(pdf_page, raw)))
            | collections.Counter(all_words(repair_page_text(pdf_page, glued)))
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
        words = collections.Counter(all_words(repair_page_text(pdf_page, " ".join(word[4] for word in line))))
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
        # The name of the link is not a text of the page: "![img-0.jpeg](img-0.jpeg)" (Mistral OCR),
        # "![image](image_1.png)" (lightonocr).
        if text == target or text.lower() == "image":
            return ""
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
    for x0, y0, x1, y1, word, *_ in sorted(pdf_page.get_text("words", flags=NOTE_FLAGS), key=lambda w: (w[1], w[0])):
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


def printed_text(pdf_page, zone, given=()):
    """The words the PDF prints in a formula's zone, those of the `given` boxes left out: the page's text gives them."""
    return " ".join(word[4] for word in pdf_page.get_text("words")
                    if in_boxes(word, [zone]) and not in_boxes(word, given))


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
    printed = printed_text(pdf_page, zone, given)
    symbols = formula_symbols(repair_page_text(pdf_page, printed)) - read_symbols(latex)
    printed = unicodedata.normalize("NFKC", printed)  # "diﬀerential" is not "di" and "erential"
    read = re.sub(r"[^A-Za-z0-9]", "", latex).lower()
    # Read with and without its commands: \mathrm {T M A X} _ {\mathrm {U B C}} reads "TMAXUBC" too.
    spelt = read + " " + re.sub(r"[^A-Za-z0-9]", "", without_commands(latex)).lower()
    words = [word for word in dict.fromkeys(re.findall(r"[A-Za-z]{3,}", printed)) if word.lower() not in spelt]
    digits = collections.Counter(char for char in printed if char.isdigit())
    total = sum(digits.values())
    digits.subtract(char for char in read if char.isdigit())
    return words, {digit: count for digit, count in sorted(digits.items()) if count > 0}, total, dict(symbols)


# A root is a sign and a bar, and only the bar says what it covers. A model reads the sign, and may
# close the root too early: an LS-DYNA manual prints "√(3/2 s:s)", which glm-ocr wrote "√(3/2) s:s" at
# every resolution (Vol. II, p. 210, seen on 2026-12-24). The formula is another one, and no word, digit
# or symbol is lacking.
ROOT_SIGNS = "√⎷"  # the second one is the foot of a tall sign, set as a stack of pieces
# With accurate boxes, the height of a glyph is that of its ink, not of its font: a sign rises up to
# its bar. The width stays the advance, which some fonts make wider than the ink.
INK_FLAGS = NOTE_FLAGS | pymupdf.TEXT_ACCURATE_BBOXES
LATEX_TOKEN_RE = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}(?:\s*\{[lcr|\s]*\})?|\\[A-Za-z]+|\\.|\S", re.S)
ROOT_RE = re.compile(r"\\sqrt(?![A-Za-z])\s*(?:\[[^\]]*\]\s*)?")  # the index of a root, "[3]", is not under its bar
# The signs a root holds, by one name each, whether the PDF prints them or a reading writes them. Of a
# tall bracket, its top piece only.
PRINTED_SIGNS = {**MATH_SYMBOLS, **MATH_RELATIONS, "⎛": "(", "⎞": ")", "⎡": "[", "⎤": "]", "⎧": r"\{", "⎫": r"\}",
                 "°": r"\circ", "⋯": r"\ldots", "∶": ":", "–": "-", "—": "-", "\u3008": r"\langle", "\u3009": r"\rangle"}
LATEX_SIGNS = {sign: sign for sign in PRINTED_SIGNS.values()} | {
    r"\colon": ":", r"\prime": "'", r"\ast": "*", r"\dots": r"\ldots", r"\cdots": r"\ldots", r"\leq": r"\le",
    r"\geq": r"\ge", r"\lbrace": r"\{", r"\rbrace": r"\}", r"\vert": "|", r"\lvert": "|", r"\rvert": "|", r"\mid": "|",
    r"\Vert": r"\|", r"\lVert": r"\|", r"\rVert": r"\|", r"\parallel": r"\|",
    r"\ell": "l", r"\hbar": "ħ"}  # these two are letters for the PDF
# Left out of both: a stop or a comma, which a bar may run over, the sign of a root in a root, a bar
# set as glyphs, a brace under a formula, the other pieces of a tall bracket, the "_" of a name.
UNCOUNTED = frozenset(".,;√⎷\u2060⏞⏟_") | frozenset(MATH_PIECES) - frozenset(PRINTED_SIGNS)
PAIRS = {"(": ")", "[": "]", r"\{": r"\}", r"\langle": r"\rangle"}
OPENING, CLOSING = frozenset(PAIRS), frozenset(PAIRS.values())
PARTNERS = PAIRS | {closing: opening for opening, closing in PAIRS.items()}
BRACKETS = OPENING | CLOSING | {"|", r"\|"}
JOINING = frozenset(MATH_RELATIONS.values()) | {":", "/"}  # what a term goes on after
MAX_WAYS = 256  # of giving the roots of a formula their bars, each tried in some milliseconds


def text_ink(blocks):
    """The characters of the horizontal text of raw blocks, each with its place (block, line, span, character):
    [(place, (character, box of its ink, baseline, size))].

    A letter beyond the first plane without a width is the one before again, where `mend_fonts` could not mend its font.
    The bar of a radical is no character (`radical_bars`).
    """
    return [((b, l, s, i), (char["c"], char["bbox"], char["origin"][1], span["size"]))
            for b, block in enumerate(blocks) for l, line in enumerate(block.get("lines", ()))
            if abs(line["dir"][0] - 1) < 1e-3 for s, span in enumerate(line["spans"]) for i, char in enumerate(span["chars"])
            if char["c"].strip() and char["c"] != RADICAL_PIECE
            and (char["c"] < "\U00010000" or char["bbox"][2] - char["bbox"][0] > 0.01)]


def page_ink(pdf_page):
    """The characters of the page's horizontal text: (character, box of its ink, baseline, size)."""
    return [mark for _, mark in text_ink(pdf_page.get_text("rawdict", flags=INK_FLAGS)["blocks"])]


def root_bars(ink, strokes, zone):
    """The bars of the roots a zone prints, each with the foot of its sign: [(y, x0, x1, foot)]."""
    return [bar for bar, _ in drawn_roots(ink, strokes, zone)]


def drawn_roots(ink, strokes, zone):
    """The roots a zone prints: [((y, x0, x1, foot) of its bar, the places in `ink` of its sign's characters)].

    The bar starts at the top right corner of the sign. The sign is a glyph, or a stack of them when it
    is tall; its font may give it no character (MathTime). Others draw it with strokes (OpenStax), or
    its upper part only (MathType). The bar may be a row of glyphs (3B2). A sign without a bar,
    "√3", says nothing of what it covers.
    """
    left, top, right, bottom = zone
    ink = [(i, *mark) for i, mark in enumerate(ink) if in_boxes(mark[1], [zone])]
    rules = [rule for rule in strokes[0] if top - 1 <= rule[0] <= bottom + 1 and left <= rule[1] < right]
    # `mend_fonts` gives the pieces of a bar set as glyphs a character without width.
    rules += [((y0 + y1) / 2, x0, x1) for _, char, (x0, y0, x1, y1), _, _ in ink
              if char == "\u2060" and y1 - y0 < 1.2 and x1 - x0 > 1]
    # By its middle, as a character: the top of a root on the next line may touch the zone.
    steep = [(x, y, length) for x, y, length in strokes[1] if left <= x < right and top <= y + length / 2 < bottom]

    def bar_from(x, y, before=0.6, after=0.6, above=1):
        """The rule that starts near a point, with those that go on from it: a bar may be drawn in pieces."""
        starts = [rule for rule in rules if -before < rule[1] - x < after and -above < rule[0] - y < 1]
        if not starts:
            return None
        y, x0, x1 = min(starts, key=lambda rule: (round(abs(rule[1] - x)), -rule[2]))
        while further := [end for level, start, end in rules
                          if abs(level - y) < 0.3 and abs(start - x1) < 0.8 and end > x1]:
            x1 = max(further)
        return y, x0, x1

    signs = []  # [x0, y0, x1, y1, has no character, size, the places of its pieces]
    for i, char, (x0, y0, x1, y1), _, size in sorted(ink, key=lambda mark: mark[2][1]):
        unknown = char == "\ufffd"
        if unknown or char in ROOT_SIGNS:
            piece = next((sign for sign in signs if sign[4] == unknown and abs(sign[0] - x0) < 0.6
                          and abs(sign[2] - x1) < 1 and y0 <= sign[3] + 1), None)
            if piece:
                piece[3] = max(piece[3], y1)
                piece[6].append(i)
            else:
                signs.append([x0, y0, x1, y1, unknown, size, [i]])
    roots = []
    for x0, y0, x1, y1, unknown, size, pieces in signs:
        if not unknown:
            bar = bar_from(x1, y0, before=(x1 - x0) / 2, after=1, above=2.5)
        else:  # a glyph without a character is a sign only right against its bar, and as tall as one
            bar = bar_from(x1, y0) if y1 - y0 > 0.8 * size else None
        if bar:
            roots.append(((*bar, y1), pieces))
    for y, x0, x1 in rules:
        if any(abs(y - bar[0]) < 1.5 and bar[1] - 2 <= x0 and x1 <= bar[2] + 2 for bar, _ in roots):
            continue
        # The longest: a thick stroke is drawn as its outline (LS-DYNA Vol. II, p. 583).
        climb = max((length for x, level, length in steep if abs(x - x0) < 1 and abs(level - y) < 1),
                    default=None)
        if climb is not None:
            lower = [sign for sign in signs if sign[1] - 2 <= y + climb <= sign[3] + 2 and abs(sign[2] - x0) < 8]
            foot = max([y + climb] + [sign[3] for sign in lower])
            roots.append(((*bar_from(x0, y, 0.1, 0.1, 0.1), foot), [i for sign in lower for i in sign[6]]))

    def foot_of(y, x0, x1, foot):
        """The foot of a root, or the baseline of a fraction's denominator just below it (Peterson, p. 529)."""
        fractions = [r for r in rules if y + 1.5 < r[0] < foot and x0 - 2 <= r[1] and r[2] <= x1 + 2]
        return max([foot] + [baseline for _, _, box, baseline, size in ink for level, start, end in fractions
                             if start - 0.5 <= (box[0] + box[2]) / 2 <= end + 0.5
                             and level < baseline < foot + 0.5 * size])

    return [((*bar[:3], foot_of(*bar)), pieces) for bar, pieces in roots]


# The bar of a letter may be a stroke of the page: no character says it, and "ε̄" read "ε", another quantity (Elsevier's
# journals, some formulas of the LS-DYNA manuals; seen on 2026-12-28). It is as wide as what it covers, and this close to
# the top of its ink, in ems: 0.03 to 0.24 in the corpus.
BAR_GAP = 0.3
BAR_WIDTH = 6  # ems: beyond, it is a line of the layout, over a text as wide as itself
BAR_REACH = 50  # points around a zone where to look for what tells its bars: the sign of a root, a numerator, a line of text


def lost_bars(pdf_page, drawn, zone, latex, given=(), under=False):
    """How many of the bars over the letters of a formula's zone, or `under` them, its reading lacks, where the PDF draws some.

    `formula_losses` counts the symbols the PDF prints: a stroke is none of them (`drawn`: `page_ink` and `math_strokes`).
    """
    bars = drawn_bars(*drawn, zone)
    if under:
        bars = drawn_underlines(*drawn, zone, bars)
    bars = [covered for _, covered in bars if not in_boxes(drawn[0][covered[0]][1], given)]
    if not bars:
        return 0
    if under:
        return max(0, len(bars) - len(re.findall(r"\\under(?:line|bar)(?![A-Za-z])", latex)))
    printed = formula_symbols(repair_page_text(pdf_page, printed_text(pdf_page, zone, given)))["¯"]
    return max(0, len(bars) + printed - read_symbols(latex)["¯"])


def strokes_around(ink, strokes, zone):
    """The strokes of a zone, from the top, those that draw a thick one together, its outline: [[(y, x0, x1)]]; the strokes around them, and
    the characters around them: (place in `ink`, character, box, middle, baseline, size)."""
    left, top, right, bottom = zone
    own = [rule for rule in strokes[0] if top <= rule[0] <= bottom and left <= (rule[1] + rule[2]) / 2 <= right]
    if not own:
        return [], [], []
    zone = left - BAR_REACH, top - BAR_REACH, right + BAR_REACH, bottom + BAR_REACH
    rules = [rule for rule in strokes[0] if zone[1] <= rule[0] <= zone[3] and rule[1] < zone[2] and rule[2] > zone[0]]
    marks = [(i, char, box, (box[0] + box[2]) / 2, baseline, size) for i, (char, box, baseline, size) in enumerate(ink)
             if in_boxes(box, [zone]) and char not in MATH_COMBINING and char not in MATH_PIECES]
    bars = []
    for rule in sorted(own):
        lately = itertools.takewhile(lambda bar: rule[0] - bar[0][0] < 3, reversed(bars))
        outline = next((bar for bar in lately if rule[0] - bar[-1][0] < 1.3
                        and abs(rule[1] - bar[-1][1]) < 1 and abs(rule[2] - bar[-1][2]) < 1), None)
        if outline:
            outline.append(rule)
        else:
            bars.append([rule])
    return bars, rules, marks


def may_have_bar(bar, covered, size, slack):
    """Whether a stroke is as wide as the characters along it, `slack` more or less at either end, in ems, and they are letters of a
    formula: no word, no row of signs, nor a text with a line of the layout along it."""
    (_, x0, x1), *_ = bar
    letters = "".join(mark[1] if mark[5] >= SCRIPT_SIZE * size else " " for mark in sorted(covered, key=lambda mark: mark[3]))
    return (abs(min(mark[2][0] for mark in covered) - x0) <= slack * size and abs(max(mark[2][2] for mark in covered) - x1) <= slack * size
            and x1 - x0 <= BAR_WIDTH * size and not re.search("[A-Za-z]{4}", letters) and bool(re.search(r"[^\W_]|[⊗\ufffd]", letters)))


def runs_past(mark, marks, others, stroke, size):
    """Whether a character over a stroke, or under it, is in a line of text, which runs on past it. The parts of the fractions beside,
    over and under the `others` at its height, are no such line."""
    (_, _, (a, _, b, _), _, level, high), (height, x0, x1) = mark, stroke
    line = [other[2] for other in marks if abs(other[4] - level) < 0.1
            and not any(abs(y - height) < 0.3 * size and start - 0.5 <= other[3] <= end + 0.5 for y, start, end in others)]
    while more := [box for box in line if (box[0] < a or box[2] > b) and box[0] < b + 0.6 * high and box[2] > a - 0.6 * high]:
        a, b = min(a, *(box[0] for box in more)), max(b, *(box[2] for box in more))
    return a <= x0 - 0.5 * size or b >= x1 + 0.5 * size


def drawn_bars(ink, strokes, zone):
    """The bars drawn over the letters of a zone: [(the strokes of a bar, from the top, the places in `ink` of what it covers)].

    The rule of a fraction may be as wide as its denominator and as near to it. But a letter stands on the line of its
    neighbours, bar or not, when a denominator hangs under it, the rule on the axis of that line. In a numerator or a
    denominator, alone, a bar is told by what stands on it: nothing but an accent, where a rule has a numerator.
    """
    bars, rules, marks = strokes_around(ink, strokes, zone)

    def is_bar(bar, inside, covered, baseline, size):
        """Whether a stroke over some characters is their bar, and no other line of the page."""
        (head, x0, x1), foot = bar[0], bar[-1][0]
        others = [rule for rule in rules if rule not in bar]
        if (not may_have_bar(bar, covered, size, 0.2)
                # a piece of a line of the layout
                or x1 - x0 > 2 * size and any(abs(y - head) < 0.5 and min(abs(end - x0), abs(start - x1)) < 1 for y, start, end in others)
                # the grid of a chart, through the text
                or any(start < x1 and end > x0 and foot + 0.35 * size < y < baseline - 0.5 for y, start, end in others)
                # a root, even when its font names its sign "p" (Chianese 2013, p. 78): against the bar, and as high
                or any(abs(box[2] - x0) < 1 and abs(box[1] - head) < 0.05 * size and char not in MATH_SYMBOLS
                       and box[3] > baseline + (0.1 if char.isalnum() else -0.1) * size for _, char, box, _, _, _ in marks)
                or any(abs(head - y) < 1.5 and start - 2 <= x0 and x1 <= end + 2 for y, start, end, _ in root_bars(
                    ink, strokes, (x0 - 4 * BAR_REACH, head - BAR_REACH, x1 + BAR_REACH, head + BAR_REACH)))):
            return False

        def ruled(mark, above, below):
            """Whether a rule other than the bar runs over or under a character, this far from its baseline."""
            return any(mark[4] - above < y < mark[4] + below and start - 0.5 <= mark[3] <= end + 0.5 for y, start, end in others)

        # A neighbour whose line passes under the stroke, and well above the letters: they are a denominator.
        if any(level - foot > 0.15 * high and baseline - level > 0.5 * high and size <= high / SCRIPT_SIZE
               and (-0.5 < x0 - box[2] < high or -0.5 < box[0] - x1 < high) for _, _, box, _, level, high in marks):
            return False
        # Beside others, on a line of text: the line above may come nearer than a numerator climbs.
        listed = any(abs(mark[4] - baseline) < 0.03 * size and not x0 < mark[3] < x1
                     and not ruled(mark, 1.3 * size, 0.6 * size) for mark in marks)
        # Just under a character of the line above, the stroke underlines it.
        if any(0 < head - mark[4] < 0.35 * mark[5] for mark in inside):
            return False

        def stands(mark):
            """Whether a character stands on the bar: not on a rule that comes between, nor in a line of text, which runs on past the bar."""
            return not ruled(mark, 0.1 * size, head - mark[4] - 0.5) and not runs_past(mark, marks, others, (foot, x0, x1), size)

        return not any(head - (0.6 if listed else 0.8) * size < mark[4] < head + 0.1 * size
                       and not (listed and mark[5] < SCRIPT_SIZE * size) and stands(mark) for mark in inside)

    found = []
    for bar in bars:
        (_, x0, x1), foot = bar[0], bar[-1][0]
        inside = [mark for mark in marks if x0 - 0.5 <= mark[3] <= x1 + 0.5]
        against = [mark for mark in inside if -0.1 * mark[5] < mark[2][1] - foot < BAR_GAP * mark[5]]
        if against:
            baseline, size = max(((mark[4], mark[5]) for mark in against), key=lambda line: line[1])
            covered = [mark for mark in inside if mark[2][1] + mark[2][3] > 2 * foot and mark[4] < baseline + 0.5 * size]
            if covered and is_bar(bar, inside, covered, baseline, size):
                found.append((bar, [mark[0] for mark in covered]))
    return found


def drawn_underlines(ink, strokes, zone, over):
    """The bars drawn under the letters of a zone, as `drawn_bars` gives those `over` them: a vector, "V̲" (Maziere 2007), or the lower of
    two stresses, "σ̲" (LS-DYNA).

    The rule of a fraction may be as near to its numerator. But a denominator hangs from it, and nothing from a bar: under it comes
    the rule of a fraction, when its letter is in the numerator, or a line of text, which runs on past it.
    """
    bars, rules, marks = strokes_around(ink, strokes, zone)
    taken = [rule for bar, _ in over for rule in bar]
    found = []
    for bar in bars:
        (head, x0, x1), foot = bar[0], bar[-1][0]
        inside = [mark for mark in marks if x0 - 0.5 <= mark[3] <= x1 + 0.5 and mark[2][1] + mark[2][3] < 2 * head]
        against = [mark for mark in inside if head - mark[2][3] < BAR_GAP * mark[5]]
        if not against or bar[0] in taken:
            continue
        # An index hangs lower than its letter, and is alone against the bar of both: "T̲ᵢ" (Maziere 2009, p. 3).
        level, size = max(((mark[4], mark[5]) for mark in against), key=lambda line: line[1])
        covered = [mark for mark in inside if mark[4] > level - 0.5 * size]
        level, size = max(((mark[4], mark[5]) for mark in covered), key=lambda line: line[1])
        # That of a letter goes down past the bar where Word slides it under the letter: "σ̲ᵢⱼ" (LS-DYNA, theory manual, p. 205).
        covered = [mark for mark in covered if mark[5] >= SCRIPT_SIZE * size or mark[2][3] < head + 0.05 * size]
        others = [rule for rule in rules if rule not in bar]
        if (not may_have_bar(bar, covered, size, 0.3)
                # the underline of a text, which goes through its tails: "Page"
                or any(mark[2][3] > head + 0.05 * size for mark in covered)
                # a piece of a line of the layout
                or any(abs(y - head) < 0.5 and min(abs(end - x0), abs(start - x1)) < 1 for y, start, end in others)):
            continue
        # A tall bracket, or a piece of one, stands on no line.
        plain = [mark for mark in marks if mark[1] not in "{|}" and mark[2][3] - mark[2][1] < 1.3 * size]
        # Under a letter that has others beside it, the next line of text may be nearer than the denominators of Word.
        listed = any(abs(mark[4] - level) < 0.1 and mark[5] >= SCRIPT_SIZE * size
                     and not x0 - 0.5 <= mark[3] <= x1 + 0.5 and x0 - 1.5 * size < mark[3] < x1 + 1.5 * size
                     and not any(abs(y - head) < 0.3 * size and start - 0.5 <= mark[3] <= end + 0.5 for y, start, end in others)
                     for mark in plain)

        def hangs(mark):
            """Whether a character is a denominator, or a part of one, that hangs from the stroke."""
            _, _, _, middle, baseline, high = mark
            return (x0 - 0.5 <= middle <= x1 + 0.5 and 0.3 * high < baseline - foot < (1 if listed else 1.5) * high
                    and not any(foot < rule[0] < baseline - 0.3 * high and rule[1] < x0 + 0.5 and rule[2] > x1 - 0.5
                                for rule in others if rule not in taken)
                    and not runs_past(mark, plain, others, (foot, x0, x1), size))

        if not any(map(hangs, plain)):
            found.append((bar, [mark[0] for mark in covered]))
    return found


def plain_letters(text):
    """The letters and digits of a text, one way for the PDF and for LaTeX: "ϕ" is "φ", "ﬁ" is "fi", and
    upsilon a "v", as the LS-DYNA manuals print it."""
    text = unicodedata.normalize("NFKD", text).replace("\u2206", "Δ").replace("\u0131", "i").replace("\u0237", "j")
    return [char for char in text.lower().replace("ς", "σ").replace("υ", "v") if char.isalnum()]


def printed_content(text):
    """The letters, digits and signs of a text of the PDF, each with its count. "\ufffd" stands for a
    character nothing is known of: no reading holds it."""
    # Three stops are an ellipsis, as the PDF prints it or as NFKC spells it.
    text = re.sub(r"\.{3}|[·⋅]{3}", "⋯", unicodedata.normalize("NFKC", text))
    content = collections.Counter(plain_letters(text))
    for char in text:
        if not (plain_letters(char) or char in UNCOUNTED or char.isspace() or unicodedata.category(char) in ("Mn", "Sk")):
            content[PRINTED_SIGNS.get(char, "\ufffd")] += 1
    return content


def token_content(token):
    """The letters, digits and sign a token of a reading prints, named as `printed_content` does."""
    if token in UNCOUNTED:
        return []
    if token in LATEX_SIGNS:
        return [LATEX_SIGNS[token]]
    if token.startswith("\\"):
        name = token[1:]
        token = GREEK_COMMANDS.get(name) or (name if name in TEX_OPERATORS else "")
    return plain_letters(token)


def latex_content(latex):
    return collections.Counter(key for token in LATEX_TOKEN_RE.findall(latex) for key in token_content(token))


def letters_of(content):
    return collections.Counter({key: count for key, count in content.items() if key.isalnum()})


def shown_signs(content):
    """The signs of a content as a note shows them: the PDF's characters, not LaTeX's commands."""
    return "".join(sign if len(sign) == 1 else next(char for char, name in PRINTED_SIGNS.items() if name == sign)
                   for sign in content.elements())


def root_spans(latex, opening=ROOT_RE):
    """Where the content of each root of a reading starts and ends, its braces included, or of what another sign opens."""
    spans = []
    for sign in opening.finditer(latex):
        level, end = 0, sign.end()
        for token in LATEX_TOKEN_RE.finditer(latex, sign.end()):
            level, end = level + (token.group() == "{") - (token.group() == "}"), token.end()
            if level <= 0:
                break
        spans.append((sign.end(), end))
    return spans


def is_closed(latex, span):
    """Whether a root of `root_spans` is closed, and before the end of its formula."""
    tokens = LATEX_TOKEN_RE.findall(latex[slice(*span)])
    return tokens.count("{") == tokens.count("}") and "$" not in tokens


def read_roots(latex):
    """The letters and digits of a reading, counted with the number of roots each stands in, and those of each root."""
    spans = root_spans(latex)
    depths, roots = collections.Counter(), [collections.Counter() for _ in spans]
    for token in LATEX_TOKEN_RE.finditer(latex):
        inside = [root for root, (start, end) in zip(roots, spans) if start <= token.start() < end]
        for letter in filter(str.isalnum, token_content(token.group())):
            depths[letter, len(inside)] += 1
            for root in inside:
                root[letter] += 1
    return depths, roots


def root_ends(latex, start):
    """Where the root whose content starts at `start` could end, and what it would hold: [(place, content)].

    The brace that closes it now is passed over. A place comes after a whole term, its scripts included,
    never after an operator, and closes what the root opened. There is none past the group, the cell or
    the row the root stands in.
    """
    tokens = [(token.group(), token.end()) for token in LATEX_TOKEN_RE.finditer(latex, start)]
    own = latex.startswith("{", start)  # its closing brace is still ahead
    places, content = [], collections.Counter()
    level = opened = 0
    upright = set()  # "|" and "‖" open and close with the same sign
    before = ""
    for (token, end), (after, _) in zip(tokens[own:], tokens[own + 1:] + [("", 0)]):
        if token == "}" and level == 0 and own:
            own = False
            continue
        level += token in ("{", r"\left") or token.startswith(r"\begin")
        level -= token in ("}", r"\right") or token.startswith(r"\end")
        sign = LATEX_SIGNS.get(token)
        if before not in (r"\left", r"\right", r"\middle"):
            opened += (sign in OPENING) - (sign in CLOSING)
            upright ^= {sign} & {"|", r"\|"}
        if level < 0 or opened < 0 or token == "$" or level == 0 and token in ("&", r"\\"):
            break
        content.update(token_content(token))
        if (level == opened == 0 and not upright and token not in ("^", "_", r"\right")
                and sign not in JOINING and after not in ("^", "_", "'", r"\prime", "{")):
            places.append((end, content.copy()))
        before = token
    return places


def roots_and_ends(latex, bars):
    """For each root of a reading, its content and the bars it would fit if it ended elsewhere: {place of
    the bar in `bars`, the first of those alike: where the root would end}."""
    found = []
    for start, end in root_spans(latex):
        root, ends = latex_content(latex[start:end]), {}
        for place, content in root_ends(latex, start):
            if content != root and content in bars:
                ends.setdefault(bars.index(content), place)
        found.append((root, ends))
    return found


def printed_roots(pdf_page, drawn, zone, given=()):
    """The characters a zone prints, as [(place in the ink, character, number of bars above it)], and for
    each bar, the places of those it covers and its content. `drawn` is (`page_ink`, `math_strokes`)."""
    ink, strokes = drawn
    bars = root_bars(ink, strokes, zone)
    marks, covered = [], [[] for _ in bars]
    for i, (char, box, baseline, size) in enumerate(ink if bars else ()):
        if in_boxes(box, [zone]) and not in_boxes(box, given):
            x, char = (box[0] + box[2]) / 2, repair_page_text(pdf_page, char)
            above = [under for under, (y, x0, x1, foot) in zip(covered, bars)
                     if x0 - 0.5 <= x <= x1 + 0.5 and y < baseline <= foot + 0.2 * size]
            marks.append((i, char, len(above)))
            for under in above:
                under.append((i, char))
    return marks, [([i for i, _ in under], printed_content("".join(char for _, char in under))) for under in covered]


def shown_marks(pdf_page, ink, places):
    """The characters at these places of the ink, with the signs that stand between them; a blank for anything else,
    and between two words."""
    places, shown = sorted(set(places)), ""
    for last, place in zip(places[:1] + places, places):
        between = "".join(char for char, *_ in ink[last + 1:place] if char not in "\u2060\ufffd")
        apart = (not between and plain_letters(ink[last][0]) and plain_letters(ink[place][0])
                 and ink[place][1][0] - ink[last][1][2] > 0.2 * ink[place][3])
        shown += (" " if apart or plain_letters(between) else between) + ink[place][0]
    return repair_page_text(pdf_page, shown)


def root_errors(pdf_page, drawn, zone, latex, given=()):
    """What a reading leaves out of a root, and what it takes in, that the PDF does not: two texts, both
    empty when its roots are the PDF's.

    Each letter or digit counts with the number of bars above it in the PDF (`drawn`: `page_ink` and
    `math_strokes`), of roots around it in the reading. One that lacks under a root and is in excess out of
    it was moved. A letter misread, lost or repeated was not: `formula_losses` sees to it. A sign counts
    only where every letter stands on its side, and where the root could hold just what its bar covers: the
    PDF may give a sign another character, or none.
    """
    ink = drawn[0]
    marks, covered = printed_roots(pdf_page, drawn, zone, given)
    if not covered:
        return "", ""
    printed = collections.defaultdict(list)  # (letter, bars above it) → where it stands in `ink`
    for i, char, depth in marks:
        for letter in plain_letters(char):
            printed[letter, depth].append(i)
    bars = [bar for _, bar in covered]
    read, roots = read_roots(latex)
    excess = read - collections.Counter({key: len(places) for key, places in printed.items()})
    # A root read as printed lost nothing: a letter it shares with another was moved out of the other.
    whole = {i for under, bar in covered if letters_of(bar) in roots for i in under}
    left_out, taken_in = [], []
    for (letter, depth), places in printed.items():
        lacking = len(places) - read[letter, depth]
        for wrong in range(len(roots) + 1):
            count = min(lacking, excess[letter, wrong])
            if count > 0:
                if wrong < depth:  # what a root leaves out is its end
                    left_out += sorted(places, key=lambda i: i not in whole)[-count:]
                else:
                    taken_in += places[:count]
                lacking -= count
                excess[letter, wrong] -= count
    if len(roots) > len(bars):
        taken_in = []  # the bar of a root was not recognised: nothing tells what it covers
    if not left_out and not taken_in:
        for root, ends in roots_and_ends(latex, bars):
            fitting = [bars[n] for n in ends if letters_of(bars[n]) == letters_of(root)]
            if fitting and root not in bars:
                return shown_signs(fitting[0] - root), shown_signs(root - fitting[0])

    return shown_marks(pdf_page, ink, left_out), shown_marks(pdf_page, ink, taken_in)


def may_move(root, bar):
    """Whether a root may be ended elsewhere to hold what a bar covers: further on, or on the other side of a bracket."""
    return letters_of(root) < letters_of(bar) or BRACKETS.issuperset((bar - root) + (root - bar))


def roots_ended(latex, places):
    """A reading, each root of `places` ended elsewhere: {(start, end) of its content: where it ends instead}."""
    edits = []  # (where, how many characters go, what comes instead)
    for (start, end), place in places.items():
        if latex.startswith("{", start):
            edits.append((end - 1, 1, "" if latex[end:end + 1].isspace() else " "))
        else:
            edits.append((start, 0, "{"))
        edits.append((place, 0, "}"))
    for where, gone, added in sorted(edits, reverse=True):
        latex = latex[:where] + added + latex[where + gone:]
    return latex


def mend_roots(pdf_page, drawn, zone, latex, given=()):
    """A reading whose roots end where the PDF ends their bars, or None where that cannot be told.

    Only the ends move, to where the root holds what its bar covers, letter for letter and sign for sign,
    and each root has a bar of its own. They move further on, or to the other side of a bracket: a model
    closes a root too early, and has only been seen to take letters in on a page read whole (LS-DYNA Vol. II,
    p. 802), and a bar measured too short would look the same. A reading that could be mended in two ways, or
    would still have a wrong root, is left as it is.
    """
    bars = [bar for _, bar in printed_roots(pdf_page, drawn, zone, given)[1]]
    spans = root_spans(latex)
    if len(spans) != len(bars):
        return None  # a bar was not recognised, or a root not read: nothing tells whose bar is whose
    if not all(is_closed(latex, span) for span in spans):
        return None  # a reading cut short, or worse
    ways = []  # for each root, the bars it may have: [(the bar, where the root would then end, None if it stays)]
    for root, ends in roots_and_ends(latex, bars):
        moves = [(bar, place) for bar, place in ends.items() if may_move(root, bars[bar])]
        alike = [bar for bar in bars if letters_of(bar) == letters_of(root)]  # a sign may be misread
        own = bars.index(root if root in alike else alike[0]) if alike else None
        ways.append(moves + [(own, None)] * (own is not None or not moves))
    if math.prod(map(len, ways)) > MAX_WAYS:
        return None

    found = set()
    for chosen in itertools.product(*ways):
        given_out = collections.Counter(bar for bar, _ in chosen if bar is not None)
        if given_out <= collections.Counter(map(bars.index, bars)):
            text = roots_ended(latex, {spans[root]: place for root, (_, place) in enumerate(chosen) if place is not None})
            if not any(root_errors(pdf_page, drawn, zone, text, given)):
                found.add(text)
    return found.pop() if len(found) == 1 else None


def unpaired(roots, bars, alike):
    """The roots no bar of their own covers, and the bars that cover no root, each bar given once: two lists of places."""
    left, free = [], list(range(len(bars)))
    for root, content in enumerate(roots):
        bar = next((bar for bar in free if alike(bars[bar]) == alike(content)), None)
        if bar is None:
            left.append(root)
        else:
            free.remove(bar)
    return left, free


def certain_move(roots, bars):
    """A root of a reading to end elsewhere, or None: (its place, the place of its bar, where it would end).

    `roots` is what `roots_and_ends` gives. A bar is left without a root, and a root without a bar can only have been
    meant for it. Of several roots that hold the same, some may be right: the bar is only given if as many of them
    could be ended there as are wrong.
    """
    contents = [root for root, _ in roots]
    left, free = unpaired(contents, bars, lambda content: content)
    vacant = collections.Counter(bars.index(bars[bar]) for bar in free)
    wrong = [contents[root] for root in left]
    ways = {root: {bar: place for bar, place in ends.items() if vacant[bar] and may_move(content, bars[bar])}
            for root, (content, ends) in enumerate(roots) if content in wrong}
    ways = {root: ends for root, ends in ways.items() if ends}
    for root, ends in ways.items():
        rivals = [other for other in ways if contents[other] == contents[root]]
        if len(ends) == 1 and len(rivals) <= wrong.count(contents[root]):
            (bar, place), = ends.items()
            if sum(bar in other for other in ways.values()) <= vacant[bar]:
                return root, bar, place
    return None


def check_roots(pdf_page, drawn, zone, text):
    """The text of a table or of a page a model read, its roots ended where the PDF ends their bars, and what was
    wrong with them: [(where the formula of the root starts in the text, (what it left out, what it took in), whether
    it is put right)].

    `root_errors` counts the letters of a formula read alone. Here there are many, a header or a figure may be left
    out, and nothing says where on the page a formula was read. So each root is given a bar that covers what it
    holds, and each bar is given once. A root left without one is wrong when a bar left without a root covers what the
    reading sets just after the root, or when the PDF prints just past that bar what the root holds. Otherwise its bar
    was not recognised, or a letter is misread, and nothing is said.
    """
    ink = drawn[0]
    marks, covered = printed_roots(pdf_page, drawn, zone)
    printed = [(line, under, content) for line, (under, content) in zip(root_bars(*drawn, zone), covered) if letters_of(content)]
    bars, found = [content for *_, content in printed], []

    def letters_at(place):
        return collections.Counter(plain_letters(repair_page_text(pdf_page, ink[place][0])))

    def shown(places, letters):
        """These letters as the PDF prints them, at the first of these places that hold them."""
        chosen = []
        for place in places:
            if letters_at(place) and letters_at(place) <= letters:
                letters = letters - letters_at(place)
                chosen.append(place)
        return shown_marks(pdf_page, ink, chosen)

    def ways():
        """`roots_and_ends`: a root never closed goes on to the end of the page, and is left as it is."""
        return [(content, ends if is_closed(text, span) else {})
                for span, (content, ends) in zip(root_spans(text), roots_and_ends(text, bars))]

    while move := certain_move(ways(), bars):
        root, bar, place = move
        span = root_spans(text)[root]
        held, holds = latex_content(text[slice(*span)]), bars[bar]
        text = roots_ended(text, {span: place})
        left_out = shown(reversed(printed[bar][1]), letters_of(holds) - letters_of(held))  # its end
        found.append((root, (left_out or shown_signs(holds - held), shown_signs(held - holds)), True))

    spans, formulas = root_spans(text), [match.span() for match in MATH_SPAN_RE.finditer(text)]
    contents = [latex_content(text[slice(*span)]) for span in spans]

    def formula_of(root):
        start, end = spans[root]
        return next(((first, last) for first, last in formulas if first <= start < last), (start, end))

    def strays(root, bar):
        """What changed sides if this bar is the root's, or None: what it covers and the reading sets just after the
        root, or what the root holds and the PDF prints just past the bar."""
        held, covers = letters_of(contents[root]), letters_of(bars[bar])
        lacking, extra = covers - held, held - covers
        (y, _, x1, foot), under, _ = printed[bar]
        after = [letter for token in LATEX_TOKEN_RE.findall(text[spans[root][1]:formula_of(root)[1]])
                 for letter in token_content(token) if letter.isalnum()]
        left_out = lacking & collections.Counter(after[:lacking.total()])
        # A letter misread lacks once and is extra once, a letter lost only lacks. Too many of them, and the bar is
        # another root's.
        if left_out and extra.total() <= (lacking - left_out).total() <= covers.total() / 4:
            return shown(reversed(under), left_out), ""
        past = [place for place, *_ in marks if place not in under and ink[place][1][0] > x1 - 1
                and y < ink[place][2] <= foot + 0.2 * ink[place][3]]
        past.sort(key=lambda place: ink[place][1][0])
        near = [letter for place in past for letter in letters_at(place).elements()][:extra.total() + 2]
        if not lacking and extra <= collections.Counter(near):
            return "", shown(past, extra)
        return None

    left, free = unpaired(contents, bars, lambda content: content)
    rest, others = unpaired([contents[root] for root in left], [bars[bar] for bar in free], letters_of)  # a sign misread
    # Of several that hold or cover the same, only what stands beside them tells which is wrong, and whose bar is free.
    wrong, vacant = [letters_of(contents[left[root]]) for root in rest], [bars[free[bar]] for bar in others]
    for root, held in enumerate(map(letters_of, contents)):
        if held in wrong:
            fitting = [((letters_of(content) - held).total(), moved) for bar, content in enumerate(bars)
                       if content in vacant and (moved := strays(root, bar))]
            if fitting:
                found.append((root, min(fitting)[1], False))
    return text, [(formula_of(root)[0], *what) for root, *what in sorted(found, key=lambda what: what[0])]


# Word slants the fraction of a script, "x^n+1⁄2": the head stands 0.3 of its size above the line of the slash, the foot 0.5
# below. A model may close the script before the slash: glm-ocr wrote "x^{n+1}/2" in one formula of ten that hold such a
# fraction (LS-DYNA, theory manual, p. 73, seen on 2026-12-28). It is another quantity, and no digit or sign is lacking.
SLASHES = "⁄∕/"
SCRIPT_RE = re.compile(r"(?<!\\)[\^_]\s*")
PAST_SCRIPT_RE = re.compile(r"(\s*/\s*)(?:[\^_]\s*)?")  # "p^{n+1}/_{2}" too (p. 748)
GOES_ON_RE = re.compile(r"\s*(?:[\^_'{]|\\prime)")  # a term with a script or a prime, a command with another argument


def script_slashes(pdf_page, ink, zone, given=()):
    """The slashes a zone prints in its scripts, or just after one: [(the signs of the script before the slash, those after
    it, the script as printed, whether its fraction holds a sum)]."""
    return [(before, after, shown, not {"+", "-"}.isdisjoint((*head, *foot)[1:]))
            for before, after, shown, head, foot in slanted_scripts(pdf_page, ink, zone, given)]


def slanted_scripts(pdf_page, ink, zone, given=()):
    """The slashes of `script_slashes`, with the head and the foot of their fractions: [(the signs of the script before the slash,
    those after it, the script as printed, the signs above the line of the slash, those below)]. The head of "n+1⁄2" is "1".

    A script is a run of signs of one size that a sign of another line carries: "2/3" alone in a cell is none. Its primes
    are left out: the PDF may set them on the letter. Nothing stands before the slash that comes after a script, "x^n/2".
    """
    marks = sorted((mark for mark in ink if in_boxes(mark[1], [zone]) and not in_boxes(mark[1], given)), key=lambda mark: mark[1])
    found = []
    for slash in marks:
        char, _, line, size = slash
        if char not in SLASHES:
            continue
        around = [mark for mark in marks if line - size < mark[1][3] and mark[1][1] < line + size / 2]

        def follow(left, right):
            """Whether two signs near the line of the slash follow each other: no script, nor what carries one, stands between."""
            x0, x1 = left[1][2], right[1][0]
            raised = unicodedata.decomposition(left[0]).startswith(("<super>", "<sub>"))  # "m²/3"
            return (x1 - x0 < 0.8 * size and abs(left[2] - right[2]) < 0.6 * size and not raised
                    and not any(x0 < (box[0] + box[2]) / 2 < x1 for _, box, _, _ in around))

        def is_off(mark):
            """Whether a sign is off the line of the slash, as the head and the foot of a slanted fraction are."""
            return abs(mark[2] - line) > SCRIPT_SHIFT * size

        run = [mark for mark in marks if mark is slash or SCRIPT_SIZE * size < mark[3] < size / SCRIPT_SIZE
               and (not is_off(mark) or char == "⁄" and abs(mark[2] - line) < 0.6 * size)]
        place = first = last = run.index(slash)
        while first and follow(run[first - 1], run[first]):
            first -= 1
        while last + 1 < len(run) and follow(run[last], run[last + 1]):
            last += 1
        head, foot, run = run[first:place], run[place + 1:last + 1], run[first:last + 1]
        boxes = [mark[1] for mark in run]
        left, right = boxes[0][0], boxes[-1][2]
        top, bottom = min(box[1] for box in boxes), max(box[3] for box in boxes)

        def carries(mark):
            """Whether a sign carries the run: off its line, as large just before it, or larger before, above or under it."""
            x0, y0, x1, y1 = mark[1]
            middle = (x0 + x1) / 2
            return (is_off(mark) and mark[3] > size * (SCRIPT_SIZE if middle < left else 1 / SCRIPT_SIZE)
                    and left - x1 < 0.8 * size and middle < right and y0 - size / 2 < bottom and top < y1 + size / 2)

        def signs(part):
            """The signs of a part of the run, named as those of a reading are."""
            named = (printed_content(repair_page_text(pdf_page, mark[0])) for mark in part)
            return tuple(sign for content in named for sign in content.elements() if sign != "'")

        # A number and its fraction, "3 1⁄2", are on one line.
        number = any(follow(mark, run[0]) for mark in marks if mark[1] < boxes[0] and not is_off(mark))
        if head and (number or not any(map(carries, marks))):
            continue
        shown = repair_page_text(pdf_page, "".join(mark[0] for mark in run))
        above, below = (list(itertools.takewhile(is_off, part)) for part in (reversed(head), foot))
        found.append((signs(head), signs(foot), shown, signs(reversed(above)), signs(below)))
    return found


def term_end(latex, start, signs):
    """Where a reading has given these signs from a place on, and no other, the braces it opened closed. None if it does not."""
    level, found = 0, ()
    for token in LATEX_TOKEN_RE.finditer(latex, start):
        level += (token.group() == "{") - (token.group() == "}")
        found += tuple(token_content(token.group()))
        if level == 0 and found == signs:
            return token.end()
        if found != signs[:len(found)]:
            break
    return None


def read_scripts(text):
    """The scripts of the formulas of a text: [(where its formula starts, the formula, its place there, its signs but for the
    primes, the slash that follows it)]."""
    scripts = []
    for match in MATH_SPAN_RE.finditer(text):
        latex = match.group()
        for start, end in root_spans(latex, SCRIPT_RE):
            named = map(token_content, LATEX_TOKEN_RE.findall(latex[start:end]))
            signs = tuple(sign for content in named for sign in content if sign != "'")
            scripts.append((match.start(), latex, (start, end), signs, PAST_SCRIPT_RE.match(latex, end)))
    return scripts


def counted(names):
    """Names with their counts, as a note gives them: "“n+1⁄2” ×2, “n−1⁄2”"."""
    return ", ".join(f"“{name}”" + (f" ×{count}" if count > 1 else "") for name, count in names.items())


def rewritten(text, edits, wrong, rank):
    """A text with its formulas edited, and what was wrong with them, as `check_roots` gives it, at a rank of FAULTS.

    Both by the place of the formula in the text: `edits`, [(start, end, what goes there)], and `wrong`, {(script as the PDF
    prints it, whether it is put right): count}.
    """
    done, last, found = "", 0, []
    for match in MATH_SPAN_RE.finditer(text):
        first, latex = match.start(), match.group()
        done, last = done + text[last:first], match.end()
        for sure in (True, False):
            names = {shown: count for (shown, kind), count in wrong[first].items() if kind is sure}
            if names:
                found.append((len(done), ("",) * rank + (counted(names),), sure))
        for start, end, new in sorted(edits[first], reverse=True):
            latex = latex[:start] + new + latex[end:]
        done += latex
    return done + text[last:], found


def mend_scripts(pdf_page, drawn, zone, text, given=()):
    """A text with formulas a model read, the scripts it closed before their slash closed where the PDF ends them, and what
    was wrong with them, as `check_roots` gives it: [(where the formula starts in the text, ("", "", its scripts as the PDF
    prints them), whether they are put right)].

    A script is known by all its signs, before the slash and after it. The PDF must print more of them than the reading
    holds, and fewer slashes with the same signs just after a script than the reading does. With one such slash nothing
    tells which script is wrong, and the slash alone does not tell what a sum is divided by, "x^k−1⁄k": those are flagged.
    """
    scripts = read_scripts(text)
    # The OCR layer of a scan sets its words where it can: "k/m" on the line looks like a script (Den Hartog, p. 125).
    if not any(slash for *_, slash in scripts) or ocr_layer(pdf_page):
        return text, []
    slashes = script_slashes(pdf_page, drawn[0], zone, given)
    kinds = {(before, after): kind for before, after, *kind in slashes}
    printed = collections.Counter((before, after) for before, after, _, _ in slashes if before and after)
    for _, _, _, signs, _ in scripts:
        printed.subtract((signs[:i], signs[i + 1:]) for i, sign in enumerate(signs) if sign == "/")
    cut = collections.defaultdict(list)
    for first, latex, span, signs, slash in scripts:
        ends = {key: slash and term_end(latex, slash.end(), key[1])
                for key, count in printed.items() if count > 0 and key[0] == signs}
        if any(ends.values()):
            key = max(filter(ends.get, ends), key=lambda key: len(key[1]))  # "1⁄20", not "1⁄2"
            start, end = span
            braced = latex.startswith("{", start)
            edit = [(end - 1, end, "") if braced else (start, start, "{"), (*slash.span(), slash[1]), (ends[key], ends[key], "}")]
            cut[key].append((first, edit, GOES_ON_RE.match(latex, ends[key]) is not None))
    edits, wrong = collections.defaultdict(list), collections.defaultdict(collections.Counter)
    for key, places in cut.items():
        rivals = sum(not before and after[:len(key[1])] == key[1] for before, after, _, _ in slashes)
        if len(places) <= rivals:
            continue
        shown, holds_sum = kinds[key]
        sure = not rivals and not holds_sum and len(places) <= printed[key] and not any(goes_on for *_, goes_on in places)
        for first, edit, _ in places:
            wrong[first][shown, sure] += 1
            edits[first] += edit if sure else []
    return rewritten(text, edits, wrong, 2)


def is_sum(signs):
    """Whether signs hold a sum out of any bracket: "k-1", and not "(n-1)" or "-1"."""
    level = 0
    for place, sign in enumerate(signs):
        level += (sign in OPENING) - (sign in CLOSING)
        if place and not level and sign in ("+", "-"):
            return True
    return False


def mend_sums(pdf_page, drawn, zone, text, given=()):
    """A text with formulas a model read, the sums a slanted slash divides in their scripts put between parentheses, and what
    was wrong with them, as `mend_scripts` gives it.

    The slant tells what the slash divides: in "Q^k−1⁄k", all of "k−1" stands above its line, Q^((k-1)/k). glm-ocr writes
    "Q ^ {k - 1 / k}", another power, and no sign is lacking (LS-DYNA, theory manual, p. 747). A script is flagged where the
    PDF prints the same signs both ways, or where a prime follows the foot: nothing tells what it goes with.
    """
    scripts = read_scripts(text)
    if not any("/" in signs for _, _, _, signs, _ in scripts) or ocr_layer(pdf_page):
        return text, []
    sums, names = collections.defaultdict(set), {}  # by the signs of a script and the place of a slash among them
    for before, after, shown, *parts in slanted_scripts(pdf_page, drawn[0], zone, given):
        key, sizes = ((*before, "/", *after), len(before)), tuple(len(part) if is_sum(part) else 0 for part in parts)
        sums[key].add(sizes)
        if any(sizes):
            names[key] = shown
    edits, wrong = collections.defaultdict(list), collections.defaultdict(collections.Counter)
    for first, latex, (start, end), signs, _ in scripts:
        places = [token.span() for token in LATEX_TOKEN_RE.finditer(latex, start, end)
                  for sign in token_content(token.group()) if sign != "'"]
        for key, shown in names.items():
            if key[0] != signs:
                continue
            slash, ((head, foot), *others), edit = key[1], sums[key], []
            sure = not others
            if head:
                # Before the braces its first sign stands in, "\mathrm {k} - 1 / k", but for those of the script itself.
                inner = latex[start + 1:places[slash - head][0]]
                opening = start + 1 + re.search(r"(?:(?:\\[A-Za-z]+\s*)?\{\s*)*$", inner).start()
                closing = len(latex[:places[slash][0]].rstrip())
                edit += [(opening, opening, "("), (closing, closing, ")")]
            if foot:
                opening = re.compile(r"\s*").match(latex, places[slash][1]).end()
                closing = term_end(latex, opening, signs[slash + 1:slash + 1 + foot]) or places[slash + foot][1]
                edit += [(opening, opening, "("), (closing, closing, ")")]
                sure = sure and not GOES_ON_RE.match(latex, closing)
            wrong[first][shown, sure] += 1
            edits[first] += edit if sure else []
    return rewritten(text, edits, wrong, 3)


# Obsidian shows the source of a formula that MathJax refuses: one that does not close what it opens, or gives a term two
# exponents. glm-ocr wrote 12 of them in the second volume of the LS-DYNA manual (seen on 2026-12-28).
# The pieces of a formula: a bracket is one with the "\left" or the "\big" that sizes it, the index of a root with its root.
SIZE_RE = re.compile(r"\\(?:left|right|[Bb]igg?[lrm]?)(?![A-Za-z])")
PIECE_RE = re.compile(r"\s*(?:\\(?:begin|end)\s*\{[^{}]*\}|" + SIZE_RE.pattern + r"\s*(?:\\[A-Za-z]+|\\.|[^\s\\])"
                      r"|\\sqrt\s*\[[^\]]*\]|\\[A-Za-z]+|\\.|\S)", re.S)
# What a piece opens or closes: a group, or a cell. The number of the formula stands out of them all.
GROUP_RE = re.compile(r"[{}&]|\\(?:begin|end|left|right|tag)(?![A-Za-z])|")
# The commands that make one term with their argument, the first ones with two: "\dot {x}", "\frac {a} {b}", and not "\times {x}".
ARGUMENTS_RE = re.compile(r"\\(?:([dt]?(?:frac|binom)|overset|underset|stackrel)|(?:over|under|wide|math)[a-z]+|text[a-z]*|operatorname"
                          r"|boldsymbol|d*dot|bar|hat|tilde|vec|check|breve|sqrt.*)", re.S)
# The formulas of a text a model wrote, and its code: there, a dollar starts a comment of a deck.
CODE_OR_FORMULA_RE = re.compile(CODE_BLOCK_RE.pattern + r"|`[^`\n]*`|(?<!\\)\$\$(?s:.+?)\$\$|" + INLINE_FORMULA_RE.pattern, re.M)


def close_groups(latex):
    """A formula that closes all it opens and nothing else, and what it lacked to do so: (LaTeX, {sign: count}).

    A "\\left(" without its "\\right" becomes a plain "(": glm-ocr closes some with ")", or on another row with "\\Bigg)". The
    formula then lacks a bracket if it does not hold as many of both. A brace that is lost goes where its group has to end
    at the latest, and one too many goes: nothing tells where the other was.
    """
    pieces = PIECE_RE.findall(latex)
    tail = latex[sum(map(len, pieces)):]
    tokens = ["".join(piece.split()) for piece in pieces]
    kinds = [GROUP_RE.match(token)[0] for token in tokens]
    signs = [LATEX_SIGNS.get(SIZE_RE.sub("", token)) for token in tokens]
    before, lacked = collections.defaultdict(str), collections.Counter()
    # Places of pieces: what is still open, the "\left" and "\right" without the other, the number of the formula.
    opened, lone, tag = [], [], -1
    single = []  # the brackets that "\left." or "\right." leaves without a partner

    def close(level, place):
        """Closes just before a place what is open beyond a level."""
        while len(opened) > level:
            i = opened.pop()
            if kinds[i] == r"\left":
                lone.append(i)
            else:
                closing = "}" if kinds[i] == "{" else tokens[i].replace("begin", "end")
                before[tag if i < tag else place] += closing
                lacked[closing] += 1

    for i, (token, kind) in enumerate(zip(tokens, kinds)):
        if kind in ("{", r"\begin", r"\left"):
            opened.append(i)
        elif kind == r"\right" and opened and kinds[opened[-1]] == r"\left":
            pair = signs[opened.pop()], signs[i]
            single += pair if "." in pair else ()
        elif kind == r"\right":
            lone.append(i)
        elif kind == r"\tag":
            tag = i
        elif kind:
            # A brace closes no environment. A cell ends what was opened in it.
            opening = {"}": "{", "&": r"\begin"}.get(kind) or token.replace("end", "begin")
            level = max((level for level, j in enumerate(opened) if tokens[j].startswith(opening)), default=-1)
            if level < 0 or kind == "}" and r"\begin" in (kinds[j] for j in opened[level:]):
                lacked[opening] += 1
                pieces[i] = " "
                continue
            close(level + 1, i)
            if kind != "&":
                opened.pop()
    close(0, len(pieces))
    sizes = {PARTNERS[sign]: SIZE_RE.match(token)[0].rstrip("lrm") for token, sign in zip(tokens, signs)
             if sign in PARTNERS and token[1:4] in ("big", "Big")}
    count = collections.Counter(signs) - collections.Counter(single)
    for sign, partner in PARTNERS.items() if lone else ():
        lacked[partner] += max(0, count[sign] - count[partner])
    for i in lone:
        pieces[i] = " " + sizes.get(signs[i], "") + SIZE_RE.sub("", tokens[i]).removeprefix(".")
        if signs[i] not in PARTNERS and (signs[i] not in ("|", r"\|") or count[signs[i]] % 2):  # bars go by two
            lacked[r"\right" if kinds[i] == r"\left" else r"\left"] += 1
    return "".join(before[i] + piece for i, piece in enumerate(pieces + [tail])), +lacked


def brace_terms(latex):
    """A formula that gives each term one exponent and one index at most, and to how many it gave two: (LaTeX, count).

    "x^a^b" becomes "{x^a}^b": the PDF prints the second one beside the first, "σ^vM ²" (LS-DYNA, Vol. II, p. 1353), an
    exponent of the whole term. LaTeX takes a prime for an exponent: it refuses the "2" of "ε'_{12}^2".
    """
    pieces, doubled = PIECE_RE.findall(latex), 0
    tail = latex[sum(map(len, pieces)):]
    terms = [(None, "", 0)]  # of each open group: where its last term starts, the sides that have a script, the arguments to come
    for i, piece in enumerate(pieces):
        token = piece.strip()
        kind = GROUP_RE.match(token)[0]
        start, sides, awaited = terms[-1]
        if kind in ("}", r"\right", r"\end") and len(terms) > 1:
            terms.pop()
        elif token in ("&", r"\\"):
            terms[-1] = (None, "", 0)
        elif token in ("^", "_", "'"):
            side = "_" if token == "_" else "^"
            start = i if start is None else start
            if side in sides and not (side == "^" and pieces[i - 1].strip() == "'"):  # "x'^2" is one exponent
                pieces[start] = re.sub(r"(?=\S)", "{", pieces[start], count=1)
                pieces[i - 1] += "}"
                sides, doubled = "", doubled + 1
            terms[-1] = (start, sides + side, 0 if token == "'" else 1)
        elif token not in (r"\limits", r"\nolimits"):
            if not awaited:
                start, sides, awaited = i, "", 1
            command = ARGUMENTS_RE.fullmatch(token)
            terms[-1] = (start, sides, awaited - 1 + (0 if not command else 2 if command[1] else 1))
            if kind in ("{", r"\begin", r"\left"):
                terms.append((None, "", 0))
    return "".join(pieces) + tail, doubled


def mend_syntax(text):
    """A text a model wrote, with formulas that MathJax accepts, and what was wrong with them, as `mend_scripts` gives it. A
    second exponent is put right; a formula that lacked something to be whole is flagged."""
    done, last, found = "", 0, []
    for match in CODE_OR_FORMULA_RE.finditer(text):
        mark = re.match(r"\$*", match[0])[0]
        if not mark:
            continue
        latex, lacked = close_groups(match[0][len(mark):-len(mark)])
        latex, doubled = brace_terms(latex)
        done, last = done + text[last:match.start()], match.end()
        if doubled:
            found.append((len(done), ("",) * 4 + ("a term" if doubled == 1 else f"{doubled} terms",), True))
        if lacked:
            found.append((len(done), ("",) * 5 + (counted(lacked),), False))
        done += mark + latex + mark
    return done + text[last:], found


def line_above(pdf_page, zone, count=6):
    """The last words of the line the PDF prints just above a zone: where to find it on the page."""
    x0, y0, x1, y1 = zone
    above = [word for word in pdf_page.get_text("words")
             if (word[1] + word[3]) / 2 < y0 and word[2] > x0 - 50 and word[0] < x1 + 50]
    if not above:
        return ""
    bottom = max(word[3] for word in above)
    line = sorted((word for word in above if word[3] > bottom - 4), key=lambda word: word[0])
    return " ".join(repair_page_text(pdf_page, word[4]) for word in line[-count:])


# What may be wrong with a formula a model read, and what a note says of it: the reading "leaves" a term out of its root, or
# "left" it when it is put right. In this order: the two of `root_errors`, then `mend_scripts`, `mend_sums`, `mend_syntax`.
FAULTS = (("leaves", "left", "“{}” out of a root whose bar covers it in the PDF"),
          ("takes", "took", "“{}” into a root whose bar does not cover it in the PDF"),
          ("closes", "closed", "a script before its slash, {} in the PDF"),
          ("leaves", "left", "without parentheses a sum its slash divides, {} in the PDF"),
          ("gives", "gave", "{} a second exponent or index"),
          ("lacks", "lacked", "{} to be whole"))


def side_by_side(faults, between):
    """Several lists of faults in the order of FAULTS, as one."""
    return tuple(between.join(filter(None, same)) for same in itertools.zip_longest(*faults, fillvalue=""))


def losses_note(model, words, digits, total, symbols, context="", roots=("", "")):
    """The note that sends a formula whose reading lacks what the PDF prints to the review.

    It says what share is lacking, and where the formula is: "the digits 1 2 3x2" alone
    did not tell a reader that two terms of nine were gone (2026-12-07). `roots` is what
    `root_errors` gives, with the other faults that could not be put right, as FAULTS orders them.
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
    says = ["it lacks " + " and ".join(lacks)] if lacks else []
    says += [f"it {now} {what.format(fault)}" for (now, _, what), fault in zip(FAULTS, roots) if fault]
    where = f", after “{context}”" if context else ""
    fault = "have lost terms or a line" if lacks or any(roots[5:]) else f"have a wrong {'root' if any(roots[:2]) else 'script'}"
    return f"formula read by {model} may {fault}{where}: " + "; ".join(says)


def review_comment(note):
    """A note of the report, for the text: the comment that stands just before what it is about."""
    return f"<!-- pdf2md: {note.replace('--', '–')}; check it against the PDF -->"


def mended_note(model, context, roots):
    """The note on a formula that was put right. `roots` is what `root_errors` gave before, with the other faults that are put
    right, as FAULTS orders them."""
    says = [f"it {then} {what.format(fault)}" for (_, then, what), fault in zip(FAULTS, roots) if fault]
    where = f", after “{context}”" if context else ""
    return f"formula read by {model} put right{where}: " + "; ".join(says)


def words_before(text, place, count=6):
    """The last words a reading gives before the formula that starts at a place, in its row if it stands in a
    table: where to find it."""
    row = text[:place].rpartition("\n")[2]
    for piece in reversed(MATH_SPAN_RE.split(row if row.lstrip().startswith("|") else text[:place])):
        words = re.sub(r"<[^<>]*>|[|*#$]", " ", piece).split()
        if any(map(all_words, words)):
            return " ".join(words[-count:])
    return ""


def settle_roots(pdf_page, zone, text, model):
    """The table or the page a model read, what is wrong with its formulas put right, or flagged just before their paragraph.
    Returns the text and the notes. Without a page, for a scan, only what LaTeX itself refuses is looked for."""
    notes = []

    def settled(text, found):
        """The text with a comment before each formula that is flagged, `found` as a check gives it."""
        formulas, comments = collections.defaultdict(list), []
        for start, moved, mended in found:
            formulas[start, mended].append(moved)
        for (start, mended), roots in sorted(formulas.items()):
            context, moved = words_before(text, start), side_by_side(roots, " ")
            if mended:
                notes.append(mended_note(model, context, moved))
            else:
                notes.append(losses_note(model, [], {}, 0, {}, context, moved))
                paragraph = sum(map(len, text[:start].rpartition("\n\n")[:2]))
                comments.append((paragraph, review_comment(notes[-1]) + "\n\n"))
        for place, comment in reversed(comments):
            text = text[:place] + comment + text[place:]
        return text

    text = settled(*mend_syntax(text))
    if pdf_page is not None and ("/" in text or ROOT_RE.search(text)):
        drawn = page_ink(pdf_page), math_strokes(pdf_page)
        for check, sign in ((mend_scripts, "/"), (mend_sums, "/"), (check_roots, r"\sqrt")):
            if sign in text:
                text = settled(*check(pdf_page, drawn, zone, text))
    return text, notes


def zone_words(pdf_page, zone):
    """The PDF's words in a zone, in the PDF's order, mathematical letters repaired: (x0, y0, x1, y1, word)."""
    return [(*word[:4], repair_page_text(pdf_page, word[4]))
            for word in pdf_page.get_text("words", flags=NOTE_FLAGS) if in_boxes(word, [zone])]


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


def split_run(token, vocabulary):
    """The words of `vocabulary` a run of letters is made of, all of it: "whereithas" → where, it, has.

    None if it is not made of them only: "other" does not hold "the", nor "hotdog" "dog".
    """
    cut = {0: []}  # length read → the words that make it up
    for end in range(1, len(token) + 1):
        for start in range(max(0, end - 40), end):
            if start in cut and token[start:end] in vocabulary:
                cut[end] = cut[start] + [token[start:end]]
                break
    return cut.get(len(token))


def prose_words(text, vocabulary):
    """The words of a reading, the glued ones taken apart against the PDF's `vocabulary`.

    Math mode drops the spaces of a sentence a model wrote in a formula: "\\mathrm {f o r}" prints
    its letters one by one, "whereithas" glues them. Letters set apart by spaces only are one word;
    a brace or an operator between them ("p _ {c}") keeps them apart. The PDF glues an index to
    its symbol, LaTeX sets it apart: neighbouring words that make up a word of the PDF give it
    too ("s _ {i j}" gives "sij", "p _ {comp}" gives "pcomp").
    """
    text = re.sub(r"(?<![A-Za-z])[A-Za-z](?:[ \t]+[A-Za-z](?![A-Za-z]))+",
                  lambda match: re.sub(r"\s+", "", match.group()), without_commands(text))
    runs = list(re.finditer(r"[A-Za-z]+", text))
    found = collections.Counter()
    for i, run in enumerate(runs):
        found.update(split_run(run.group().lower(), vocabulary) or [run.group().lower()])
        joined, end = run.group().lower(), run.end()
        for following in runs[i + 1:i + 4]:
            # Only across the writing of an index: "s _ {i j}" is "sij", "s + i + j" is not.
            if not re.fullmatch(r"[\s_^{}]*", text[end:following.start()]):
                break
            joined, end = joined + following.group().lower(), following.end()
            if joined in vocabulary:
                found[joined] += 1
    return found


def lost_prose(words, text, body):
    """Words of a sentence, in the body's size, that a reading lacks: more than two, a sentence is lost.

    Counted: "the" printed twice and read once is one lost. A word counts whole, or as part of a
    run of letters made only of the zone's words, or made of neighbouring words (`prose_words`):
    "other" read does not give back "the".
    """
    printed = collections.Counter(letters(w[4]) for w in words
                                  if re.fullmatch(r"[a-z]{3,}[,.;:]?", w[4]) and w[3] - w[1] >= 0.85 * body)
    read = prose_words(text, {letters(w[4]) for w in words} - {""})
    return [word for word, count in printed.items() for _ in range(count - read[word])]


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


def lacking(losses, roots=("", "")):
    """What a reading lacks, as (terms, symbols): the order in which two readings compare.

    A lost word or digit is a lost term; a lost symbol, a damaged one: it only decides between
    readings that lose as many terms (seen on 2026-12-08: equations lost at 300 dpi, all there
    at 400 dpi but with their dots). A root too short or too long damages the formula as well.
    """
    words, digits, _, symbols = losses
    return len(words) + sum(digits.values()), sum(symbols.values()) + sum(map(bool, roots))


def best_reading(pdf_page, zone, latex, reading, given, drawn):
    """The reading of a formula that lacks least of what the PDF prints in its zone.

    Its scripts are closed and its roots ended where the PDF ends them first, which asks nothing of the model. A reading
    that lacks something, or whose roots or scripts are still not the PDF's, is read again at the resolutions of
    `REREAD_DPIS`, by `reading(png, zone)`. Returns (LaTeX, its losses as `formula_losses` gives them,
    its roots as `root_errors` does, those that were mended, its resolution). Wrong scripts go with the roots.
    """
    def measure(latex):
        latex, found = mend_syntax(latex)
        for mend in (mend_scripts, mend_sums):
            latex, wrong = mend(pdf_page, drawn, zone, latex, given)
            found += wrong
        roots, mended = root_errors(pdf_page, drawn, zone, latex, given), ("", "")
        if any(roots) and (right := mend_roots(pdf_page, drawn, zone, latex, given)):
            latex, roots, mended = right, mended, roots
        *lost, symbols = formula_losses(pdf_page, zone, latex, given)
        for sign, under in (("¯", False), ("_", True)):
            if bars := lost_bars(pdf_page, drawn, zone, latex, given, under):
                symbols = {**symbols, sign: bars}
        wrong, right = ([what for _, what, sure in found if sure is kind] for kind in (False, True))
        return latex, (*lost, symbols), side_by_side([roots, *wrong], ", "), side_by_side([mended, *right], ", ")

    kept, kept_dpi = measure(latex), ZONE_DPI
    for dpi in REREAD_DPIS:
        if not any(lacking(*kept[1:3])):
            break
        other = reading(formula_png(pdf_page, zone, dpi), zone)
        if other is None:
            continue  # unusable at this resolution: the reading kept stands
        measured = measure(other)
        # Only a reading that lacks strictly less: on a tie, the measured resolution wins.
        if lacking(*measured[1:3]) < lacking(*kept[1:3]):
            kept, kept_dpi = measured, dpi
    return *kept, kept_dpi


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
    words or digits the PDF prints in its zone, or that ends a root or a script where the PDF does
    not, is read again at other resolutions, and the reading that lacks least is kept; one that
    still lacks something is noted for review.
    """
    formulas, calls, images, notes = {}, 0, iter(pngs), []
    body = body_height(pdf_page) if pdf_page is not None else 0
    drawn = (page_ink(pdf_page), math_strokes(pdf_page)) if pdf_page is not None else None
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
                latex, losses, roots, mended, kept_dpi = best_reading(pdf_page, part, latex, reading, given, drawn)
                lacks = any(lacking(losses, roots))
                reader = model if kept_dpi == ZONE_DPI else f"{model} at {kept_dpi} dpi"
                if RUN_TOGETHER_RE.search(latex):
                    notes.append(f"formula read by {model} holds words run together, as a model wrote them")
                if kept_dpi != ZONE_DPI and not lacks:
                    notes.append(f"formula read by {model} again at {kept_dpi} dpi, where it lacks less of "
                                 f"what the PDF prints than at {ZONE_DPI} dpi")
                if any(mended):
                    notes.append(mended_note(reader, line_above(pdf_page, part), mended))
                if lacks:
                    # One note per formula: the resolution kept goes into the one that flags it.
                    note = losses_note(reader, *losses, line_above(pdf_page, part), roots)
                    notes.append(note)
                    # Also beside the formula, where the reader of the note will be.
                    read.append(review_comment(note))
            if latex:
                read.append(latex)
        formulas[index] = "\n\n".join(read)
    placed = place_formulas(text, formulas)
    if placed is not None:
        # A page whose formulas find no place is read whole: the notes of these readings would not hold.
        page.notes.extend(notes)
    if pdf_page is not None:
        report_ambiguity(page, pdf_page)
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
    # Remove one outer delimiter, not every pipe: consecutive pipes are empty cells.
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith(r"\|"):
        text = text[:-1]
    return re.split(r"(?<!\\)\|", text)


def table_rows(markdown):
    """The cells of each row, without the Markdown rule."""
    return [[cell.strip() for cell in table_cells(line)] for line in markdown.splitlines()
            if line.strip().startswith("|") and not TABLE_RULE_RE.fullmatch(line.strip())]


def table_words(markdown, canonical=False):
    """Words of a table for the PDF word counter, or for structural comparison.

    The default keeps the counter's historical behavior: repairing a native hyphenation
    must not make a missing-word check pass when no PDF counter was supplied. Structural
    cell checks opt into the canonical writing with ``canonical=True``.
    """
    return [word for row in table_rows(markdown) for cell in row
            for word in table_cell_words(cell, canonical=canonical)]


def table_cell_text(text):
    """Canonical writing for comparison, without changing the text that may be accepted.

    Full-width relation signs, three dots and a superscript lowercase ``o`` after a digit
    have the same meaning as their half-width/LaTeX writings. Hyphenation needs the other
    reading as evidence and is therefore handled by :func:`table_cell_pair_text`.
    """
    text = text.replace("＜", "<").replace("＞", ">")
    text = TABLE_DEGREE_O_RE.sub("∘", text)
    return TABLE_DOTS_RE.sub("…", text)


def table_bar_evidence(text, base):
    """Whether a bar command in ``text`` applies to the same single letter as ``base``."""
    name = next((name for name, symbol in GREEK.items() if symbol == base), base)
    command = r"\\(?:bar|overline)"
    return bool(re.search(command + r"\s*\{\s*\\?" + re.escape(name) + r"(?![A-Za-z])", text, re.I)
                or re.search(command + r"\s*\\?" + re.escape(name) + r"(?![A-Za-z])", text, re.I))


def repair_table_bar_dashes(text, other):
    """Read the PDF's superscript en dash as a bar only with matching bar evidence."""
    def replace(match):
        base = match.group("base")
        return base + "¯" if table_bar_evidence(other, base) else match.group(0)
    return TABLE_BAR_DASH_RE.sub(replace, text)


def table_cell_pair_text(native, read):
    """Canonicalize a pair, repairing only a hyphenation proved by the other cell.

    ``mate-<br>rial``/``material`` is a line-break repair, including when the cell also
    holds LaTeX. ``bc-<br>plane``/``bc-plane`` keeps its hyphen: the other reading does
    not contain the joined word ``bcplane``. Only alphabetic pieces of at least two
    letters are eligible, so a mathematical minus is not silently discarded. A superscript
    en dash becomes a bar only when the other reading has a matching ``\\bar``/``\\overline``;
    ASCII ``-`` and mathematical ``−`` superscripts are never repaired this way.
    """
    native, read = table_cell_text(native), table_cell_text(read)

    def repair(text, other):
        words = set(all_words(other))
        def replace(match):
            joined = match.group(1) + match.group(2)
            return joined if joined.lower() in words else match.group(0)
        return TABLE_HYPHENATION_RE.sub(replace, text)

    native, read = repair(native, read), repair(read, native)
    return repair_table_bar_dashes(native, read), repair_table_bar_dashes(read, native)


def table_cell_words(text, canonical=True):
    """Words of a cell, with recognized LaTeX notation reduced to its content."""
    if canonical:
        text = table_cell_text(text)

    def operator(match):
        name = match.group(1).lower()
        if not canonical and name in TABLE_CANONICAL_COMMANDS:
            return match.group(0)
        return TABLE_LATEX_OPERATOR_SYMBOLS[name]

    text = TABLE_LATEX_OPERATOR_RE.sub(operator, text)
    text = LATEX_GREEK_RE.sub(lambda match: GREEK[match.group(1).lower()], text)
    return all_words(TABLE_LATEX_IGNORED_RE.sub(" ", text))


def table_cell_has_formula(text):
    return bool(TABLE_FORMULA_RE.search(text) or TABLE_LATEX_COMMAND_RE.search(text))


def prose_apostrophe_spans(native, read):
    """ASCII apostrophe offsets paired with the same prose word in the other reading.

    Only one-apostrophe alphabetic words are paired, by spelling and occurrence order.
    Thus ``Young’s``/``Young's`` can be treated as prose without hiding a prime in any
    other word of the cell. Unpaired or ambiguous occurrences keep their prime count.
    """
    def occurrences(text):
        found = collections.defaultdict(list)
        for match in TABLE_PROSE_APOSTROPHE_RE.finditer(text):
            word = match.group(0)
            if word.count("'") + word.count("’") != 1:
                continue
            key = word.lower().replace("’", "'")
            found[key].append((match, word))
        return found

    before, after = occurrences(native), occurrences(read)
    native_spans, read_spans = [], []
    for key in before.keys() & after.keys():
        for (native_match, native_word), (read_match, read_word) in zip(before[key], after[key]):
            if "’" in native_word and "'" in read_word:
                read_spans.append(read_match.start() + read_word.index("'"))
            elif "'" in native_word and "’" in read_word:
                native_spans.append(native_match.start() + native_word.index("'"))
    return native_spans, read_spans


def table_cell_symbols(text, prose_apostrophes=()):
    """Mathematical symbols of a cell, with common LaTeX and PDF writings canonicalized.

    ``prose_apostrophes`` contains only the ASCII offsets paired by
    :func:`prose_apostrophe_spans`; all other apostrophes retain their prime meaning.
    """
    text = table_cell_text(text)
    for offset in sorted(prose_apostrophes, reverse=True):
        if 0 <= offset < len(text) and text[offset] == "'":
            text = text[:offset] + "’" + text[offset + 1:]
    symbols = read_symbols(text)
    # An unpaired superscript en dash still counts as a bar: omitting the bar must not
    # become acceptable merely because the matching \bar command is absent.
    symbols["¯"] += len(TABLE_BAR_DASH_RE.findall(text))
    for match in TABLE_LATEX_COMMAND_RE.finditer(text):
        for symbol in TABLE_LATEX_OPERATOR_SYMBOLS.get(match.group(1).lower(), ""):
            if symbol in TABLE_EXTRA_SYMBOLS:
                symbols[symbol] += 1
    for symbol in TAG_RE.sub(" ", text):
        if symbol in TABLE_EXTRA_SYMBOLS:
            symbols[symbol] += 1
    return symbols


def fraction_evidence(text):
    return bool(re.search(r"<br\s*/?>|/|(?<!\\)\\[dt]?frac(?![A-Za-z])", text, re.I))


def operator_evidence(text):
    return any(word in OPERATORS for word in all_words(text))


def table_notation_compatible(native, read):
    """Whether every command is known notation, with evidence for semantic commands."""
    for text, other in ((native, read), (read, native)):
        for match in TABLE_LATEX_COMMAND_RE.finditer(table_cell_text(text)):
            name = match.group(1).lower()
            if name in TABLE_STYLE_COMMANDS or name in GREEK or name in TABLE_LATEX_OPERATOR_SYMBOLS:
                continue
            if name in TABLE_FRACTION_COMMANDS and fraction_evidence(other):
                continue
            if name == "operatorname" and operator_evidence(other):
                continue
            return False
    return True


def hyphenation_evidence(text):
    return bool(re.search(r"[A-Za-z]-\s*<br\s*/?>", text, re.I))


def clipped_header_completion(native, read):
    """Whether ``read`` only restores one or two capital letters clipped from a header.

    This is intentionally not a general spelling correction: both cells must be single
    uppercase alphabetic words, the native word must be an exact suffix, and the caller
    must also establish that the cell is in the header row.
    """
    native, read = native.strip(), read.strip()
    prefix = read[:-len(native)] if native and read.endswith(native) else ""
    return (len(native) >= 4 and native.isalpha() and read.isalpha()
            and native.isupper() and read.isupper() and prefix.isalpha() and prefix.isupper()
            and 1 <= len(prefix) <= 2)


def header_completion_evidence(native, read, expected):
    """Whether the PDF's own words demonstrate a narrow clipped-header completion."""
    if expected is None or not clipped_header_completion(native, read):
        return False
    native_words = set(table_cell_words(native, canonical=False))
    read_words = set(table_cell_words(read, canonical=False))
    return (bool(read_words) and all(word in expected for word in read_words)
            and any(word not in expected for word in native_words))


def table_cell_compatible(native, read, header=False, expected=None):
    """Whether a cell keeps its words, symbols, and supported notation."""
    if header and header_completion_evidence(native, read, expected):
        return True
    if not table_notation_compatible(native, read):
        return False
    native_text, read_text = table_cell_pair_text(native, read)
    before, after = table_cell_words(native_text), table_cell_words(read_text)
    if before != after and "".join(before) != "".join(after):
        return False
    # Pair only the same prose word occurrences; a prime elsewhere in the cell remains
    # visible (notably when a cell contains both Young’s and a mathematical x′).
    native_apostrophes, read_apostrophes = prose_apostrophe_spans(native_text, read_text)
    native_symbols = table_cell_symbols(native_text, native_apostrophes)
    read_symbols = table_cell_symbols(read_text, read_apostrophes)
    if native_symbols == read_symbols:
        return True
    if table_cell_has_formula(native) or table_cell_has_formula(read):
        return False
    # Outside marked formulas, only a hyphen at a PDF line break can be prose repair.
    if hyphenation_evidence(native) or hyphenation_evidence(read):
        return (set(native_symbols - read_symbols) <= {"−"}
                and set(read_symbols - native_symbols) <= {"−"})
    return False


def table_structure_refusal(native, table, expected=None):
    """Why the rows or columns of a reading cannot be aligned with the PDF's; empty if they can.

    A cell key holds its ordered words, formula status, canonical symbols, and command names.
    If the same keys occupy different coordinates, their row/column permutation is proven. Every
    changed key is checked for compatible words, symbols, and supported notation; a compatible
    cell at another changed coordinate makes the alignment ambiguous, so the PDF wins instead of
    guessing a row or column. An incompatible coordinate without such an alternative is reported
    as incompatible content or notation, not as a spatial ambiguity. Legitimate notation changes
    can therefore pass without allowing added prose or a different operator. A clipped header
    additionally needs the PDF counter's evidence for its completed word.
    """
    before, after = table_rows(native), table_rows(table)
    if not before or len(before) != len(after) or any(len(a) != len(b) for a, b in zip(before, after)):
        return ""
    raw_native = {(r, c): cell for r, row in enumerate(before) for c, cell in enumerate(row)}
    raw_read = {(r, c): cell for r, row in enumerate(after) for c, cell in enumerate(row)}
    native_cells, read_cells = {}, {}
    for position, native_cell in raw_native.items():
        native_cells[position], read_cells[position] = table_cell_pair_text(
            native_cell, raw_read[position])

    def alignment_key(cell):
        # Formula notation may change in place, but a formula moving to a plain cell (or the
        # reverse) is structural evidence, not a spelling variant.
        return tuple(table_cell_words(cell)), bool(TABLE_FORMULA_RE.search(cell))

    def semantic_key(cell):
        return tuple(table_cell_words(cell)), tuple(sorted(table_cell_symbols(cell).items()))

    def key(cell):
        commands = tuple(sorted(match.group(1).lower() for match in TABLE_LATEX_COMMAND_RE.finditer(cell)))
        return alignment_key(cell), semantic_key(cell)[1], commands

    native_alignment = {position: alignment_key(cell) for position, cell in native_cells.items()}
    read_alignment = {position: alignment_key(cell) for position, cell in read_cells.items()}
    if (collections.Counter(native_alignment.values()) == collections.Counter(read_alignment.values())
            and any(native_alignment[position] != read_alignment[position] for position in native_cells)):
        return "with rows or columns permuted"
    native_keys = {position: key(cell) for position, cell in native_cells.items()}
    read_keys = {position: key(cell) for position, cell in read_cells.items()}
    changed = {position for position in native_cells if native_keys[position] != read_keys[position]}
    native_semantic = {position: semantic_key(cell) for position, cell in native_cells.items()}
    read_semantic = {position: semantic_key(cell) for position, cell in read_cells.items()}

    def indistinguishable(source, target):
        # Repeated identical cells can be exchanged without changing either reading. Their
        # coexistence is not evidence of an alternative spatial alignment.
        return (native_alignment[source] == native_alignment[target]
                and read_alignment[source] == read_alignment[target]
                and native_semantic[source] == native_semantic[target]
                and read_semantic[source] == read_semantic[target])

    def alternative(source, targets):
        return any(target != source and not indistinguishable(source, target)
                   and table_cell_compatible(native_cells[source], read_cells[target],
                                             header=target[0] == 0, expected=expected)
                   for target in targets)

    compatible = {source: table_cell_compatible(native_cells[source], read_cells[source],
                                                header=source[0] == 0, expected=expected)
                  for source in changed}
    # An incompatible coordinate is called ambiguous only when another changed coordinate
    # offers a real alternative for that same native cell. Otherwise the content itself is
    # incompatible; it must not be misreported as a possible row/column movement.
    for source in sorted(changed):
        if not compatible[source]:
            if alternative(source, changed):
                return "with an ambiguous row/column alignment"
            return "with incompatible cell content or notation"
    semantic_changed = {position for position in changed
                        if native_semantic[position] != read_semantic[position]}
    for source in sorted(semantic_changed):
        if alternative(source, semantic_changed):
            return "with an ambiguous row/column alignment"
    return ""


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
    # Without its "|---|" line, Markdown does not draw the table: the note would show its pipes as
    # text. A second one would be a row of dashes in the middle. One set lower than under the first
    # row (a head cut in two) still gives its rows with formulas, but never replaces the whole table.
    rules = [i for i, line in enumerate(lines) if TABLE_RULE_RE.fullmatch(line)]
    return "\n".join(lines) if len(lines) >= 3 and len(rules) == 1 and rules[0] > 0 else ""


def table_refusal(native, table, expected=None):
    """Why a model's reading of a table does not replace the PDF's; empty if it does.

    The word count is not enough: a model can slide a cell from one row to another
    without losing a single word. The shape and the row/column alignment must stay the same.
    """
    if not table:
        return "unusable"
    # The shape counts the columns of the first row only: a row with a cell less, or one slid into
    # the next, would keep it.
    widths = {len(table_cells(line)) for line in table.splitlines() if not TABLE_RULE_RE.fullmatch(line.strip())}
    if len(widths) > 1:
        return "with rows of different lengths"
    if table_shape(table) != table_shape(native):
        (rows, columns), (found_rows, found_columns) = table_shape(native), table_shape(table)
        return f"of a different shape ({found_rows} rows × {found_columns} columns instead of {rows} × {columns})"
    if not TABLE_RULE_RE.fullmatch(table.splitlines()[1].strip()):
        return "without its rule under the head"
    pdf_expected = expected
    expected = collections.Counter(table_words(native)) if expected is None else expected
    read = collections.Counter(table_words(table))
    missing = sorted((expected - read).elements())
    kind, reason = unfaithful(missing, sum(expected.values()))
    if kind:
        return f"{kind}, {reason}"
    # No more than lost: a value the table does not print, put in a cell, changes it as surely.
    added = sorted(word for word in (read - expected).elements() if word.isdigit())
    if added:
        return "unfaithful, it adds " + ("the numbers " if len(added) > 1 else "the number ") + " ".join(added[:6])
    return table_structure_refusal(native, table, pdf_expected)


def halfwidth(text):
    """Text where the full-width punctuation a model writes ("$\\beta$，material") is the Latin one."""
    text = re.sub(r"[ \t]*([，：；）])[ \t]*(?=(\|)?)",
                  lambda match: unicodedata.normalize("NFKC", match.group(1)) + ("" if match.group(2) else " "), text)
    return re.sub(r"[ \t]*（[ \t]*", " (", text)


def table_row_keys(markdown):
    """The normalized first-cell key of each row, excluding the Markdown rule."""
    return [norm(row[0]) if row else "" for row in table_rows(markdown)]


def table_row_permutation(native, table):
    """Whether the order of unique row keys proves a permutation."""
    before, after = table_row_keys(native), table_row_keys(table)
    native_positions, read_positions = collections.defaultdict(list), collections.defaultdict(list)
    for keys, positions in ((before, native_positions), (after, read_positions)):
        for index, key in enumerate(keys):
            if key:
                positions[key].append(index)
    common = {key for key, positions in native_positions.items()
              if len(positions) == 1 and len(read_positions.get(key, [])) == 1}
    # Too few common keys is not evidence of a permutation: merged rows can remove keys.
    # The per-row checks below still refuse duplicate, empty, or unfaithful candidate rows.
    return [key for key in before if key in common] != [key for key in after if key in common]


def rows_with_formulas(native, table):
    """The PDF's table, where each row a model reread with its formulas takes that reading.

    A model that reads a table whole often reshapes it: it runs a row whose first cell is
    empty ("EQ.0: Free") into the row above (27 tables of 105 in an LS-DYNA manual, 2026-12-08),
    or loses a sentence in one cell. Its rows with formulas can still be right. A row is taken
    when its normalized first cell names it once in each table, or its normalized second cell
    does when the first is empty in both readings. It must have as many cells and hold LaTeX;
    outside its LaTeX, it holds no word the PDF row does not, and each word of the PDF row it
    does not hold there is spelt by its LaTeX ("Ea", "$E_a$"). A cache row that combines a
    uniquely keyed native row and the following blank-first-cell continuation replaces both
    only when their combined cells pass the same checks; the ordinary one-row checks still
    apply otherwise. Returns the table, the number of rows taken, and the PDF words their
    LaTeX spells, which the word check cannot see. Only a permuted or ambiguous spatial
    alignment invalidates all rows: incompatible content is refused cell by cell without
    vetoing unrelated safe rows.
    """
    if table and table_shape(native) == table_shape(table):
        structural = table_structure_refusal(native, table)
        if structural in ("with an ambiguous row/column alignment", "with rows or columns permuted"):
            return native, 0, collections.Counter()
    if table_row_permutation(native, table):
        return native, 0, collections.Counter()

    def cells(line):
        return table_cells(line) if line.strip().startswith("|") else []

    def key(line):
        row = cells(line)
        if not row:
            return None
        # The key column is part of the identity: a blank first cell on only one side must
        # not make its second cell match the other side's first cell.
        column = 0 if row[0].strip() else 1
        if column == len(row):
            return None
        name = norm(row[column])
        return (column, name) if name else None

    def cell_spelt(native_cell, read_cell):
        if not table_cell_compatible(native_cell, read_cell):
            return None
        prose = collections.Counter(all_words(re.sub(r"\$[^$]*\$", " ", read_cell)))
        math = "".join(all_words(" ".join(re.findall(r"\$[^$]*\$", read_cell))))
        native_words = collections.Counter(all_words(native_cell))
        lacking = native_words - prose
        if prose - native_words or not all(word in math for word in lacking):
            return None
        return lacking

    def row_spelt(native_cells, read_cells):
        spelt_row = collections.Counter()
        for native_cell, read_cell in zip(native_cells, read_cells):
            lacking = cell_spelt(native_cell, read_cell)
            if lacking is None:
                return None
            spelt_row += lacking
        return spelt_row

    read = collections.defaultdict(list)
    for line in table.splitlines():
        read[key(line)].append(line)
    lines = native.split("\n")
    names = collections.Counter(key(line) for line in lines)
    out, taken, spelt = [], 0, collections.Counter()
    index = 0
    while index < len(lines):
        line = lines[index]
        name = key(line)
        candidates = read.get(name, [])
        other = candidates[-1] if candidates else ""
        eligible = bool(name and names[name] == 1 and len(candidates) == 1 and "$" in other)
        if eligible:
            native_cells, read_cells = cells(line), cells(other)
            if len(native_cells) == len(read_cells):
                continuation = name[0] == 0 and index + 1 < len(lines)
                if continuation:
                    next_line = lines[index + 1]
                    next_cells = cells(next_line)
                    continuation = (next_line.strip().startswith("|")
                                    and not TABLE_RULE_RE.fullmatch(next_line.strip())
                                    and bool(next_cells) and not next_cells[0].strip()
                                    and len(next_cells) == len(native_cells))
                if continuation:
                    # A continuation has no key of its own in the first cell. Combine every
                    # other cell with the corresponding cell above before applying the usual
                    # checks, so accepting the cache row cannot duplicate the flattened formula.
                    combined = [native_cells[0]] + [native_cells[column] + " " + next_cells[column]
                                                   for column in range(1, len(native_cells))]
                    spelt_row = row_spelt(combined, read_cells)
                    if spelt_row is not None:
                        out.append(other.strip())
                        taken += 1
                        spelt += spelt_row
                        index += 2
                        continue
                    # Extra continuation words make the ordinary cell comparison fail too;
                    # a compatible single row remains eligible when the cache did not merge it.
                spelt_row = row_spelt(native_cells, read_cells)
                if spelt_row is not None:
                    out.append(other.strip())
                    taken += 1
                    spelt += spelt_row
                    index += 1
                    continue
        out.append(line)
        index += 1
    return "\n".join(out), taken, spelt


def scripts_kept(native, table):
    """A model's table, the indices and exponents of the PDF set in the cells that hold its signs without them: a model
    writes "3.0×104" for "3.0 × 10<sup>4</sup>" (LS-DYNA Vol. II, p. 1731). No number is missing: "104" is the word of
    the PDF too. The spaces stay those of the reading, that the PDF often lacks after an exponent."""
    def signs(cell):
        """The signs of a cell, less its spaces, its emphasis and its last stop: [(sign, its script, its place)]."""
        found, script = [], ""
        for part in re.finditer(r"<br>|<(/?)(su[bp])>|[^\s_*]", cell.rstrip(" .")):
            if part[2]:
                script = "" if part[1] else part[2]
            elif part[0] != "<br>":  # "²" and "½" have their scripts
                whole = unicodedata.decomposition(part[0]).startswith(("<su", "<fr"))
                sign = part[0] if whole else unicodedata.normalize("NFKC", part[0]).translate({0x2212: "-", 0x2019: "'"})
                found += [(c, script, part.start()) for c in sign]
        return found

    def scripted(own, read):
        """A cell of the reading, with the scripts of the PDF's own cell."""
        theirs, ours = signs(own), signs(read)
        if TABLE_FORMULA_RE.search(read) or [sign for sign, _, _ in theirs] != [sign for sign, _, _ in ours]:
            return read
        runs = [(script, [place for _, (_, _, place) in run])
                for script, run in itertools.groupby(zip(theirs, ours), key=lambda pair: pair[0][1])]
        for script, places in reversed(runs):
            if script:
                first, end = places[0], places[-1] + 1
                read = f"{read[:first]}<{script}>{read[first:end]}</{script}>{read[end:]}"
        return read

    own, lines, rows = table_rows(native), table.split("\n"), []
    for i, line in enumerate(lines):
        if line.strip().startswith("|") and not TABLE_RULE_RE.fullmatch(line.strip()):
            rows.append((i, table_cells(line)))
    if [len(row) for row in own] != [len(row) for _, row in rows]:
        return table
    for before, (i, after) in zip(own, rows):
        kept = [scripted(a, b) for a, b in zip(before, after)]
        if kept != after:
            lines[i] = "|" + "|".join(kept) + "|"
    return "\n".join(lines)


def read_tables(pdf_page, page, text, model, ocr):
    """Has the tables with formulas of a page reread. Returns the text, the number of calls and of tables replaced.

    The direct reading flattens a fraction in a cell ("υr= υ<br>υ0"); a model gives it back
    in LaTeX. Its reading replaces the PDF's table only if it keeps its shape and its words.
    """
    calls = replaced = 0
    # Kept aside until every table is read: a call that fails on a later table leaves the page as
    # read in the PDF, and the words taken off what it must give back would hide words truly missing.
    notes, spelt_all = [], collections.Counter()
    for zone, native, expected in page.table_boxes.values():
        if text.count(native) != 1:
            notes.append("table with formulas not found in the text: left as read in the PDF")
            continue
        calls += 1
        answer, truncated = ocr(model, formula_png(pdf_page, zone), TABLE)
        table = "" if truncated else table_markdown(answer)
        refusal = table_refusal(native, table, expected)
        if refusal:
            table, taken, spelt = rows_with_formulas(native, table) if table else (native, 0, None)
            if not taken:
                notes.append(f"table with formulas left as read in the PDF: reading by {model} {refusal}")
                continue
            spelt_all += spelt
            notes.append(f"table with formulas partly reread: {taken} row(s) with formulas taken from "
                         f"the reading by {model}, the others left as read in the PDF; the whole reading "
                         f"was {refusal}")
        table, wrong = settle_roots(pdf_page, zone, scripts_kept(native, halfwidth(table)), model)
        notes += wrong
        text = text.replace(native, table)
        replaced += 1
    page.notes.extend(notes)
    if page.expected is not None:
        page.expected -= spelt_all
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
    ahead, foreseen = ahead_of(ocr), 0
    for done, (page, model) in enumerate(zip(todo, chosen), 1):
        scan = page.reader == UNREAD
        # As many pages under way as readings asked at once: this one and the next ones. Their images
        # are made here, PyMuPDF being used by one thread only, and no further ahead, to bound memory.
        while ahead and not unreachable and foreseen < min(len(todo), done - 1 + ahead.jobs):
            for png, kind in first_readings(doc[todo[foreseen].number - 1], todo[foreseen], dpi, zones, tables):
                if not kept(ocr, chosen[foreseen], png, kind):
                    ahead.ask(chosen[foreseen], png, kind)
            foreseen += 1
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
                    clean_model_output(text),
                    [repair_page_text(pdf_page, word[4]) for word in pdf_page.get_text("words")]))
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
            if unreachable and ahead:
                ahead.drop()
            continue
        report_ambiguity(page, pdf_page)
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
        if truncated and scan:
            # Nothing to measure a scan's reading against: a cut one would pass for the whole page,
            # and a program that trusts the exit code would take it as converted. The part read is
            # kept, but the page counts as a failed reading (exit 3). The cache keeps the cut answer:
            # read again, the same model would stop at the same place.
            page.failed = True
            page.notes.append(f"answer from {model} truncated: the end of the page is missing, "
                              "only another model (--scan-model) may read it whole")
        elif truncated:
            page.notes.append(f"answer from {model} truncated, the end of the page may be missing")
        if scan:
            if text:
                page.text, wrong = settle_roots(None, (), text, model)
                page.reader = model
                page.notes += strays + wrong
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
        text, wrong = settle_roots(pdf_page, tuple(pdf_page.rect), text, model)
        page.notes += wrong
        page.text, orphans = anchor_images(text, page.text, page.formula_boxes)
        page.reader = model
        page.structure = []  # the model wrote the tables itself: the direct reading's are gone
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
    # An underscore escaped by `delimited` is the title's own.
    lines = [line.replace(r"\_", "_") if isinstance(line, str) else line for line in lines]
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
    # A heading spelt a little differently from its bookmark, or without its number ("Vibration
    # Concepts and Methods" for "Chapter 1. Vibration Concepts and Methods", Adams). Never one with
    # a number the numbered bookmark lacks: "Chapter 2" is not "Chapter 1" misspelt but another
    # heading, nor is "Chapter 2.1" a "Chapter 1.2": a line's numbers, if it has any, are the
    # bookmark's, in the same order. The line is replaced only if the bookmark holds each of its
    # words: the check of the PDF's words is already done, a word lost here goes unseen. Otherwise
    # the bookmark goes above the line, which stays (an empty range).
    numbers = re.findall(r"\d+", title)
    near = [(similarity(key, text), i) for i, text in texts if 0.7 < len(text) / len(key) < 1.4
            and not (numbers and re.findall(r"\d+", lines[i]) not in ([], numbers))]
    if near and max(near)[0] >= 0.85:
        i = max(near)[1]
        dropped = collections.Counter(all_words(lines[i])) - collections.Counter(all_words(title))
        return (i, i) if dropped else (i, i + 1)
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
            out += ["", "#" * depth + " " + literal(" ".join(toc[line][1].split())), "", *marker]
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


def literal(title):
    """A title as the Markdown that displays it letter for letter.

    Written as it is, a bookmark "*KEY_010/*KEY_NAME" shows "KEY_010/" in italics and loses its
    asterisks: 344 of the 370 notes of a keyword manual, seen on 22/12/2026. A lone bracket
    ("Note] end") would close the label of a link, "<option>" would be a tag, "$" opens a
    formula in Obsidian. An underscore inside a word opens nothing and stays as it is: a search
    for "KEY_010" still finds the heading.
    """
    # A backslash escapes only a punctuation mark: before a letter ("ALE\\S-ALE") it is already literal.
    title = re.sub(r"\\(?=[!-/:-@\[-`{-~]|$)|[*`\[\]<$]", r"\\\g<0>", title)
    return re.sub(r"(?<![^\W_])_|_(?![^\W_])", r"\\_", title)


def link(filename, label):
    return f"[{literal(label)}]({urllib.parse.quote(filename)})"


def index_note(title, pdf, sections, toc, marked, report):
    """The entry note: contents linked to the files, and the conversion report."""
    opened = {section.bookmark: section for section in sections}
    lines = [f"# {literal(title)}", "", "## Contents", ""]
    if None in opened:
        section = opened[None]
        lines.append(f"- {link(section.filename, pathlib.Path(section.filename).stem)} — p. {section.page}")
    base, level = min((toc[index][0] for index in marked), default=1), -1
    for index in sorted(marked):
        depth, name, page = toc[index][:3]
        name = " ".join(name.split())
        label = link(opened[index].filename, name) if index in opened else literal(name)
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


def writable_folder(folder, what):
    """Refuses before any work a folder that cannot be made: a file stands on its path."""
    for place in (folder, *folder.parents):
        if place.exists():
            if not place.is_dir():
                raise NotADirectoryError(f"{place} is a file: {what} cannot be written in {folder}")
            return


def write_whole(path, content):
    """Writes a file aside, then puts it in place: a full disk or a stop leaves no file cut short.

    With --overwrite, a note is only ever replaced by a complete one. The file aside is hidden
    ("."), as Obsidian shows no such file, and is taken away if the writing fails.
    """
    partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        if isinstance(content, bytes):
            partial.write_bytes(content)
        else:
            partial.write_text(content, encoding="utf-8", newline="\n")
        # The file replaced keeps its mode and its owner, as writing into it did: a note of a vault
        # shared with other accounts must stay theirs to change.
        try:
            old = path.stat()
        except FileNotFoundError:
            pass
        else:
            os.chmod(partial, old.st_mode & 0o7777)
            if hasattr(os, "chown") and (old.st_uid, old.st_gid) != (partial.stat().st_uid, partial.stat().st_gid):
                try:
                    os.chown(partial, old.st_uid, old.st_gid)
                except PermissionError:
                    pass  # only root may give a file away: the owner then stays the writer
        partial.replace(path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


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
               or any(note != "blank page" for note in page.notes) or page.structure
               or any(record.get("ambiguous") for record in page.margin_lines)]
    (folder / "pages").mkdir(parents=True, exist_ok=True)
    data = {
        "pdf2md": __version__, "pdf": str(pdf), "output": str(report.out),
        "date": datetime.datetime.now().isoformat(timespec="seconds"),
        "code": report.code, "pages": report.pages, "files": files, "images": report.images,
        "bookmarks": report.bookmarks, "pdf_bookmarks": report.toc,
        "misplaced_bookmarks": [{"title": title, "page": number} for title, number in report.misplaced],
        "unread_pages": report.unread, "failed_readings": report.failed, "flagged_pages": [page.number for page in flagged],
        "to_read_whole": report.reread, "margin_lines": report.margin_lines, "letters_by_place": report.placed,
        "structure": [{"page": number, "kind": kind} for number, kind in report.structure],
        "details": [{"page": page.number, "reader": page.reader, "reason": page.reason, "notes": page.notes,
                     "structure": page.structure,
                     "missing_words": page.missing, "added_words": page.added, "margin_lines": page.margin_lines,
                     "files": by_page[page.number]} for page in pages],
    }
    write_whole(folder / "report.json", json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    escape = html.escape
    body = [f"<h1>Review of {escape(pdf.name)}</h1>",
            '<div class="summary">' + "<br>".join(escape(line) for line in report.lines()[:4])
            + f"<br>{len(flagged)} page(s) to review out of {report.pages}.</div>"]
    audit = margin_summary(report.margin_lines)
    if audit:
        body.append('<section><h2>Margin line audit</h2><ul>'
                    + "".join(f"<li>{escape(line)}</li>" for line in audit) + "</ul></section>")
    for page in flagged:
        name = f"pages/p{page.number:04d}.jpg"
        write_whole(folder / name, doc[page.number - 1].get_pixmap(dpi=REVIEW_DPI).tobytes("jpeg", jpg_quality=75))
        reader = page.reader if page.reader in ("pdf", UNREAD) else f"{page.reader} ({page.reason})"
        body.append(f'<section id="p{page.number}"><h2>p. {page.number} — {escape(reader)}'
                    f' — {escape(", ".join(by_page[page.number]))}</h2>')
        notes = page.notes + [STRUCTURE[kind].lower() for kind in dict.fromkeys(page.structure)]
        if notes:
            body.append('<ul class="notes">' + "".join(f"<li>{escape(note)}</li>" for note in notes) + "</ul>")
        if page.margin_lines:
            body.append('<ul class="notes">' + "".join(
                f'<li>margin {escape(record["action"])}: {escape(record["text"])} '
                f'({escape(record["reason"])})</li>' for record in page.margin_lines) + "</ul>")
        if page.missing:
            body.append(f'<p class="missing">PDF words missing: {escape(" ".join(page.missing))}</p>')
        if page.added:
            body.append(f'<p class="added">Words the PDF does not carry: {escape(" ".join(page.added))}</p>')
        body.append(f'<div class="sides"><img loading="lazy" src="{name}" alt="page {page.number}">'
                    f'<div class="text">{escape(page.text)}</div></div></section>')
    page_html = (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
                 f"<title>Review of {escape(pdf.name)}</title><style>{REVIEW_STYLE}</style>\n{REVIEW_MATH}</head>\n"
                 "<body>\n" + "\n".join(body) + "\n</body></html>\n")
    write_whole(folder / "review.html", page_html)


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
    # Before any work: an output found unwritable at the end would cost every model's reading.
    writable_folder(out / "images", "the notes and their images")
    if review:
        writable_folder(pathlib.Path(review) / "pages", "the review")
    if out.exists() and any(out.iterdir()) and not overwrite:
        raise FileExistsError(f"{out} exists and is not empty (--overwrite to write over it)")

    doc = pymupdf.open(pdf)
    try:
        placed = []
        try:
            placed = mend_fonts(doc)
        except FONT_ERRORS as error:
            log(f"Fonts left as the PDF gives them: {error}")
        return convert_document(doc, pdf, out, level, pages, ocr_pages, ocr, models, dpi, log, zones, review, tables,
                                placed)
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


def convert_document(doc, pdf, out, level, pages, ocr_pages, ocr, models, dpi, log, zones=True, review=None, tables=True,
                     placed=()):
    numbers = parse_pages(pages, doc.page_count) if pages else list(range(1, doc.page_count + 1))
    if not numbers:
        raise ValueError(f"no page to convert: the PDF has {doc.page_count}, --pages asks for \"{pages}\"")
    forced = set(parse_pages(ocr_pages, doc.page_count)) if ocr_pages else set()
    if ocr_pages and not forced & set(numbers):
        raise ValueError(f"--ocr-pages \"{ocr_pages}\" selects no converted page")
    toc = doc.get_toc()
    slug = slugify(pdf.stem)
    report = Report(out, pages=len(numbers), placed=list(placed))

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
        report.margin_lines = [record for page in ordered for record in page.margin_lines]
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
            # What draws no sign (SYMBOL_FONTS, TEXT_GLYPHS) has no width: MuPDF may see a space after it.
            page.text, found = displayable(delimited(re.sub("\u2060 ?", "", page.text)))
            page.structure += found + ["signs"] * (unreadable(page.text)[0] > 0)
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
            report.structure += [(page.number, kind) for kind in page.structure]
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
            write_whole(out / "images" / name, (pathlib.Path(tmp) / sources[name]).read_bytes())
        for filename, text in texts.items():
            write_whole(out / filename, text)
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
    service = args.api.lower()
    url, variable = SERVICES.get(service, (args.api, API_KEY_VARIABLE))
    if "://" not in url:
        raise ValueError(f"--api \"{args.api}\" is neither an address nor a known service ({', '.join(SERVICES)})")
    # The default models are Ollama's: a service does not know them under that name.
    only = given["formulas"] or given["scan"] or SERVICE_MODELS.get(service)
    if not only:
        raise ValueError("with --api, name the model with --formula-model or --scan-model "
                         "(one is enough for both)")
    key = environ.get(variable, "").strip()
    if not key and service in SERVICES:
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


def main(argv=None):
    # The Windows console is not UTF-8 by default: to set before argparse, which writes
    # the help and its errors.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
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
    parser.add_argument("--jobs", type=positive, default=1, metavar="N",
                        help="readings asked of the model at once (default: 1); for a remote service, or an "
                             "Ollama set to answer several requests at once")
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
    if ocr is not None and args.jobs > 1:
        ocr = Ahead(ocr, args.jobs)  # under the cache: a reading kept is not asked again
    if ocr is not None and not args.no_cache:
        ocr = Cached(ocr, args.cache or cache_folder(), cache_origin(args.api or args.ollama),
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
