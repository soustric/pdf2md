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
  exact and fast, no vision model needed.
- **The bookmarks give the structure**: headings, levels, and the split into files.
- **A vision model reads only what the text cannot give**: formulas, tables that carry
  symbols, scanned pages. Locally through Ollama, or through a remote service.
- **The conversion checks itself**: every PDF word missing from the result is reported, and
  every page a model read.

## Quick start

With [uv](https://docs.astral.sh/uv/), nothing to install, nor even to download:

```
uv run https://raw.githubusercontent.com/soustric/pdf2md/main/pdf2md.py guide.pdf
```

A PDF of text needs nothing more. Formulas and scans are read by two models, by default
through [Ollama](https://ollama.com):

```
ollama pull glm-ocr        # formulas and tables
ollama pull qwen3.6:35b    # scanned pages
```

To have it as a command: `uv tool install https://github.com/soustric/pdf2md/archive/refs/heads/main.zip`
(`pipx install` takes the same address). Without uv: `pip install -r requirements.txt`, then
`python pdf2md.py guide.pdf`, with Python 3.11 or later.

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
- The entry note ends with the conversion report: the pages to check, and why.
- **Nothing is ever deleted** in the output folder, even with `--overwrite`.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" width="100%"
       alt="The PDF gives its bookmarks and its text. The text and its layout go straight into the Markdown notes; only formulas, symbol tables and scanned pages go to a vision model, whose LaTeX takes their place. A word check then produces the report.">
</picture>

- **Without a model**, the reading is mended from what the PDF itself gives: glued words cut
  apart, cut paragraphs and table rows made whole, a formula inside a paragraph written in
  LaTeX, code listings kept as code, running headers and footers dropped.
- **Each formula is cropped and read on its own**; the text around it stays the PDF's. Tables
  that carry formulas are reread, scanned pages are read whole.
- **The PDF text wins over a model's**: a reading that loses a number, or more than 10 % of the
  words, is rejected.
- **Readings are cached**: an interrupted conversion, run again, resumes where it stopped.

[`docs/details.md`](docs/details.md) gives each rule, with its limits.

## Models

`glm-ocr`, the default, is a small model made for reading documents. On the
[formula bench](bench/README.md), it reads more formulas exactly than any other model tried locally.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-dark.svg">
  <img src="docs/images/bench-light.svg" width="100%"
       alt="Bar chart of formulas read exactly out of 29 by local models and by Mistral OCR; the numbers are in bench/results.md.">
</picture>

Every measurement is in [`bench/results.md`](bench/results.md). Those of the chart were made
with pdf2md 0.9.6 to 0.9.9, but for Mistral OCR (0.9.53); formula reading has changed since.

With `--api`, what a model reads **leaves the machine** as images: formulas and tables one by
one, and whole pages, text included, for scans, for `--ocr-pages` and for a page whose formulas
cannot be read alone. The key is read from the environment only:

| `--api` | Key | Model when none is named |
| --- | --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` | |
| `scaleway` | `SCW_SECRET_KEY` | |
| `opencode` | `OPENCODE_API_KEY` | |
| `mistral`, `mistral-eu` | `MISTRAL_API_KEY` | `mistral-ocr-latest` |
| an address | `PDF2MD_API_KEY` (optional) | |

The model must accept images. Where the service has none of its own, name it with
`--formula-model` or `--scan-model`. `mistral-eu` keeps the pages in the European Union.

## Reviewing a conversion

The report lists the pages to check: those a model read, those where PDF words are missing
(with the words), and the pages left unread. `--review DIR` adds `review.html`, each flagged
page next to its conversion, and `report.json` for a program.

<p align="center">
  <img src="docs/images/review.png" width="760"
       alt="The review page: a summary of the conversion, then a flagged page shown as the PDF image next to its Markdown with rendered formulas, and the PDF words found missing.">
</p>

The word check cannot see a formula symbol, a scanned page, or a missing figure: review the
pages read by a model against the PDF.

## Limits

- A PDF without bookmarks gives a single file.
- Two consecutive tables without ruling lines stay merged.
- The figures of a scanned page are not extracted.
- A variable set alone in the italic of the text stays as the PDF text gives it.

The others are in [`docs/details.md`](docs/details.md#limits).

## Next to Marker and Docling

[Marker](https://github.com/datalab-to/marker) and
[Docling](https://github.com/docling-project/docling) are the tools to try first for a PDF without
bookmarks, a complex layout, a scan or another format: they find the structure with layout
models. Like pdf2md, both can take the text from the PDF itself, and neither rewrites it with an
LLM unless asked. pdf2md does less, for manuals with bookmarks:

- **Lighter**: one file, no PyTorch, no GPU; its layout models are the few megabytes that
  PyMuPDF carries.
- **Bookmarks** make the headings, their levels and the split into one note per chapter.
- **A word count**, page by page, of what the result lost.

This comes from their documentation, read in December 2026: the three have not been measured
against each other.

## Development

```
pip install -r requirements-dev.txt
python -m pytest
```

The tests build their own PDFs and simulate the models. pymupdf4llm and PyMuPDF are pinned: a
new version changes the text, so it comes in only after a comparison with `bench/replay.py`
([`bench/README.md`](bench/README.md)).

## License

MIT. Its dependencies pymupdf4llm and PyMuPDF are under the AGPL (or a commercial licence
from Artifex). The images in `docs/images` show pages of *University Physics Volume 1*,
OpenStax, under CC BY 4.0.
