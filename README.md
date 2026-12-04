[Version française](README.fr.md)

# pdf2md

Converts a documentation PDF into a folder of Markdown notes: one file per chapter,
figures in place, headings taken from the original document. The goal is to make a help
file or a guide searchable from Obsidian, not to reproduce its layout.

The tool is a single file, `pdf2md.py`. It works the same way on Linux and on Windows,
run by hand or called by an agent (Claude Code, OpenCode).

## How it works

1. **The text is read from the PDF** by [pymupdf4llm](https://pymupdf.readthedocs.io/en/latest/pymupdf4llm/).
   This is exact and fast: 126 pages in under a minute, with no model and no GPU.
2. **The PDF bookmarks define the structure.** They give the headings, their level and
   how the document is split into files. Anything the layout takes for a heading without a
   bookmark to confirm it ("Note:", a caption, a numbered step) is turned back into bold.
3. **A vision model reads only what needs it**, through Ollama:
   - a detected formula — formulas in a PDF are often drawings, with no text: direct
     reading keeps only their number "(4.1)". Each formula is cropped and read on its own;
     the text of the page stays the PDF's;
   - a page without text, that is a scan: a large image with at most a few characters
     (a page number), or a drawing without text.

   A page that carries only a few words and no image ("Part II") keeps its text, and a
   blank page is only reported, even when listed in `--ocr-pages`: neither one takes up
   the model.
   Mathematical symbols written in the PDF text ("𝑝", "𝜎") are rendered as plain letters
   ("p", "σ"): otherwise PyMuPDF returns them truncated, as Korean characters.
4. **The conversion checks itself** and states what it could not do, in the entry note of
   the folder.

## Installation

Python 3.10 or later is required. The simplest way is [uv](https://docs.astral.sh/uv/),
which reads the dependencies declared at the top of the script and installs nothing in
the repository:

```
uv run pdf2md.py guide.pdf
```

Without uv, in a virtual environment:

```
# Linux
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python pdf2md.py guide.pdf

# Windows
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python pdf2md.py guide.pdf
```

Models are only needed for formulas and scans:

```
ollama pull glm-ocr        # 2.7 GB — pages with formulas
ollama pull qwen3.6:35b    # scanned pages
```

## Usage

```
pdf2md.py guide.pdf                                    # the whole document, next to the PDF
pdf2md.py guide.pdf --ollama http://localhost:11434    # with the models of an Ollama server
pdf2md.py guide.pdf --level 2                          # one file per "2.1" section
pdf2md.py guide.pdf --pages 1-40 -o trial              # an excerpt, elsewhere
pdf2md.py guide.pdf --ocr no                           # without any model
pdf2md.py guide.pdf --ocr-pages 60-61                  # have the model reread these pages
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
```

| Option | Purpose |
| --- | --- |
| `-o`, `--output` | output folder; by default a folder named after the PDF, next to it |
| `--level N` | bookmark level that starts a new file (default 1: one file per chapter) |
| `--pages 1-40,78` | pages to convert |
| `--ocr auto\|no` | `auto`: a model reads pages with formulas and pages without text; `no`: never |
| `--ocr-pages 60-61` | pages to submit whole to the formula model, even with no formula detected; error if none of them is converted |
| `--tables zones\|pdf` | `zones` (default): the model rereads only the tables that carry formulas; `pdf`: never |
| `--formulas zones\|page` | `zones` (default): the model reads each formula on its own; `page`: it rereads the whole page |
| `--ollama URL` | Ollama server (default: `$OLLAMA_HOST`, otherwise `http://localhost:11434`) |
| `--api SERVICE\|URL` | read through a remote service instead of Ollama: `openrouter`, `scaleway`, `opencode`, or the address of an OpenAI-compatible API |
| `--formula-model` | default `glm-ocr` with Ollama; must be named with `--api` |
| `--scan-model` | default `qwen3.6:35b` with Ollama; must be named with `--api` |
| `--dpi` | resolution of figures and of pages submitted to the model (default 150, at most 600) |
| `--overwrite` | write over an existing folder |
| `--review DIR` | write `report.json` and `review.html` to this folder; choose one outside a synced vault |
| `--cache DIR` | where to keep model readings (default: `$PDF2MD_CACHE`, otherwise `~/.cache/pdf2md`) |
| `--no-cache` | neither reuse nor keep any reading |

The French option names of versions before 0.9.0 (`--sortie`, `--niveau`, `--pages-ocr`,
`--formules`, `--tableaux`, `--modele-formules`, `--modele-scan`, `--ecraser`, `--revue`,
`--sans-cache`, and `--ocr non`) are still accepted but deprecated: they are hidden from
`--help`, and each use prints a one-line warning on stderr naming its English replacement.

Exit code: `0` converted, `1` error, `2` converted but some pages were not read, `130`
conversion interrupted (Ctrl-C).
A command-line error (missing or invalid argument) exits with code `1`; code `2` is
reserved for unread pages.

Standard output carries only the progress and the report; pymupdf4llm's messages go to
standard error.

While a model reads, which can take hours on a scanned PDF, each page is announced, then
its duration and an estimate of the remaining time, based on the pages already read by
the same model ("remaining ≈ 2 h 50 (31 p.)").

If Ollama does not answer, the conversion runs to the end with direct reading and says
so.

### Formulas, read one by one

On a page where formulas are detected, the model does not get the page: it gets each
formula, cropped at 300 dpi and padded with white, and its LaTeX replaces the image of the
formula in the PDF text.

- **The text does not go through the model**: it can be neither lost nor "corrected". The
  report lists these pages under "formulas, read one by one".
- **It is much faster**: measured on 2026-12-03 with `glm-ocr` on four pages of a
  technical manual (23 formulas), 68 s against 488 s for whole pages.
- **Accuracy is comparable** on the formulas checked against the image, provided the crop
  is padded with white: cropped tight against the edge, `glm-ocr` writes "V" for "∇" or
  breaks a "\times". A square root stays badly closed in both cases.
- **Words in a formula get their spaces back**: `glm-ocr` writes `\mathrm {i f} V`,
  which displays as "ifV". A space is restored around a lowercase word and before a
  remark in parentheses ("= 0 (Arrhenius)"), except in a subscript, a superscript or after
  a function name.
- **Formulas display as printed**: in an array, MathJax sets each cell in text style,
  the limits of a sum beside it and fractions small; each cell of an array holding a sum,
  an integral or a fraction gets `\displaystyle`. A long arrow over a single letter
  (`\overrightarrow{p}`) overhangs the "d" before it and becomes `\vec{p}`, separated from
  a differential "d" by a thin space.
- **Text inside a formula box stays the PDF's**: the layout sometimes puts a line of
  sentence in the box of the formula below it ("Now, we can sum all torques … of all
  external forces in a new reference frame:"). The box is split at such lines: they come
  from the PDF's text, and only the formulas between them go to the model. These lines
  also count in the word check, so a line lost this way is reported. A formula written
  inside such a line stays as the PDF gives it, without LaTeX.
- **Fallback**: a formula that is unreadable, truncated or has no place in the text makes
  the whole page go to the model, and the report says so.
- **What zones do not see**: an inline formula that the layout did not detect.
  `--ocr-pages` submits the whole page; `--formulas page` restores the old behaviour for
  the whole document.

### Tables wrongly merged

The layout often takes several consecutive tables for a single one: in a solver's input
manual, two keyword cards and the list of variables that follows them. Direct reading
returns them chopped up ("DESCRIPTIO | N", "ation of state I").

- **The ruling lines of the page say where each table starts.** A box that holds several
  ruled grids is split: each grid becomes a table, whose columns are its vertical lines,
  and the unruled text that separates or follows them becomes a two-column table (name,
  description), split at a vertical gap.
- **No model is involved**: the words are the PDF's, ordered by their position.
- **Spanning cells**: a Markdown table cannot make a cell span two columns. When the body
  of a card spans its cells (five variables under ten numbers), the table takes the
  columns of the body and the header gives the span: "1–2", "3–4".
- **Safeguard**: the split is kept only if it returns at least as many PDF words as the
  merged table, and no fewer numbers. Otherwise the table stays as read.
- Measured on 2026-12-04 on 61 pages of a technical manual, without a model: 19 boxes out
  of 53 merged several tables; after splitting, 86 tables instead of 53, and 88 PDF words
  missing instead of 259, with no page losing any.

### Tables with formulas

Direct reading returns a table of words correctly, but flattens whatever mathematics a
cell carries: "ωCvof product", "υr= υ<br>υ0". A table that carries symbols is therefore
cropped and reread on its own by the formula model, like a formula.

- **Only those tables are reread.** A table of words (the keyword cards of a solver
  manual) stays the PDF's, with no call to the model.
- **The model's reading replaces the PDF table only if it passes three checks**;
  otherwise the PDF table stays, and the report says why:
  - *shape*: same number of rows and columns. A model can slide a cell from one row to
    another, or drop a row, without the word count noticing;
  - *numbers*: no number from the PDF may be missing. In a table of values, "4.2788"
    read for ".42788" costs only one word in two hundred;
  - *words*: at most 10 % lost, measured against the words the PDF carries inside the
    table's box — not against direct reading, which glues words together
    ("ParameterZin") and keeps end-of-line hyphenation.
- A table returned as HTML (`glm-ocr`) is rewritten as Markdown; a merged cell gets it
  rejected.
- Measured on 2026-12-04 on 61 pages of a technical manual with Mistral (Scaleway), after
  splitting wrongly merged tables: one table reread on 12 pages, 2 readings rejected (a
  dropped row, a different shape), and "ωCvof product" becomes
  "$\omega C_{v}$ of product".
- `--tables pdf` leaves all tables as read from the PDF.

### Reviewing flagged pages

`--review DIR` writes, to a separate folder:

- `report.json` — the report for a program: version, exit code, files written, unread
  pages, and for each page its reader (`pdf`, a model, or unread), the reason, the
  notes, the PDF words missing and the files it appears in;
- `review.html` — each flagged page (read by a model, unread, or carrying a note), its
  image next to the converted text, with its notes and missing words. This is how to see
  what no word count sees: a badly closed square root, a lost sign;
- `pages/` — the images of these pages, at 110 dpi.

Formulas on the review page are rendered if the browser can reach MathJax (jsDelivr);
otherwise their LaTeX stays readable as is. Nothing is sent: the browser only loads the
script.

This folder must not be inside a synced vault: the page images would spread to every
device. Files it already holds under these names are overwritten.

### Resuming a conversion

Nothing is written to the output folder before the end. Each successful model reading is
therefore kept aside, in the cache: an interrupted conversion (Ctrl-C, server shutdown,
exhausted quota) is restarted with the same command and picks up the pages already read,
without calling the model. The progress announces them ("p. 19 taken from an earlier
reading").

- A reading is reused if the page renders the same image (same PDF, same `--dpi`), for
  the same model, at the same address (`--ollama` or `--api`) and with the same prompt.
  Changing any of them rereads the page.
- The cache is never in the output folder, which may be a synced vault. It holds only
  text, a few kilobytes per page, and nothing empties it: it has to be deleted by hand.
- A failure is not kept: a rejected or interrupted page will be read again.

### Through a remote service

`--api` replaces Ollama with a service that speaks the OpenAI API (`/chat/completions`).
**Pages read by a model then leave the machine**, as images: the tool reminds you of this
at startup. Pages read directly from the PDF are never sent.

| `--api` | Address | Variable holding the key |
| --- | --- | --- |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| `scaleway` | `https://api.scaleway.ai/v1` | `SCW_SECRET_KEY` |
| `opencode` | `https://opencode.ai/zen/v1` | `OPENCODE_API_KEY` |
| an address | as is | `PDF2MD_API_KEY`, optional |

```
export OPENROUTER_API_KEY=…
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
pdf2md.py guide.pdf --api http://localhost:11434/v1 --scan-model qwen3.6:35b
```

- The key is given only through the environment: as an argument, it would show in the
  process list.
- The default models are Ollama's: with `--api`, one must be named, under the name the
  service gives it. A single named model serves for both formulas and scans.
- The model must accept an image; at OpenCode, only those served by `/chat/completions`
  are suitable.
- Reasoning is turned off (`reasoning_effort: none`): otherwise a reasoning model spends
  its answer thinking and returns an empty page. A field that a model rejects (400) is
  removed and the page requested again.
- `lightonocr-3-0.8b`, at Scaleway, expects the page in another form (`file`): it cannot
  be used through `--api`.
- A transient refusal (429, 5xx) is retried four times, honouring `Retry-After`. A
  rejected key or exhausted credit (401, 402, 403) stops the reading: the remaining pages
  keep the PDF text, as when Ollama does not answer. The same goes for an exhausted quota,
  stopped without waiting, and for a 429 that persists through the four attempts: each
  remaining page would otherwise cost the same waits for the same refusal.
- Formulas that a model delimits with `\( … \)` or `\[ … \]` are rewritten as `$ … $` and
  `$$ … $$`, the only forms Obsidian displays. This also applies to Ollama.
- The safeguards are the same as with Ollama: a reading is rejected beyond 10 % of words
  lost, and pages read by a model are flagged in the report.

## Output

```
guide/
  guide.md                         entry note: linked contents, conversion report
  1 - Chapter 1 Introduction.md
  2 - Chapter 2 Steady-State.md
  images/
    guide-p0021-16.png             page 21, 16th box of the page
```

- The entry note is named after the folder. If a section would bear the same name (a PDF
  `3 - Installation.pdf` whose 3rd section is "Installation"), the section takes the
  suffix "(section)" rather than being overwritten.
- The result stays **where the conversion took place**. Moving it elsewhere is a separate
  operation: the folder moves as a block, its links are relative.
- Each file starts with the title of its bookmark; subheadings are counted from it.
- `<!-- p. 78 -->` marks each page change in the PDF. Invisible when reading in Obsidian,
  it lets you find the original page.
- Repeated headers and footers are not kept.
- The tool **never deletes anything** in the output folder, even with `--overwrite`: the
  folder may be inside a synced vault, where a deletion made outside Obsidian can be
  undone by another device. After converting again with a different `--level`, the files
  of the old split therefore remain next to the new ones.

## Workflow

1. **Convert.** On a large document, first try an excerpt (`--pages 1-30 -o trial`).
2. **Read the "Conversion" section of the entry note.** It lists:
   - pages read by a model — **review these first**, a model can be wrong without saying
     so;
   - pages where PDF words are missing from the converted text, with those words;
   - bookmarks whose title was not found on the page;
   - unread pages;
   - pages whose text was taken as is: direct reading had taken their single line for a
     footer;
   - links to a non-existent figure that a model had written, and which were removed;
   - blank pages.
3. **Review the flagged pages** against the PDF, and correct them by hand.
4. **Move** the folder to where it belongs.

### What the report does not say

The check compares the words of each PDF page with those of the converted text. It sees a
word that is lost, split ("TGRAD-MAG") or glued to its neighbour. It does not see:

- **a scanned page**: there is no text to compare against, hence no check;
- **a formula symbol**: it is not in the PDF text;
- **a badly split table** whose words are all present;
- **a missing or misplaced figure**.

## Models, measured

Tests of 2026-11-11, Ollama on an integrated GPU.

| Case | Model | Duration | Finding |
| --- | --- | --- | --- |
| page with formulas | `glm-ocr` | 30 s, 2 min on the first call | correct LaTeX, equation numbers kept |
| scanned page | `qwen3.6:35b` | 5 to 6 min | correct text, headings and tables; **invented the end of a sentence where the scan was masked**, even when told not to complete anything |
| scanned page | `glm-ocr` | ≈ 4 min | faster, but repeated mistakes ("mémoisés") and lost values |

`deepseek-ocr` failed on two pages out of three and is not used.

A page rendered at 150 dpi costs nearly 2,800 tokens: the tool asks Ollama for a context
of 16,384 tokens, otherwise the answer is truncated before the end of the page.

A model's reading of a page with formulas is accepted only if it returns at least 90 % of
the PDF words; otherwise the PDF text is kept and the report says so.
It is also rejected if a single number from the PDF is missing: a wrong value costs only
one word, and would pass under that threshold.
A Greek letter written in LaTeX (`\rho`) counts as the one the PDF carries ("ρ"): without
this, a page full of symbols was wrongly rejected (17 % of "lost words" on a page of a
technical manual, 6 % since 0.3.1).

## The formula bench

The safeguard counts words: it sees neither a badly closed square root, nor a dot added
over a symbol, nor a lost sign — three mistakes found on 2026-12-03 in readings that
nothing flagged. `bench/bench.py` judges a model on the formulas themselves, against
references reviewed once.

```
bench/bench.py seed NAME guide.pdf --pages 19,53     # reads the formulas, writes bench/references/NAME.json
bench/bench.py review NAME -o review.html            # each PDF formula next to its reference
bench/bench.py measure NAME --model glm-ocr          # correct formulas, differences, duration
bench/bench.py measure NAME --formulas page --api scaleway --model mistral-small-3.2-24b-instruct-2506
```

- A wrong reference is corrected by hand in `bench/references/NAME.json`, then marked
  `"reviewed": true`. Until it is, the measurement reminds you: seeded by a model, an
  unreviewed reference only measures resemblance to that model.
- Two formulas are considered equal when they differ only in style (`\mathrm`, `\left`,
  spacing, superfluous braces, `\overline` for `\bar`). Otherwise the measurement shows
  the difference: "`\nabla`" → "`V`".
- Limitation: two ways of writing the same structure (`cases` versus `array`, an equation
  in two blocks) count as a difference even though they display the same. The details let
  you judge.
- The reference shipped in `bench/references/`, `openstax-physics-1`, holds 29 formulas
  from 10 pages of *University Physics Volume 1* (OpenStax, CC BY 4.0; access for free at
  https://openstax.org/books/university-physics-volume-1). The PDF itself is not in the
  repository: download it from the `source` address the reference gives into
  `bench/local/`, or pass `--pdf`.
  References built on documents that cannot be published go in `bench/local/`, which git
  ignores.

## Known limitations

- **Formulas**: detection relies on pymupdf4llm's layout model. An inline formula in a
  paragraph can escape it — what remains is "= magnitude of the velocity vector" without
  the symbol. `--ocr-pages` submits the pages concerned whole to the model, which is then
  the only one able to render it.
- **Tables**: splitting wrongly merged tables relies on the ruling lines of the page. Two
  consecutive tables without lines stay merged, the caption of the second split across
  the columns. A cell that spans columns anywhere other than throughout the body of the
  table (a single row covering two columns) is put in one of the two, the other staying
  empty.
- **Scans**: the figures of a scanned page are not extracted, only the text is.
- **PDF without bookmarks**: a single file, with the headings the layout lets one guess.
  The same goes for an excerpt in which no page carries a bookmark; the report
  distinguishes it from a PDF that has none, and the file is called "Start of the extract"
  rather than "Front matter".
- **Printed table of contents**: it is converted like the rest, and therefore matches
  every search. The entry note replaces it: this file can be discarded.

## In an Obsidian vault

- Convert through the path the Obsidian client sees: if the vault is reachable by two
  paths (a share and the underlying disk, for instance), Obsidian may not notice what is
  written through the other one.
- Give the files to the account Obsidian runs under (for example `chown -R`), so it can
  modify them.
- With a synced vault, check that the files were uploaded, and move them through
  Obsidian, not through the file system.

## Development

```
pip install -r requirements-dev.txt
python -m pytest
```

The tests build their own PDF: no real document is required, nor Ollama, nor a key — the
remote service is simulated by a local server.

## License

pdf2md is released under the [MIT License](LICENSE).

Its dependencies pymupdf4llm and PyMuPDF are licensed under the AGPL (or a commercial
licence from Artifex): their terms apply to them, and to anything distributed with them.
