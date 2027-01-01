# RenderBench

Measure before you farm: RenderBench renders a few frames of **your** Blender Cycles scene, locally or
on [Modal](https://modal.com), and tells you which settings are good enough, what the whole job
would cost and take, and how sure that estimate is.

**Status: alpha.** It works end to end and is tested, but it has been run on Modal only in small
runs on one GPU type (T4). Numbers and interfaces may change. See [Known limitations](#known-limitations).

![RenderBench HTML report: the answer at the top, then each candidate render next to the reference with a difference map](docs/images/report-desktop.png)

<sup>An HTML report from a real run ([docs/example](docs/example/)): the answer first, then each candidate next to the
512-sample reference with a difference map, a cost-versus-quality chart, and the tables.</sup>

## What it is, and for whom

You render product shots or short animations with Cycles and pay per GPU second. Before you start
450 frames you want to know: is 48 samples enough, or can you drop to 16? Is it 20 cents or 20
dollars? RenderBench answers that with measurements on your own scene:

- renders sampled frames with several settings (samples, resolution, GPU type) plus a high-sample
  reference, and compares them with PSNR and SSIM;
- measures render time separately from container start and Blender start;
- estimates the whole job's cost and wall time with an interval and a stated method, and warns when
  the sample run waited for capacity;
- refuses paid runs without `--paid` and a `--budget`, and checks its own worst case before
  anything starts;
- writes a manifest with hashes of inputs, settings, environment and the price table, so a run can be
  compared with a later one;
- treats every `.blend` as untrusted (no autoexec, scripts disabled; on Modal a function without
  network access).

It is for indie developers, 3D generalists and small studios who are comfortable in a terminal but do
not run a render farm.

**What it is not.** Not a render farm: it renders sample frames, not your production job. For that,
use [farmhand](https://github.com/BradyAJohnston/farmhand) on Modal or
[Flamenco](https://flamenco.blender.org) on your own machines. It does not predict without rendering,
does not do EEVEE, gives no scene optimisation advice, and has no GUI.

## Quickstart (about 5 minutes)

RenderBench is not on PyPI yet. It needs Python 3.12 or newer.

**1. Install** (no Blender needed for this step and the next):

```sh
git clone https://github.com/Studio-Fanoos/RenderBench
cd RenderBench
uv tool install .            # or: pipx install .
renderbench doctor           # says what it found; it never starts Blender
```

**2. Look at a real result.** [docs/example](docs/example/) holds a real Modal run of the built-in
cardboard box scene. Open `docs/example/report.html` in a browser, then ask for a whole-job estimate
from it:

```sh
renderbench estimate docs/example/run --frames 1-450 --parallel 3 --config cfg-6241df
```

**3. Free, on your own machine** (needs Blender 5.3 on `PATH`, in a default install location, or in
`RENDERBENCH_BLENDER`; local runs record no cost):

```sh
renderbench bench --scene glass_bottle --frames 1-450 --sample-frames 3 \
    --samples 16,48 --reference-samples 512 --resolution 540x960
# or your own file:  renderbench bench my_scene.blend --frames 1-450 --sample-frames 3 ...
```

The run directory under `runs/` gets `report.html`, `report.md`, `results.csv` and the JSON files.

**4. On Modal, with a budget.** Install the extra and log in with Modal's own CLI (RenderBench never
reads the credentials):

```sh
uv tool install ".[modal]"
modal setup

# See the plan and the worst case without spending anything:
renderbench bench my_scene.blend --backend modal --gpu T4 --frames 1-450 \
    --sample-frames 4 --frames-per-container 2 --samples 16,48 --reference-samples 512 --dry-run

# Then for real. It refuses to start if its worst case is above the budget:
renderbench bench my_scene.blend --backend modal --gpu T4 --frames 1-450 \
    --sample-frames 4 --frames-per-container 2 --samples 16,48 --reference-samples 512 \
    --paid --budget 0.50

# After Modal's billing hour has closed, replace the estimate with the billed amount:
renderbench reconcile runs/<run_id>
```

Only the `.blend` is uploaded; the run lists it before it starts. Use at least 2 containers per
setting (`--frames-per-container`) and 5 or more sampled frames if you want an interval rather than a
single number.

Other commands: `inspect` (reads the `.blend` header without Blender), `scenes list|build`,
`compare` (two runs side by side), `report`, `pricing show`, `schema`.

## How it compares

Checked 2026-12-31 and 2027-01-01; details and sources in [docs/DESIGN.md](docs/DESIGN.md), section 2.

| | Blender Open Data | farmhand | Modal's Blender example | RenderBench |
|---|---|---|---|---|
| Renders your own scene | no, 7 fixed scenes | yes | yes | yes, a sample of frames |
| Renders the whole job | no | **yes** | yes | no |
| Cost per run | no | no (a static GPU price guide) | no | estimated, then billed via `reconcile` |
| Whole-job estimate with an interval | no | no | no | yes |
| Quality against a reference | no | no | no | PSNR and SSIM, difference maps |
| Money budget enforced before start | n/a | no (container count and timeout) | no | yes, RenderBench's own worst case |
| Local backend | yes | no | no | yes |
| Best for | comparing devices on standard scenes | rendering on Modal | learning how to run Blender on Modal | deciding settings and budget before you render |

Honestly: running Blender on Modal is solved (farmhand, the Modal example), and comparing GPUs on
standard scenes is solved (Open Data). What we did not find in one open tool is your own scene, cold
start measured separately, billing reconciled, an estimate with a stated interval, a sweep judged
against a reference, and an enforced budget. That combination is why RenderBench exists; it is a
niche, and the production render belongs in farmhand or Flamenco.

## Known limitations

- **Tested narrowly.** Blender 5.3.1 only (CI on Linux CPU, Modal on T4). No other GPU types have run
  for real, and local GPU renders have not been tested with a real Blender.
- **The estimate has been checked against two full jobs only.** In the first (a mug scene, 450
  frames) the estimate was about 60% too high on cost: it counted waiting for a free GPU as billed
  time. After that was changed, a second trial on another scene, with the estimate saved before the
  job ran, came out inside the cost interval (0.0829 USD billed, estimated 0.0885 [0.0766, 0.1039]),
  but the wall time was shorter than the interval because the sample run had waited in a queue and
  the full job had not. Details in DESIGN.md sections 18.5 to 18.7. Two trials prove nothing about
  coverage in general.
- **Wall time depends on Modal's queue.** The estimate takes container starts from the sample run;
  if that run waited for capacity, the estimate says so, but a later run may wait longer or not at
  all.
- **The budget bounds RenderBench's own worst case, not Modal's invoice.** It uses a dated price
  table with fixed resources and reserves 0.02 USD for the image build, which Modal bills to the run
  (about 0.002 USD for the Blender 5.3.1 image; a larger or slower build can cost more). Prices that
  changed since the table's date are not seen.
- **Large results are not all returned.** A container's result must stay under Modal's 2 MiB limit
  for restricted functions; frames beyond that are rendered and timed but not downloaded.
- **"Passes" means no gross error.** The default thresholds (SSIM 0.98, PSNR 38 dB) are starting
  points, not a perceptual judgement; a difference below the repeat noise cannot be told apart.
- **Reproducibility has limits.** The Blender tarball is pinned by hash, but the Debian base image
  and its apt packages are not; built-in scenes are identified by script hash, since `.blend` bytes
  differ between builds.
- **Local runs are not sandboxed.** Blender runs with your permissions; render untrusted files on
  Modal or in a virtual machine.

## How it was built

RenderBench was largely written with an AI coding assistant (Anthropic's Claude), directed by
Studio Fanoos. The design, every test result and every real Modal run with its cost are recorded in
[docs/DESIGN.md](docs/DESIGN.md).

## Contributing, conduct, security

See [CONTRIBUTING.md](CONTRIBUTING.md), the [Code of Conduct](CODE_OF_CONDUCT.md) and
[SECURITY.md](SECURITY.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Licence

MIT, except the code that runs inside Blender (`src/renderbench/blender_side/`,
`src/renderbench/scenes/`, `tests/e2e/make_tricky_blend.py`), which is GPL-3.0-or-later because it
uses Blender's Python API; see [LICENSE](LICENSE) and [LICENSES/](LICENSES/). The built-in scenes
are CC0.
