[Version française](README.fr.md)

# Formula bench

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

Each measurement adds a row to [`bench/results.md`](results.md), or to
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
