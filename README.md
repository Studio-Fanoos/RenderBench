# RenderBench

Benchmark Blender Cycles renders on cost, quality and reproducibility, locally and on Modal.

**Status: alpha.** Everything in [docs/DESIGN.md](docs/DESIGN.md) is implemented and tested; the
Modal backend has been run for real only in small runs (see section 18 of the design).

```sh
# What is in this file? Reads the header; Blender is not started.
renderbench inspect product.blend

# Free local sweep: 3 sampled frames, two sample counts, a reference, 2 repeats.
renderbench bench product.blend --frames 1-450 --sample-frames 3 --samples 16,48 \
    --reference-samples 512 --repeat 2 --resolution 540x960

# Plan a Modal run and see its worst case without spending anything.
renderbench bench product.blend --backend modal --gpu L4 --frames 1-450 --sample-frames 5 --dry-run

# Paid: needs --paid and --budget; stops before RenderBench's own worst case exceeds the budget.
renderbench bench product.blend --backend modal --gpu L4 --frames 1-450 --sample-frames 5 \
    --samples 48 --paid --budget 0.50

# Whole-job estimate with an interval, from that run.
renderbench estimate runs/<run_id> --frames 1-450 --parallel 10
```

Other commands: `doctor`, `scenes list|build`, `compare`, `report`, `reconcile`, `pricing show`,
`schema`. Every `.blend` is treated as untrusted: Blender runs with `--factory-startup
--disable-autoexec` and the file is opened with scripts disabled. On Modal the render function is a
restricted function without network access.

The budget bounds RenderBench's own worst-case estimate (tariff table, fixed resources), not Modal's
invoice. It reserves a fixed 0.02 USD for the image build, which Modal bills to the run (about
0.002 USD for the Blender 5.3.1 image); a larger build can cost more. `reconcile` shows the billed
amount where Modal provides billing reports.

## Development

```sh
uv sync                  # add --extra modal for the Modal backend
uv run pytest            # real-Blender tests run only when RENDERBENCH_BLENDER is set (CI)
```

## Licence

MIT, except the code that runs inside Blender (`src/renderbench/blender_side/`,
`src/renderbench/scenes/`, `tests/e2e/make_tricky_blend.py`), which is GPL-3.0-or-later. Generated
scenes are CC0. See [LICENSE](LICENSE).
