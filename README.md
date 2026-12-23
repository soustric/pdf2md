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

With [uv](https://docs.astral.sh/uv/), nothing to install, nor even to download:

```
uv run https://raw.githubusercontent.com/soustric/pdf2md/main/pdf2md.py guide.pdf
```

From a copy of the file, `uv run pdf2md.py guide.pdf` does the same. To have it as a command:

```
uv tool install https://github.com/soustric/pdf2md/archive/refs/heads/main.zip
pdf2md guide.pdf
```

`pipx install` takes the same address. Without uv:
`pip install -r requirements.txt`, then `python pdf2md.py guide.pdf`. Python 3.11 or
later: pymupdf4llm requires it. pymupdf4llm and PyMuPDF are pinned to the version tested: a new
one changes the text, so it comes in only after a comparison with `bench/replay.py`.

The models are only needed for formulas and scans:

```
ollama pull glm-ocr        # formulas and tables
ollama pull qwen3.6:35b    # scanned pages
```

## Usage

The examples write `pdf2md.py` for `uv run pdf2md.py`, `python pdf2md.py`, or `pdf2md` once installed.

```
pdf2md.py guide.pdf                          # the whole document, next to the PDF
pdf2md.py guide.pdf --pages 1-40 -o trial    # an excerpt, elsewhere
pdf2md.py guide.pdf --level 2                # one file per section
pdf2md.py guide.pdf --ocr no                 # no model at all
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
pdf2md.py guide.pdf --api mistral --jobs 4   # Mistral OCR, four readings at once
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
| `--api SERVICE\|URL` | use `openrouter`, `scaleway`, `opencode`, `mistral`, `mistral-eu`, or any OpenAI-compatible address |
| `--formula-model`, `--scan-model` | models to use (defaults: `glm-ocr`, `qwen3.6:35b`) |
| `--jobs N` | readings asked of the model at once (default 1) |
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

- `<!-- p. 78 -->` marks each page of the PDF, to find the original.
- **The direct reading is mended from what the PDF itself gives**, without a model: words a
  tight justification glued are cut apart, paragraphs and table rows the layout cut are whole
  again, a formula set inside a paragraph in a math font is written in LaTeX
  (`$\bar{v}=\frac{\Delta x}{\Delta t}$`), code listings stay in code blocks, a list of names
  facing their descriptions becomes a table, and running headers and footers are dropped,
  each removal recorded.
- **Nothing is ever deleted** in the output folder, even with `--overwrite`.

## How models are used

- **Formulas** are cropped and read one by one; the text around them stays the PDF's. A
  reading that lacks words, digits or symbols the PDF prints there is read again at other
  resolutions, and flagged for review if it still lacks something.
- **Tables** that carry formulas are reread. The reading replaces the PDF's table, or only
  its rows with formulas, when it keeps the table's shape, its numbers and its words.
- **Scanned pages** are read whole by the scan model. An answer cut before its end counts
  as a failed reading (exit `3`).
- **A page with text that is read whole** (a formula that cannot be read alone,
  `--ocr-pages`, a scan with an OCR layer) keeps the PDF text if the reading loses a number,
  or more than 10 % of the words.

[`docs/details.md`](docs/details.md) gives each of these rules, and each repair of the direct
reading, with its limits.

Readings are cached: an interrupted conversion, run again with the same command, resumes
without calling the model for pages already read. A cache that cannot be written (a full
disk) is reported once, and the conversion goes on without it.

### Which formula model

`glm-ocr`, the default, is a small model made for reading documents. On the [formula bench](bench/README.md),
it reads more formulas exactly than any other model tried locally, in a few
seconds each.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-dark.svg">
  <img src="docs/images/bench-light.svg" width="100%"
       alt="Bar chart of formulas read exactly out of 29 by local models and by Mistral OCR; the numbers are in bench/results.md.">
</picture>

Every measurement, local or remote, is in [`bench/results.md`](bench/results.md). Those of
the chart were made with pdf2md 0.9.6 to 0.9.9, but for Mistral OCR (0.9.53); formula reading has
changed since.

### Remote services

With `--api`, the pages a model reads **leave the machine** as images. The key is read from
the environment only:

| `--api` | Key | Model when none is named |
| --- | --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` | |
| `scaleway` | `SCW_SECRET_KEY` | |
| `opencode` | `OPENCODE_API_KEY` | |
| `mistral`, `mistral-eu` | `MISTRAL_API_KEY` | `mistral-ocr-latest` |
| an address | `PDF2MD_API_KEY` (optional) | |

The model must accept images. Where the service has none of its own, name it with
`--formula-model` or `--scan-model`.

- **Mistral OCR** is made for reading documents: it takes the image alone and returns its
  Markdown, at a price per page. `mistral-eu` is the address that keeps the pages in the
  European Union. Its readings go through the same checks as any model's. On the formula
  bench it reads 21 of 29 lone formulas exactly, and 23 when it is given the whole page, in 2
  to 3 seconds a page, against 26 for `glm-ocr` in 31 seconds; asked for one formula, it
  answers with the text around it when the zone holds some, and that reading is refused.
- **Scaleway**'s `lightonocr-3-0.8b` is asked with the image alone, the only request it
  accepts, but is not one to rely on here: none of 29 lone formulas on the bench, and on eight
  whole pages of the same textbook it lost 4 to 15 % of the words, numbers among them, depending
  on the resolution. Nothing measures the reading of a scan: prefer a general model there.
- **`--jobs 4`** asks four readings at once, where a service answers several: the pages are
  still worked on in order, and the result is the same. Only the first reading of each formula,
  table or page is asked ahead, so the gain depends on how many are read again: 34 s down to
  22 s on seven pages of formulas at Scaleway. A service that answers 429 wants fewer.

## Reviewing a conversion

The "Conversion" section of the entry note lists the pages to check: those read by a
model, with the words a whole reading adds, those where PDF words are missing (with the
words), unread pages, and bookmarks not found. It also counts, by page, the drawn tables the conversion
did not give as drawn: left as pictures, written as plain text, or written with other cells than
the ruled ones. Pages that lose several words (of three letters or more) are given as an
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

`bench/bench.py` measures a model on formulas, against references reviewed by hand, and
`bench/replay.py` replays a conversion from the cache of the models' readings, to check a
change to pdf2md on hundreds of real pages without a model: see
[`bench/README.md`](bench/README.md).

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
