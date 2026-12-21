[Version française](README.fr.md)

<h1 align="center">pdf2md</h1>

<p align="center">
  <b>Turns a PDF into Markdown notes, with its formulas in LaTeX.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Tested on Linux with Python 3.14" src="https://img.shields.io/badge/tested-Linux%20%C2%B7%20Python%203.14-informational">
  <img alt="A single file" src="https://img.shields.io/badge/a%20single%20file-pdf2md.py-success">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/before-after-dark.png">
    <img src="docs/images/before-after.png" width="760"
         alt="A passage of a physics textbook with two summation formulas, above the same passage as a Markdown note where the formulas are LaTeX rendered by MathJax.">
  </picture>
  <br>
  <sub>A page of <i>University Physics Volume 1</i> (OpenStax, CC BY 4.0), converted by pdf2md with <code>glm-ocr</code>.</sub>
</p>

pdf2md converts a manual, a guide or a textbook into a folder of Markdown notes, one file per
chapter, ready for [Obsidian](https://obsidian.md) or any Markdown tool.

- **The text comes from the PDF**, read by [pymupdf4llm](https://pymupdf.readthedocs.io/en/latest/pymupdf4llm/):
  exact and fast, no model needed.
- **The bookmarks give the structure**: headings, levels, and the split into files.
- **A vision model reads only what the text cannot give**: formulas, tables that carry
  symbols, scanned pages. Locally through Ollama, or through an OpenAI-compatible service.
- **The conversion checks itself**: every PDF word missing from the result, every word a
  model's reading of a whole page adds, and every page read by a model, is reported.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" width="100%"
       alt="The PDF gives its bookmarks and its text. The text and its layout go straight into the Markdown notes; only formulas, symbol tables and scanned pages go to a vision model, whose LaTeX takes their place. A word check then produces the report.">
</picture>

Each formula is cropped and read on its own; its LaTeX replaces the formula in the PDF's
text, and the text around it does not go through the model. Only scanned pages, and a page
whose formulas cannot be read one by one or that `--ocr-pages` names, are sent to the model
whole, text included: with `--api`, that text leaves the machine. A formula set inside a paragraph in a
math font needs no model: its LaTeX is written from the characters and strokes of the PDF.

## Quick start

With [uv](https://docs.astral.sh/uv/), nothing to install:

```
uv run pdf2md.py guide.pdf
```

Otherwise: `pip install -r requirements.txt`, then `python pdf2md.py guide.pdf`. Python 3.11 or
later: pymupdf4llm requires it. pymupdf4llm and PyMuPDF are pinned to the version tested: a new
one changes the text, so it comes in only after a comparison with `bench/replay.py`.

The models are only needed for formulas and scans:

```
ollama pull glm-ocr        # formulas and tables
ollama pull qwen3.6:35b    # scanned pages
```

## Usage

The examples write `pdf2md.py` for `uv run pdf2md.py` or `python pdf2md.py`.

```
pdf2md.py guide.pdf                          # the whole document, next to the PDF
pdf2md.py guide.pdf --pages 1-40 -o trial    # an excerpt, elsewhere
pdf2md.py guide.pdf --level 2                # one file per section
pdf2md.py guide.pdf --ocr no                 # no model at all
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
```

<details>
<summary><b>All options</b></summary>

| Option | Purpose |
| --- | --- |
| `-o`, `--output` | output folder (default: named after the PDF, next to it) |
| `--level N` | bookmark level that starts a new file (default 1) |
| `--pages 1-40,78` | pages to convert |
| `--ocr auto\|no` | let a model read formulas and scans, or never |
| `--ocr-pages 60-61` | pages to send whole to the model |
| `--formulas zones\|page` | read each formula on its own (default), or the whole page |
| `--tables zones\|pdf` | reread the tables that carry symbols (default), or keep the PDF's |
| `--ollama URL` | Ollama server (default `$OLLAMA_HOST`, or `http://localhost:11434`) |
| `--api SERVICE\|URL` | use `openrouter`, `scaleway`, `opencode`, or any OpenAI-compatible address |
| `--formula-model`, `--scan-model` | models to use (defaults: `glm-ocr`, `qwen3.6:35b`) |
| `--dpi` | resolution of figures and of pages sent to a model (default 150) |
| `--overwrite` | write over an existing folder |
| `--review DIR` | write `report.json` and `review.html` there |
| `--cache DIR`, `--no-cache` | where model readings are kept, or not at all |

Exit code: `0` converted, `1` error, `2` converted with unread pages, `3` converted but readings
by a model failed (those pages keep the PDF text, or the part of a scan read before the answer
was cut; the report says which, as does `report.json` with `--review`), `130` interrupted.

</details>

## What you get

```
guide/
  guide.md                      entry note: contents and conversion report
  1 - Introduction.md
  2 - Installation.md
  images/
```

- `<!-- p. 78 -->` marks each page of the PDF, to find the original. When a sentence runs on
  from one page to the next, the marker ends the line it cuts, so that the paragraph stays one.
- A paragraph the layout cut in two within a page, where a line holds taller marks such as
  the arrows of vectors, is whole again when its first part stops without ending its sentence
  and the second goes on with a small letter, right below it.
- Words a tight justification glued together ("asimultaneouspair": a PDF made by TeX writes
  no space character, it only moves the next word along) are cut apart where the PDF leaves
  a gap between them.
- Text that follows a subscript set lower at the start of a line ("D" then "AB") is marked
  superscript by MuPDF, and the direct reading glues its words
  ("<sup>becausethesetwovectorshavedifferentdirections</sup>"). Set as large as the text of the
  page and on the baseline of its line, it is text again, with the spaces of the PDF. A
  superscript proper is smaller, and stays one.
- A formula set inside a paragraph in a math font (STIX, those of TeX, MathTime…) is written in
  LaTeX between dollars, rebuilt from the characters and strokes of the PDF: indices and
  exponents, accents (the arrow of a vector, a bar, a dot), fractions and radicals, Greek
  letters and the styles of math alphabets, as in `$\vec{\mathbf{D}}_{AB}$` or
  `$\bar{v}=\frac{\Delta x}{\Delta t}$`. A letter in the italic of the text that carries an
  index is one too, in a paragraph that holds a math font (`$\frac{1}{2}m_{1}v_{1}^{2}$`). A
  number or a Greek letter alone stays text, a dollar sign of the text is escaped (`\$5`), and a
  formula that would leave a character of its own in the text stays text, as the PDF gives it.
- An underscore LaTeX draws as a rule rather than a character, which the direct reading takes
  for a strikethrough ("linear ~~e~~ lastic"), is put back: "linear_elastic".
- A heading set at the start of its paragraph ("4.1.7 OBSOLETE ALLOYS – Table 4.1.7
  includes…") takes its bookmark just before that paragraph, which stays whole.
- Running headers and footers keep the proven rules: exact recurrence on at least three pages,
  a number following the PDF page with the same offset on at least three pages, page numbers,
  and the current section's name. Explicit non-linear folios in margins are also recognized.
  Numbered lines removed by the page-offset rule are flagged for review, without a keyword
  blacklist. Every occurrence is recorded in `report.json` with `--review`; Markdown summaries
  are grouped by reason, not written as one note per page.
- Code listings (text in a monospaced font) stay in code blocks, line by line, even where
  the layout took some of their lines for list items.
- In a table, the words the direct reading runs together ("seeRemark"), cuts at a column
  ("|Card 2.T|his card is r|equired.|") or leaves hyphenated across the lines of a cell are
  mended against the words the PDF gives there. A row whose cells hold several lines is rebuilt
  from the lines of the PDF it is made of: a sentence in one cell, a row of values in its columns.
  A value centred over two columns and cut at their boundary ("|6|.5|") is whole again in the
  first.
- **Nothing is ever deleted** in the output folder, even with `--overwrite`.

## How models are used

- **Formulas** are cropped and read one by one. A formula that cannot be read sends the
  whole page to the model instead. A reading that lacks words, digits or symbols (Greek
  letters, primes, dots, bars, partials, signs) the PDF prints in the formula's zone (a lost term or
  line, a misread letter, a table taken for a formula) is read again at 150 dpi, then at 400 dpi, and the reading that lacks least is kept; one that
  still lacks something is flagged for review, in the report and by a `<!-- pdf2md: … -->`
  comment just before the formula, which says how many of the printed digits are lacking.
  What the PDF prints beside a formula, in the same zone, stays the PDF's: a label
  ("where", "EQ.0.0:") the model dropped is put back, and a sentence it wrote in the formula
  as run-together letters comes back in the PDF's words. A line of text the page already
  gives is neither looked for in the reading nor repeated in it; between two formulas the
  layout boxed together, it goes back between them. A line of text the layout took for a
  formula ("EQ.2.0: Linear hardening") is the PDF's, without a model. A
  reading that still loses a sentence sends the whole page to the model.
- **Tables** that carry formulas are reread by the formula model: a Greek letter next to an
  operator or set in italics counts, not one that names a quantity (ω for a density in a table
  of values). The reading replaces the
  PDF's table only if it has the same shape, every number of the PDF, loses at most 10 % of
  its words, and has a demonstrable row/column alignment. A proven permutation, an ambiguous
  spatial alternative, and incompatible cell content or notation keep the whole reading from
  replacing the PDF, with distinct notes. Only the two spatial refusals veto every fallback row;
  incompatible cells are refused individually. Failing that, its rows with formulas replace the
  PDF's one by one, each matched by a unique normalized first-cell key, or a unique second-cell
  key when the first cell is empty in both readings. It must have as many cells and keep the
  words of its row. A cache row that merges a native row and the following blank-first-cell
  continuation replaces both only when their combined cells pass the same checks; otherwise the
  ordinary one-row checks apply, without duplicating a flattened continuation. Added prose,
  unknown commands, and changes to recognized mathematical operators are refused. Paired prose
  apostrophes, full-width relation signs, evidenced line-break hyphenation, and the recognized
  `\circ`, `\dots`, `\ln` and `\sin` writings are compared by meaning, without hiding a prime elsewhere
  in the cell. A native superscript en dash is counted as a bar and is canonicalized only when
  the other reading has a matching `\bar`/`\overline`; `-` and `−` superscripts are not repaired. A clipped uppercase header is completed only in the header row, with an exact
  suffix, a one-or-two-letter capital prefix, and PDF words that contain the completed word but
  not the clipped fragment; without that counter evidence, the completion remains refused.
  This is not a complete LaTeX semantic proof or a general spelling correction: symbol counters
  do not establish operator order, and fraction or layout structures outside the recognized
  checks remain a review limit, not a guarantee of fidelity.
- **Tables merged by the layout** are split along the ruling lines of the page, without a
  model.
- **Scanned pages** are read whole by the scan model. An answer cut before its end keeps
  what was read, but the page counts as a failed reading (exit `3`): nothing on a scan
  measures what is missing. The cut answer is cached; only another model reads it again. A
  cut answer that holds nothing leaves the page unread (exit `2`).
- A page that has text and is read whole (fallback, `--ocr-pages`) keeps the PDF text if
  the reading loses more than 10 % of the words the PDF carries, or a single number. The
  measure is the PDF's words, not its direct reading, which writes the indices of a formula
  as a number ("v 20" for v₀²). An equation number the reading lost is put back from the PDF
  when the page has as many numbers as formulas; otherwise the report names it. A sentence
  the model wrote inside a displayed formula goes back to the text; a formula still holding
  a stray `$` is named in the report. The words of three letters or more that the reading
  holds and the page does not carry (a sentence the model invented, a paragraph read twice,
  but also the text of a figure the PDF holds as an image) are named in the report, without
  rejecting the reading. The figures extracted from the page go back where the model wrote a
  link of its own for them, if it wrote one per figure, otherwise after the line that
  preceded them in the PDF; a link that leads nowhere gives way to its text.
- **Scans with an OCR layer** (invisible text over a picture of the page) whose direct
  reading loses several words are read whole by the formula model. The layer is only an old
  reading of the image ("7" for "I"): the reading is kept unless it loses more than 10 % of
  the layer's words of three letters or more, a running head it leaves out aside; a lost
  number does not reject it. Its formulas do not count among the words the reading adds:
  the layer reads them as letters.

Readings are cached: an interrupted conversion, run again with the same command, resumes
without calling the model for pages already read. A cache that cannot be written (a full
disk) is reported once, and the conversion goes on without it.

### Which formula model

`glm-ocr`, the default, is a small model made for reading documents. On the formula bench
below, it reads more formulas exactly than any other model tried locally, in a few
seconds each.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-dark.svg">
  <img src="docs/images/bench-light.svg" width="100%"
       alt="Bar chart of formulas read exactly out of 29 by local models; the numbers are in bench/results.md.">
</picture>

Every measurement, local or remote, is in [`bench/results.md`](bench/results.md). They were
made with pdf2md 0.9.6 to 0.9.9; formula reading has changed since.

### Remote services

With `--api`, the pages a model reads **leave the machine** as images. The key is read from
the environment only:

| `--api` | Key |
| --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` |
| `scaleway` | `SCW_SECRET_KEY` |
| `opencode` | `OPENCODE_API_KEY` |
| an address | `PDF2MD_API_KEY` (optional) |

The model must accept images, and must be named with `--formula-model` or `--scan-model`.

## Reviewing a conversion

The "Conversion" section of the entry note lists the pages to check: those read by a
model, with the words a whole reading adds, those where PDF words are missing (with the
words), unread pages, and bookmarks not found. Pages that lose several words (of three letters or more) are given as an
`--ocr-pages` option, to have a model read them whole in a second run; a page whose whole
reading was already rejected is not. An index the PDF sets against its letter ("DAB" for D with
the index AB) counts as a word of its own where the readings write it apart: in a formula's
LaTeX, or set in a math font or in a style of its own, but not in a table. A power stays one
number ("10⁴" counts as 104). `--review DIR` adds `review.html`, each flagged page next to its
conversion, and `report.json` for a program. The latter's `margin_lines` list records every dropped
or ambiguous margin occurrence; ambiguous lines kept in the text also flag their page for review.
The Markdown report only groups these decisions by reason. Keep that folder outside a synced vault.

<p align="center">
  <img src="docs/images/review.png" width="760"
       alt="The review page: a summary of the conversion, then a flagged page shown as the PDF image next to its Markdown with rendered formulas, and the PDF words found missing.">
</p>

The word check cannot see a formula symbol, a scanned page, or a missing figure: review
the pages read by a model against the PDF.

## Limitations

- A character whose mathematical plane was cut is repaired only when its span or current-page context gives positive math-font evidence. Ambiguous Hangul/math characters are kept as printed and named in the report; unknown or custom fonts and conflicts on the same page may therefore remain unrepaired.
- A caption and a running line can have identical text, position and font. A numbered line that
  matches the page-offset rule may be dropped, but every removal is recorded in `margin_lines`
  and flagged for review. Other ambiguous numbering is kept and flagged; an exactly recurrent
  line is still dropped after three occurrences, with each removal recorded rather than silent.
- A formula inside a paragraph is rebuilt only when the paragraph holds a math font: a variable
  set alone in the italic of the text stays as the PDF text gives it, and so does a formula the
  layout takes for a picture, one the reading cannot write whole (a symbol the PDF gives no
  Unicode for), or one in a box that pymupdf4llm's own functions would not write again exactly
  as it did. `--ocr-pages` sends such a page to the model.
- Two consecutive tables without ruling lines stay merged.
- A PDF without bookmarks gives a single file.
- The figures of a scanned page are not extracted, nor are those of a scan with an OCR
  layer read whole; its captions may be lost with them.

## Formula bench

`bench/bench.py` measures a model on formulas, against references reviewed by hand
(`python bench/bench.py`, as `python bench/replay.py` below):

```
bench/bench.py seed NAME guide.pdf --pages 19,53    # first reading, to review
bench/bench.py review NAME -o review.html           # each formula next to its reference
bench/bench.py measure NAME --model glm-ocr         # exact formulas, differences, duration
```

The shipped reference, `openstax-physics-1`, covers 29 formulas from *University Physics
Volume 1* (OpenStax, CC BY 4.0, https://openstax.org/books/university-physics-volume-1).
Download the PDF from its `source` into `bench/local/`, which git ignores; a reference
refuses a PDF whose SHA-256 is not the one it records.

A new reference is written in `bench/local/`: it holds what the document prints, and most
documents cannot be published. `seed --public` writes it in `bench/references/`, for a
document whose license allows it; outside `bench/`, only the PDF's name is recorded.

Each measurement adds a row to [`bench/results.md`](bench/results.md), or to
`bench/local/results.md` for a reference kept local; `--no-record` leaves the table alone.
`--prompt` tries a model's own prompt (`""` for the image alone) before it is written into pdf2md;
`--think` lets an Ollama model reason before answering.

`bench/replay.py` replays a conversion from the cache of the models' readings, without a
model: a change to pdf2md is checked on hundreds of real pages in a few minutes, against a
snapshot taken before it.

```
bench/replay.py guide.pdf --pages 700-1000 --save bench/local/before.json
bench/replay.py guide.pdf --pages 700-1000 --against bench/local/before.json --show 812
```

It prints the counts of the report before and after (pages read by a model, notes by kind,
bookmarks not found), the pages whose text changed, and the notes that came or went. A
reading missing from the cache leaves its page as read in the PDF, and is counted.

## Development

```
pip install -r requirements-dev.txt
python -m pytest
```

The tests build their own PDFs and simulate the models.

## License

MIT. Its dependencies pymupdf4llm and PyMuPDF are under the AGPL (or a commercial licence
from Artifex). The images in `docs/images` show pages of *University Physics Volume 1*,
OpenStax, under CC BY 4.0.
