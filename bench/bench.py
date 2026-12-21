"""pdf2md test bench: judges a model on the formulas, not only on the words.

A word count sees neither a badly closed root nor a lost sign. This bench compares the
LaTeX a model returns for each formula with a reference reviewed once by a human.

    bench.py seed NAME PDF --pages 19,53           # reads the formulas, writes local/NAME.json
    bench.py review NAME -o review.html            # each formula next to its reference, to review
    bench.py measure NAME --model glm-ocr          # scores a model: time, exact formulas
    bench.py measure NAME --api scaleway --model mistral-small-3.2-24b-instruct-2506 --formulas page

Each measurement adds a row to bench/results.md, or to bench/local/results.md for a
reference that is not public.

NAME is a reference name, looked up in bench/references/ then in bench/local/ (git-ignored,
for references built on documents that cannot be published), or the path of a JSON file.
A new reference goes to bench/local/; only `seed --public` writes it in bench/references/.
A reference is corrected by hand in its file, then marked "reviewed": true.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import difflib
import hashlib
import html
import json
import os
import pathlib
import re
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pdf2md  # noqa: E402
import pymupdf  # noqa: E402

BENCH = pathlib.Path(__file__).resolve().parent
REFERENCES = BENCH / "references"
LOCAL = BENCH / "local"
RESULTS = "results.md"
RESULTS_HEAD = """# Formula bench results

One row per `bench.py measure`. "cache": the readings came from the cache, so the time
does not measure the model.

| Date | Reference | pdf2md | Model | Service | Formulas read | Exact | Mean score | s per page | Words lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
"""

# What changes the look of a formula without changing its meaning is not a mistake.
STYLE_RE = re.compile(r"\\(?:mathrm|mathbf|mathit|mathsf|boldsymbol|bm|text|textrm|textbf|textup|textit|textsf|"
                      r"operatorname)\s*"
                      r"\{([^{}]*)\}")
SPACING_RE = re.compile(r"\\(?:left|right|displaystyle|textstyle|scriptstyle|scriptsize|small|large|Large|"
                        r"quad|qquad|limits|nolimits|mathop|eqno|leqno|"
                        # a style left without braces applies to the next symbol: it is set aside too
                        r"bf|rm|it|sf|mathrm|mathbf|mathit|mathsf|boldsymbol|bm|boldmath)(?![A-Za-z])"
                        r"|(?<!\\)\\[,;!: ]|~")
# Models write the same layout in several ways: these are brought to one before comparing.
OLD_STYLE_RE = re.compile(r"\{\s*\\(bf|rm|it|sf)(?![A-Za-z])\s*([^{}]*)\}")  # {\bf v} is \mathbf{v}
EMPTY_DELIMITER_RE = re.compile(r"\\(?:left|right)\s*\.")  # \right. draws nothing
CASES_RE = re.compile(r"\\begin\s*\{cases\}")  # cases is an array opened by a brace
# An array, aligned or cases: the rows and their content count, not the name nor the alignment.
LAYOUTS = r"(?:array|aligned|align|alignat|gathered|gather|split|eqnarray|matrix|cases)\*?"  # not pmatrix: it draws
ENVIRONMENT_RE = re.compile(r"(?:\\\\\s*)?\\end\s*\{" + LAYOUTS + r"\}"
                            r"|\\begin\s*\{" + LAYOUTS + r"\}(?:\s*\{[lcr| ]*\})?|(?<!\\)&")
TAG_RE = re.compile(r"\\tag\*?\s*\{([^{}]*)\}")  # an equation number, \tag{12.7} or (12.7)
DOTS_RE = re.compile(r"\\(?:ldots|cdots|dotsc|dotsb|dots)(?![A-Za-z])|\.\s*\.\s*\.")
PRIME_RE = re.compile(r"\^\s*(?:\{\s*\\prime\s*\}|\\prime(?![A-Za-z]))")
ROW_SPACE_RE = re.compile(r"(?<=\\\\)\s*\[\s*-?[0-9.]+\s*(?:pt|em|ex|mm)\s*\]")  # "\\[10pt]": space between rows
HARPOON_RE = re.compile(r"\\overset\s*\{\s*\\(?:rightharpoonup|rightarrow|to)\s*\}")  # the book's vector arrow
CARET_RE = re.compile(r"\\overset\s*\{\s*\\wedge\s*\}")  # a caret set over a letter is its hat
# Commands whose braces delimit an argument; around anything else, braces only group.
ONE_ARGUMENT = {r"\sqrt", r"\vec", r"\hat", r"\bar", r"\dot", r"\ddot", r"\tilde", r"\widehat", r"\widetilde",
                r"\underline", r"\boxed", r"\check", r"\breve", r"\mathring"}
TWO_ARGUMENTS = {r"\frac", r"\binom", r"\overset", r"\underset", r"\stackrel"}
SAME = {r"\overline": r"\bar", r"\overrightarrow": r"\vec", r"\dfrac": r"\frac", r"\tfrac": r"\frac", r"\varepsilon": r"\epsilon",
        r"\le": r"\leq", r"\ge": r"\geq", r"\ne": r"\neq"}
TOKEN_RE = re.compile(r"\\[A-Za-z]+|\\.|\S")
BLOCK_RE = re.compile(r"\$\$(.+?)\$\$", re.S)
# Review page: the PDF's formula and its reference one under the other, at the same scale.
REVIEW_SCALE = 2.6  # screen pixels per page point: a 10-point body reads like 26 pixels
REVIEW_STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; margin: 2rem auto; max-width: 1200px; padding: 0 1rem;
       background: #f4f4f4; color: #1c1c1c; }
section { background: #fff; border: 1px solid #d5d5d5; border-radius: 8px; padding: 1.2rem 1.5rem; margin: 0 0 1.5rem; }
h2 { font-size: 1rem; margin: 0 0 .8rem; font-weight: 600; }
.number { display: inline-block; min-width: 2rem; padding: .1rem .5rem; margin-right: .5rem; border-radius: 1rem;
          background: #1c1c1c; color: #fff; text-align: center; }
.label { margin: 1rem 0 .3rem; font-size: .8rem; text-transform: uppercase; letter-spacing: .05em; color: #777; }
img { display: block; max-width: 100%; height: auto; }
.reference { font-size: 1.6rem; overflow-x: auto; padding: .3rem 0; }
.reference mjx-container { margin: 0 !important; text-align: left !important; }
details { margin-top: 1rem; color: #555; } summary { cursor: pointer; font-size: .85rem; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; margin: .5rem 0 0; }
"""


def tokens(latex):
    """The tokens of a formula, rid of style, spacing, layout and superfluous braces."""
    latex = latex.replace("$$", " ").strip().strip("$")  # two blocks of the same box read one after the other
    latex = OLD_STYLE_RE.sub(r"\\mathbf{\2}", latex)
    latex = EMPTY_DELIMITER_RE.sub(" ", latex)
    latex = CASES_RE.sub(r"\\{ ", latex)
    latex = ENVIRONMENT_RE.sub(" ", latex)
    latex = TAG_RE.sub(r"(\1)", latex)
    latex = DOTS_RE.sub(r" \\dots ", latex)
    latex = PRIME_RE.sub("'", latex)
    latex = HARPOON_RE.sub(r"\\vec", latex)
    latex = CARET_RE.sub(r"\\hat", latex)
    latex = ROW_SPACE_RE.sub(" ", latex)

    def unstyle(match):
        # In a subscript or superscript, braces carry meaning: "x^{EM}" is not "x^E M".
        before = latex[:match.start()].rstrip()
        return f"{{{match.group(1)}}}" if before.endswith(("^", "_")) else match.group(1)

    previous = None
    while previous != latex:  # a style may contain another
        previous, latex = latex, STYLE_RE.sub(unstyle, latex, count=1)
    found = [SAME.get(token, token) for token in TOKEN_RE.findall(SPACING_RE.sub(" ", latex))]
    # Braces only count if they delimit an argument or a script: "{x}" is worth "x", and so
    # is a group set with nothing to take it ("= {\frac a b}", "F_{kx} {\hat i}", dear to Qwen).
    kept, opened, second = [], [], None
    for token in found:
        if token == "{":
            before = kept[-1] if kept else ""
            needed = before in ("^", "_") or before in ONE_ARGUMENT or before in TWO_ARGUMENTS or second == len(kept)
            opened.append((len(kept), needed, before in TWO_ARGUMENTS))
            kept.append(token)
        elif token == "}" and opened:
            start, needed, first_of_two = opened.pop()
            if needed and len(kept) - start != 2:
                kept.append(token)
            else:
                del kept[start]
            second = len(kept) if first_of_two else None  # \frac{a}{b}: the next group is its second argument
        else:
            kept.append(token)
    return prime_first(kept)


def prime_first(found):
    """A prime set before or after a subscript prints the same: it is put before."""
    out = []
    for token in found:
        start = len(out) - 1
        if token == "'" and out and out[-1] == "}":
            depth = 0
            for start in range(len(out) - 1, -1, -1):
                depth += {"}": 1, "{": -1}.get(out[start], 0)
                if depth == 0:
                    break
        if token == "'" and start > 0 and out[start - 1] == "_":
            out.insert(start - 1, token)
        else:
            out.append(token)
    return out


def similarity(reference, reading):
    """From 0 to 1; 1 when the two formulas differ only in style."""
    a, b = tokens(reference), tokens(reading)
    return 1.0 if a == b else min(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 0.999)


def differences(reference, reading):
    """What separates a reading from its reference, in plain words: "expected → read"."""
    a, b = tokens(reference), tokens(reading)
    out = []
    for tag, i, j, k, m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append(f"\"{' '.join(a[i:j])}\" → \"{' '.join(b[k:m])}\"")
    return out


def best_match(reference, blocks):
    """On a whole page, formulas are not sorted by box: the most similar one answers."""
    return max(blocks, key=lambda block: similarity(reference, block), default="")


def reference_path(name, existing=True, public=False):
    """The file of a reference: a path as given, otherwise a name in references/, then in local/.

    A new one goes to local/, which git ignores, unless it is `public`: a reference holds what
    a document prints, and most documents cannot be published.
    """
    path = pathlib.Path(name)
    if path.suffix == ".json" or len(path.parts) > 1:
        return path
    candidates = [REFERENCES / f"{name}.json", LOCAL / f"{name}.json"]
    if existing:
        return next((candidate for candidate in candidates if candidate.exists()), candidates[0])
    return candidates[0] if public else candidates[1]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load(name):
    path = reference_path(name)
    if not path.exists():
        sys.exit(f"Error: no reference \"{name}\" (looked in {REFERENCES} and {LOCAL})")
    return json.loads(path.read_text(encoding="utf-8")), path


def open_pdf(args, data):
    """The reference's PDF: a relative path is read from bench/, then from bench/local/.

    A public reference records a PDF found outside bench/ by its name only: it is looked for in
    bench/local/, where git does not take it.
    """
    path = pathlib.Path(args.pdf or data["pdf"])
    if not path.is_absolute() and not args.pdf:
        path = next((place / path for place in (BENCH, LOCAL) if (place / path).exists()), BENCH / path)
    if not path.exists():
        source = f", download it from {data['source']}" if data.get("source") else ""
        sys.exit(f"Error: no PDF at {path} (--pdf to give its path{source})")
    # Another edition under the same name puts other formulas in the same zones: every reading
    # would be scored against formulas it was never shown.
    if data.get("sha256") and sha256(path) != data["sha256"]:
        sys.exit(f"Error: {path} is not the PDF of the reference (its SHA-256 differs)")
    return pymupdf.open(path)


def native_pages(doc, numbers):
    with tempfile.TemporaryDirectory() as tmp:
        pages, _ = pdf2md.read_native(doc, numbers, tmp, "bench", 150, lambda message: None)
    return pages


def reader(args):
    """pdf2md's reader, with its options: Ollama by default, --api for a service."""
    args.ocr, args.formula_model, args.scan_model = "auto", args.model, None
    try:
        ocr, models, notice = pdf2md.reader(args)
    except ValueError as error:
        sys.exit(f"Error: {error}")
    if notice:
        print(notice, flush=True)
    return ocr, models["formulas"]


def seed(args):
    path = reference_path(args.name, existing=False, public=args.public)
    if path.exists() and not args.overwrite:
        sys.exit(f"Error: {path} exists (--overwrite to start from scratch, reviews included)")
    ocr, model = reader(args)
    doc = pymupdf.open(args.pdf)
    numbers = pdf2md.parse_pages(args.pages, doc.page_count)
    pages = native_pages(doc, numbers)
    formulas = []
    for number in numbers:
        page = pages[number]
        print(f"p. {number}: {len(page.formula_boxes)} formula boxes", flush=True)
        # The formulas as pdf2md reads them: a box that holds lines of text gives one zone per formula.
        zones = [(index, zone) for index, parts in pdf2md.formula_pieces(page).items()
                 for kind, zone in parts if kind == "formula"]
        for index, zone in zones:
            text, _ = ocr(model, pdf2md.formula_png(doc[number - 1], zone), True)
            formulas.append({"page": number, "box": index, "zone": [round(value, 1) for value in zone],
                             "latex": pdf2md.block_formula(text), "reviewed": False})
    # Inside bench/, the PDF is recorded relative to it, so the reference works in any clone.
    # Outside, a published reference keeps only its name: a path says whose machine it was.
    pdf = args.pdf.resolve()
    where = pdf.relative_to(BENCH) if pdf.is_relative_to(BENCH) else pathlib.Path(pdf.name) if args.public else pdf
    data = {"pdf": where.as_posix(), "sha256": sha256(pdf), "pages": numbers, "seed": model, "formulas": formulas}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(formulas)} formulas written to {path}: to review, then to mark \"reviewed\"")


def review(args):
    data, path = load(args.name)
    doc = open_pdf(args, data)
    escape = html.escape
    rows = []
    for k, formula in enumerate(data["formulas"], 1):
        # The formula alone, without the white margin meant for the model, and enlarged from its size on
        # the page: shown at its size in pixels, a small formula is unreadable on a fine screen.
        zone = pymupdf.Rect(formula["zone"])
        png = doc[formula["page"] - 1].get_pixmap(dpi=pdf2md.ZONE_DPI, clip=zone).tobytes("png")
        image = "data:image/png;base64," + base64.b64encode(png).decode()
        width = round(zone.width * REVIEW_SCALE)
        state = "reviewed" if formula["reviewed"] else "to review"
        rows.append(
            f'<section id="f{k}"><h2><span class="number">{k}</span> p. {formula["page"]}, '
            f'box {formula["box"]} — {state}</h2>'
            f'<p class="label">In the PDF</p><img src="{image}" alt="formula {k}" style="width:{width}px">'
            f'<p class="label">Reference, as it is displayed</p>'
            f'<div class="reference">{escape(formula["latex"])}</div>'
            f'<details><summary>LaTeX</summary><pre>{escape(formula["latex"])}</pre></details></section>')
    done = sum(formula["reviewed"] for formula in data["formulas"])
    page = (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>References {escape(args.name)}</title>'
            f"<style>{REVIEW_STYLE}</style>\n{pdf2md.REVIEW_MATH}</head>\n"
            f"<body><h1>References \"{escape(args.name)}\"</h1>"
            f"<p>{len(rows)} formulas, of which {done} reviewed. For each: the PDF's formula, then just below "
            "the reference as it is displayed, at the same scale. A wrong reference is corrected in "
            f"<code>{escape(str(path))}</code>.</p>\n" + "\n".join(rows) + "\n</body></html>\n")
    args.output.write_text(page, encoding="utf-8", newline="\n")
    print(f"{len(rows)} formulas, of which {done} reviewed: {args.output}")


def measure(args):
    data, path = load(args.name)
    ocr, model = reader(args)
    if args.prompt is not None:
        # The model's own prompt, tried before it is written into pdf2md; "" sends the image alone.
        pdf2md.FORMULA_PROMPTS = {model.rsplit("/", 1)[-1]: args.prompt, **pdf2md.FORMULA_PROMPTS}
    if args.think:
        if args.api:
            sys.exit("Error: --think is for Ollama only")
        pdf2md.THINK = True
    if not args.no_cache:
        # A reading with reasoning is kept apart: the cache key does not know about it.
        folder = pathlib.Path(args.cache or pdf2md.cache_folder()) / ("think" if args.think else "")
        ocr = pdf2md.Cached(ocr, folder, pdf2md.cache_origin(args.api or args.ollama))
    doc = open_pdf(args, data)
    pages = native_pages(doc, data["pages"])
    by_page = {}
    for formula in data["formulas"]:
        by_page.setdefault(formula["page"], []).append(formula)
    results, seconds, lost, words, calls = [], 0.0, 0, 0, 0
    for number, formulas in by_page.items():
        started = time.monotonic()
        if args.formulas == "zones":
            readings = [pdf2md.block_formula(ocr(model, pdf2md.formula_png(doc[number - 1], f["zone"]), True)[0])
                        for f in formulas]
        else:
            png = doc[number - 1].get_pixmap(dpi=150).tobytes("png")
            text = pdf2md.clean_model_output(ocr(model, png)[0])
            missing, total = pdf2md.lost_words(pages[number].text, text)
            lost, words = lost + len(missing), words + total
            # A block answers one reference only: the closest one for two formulas would score twice.
            blocks, readings = BLOCK_RE.findall(text), []
            for formula in formulas:
                readings.append(best_match(formula["latex"], blocks))
                if readings[-1] in blocks:
                    blocks.remove(readings[-1])
        spent = time.monotonic() - started
        seconds += spent
        calls += len(formulas) if args.formulas == "zones" else 1
        exact = 0
        for formula, reading in zip(formulas, readings):
            score = similarity(formula["latex"], reading)
            exact += score == 1.0
            results.append({"page": number, "box": formula["box"], "reviewed": formula["reviewed"],
                            "score": round(score, 3),
                            "differences": differences(formula["latex"], reading) if score < 1 else [],
                            "reading": reading})
        print(f"p. {number}: {exact}/{len(formulas)} formulas exact, {spent:.0f} s", flush=True)
    for result in results:
        if result["score"] < 1:
            unsure = "" if result["reviewed"] else " (reference not reviewed)"
            print(f"  p. {result['page']}, box {result['box']}: {result['score']:.2f}{unsure} — "
                  + "; ".join(result["differences"][:4]))
    exact = sum(result["score"] == 1.0 for result in results)
    read = sum(result["reviewed"] for result in results)
    # Only a known service is named: an address may be private, and the table may be published.
    service = ("Ollama" if not args.api else args.api.lower() if args.api.lower() in pdf2md.SERVICES
               else "other API")
    summary = {"reference": path.stem, "model": model, "prompt": pdf2md.prompt_for(model, True), "think": args.think,
               "service": service, "formulas_read": args.formulas,
               "pdf2md": pdf2md.__version__, "readings": calls,
               "cached_readings": getattr(ocr, "hits", 0),
               "formulas": len(results), "exact": exact, "mean_score": round(sum(r["score"] for r in results)
                                                                             / max(len(results), 1), 3),
               "reviewed_references": read, "seconds": round(seconds, 1),
               "seconds_per_page": round(seconds / max(len(by_page), 1), 1)}
    if args.formulas == "page":
        summary["lost_words"], summary["words"] = lost, words
    print(f"{model}, formulas read by {args.formulas}: {exact}/{len(results)} exact, mean score "
          f"{summary['mean_score']:.3f}, {summary['seconds_per_page']:.0f} s per page"
          + (f", {lost} words lost out of {words}" if args.formulas == "page" else "")
          + (f" — {len(results) - read} references are not reviewed" if read < len(results) else ""))
    if args.output:
        args.output.write_text(json.dumps({"summary": summary, "details": results}, ensure_ascii=False, indent=1)
                               + "\n", encoding="utf-8", newline="\n")
    if not args.no_record:
        table = results_path(path)
        record(summary, table)
        print(f"Recorded in {table}")
    return summary


def results_path(reference):
    """A measurement goes to the published table only if its reference is published."""
    public = reference.resolve().parent == REFERENCES.resolve()
    return (BENCH if public else LOCAL) / RESULTS


def record(summary, table, today=None):
    """Adds a measurement as one row of a Markdown table, which is created with its head."""
    exact = f"{summary['exact']}/{summary['formulas']}"
    if summary["reviewed_references"] < summary["formulas"]:
        exact += f" ({summary['formulas'] - summary['reviewed_references']} unreviewed)"
    cached, readings = summary["cached_readings"], summary["readings"]
    speed = f"{summary['seconds_per_page']:.0f}"
    if cached and cached >= readings:
        speed = "cache"
    elif cached:
        speed += f" ({cached}/{readings} from cache)"
    lost = f"{summary['lost_words']}/{summary['words']}" if "lost_words" in summary else ""
    model, prompt = f"`{summary['model']}`", summary.get("prompt", pdf2md.DEFAULT_FORMULA_PROMPT)
    if prompt != pdf2md.DEFAULT_FORMULA_PROMPT:  # a model's own prompt is part of what was measured
        model += f", prompt `{prompt}`" if prompt else ", image alone"
    if summary.get("think"):
        model += ", with reasoning"
    cells = [(today or datetime.date.today()).isoformat(), summary["reference"], summary["pdf2md"],
             model, summary["service"], summary["formulas_read"], exact,
             f"{summary['mean_score']:.3f}", speed, lost]
    table.parent.mkdir(parents=True, exist_ok=True)
    new = not table.exists()
    with table.open("a", encoding="utf-8", newline="\n") as file:
        file.write((RESULTS_HEAD if new else "") + "| " + " | ".join(str(cell).replace("|", "\\|") for cell in cells)
                   + " |\n")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="pdf2md test bench on formulas.")
    commands = parser.add_subparsers(dest="command", required=True)

    def model_options(command):
        command.add_argument("--ollama", default=os.environ.get("OLLAMA_HOST") or "http://localhost:11434")
        command.add_argument("--api", metavar="SERVICE|URL")
        command.add_argument("--model", help="default: glm-ocr with Ollama")

    name_help = "reference name (in bench/references/, then bench/local/) or path of its JSON file"
    command = commands.add_parser("seed", help="reads the formulas of a PDF and turns them into references to review")
    command.add_argument("name", help=name_help)
    command.add_argument("pdf", type=pathlib.Path)
    command.add_argument("--pages", required=True)
    command.add_argument("--overwrite", action="store_true")
    command.add_argument("--public", action="store_true",
                         help="writes a new reference in bench/references/, published with the code, "
                              "rather than in bench/local/: only for a document that may be published")
    model_options(command)
    command.set_defaults(run=seed)

    command = commands.add_parser("review", help="writes a page where each reference is reviewed next to its formula")
    command.add_argument("name", help=name_help)
    command.add_argument("-o", "--output", type=pathlib.Path, required=True)
    command.add_argument("--pdf", type=pathlib.Path, help="if the PDF is no longer where the reference says")
    command.set_defaults(run=review)

    command = commands.add_parser("measure", help="scores a model against the references")
    command.add_argument("name", help=name_help)
    command.add_argument("--formulas", choices=["zones", "page"], default="zones")
    command.add_argument("--pdf", type=pathlib.Path)
    command.add_argument("--cache", type=pathlib.Path)
    command.add_argument("--no-cache", action="store_true")
    command.add_argument("-o", "--output", type=pathlib.Path, help="writes the details as JSON")
    command.add_argument("--think", action="store_true", help="lets the model reason before answering (Ollama only)")
    command.add_argument("--prompt", help="formula prompt to try instead of pdf2md's for this model (\"\" for none)")
    command.add_argument("--no-record", action="store_true",
                         help="does not add the measurement to the results table")
    model_options(command)
    command.set_defaults(run=measure)

    args = parser.parse_args(argv)
    pymupdf.set_messages(stream=sys.stderr)
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
