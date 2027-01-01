# AGENTS.md

Notes for coding agents and contributors working on RenderBench.

## Rules

- Read `docs/DESIGN.md` first; it is the source of truth for scope, schemas and safety rules.
- Never start Blender on the maintainer's development Mac. Tests that need Blender are marked
  `blender` and run in CI; paid Modal tests are marked `modal_paid` and are manual and opt-in.
- Never read, print or copy Modal credential files or token environment variables.
- Files that import `bpy` live only in `src/renderbench/blender_side/` and `src/renderbench/scenes/`
  and carry a GPL-3.0-or-later SPDX header (enforced by `tests/unit/test_licensing.py`).
- Tariff tables are never edited after publication; a price change is a new dated file.
- Run `uv run pytest` and `uv run ruff check . && uv run ruff format --check .` before committing.

## Status (2027-01-01)

Done (phase 1):
- `docs/DESIGN.md` complete (schema version 1.0).
- Skeleton: CLI with all commands registered; working: `inspect` (header only), `pricing show`,
  `schema`, paid-run gate. Header reader, frame sampling, tariff table, redaction, JSON Schemas.
- 89 unit tests pass on Python 3.12.

Open (phase 2, after project-lead approval):
- Open decisions in DESIGN.md section 17 (Modal image strategy, licence split, name, thresholds).
- Runner and probe inside Blender, local backend with fake Blender, Modal backend, budget
  preflight and ledger, estimate, quality metrics, reports, reconcile, built-in scenes.
- Items marked **(verify)** in DESIGN.md need a real render before they go into user docs.
