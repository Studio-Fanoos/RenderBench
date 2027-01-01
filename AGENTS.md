# AGENTS.md

Notes for coding agents and contributors working on RenderBench.

## Rules

- Read `docs/DESIGN.md` first; it is the source of truth for scope, schemas and safety rules.
- Never start Blender on the maintainer's development Mac. Tests that need Blender are marked
  `blender` and run in CI; paid Modal tests are marked `modal_paid` and are manual and opt-in.
- Never read, print or copy Modal credential files or token environment variables.
- Files that import `bpy` live only in `src/renderbench/blender_side/`, `src/renderbench/scenes/`
  and `tests/e2e/make_tricky_blend.py`, and carry a GPL-3.0-or-later SPDX header (enforced by
  `tests/unit/test_licensing.py` for the package).
- Only `backends/modal_backend.py` (`ModalGateway`) imports `modal`. Tests replace it with
  `tests/fakes/fake_modal.py`; an autouse fixture in `tests/conftest.py` fails any real Modal call.
- Tariff tables are never edited after publication; a price change is a new dated file.
- Run `uv run pytest` and `uv run ruff check . && uv run ruff format --check .` before committing.

## Status (2027-01-01, phase 2)

Done:
- Phase 1: design and skeleton. Phase 2 steps 1 to 5: runner contract with a fake Blender, local
  backend, budget preflight and ledger, estimate, quality metrics, reports, compare, reconcile,
  doctor, Modal adapter tested against a fake Modal, three built-in scenes, CI (Linux, macOS,
  Windows without Blender; Linux with real Blender 5.3.1 on CPU).
- Step 6 (real Modal runs, 2027-01-01): 14 runs on T4, 0.30 USD billed in total. DESIGN.md section 18
  has every run, its cost, the verified items and what differed from the design (2 MiB result
  limit with restrict_modal_access, retries after memory kills, billing of builds and starts).

Open:
- Nothing is published: private repo, no release, no PyPI.
- Scene manifests: rebuild with the CI artifact `scene-manifests` whenever `scenes/build.py` changes.
- Not tested for real: `scenes build --backend modal`, GPUs other than T4, uploading a user .blend
  to Modal, local GPU renders with real Blender.
- The estimate counts capacity queueing as billable; a sample run during a queue overestimates
  (section 18.5). Improving that needs more trials, not one.
