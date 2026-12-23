# pdf2md — instructions for an agent

`README.md` says what the tool does and how to use it. This file says how to work on it.

## The repository

- `pdf2md.py` — the whole tool, in one file, so that it can be copied and run as is
  (`uv run pdf2md.py`). Do not split it into a package without a reason.
- `pyproject.toml` — only makes that file installable as the `pdf2md` command. It holds neither
  the version (`pdf2md.py`) nor the pinned dependencies (`requirements.txt`).
- `tests/test_pdf2md.py` — the tests. They build their own PDF and simulate the model.
- `bench/bench.py` — the formula bench, separate from the tool: it compares what a model
  reads with references reviewed by the maintainer (`bench/references/`). It needs the
  real PDF and a real model: it is not a test, it does not run with pytest. Only its
  formula comparison is tested (`tests/test_bench.py`).
- `bench/local/` is ignored by git: references built on documents that cannot be
  published (copyrighted manuals, private documents) go there, never in
  `bench/references/`.

## The rules

- **English** for commit messages, comments, docstrings, documentation and messages to
  the user, as well as for identifiers.
- `README.fr.md` is the French translation of `README.md`: when `README.md` changes,
  update `README.fr.md` in the same commit. The same holds for `docs/details.md` and
  `bench/README.md`, each with its `.fr.md`.
- `README.md` stays short: what the tool does and how to run it. A rule of the conversion,
  a repair of the direct reading, and their limits, go into `docs/details.md`.
- A commit says what it does, in the imperative: "Report lost words per page".
- A comment says why, not what the line does.
- Work on a branch; `main` is written only with the maintainer's agreement.
  **The clone may be shared between several agents and may have been left on `main`**:
  before the first commit, check `git branch --show-current`, and if it is `main`,
  create your branch first (`git switch -c name`). A commit made on `main` and then
  copied to a branch still leaves `main` modified.
- Run `python -m pytest` before proposing a merge, and say what it returns.

## What must not change without discussion

- **The tool deletes nothing in the output folder.** Images go through a temporary
  folder for that reason.
- **Bookmarks are the only source of structure.** A heading guessed from the layout does
  not create one. Only when no bookmark falls on the converted pages are the layout's
  headings kept, and the report says so.
- **The PDF text wins over a model's**: a reading that loses a number, or more than 10 % of
  the words (`MAX_LOSS`), is rejected, and everything a model has read is flagged in the
  report. A scan has no text to measure against: its reading is kept, and a cut one counts as
  a failed reading.
- No dependency beyond `pymupdf4llm` and the PyMuPDF it brings (declared too, since the code
  imports it): calls to Ollama or to a remote service go through `urllib`.
- **An API key is read only from the environment**: never from an argument, a file in
  the repository, a message or the report.

## Trying it on a real document

Never in an Obsidian vault: write to a temporary folder (`-o`). A run with a model keeps
the GPU busy for several minutes per page.
