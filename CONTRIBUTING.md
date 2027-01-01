# Contributing to RenderBench

Thanks for looking. RenderBench is alpha and small, so issues with real numbers are worth more than
large pull requests.

## Good first contributions

- **A result that surprised you.** Open an issue with the run's `manifest.json` and `result.json`
  (they contain no paths or account data; check before you post) and say what you expected.
- **A new GPU or tariff table.** Use the "New GPU or price table" issue form. Tariff tables are dated
  and never edited after publication: a price change is a new file under
  `src/renderbench/data/pricing/`, with the source URL and the date you read it.
- **An estimate trial.** Run a sample, save the `renderbench estimate` output before you run the
  whole job, then run it and report both. Misses are as useful as hits (see DESIGN.md sections 18.5
  to 18.7).

## Before you write code

Read [docs/DESIGN.md](docs/DESIGN.md): it is the source of truth for scope, the JSON schemas, the
budget rules and the safety rules. If a change needs the design to change, open an issue first.

## Development

```sh
uv sync --extra modal
uv run pytest                      # tests that need Blender or a paid Modal run are skipped
uv run ruff check . && uv run ruff format --check .
```

- Tests never start a real Blender unless `RENDERBENCH_BLENDER` is set (CI does this on Linux), and
  never call real Modal: a fake replaces it. Paid Modal tests are marked `modal_paid` and are manual.
- Files that import `bpy` live only in `src/renderbench/blender_side/`, `src/renderbench/scenes/`
  and `tests/e2e/make_tricky_blend.py`, and are GPL-3.0-or-later; everything else is MIT. A test enforces the headers.
- Only `backends/modal_backend.py` imports `modal`.
- Every `.blend` is untrusted: do not add code paths that run scripts from a file or enable
  autoexec.
- Anything that can come from a `.blend`, a file name or a log must be escaped in reports.

## Pull requests

- One topic per pull request, with a test that fails without the change.
- Update `CHANGELOG.md` under "Unreleased".
- Say how you tested it, and whether anything ran on a paid backend (and what it cost).
- By contributing you agree that your contribution is licensed under the licence of the files you
  change (MIT, or GPL-3.0-or-later for the Blender-side code).

## Conduct and security

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems privately
as described in [SECURITY.md](SECURITY.md), not in a public issue.
