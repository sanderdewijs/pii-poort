# Contributing

> **Never paste real text in an issue, pull request or test.** Not even one sentence, not even with
> the name removed. Report a missed name with an *invented* name of the same shape.
>
> **Plak nooit echte teksten in een issue, pull request of test.** Ook niet één zin, ook niet zonder
> de naam. Meld een gemiste naam met een *verzonnen* naam in dezelfde vorm.

The output of `shadowlab review` and of the review scripts in `scripts/` is real case text. It never
belongs in an issue, a pull request, a chat or an AI session.

Issues and pull requests are welcome in English and Dutch. The design documents in `docs/` are Dutch.

## Setup

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m spacy download nl_core_news_lg
.venv/bin/python -m pytest tests/
.venv/bin/ruff check .
```

Tests that need GLiNER, Ollama or an external CLI skip themselves when it is missing.

## How changes are made here

- **Design first.** A non-trivial change starts with a document in `docs/`: what it does, what it does
  not solve, and what is still open. See [`CLAUDE.md`](CLAUDE.md) for the working rules and an index.
- **What a machine can check gets a guard test.**
- **New layers only add.** A layer may add spans, never suppress them. The worst case of a layer is
  that it contributes nothing.
- **Changed a recognizer?** Run the golden corpus (`tests/corpus`). If a marker starts failing, add `?`
  to it on purpose; never rewrite the text to make it pass.
- **Quote numbers with their counts** and the command that reproduces them, from synthetic data only.

By contributing you agree that your contribution is licensed under the Apache License 2.0.
