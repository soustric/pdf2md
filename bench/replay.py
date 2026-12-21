"""Replays a conversion from the cache of the models' readings: no model, no GPU.

A change to pdf2md is checked on hundreds of real pages in a few minutes, against a
snapshot taken before it: which pages change their text, their notes, their reader.

    replay.py PDF --pages 700-1000 --save before.json              # a snapshot
    replay.py PDF --pages 700-1000 --against before.json           # what changed since
    replay.py PDF --pages 700-1000 --against before.json --show 812  # the change of a page

The models, the address and the cache must be those of the conversion that filled the
cache (`--ollama`, `--api`, `--formula-model`, `--cache`, as for pdf2md). A reading the
cache does not hold is not asked of a model: its page is counted as missed and keeps
the PDF text, in both snapshots alike. The cache is only read.

A snapshot holds the converted text of each page: keep those of a document that cannot
be published in bench/local/, which git ignores.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import hashlib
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


class NotCached(Exception):
    """A reading the cache does not hold: pdf2md treats it as a model that failed."""


class CacheOnly(pdf2md.Cached):
    """The cache of pdf2md, which never calls a model and never writes."""

    def __init__(self, folder, origin):
        super().__init__(self.refuse, folder, origin)
        self.missed = 0

    def refuse(self, *args):
        self.missed += 1
        raise NotCached("not in the cache")


def pages_of(folder):
    """The converted text of each page, cut at the page markers of the notes."""
    texts = collections.defaultdict(list)
    for note in sorted(pathlib.Path(folder).glob("*.md")):
        # The heading that opens a note goes with the page its first marker names.
        page, held = None, []
        for line in note.read_text(encoding="utf-8").split("\n"):
            # A marker ends the line of a sentence that runs on from one page to the next.
            marker = re.search(r"(?:^| )<!-- p\. (\d+) -->$", line)
            if marker:
                if marker.start():
                    (texts[page] if page is not None else held).append(line[:marker.start()])
                page = int(marker.group(1))
                texts[page] += held
                held = []
            elif page is not None:
                texts[page].append(line)
            else:
                held.append(line)
    return {page: "\n".join(lines).strip() for page, lines in texts.items()}


def kind(note):
    """A note without its numbers and its details: "N PDF word(s) missing…"."""
    return re.sub(r"\d+", "N", note.split(":")[0])[:70]


def file_digest(path):
    """The SHA-256 of a file, read by blocks: a manual of several hundred megabytes stays on disk."""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot(pdf, pages, ocr, models):
    """Converts the pages into a temporary folder; returns what the conversion gave."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        report = pdf2md.convert(pdf, pathlib.Path(tmp) / "out", pages=pages, ocr=ocr, models=models,
                                log=lambda message: None)
        texts = pages_of(pathlib.Path(tmp) / "out")
    notes = collections.defaultdict(list)
    for page, note in report.notes:
        notes[str(page)].append(note)
    return {
        "pdf": pathlib.Path(pdf).name, "sha256": file_digest(pdf),
        "pages": pages, "version": pdf2md.__version__,
        "seconds": round(time.monotonic() - started), "hits": ocr.hits, "missed": ocr.missed,
        "bookmarks": report.bookmarks, "misplaced": [[title, page] for title, page in report.misplaced],
        "readers": {str(page): model for page, model, _ in report.by_model},
        "failed": report.failed, "notes": dict(notes),
        "text": {str(page): text for page, text in sorted(texts.items())},
    }


def summary(snap):
    """The counts of a snapshot, by line: what a change is judged on first."""
    counts = collections.Counter()
    counts["pages read by a model"] = len(snap["readers"])
    counts["pages missed in the cache"] = len(snap["failed"])
    counts["bookmarks not found"] = len(snap["misplaced"])
    for notes in snap["notes"].values():
        counts.update(kind(note) for note in notes)
    return counts


def compare(old, new):
    """The lines that say what changed from the snapshot `old` to `new`."""
    out = [f"{old['version']} -> {new['version']}, pages {new['pages']}"]
    if old["pages"] != new["pages"] or old["pdf"] != new["pdf"]:
        out.append(f"  not the same pages: {old['pdf']} {old['pages']} against {new['pdf']} {new['pages']}")
    # Two editions of a manual share a name: compared, every page would seem to change.
    if old.get("sha256") and new.get("sha256") and old["sha256"] != new["sha256"]:
        out.append("  not the same PDF: its SHA-256 differs")
    elif not (old.get("sha256") and new.get("sha256")):
        out.append("  a snapshot without SHA-256 (before pdf2md 0.9.41): the PDF is known by its name only")
    before, after = summary(old), summary(new)
    for name in sorted(before.keys() | after.keys(), key=lambda name: -max(before[name], after[name])):
        sign = " " if before[name] == after[name] else "*"
        out.append(f" {sign} {before[name]:5} -> {after[name]:<5} {name}")
    changed = sorted((int(page) for page in old["text"].keys() | new["text"].keys()
                      if old["text"].get(page) != new["text"].get(page)))
    out.append(f"  text changed on {len(changed)} page(s)" + (": " + pdf2md.spans(changed) if changed else ""))
    # The count of failed pages can stay the same while other pages fail: they are named.
    failed = (set(map(str, old["failed"])), set(map(str, new["failed"])))
    for page in sorted({*old["notes"], *new["notes"], *old["readers"], *new["readers"], *failed[0], *failed[1]},
                       key=int):
        gone = [note for note in old["notes"].get(page, []) if note not in new["notes"].get(page, [])]
        came = [note for note in new["notes"].get(page, []) if note not in old["notes"].get(page, [])]
        reader = (old["readers"].get(page, "pdf"), new["readers"].get(page, "pdf"))
        fails = (page in failed[0], page in failed[1])
        if gone or came or reader[0] != reader[1] or fails[0] != fails[1]:
            out.append(f"  p. {page}" + (f": read by {reader[0]} -> {reader[1]}" if reader[0] != reader[1] else "")
                       + (f"; reading failed: {'yes' if fails[0] else 'no'} -> {'yes' if fails[1] else 'no'}"
                          if fails[0] != fails[1] else ""))
            out += [f"    - {note}" for note in gone] + [f"    + {note}" for note in came]
    return out


def show(old, new, page):
    """The difference of one page's text, as a unified diff."""
    return list(difflib.unified_diff(old["text"].get(str(page), "").split("\n"),
                                     new["text"].get(str(page), "").split("\n"),
                                     f"p. {page} ({old['version']})", f"p. {page} ({new['version']})", lineterm=""))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("pdf", type=pathlib.Path)
    parser.add_argument("--pages", required=True, help="pages to replay, for example 700-1000,2013")
    parser.add_argument("--save", type=pathlib.Path, help="writes the snapshot into this file")
    parser.add_argument("--against", type=pathlib.Path, help="compares with this snapshot")
    parser.add_argument("--show", type=int, action="append", default=[], metavar="PAGE",
                        help="with --against, prints the change of this page's text")
    parser.add_argument("--ollama", default=os.environ.get("OLLAMA_HOST") or "http://localhost:11434",
                        help="address of the Ollama server that filled the cache")
    parser.add_argument("--api", metavar="SERVICE|URL", help="service that filled the cache")
    parser.add_argument("--formula-model")
    parser.add_argument("--scan-model")
    parser.add_argument("--cache", type=pathlib.Path, help=f"cache folder (default: {pdf2md.cache_folder()})")
    args = parser.parse_args(argv)
    pymupdf.set_messages(stream=sys.stderr)
    given = {"formulas": args.formula_model, "scan": args.scan_model}
    only = None if not args.api else given["formulas"] or given["scan"]
    if args.api and not only:
        parser.error("with --api, name the model with --formula-model or --scan-model")
    models = {role: given[role] or only or pdf2md.MODELS[role] for role in pdf2md.MODELS}
    ocr = CacheOnly(args.cache or pdf2md.cache_folder(), pdf2md.cache_origin(args.api or args.ollama))
    new = snapshot(args.pdf, args.pages, ocr, models)
    print(f"pdf2md {new['version']}, {new['pdf']} p. {new['pages']}: {new['seconds']} s, "
          f"{new['hits']} readings from the cache, {new['missed']} missed")
    if args.against:
        old = json.loads(args.against.read_text(encoding="utf-8"))
        print("\n".join(compare(old, new)))
        for page in args.show:
            print("\n".join(show(old, new, page)) or f"p. {page}: same text")
    else:
        for name, count in summary(new).most_common():
            print(f"  {count:5} {name}")
    if args.save:
        args.save.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Snapshot written to {args.save}")


if __name__ == "__main__":
    main()
