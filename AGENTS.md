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

## Status (2027-01-01, phase 3)

Done:
- Phase 1: design and skeleton. Phase 2: runner contract with a fake Blender, local backend, budget
  preflight and ledger, estimate, quality metrics, reports, compare, reconcile, doctor, Modal adapter
  tested against a fake Modal, three built-in scenes, CI (Linux, macOS, Windows without Blender;
  Linux with real Blender 5.3.1 on CPU), 14 real Modal runs on T4 (0.30 USD billed).
- Phase 3: the estimate separates cost (time in the container plus a billed-start range) from wall
  time (with queue warnings); `scenes build --backend modal` has the same `--paid --budget` gate as
  `bench`; the reports open with the answer, and the HTML shows renders next to the reference with a
  calm difference map and a cost-versus-quality chart (checked at 1280 and 390 px, light and dark);
  README, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, CHANGELOG, issue forms and a PR template; CI
  builds the wheel and sdist, checks both licences and runs the quickstart from a clean install on
  three systems; a manual-only release workflow that only builds; `docs/example` from a real run;
  runs 15 to 18 on Modal (DESIGN.md section 18).

Open:
- Nothing is published: private repo, no tag, no release, no PyPI. Drafts for posts live outside
  the repo and wait for the maintainer.
- Before going public: enable private vulnerability reporting (SECURITY.md points to it) and put a
  reporting contact in CODE_OF_CONDUCT.md if the organisation profile has none.
- Scene manifests: rebuild with the CI artifact `scene-manifests` whenever `scenes/build.py` changes.
- Not tested for real: GPUs other than T4, local GPU renders with real Blender.
- The estimate has two full-job trials (DESIGN.md 18.5 to 18.7). In the second, fixed in advance,
  cost and billable time fell inside the interval; wall time missed in both because the sample runs
  waited for capacity. More trials are needed before claiming coverage.
