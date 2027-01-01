# RenderBench design

Status: phase 3, 2027-01-01. Schema version described here: 1.0.
Items marked **(verify)** in phase 1 were checked in phase 2; section 18 records the outcome of each.

## 1. What RenderBench is

RenderBench measures what it costs, how long it takes and how good it looks to render *your* Blender scene on a given backend, and turns a few measured frames into an estimate for the whole job, with an interval and a stated method.

It answers questions like:

- "450 frames of this turntable at 1080x1920 on a Modal L40S: how much, how long, how sure are we?"
- "Is 48 samples still good enough against a 1024-sample reference, or can I drop to 32?"
- "Does an L4 beat an L40S per frame for this scene once cold start is counted?"
- "Is this run comparable to last week's run, and if not, what changed?"

It came out of Studio Fanoos' own product-video workflow (15-second product videos rendered with Cycles on Modal), where we wanted to know the price and the acceptable sample count before paying for the full render.

### Audience

Indie developers, 3D generalists and small studios who render with Blender Cycles, locally or on serverless GPUs, and pay per second. They are comfortable with a terminal but do not run a render farm.

### Goals

1. Measure per frame: wall time, cold start separately from render time, GPU utilisation where the platform exposes it.
2. Report cost from real billing where available, otherwise estimate it from a dated, sourced tariff table. Every cost value says which of the two it is.
3. Estimate the price and duration of a whole job with an interval, and explain how the interval was computed.
4. Compare configurations (samples, resolution, device, GPU type, Blender version) on time, cost and image quality against a reference.
5. Make runs reproducible: a manifest records inputs, settings, environment and tariff table, with hashes.
6. Never spend money by surprise: paid backends need an explicit flag and a budget, and the budget is enforced.
7. Treat every `.blend` as untrusted.

### Non-goals (v1)

- **Not a render farm.** RenderBench renders sample frames, not production jobs. For production rendering on Modal use farmhand or your own script; on your own machines use Flamenco.
- **No prediction without measuring.** No "complexity score" guesses; every estimate rests on frames rendered with the real scene on the real backend.
- **Cycles only.** EEVEE in headless containers depends on EGL/OpenGL availability and is out of scope for v1.
- **Two backends:** local (macOS, Linux, Windows) and Modal. The adapter interface allows more later; none are promised.
- **No scene optimisation advice**, no Blender add-on or GUI, no multi-GPU per container, no electricity-cost claims (local runs record cost `none`).
- **No sandbox for local runs.** Local Blender runs with your user's permissions. Untrusted files are safer on Modal (container isolation is Modal's, not ours).
- **No legal advice.** Section 14 records our licensing reading, not a legal opinion.
- **Cut from v1** (little value for the work): FLIP metric, `inspect --deep` on Modal (local only; every Modal run reports the same probe data), `pricing check` against live rates, Open Data scaling hints, the `renderbench.toml` job file (flags only), `--record-paths`, user-supplied electricity cost (`--power-watts`, `--energy-price`), a `--retries` flag (always 0), and dataclasses for the documents (they are plain JSON objects checked against the shipped JSON Schemas).

## 2. Existing tools (checked 2026-12-31 / 2027-01-01, sources opened directly)

| Tool | What it does | Licence | What it does not do (for our question) |
|---|---|---|---|
| **Blender Benchmark / Open Data** (opendata.blender.org, projects.blender.org/infrastructure/blender-open-data) | Launcher renders 7 fixed standard scenes, reports samples per minute per device; public dataset in JSON/CSV. Runs Blender with `--enable-autoexec` on its own scenes. | GPL-3.0 (code); data published as "license-free" | Uses its own scenes, not yours. No cost, no cloud backends, no cold start, no quality comparison, no job estimate. Excellent for comparing devices. |
| **farmhand** (github.com/BradyAJohnston/farmhand, PyPI `farmhand-bpy` 0.1.0, created 2026-09-21) | CLI that uploads a `.blend` to Modal, splits frames over GPU containers (bpy from PyPI), streams frames back, stitches video server-side. Includes a static GPU guide (Modal price / Open Data score, read 2026-09-21) and notes on per-container overhead. | MIT | No measurement of cost or time per run, no estimate or interval, no money budget (only `max_containers` and a per-container `timeout`), no quality comparison, no local backend, no manifests. Files stay on a Modal Volume until `cleanup`. |
| **Flamenco** (flamenco.blender.org, projects.blender.org/studio/flamenco) | Self-hosted render farm manager (Go, SQLite, job types in JavaScript), Manager + Workers + Blender add-on; used at Blender Studio. | GPL-3.0-or-later | Not about cost or benchmarking; no cloud billing. |
| **Modal example `blender_video.py`** (github.com/modal-labs/modal-examples, `02_gpus/blender/`) | Minimal example: `bpy==4.5.0` on `debian_slim`, L40S, `max_containers=10`, one frame per call, ffmpeg combine. | MIT | An example, not a tool. No measurement, cost or budget. |
| **Nimbus** (github.com/MrBunUniverse/Nimbus) | macOS app that renders on Google Colab; "test five frames" to estimate time and compute units; spending reserve and idle shutdown. | MIT | Colab only; estimate without a stated interval; no quality comparison. Closest in spirit ("test before you spend"). |
| **blender_modal_bridge** (github.com/liqi155134/blender_modal_bridge) | Blender add-on that submits to Modal (OptiX), progress, auto-download; concurrency capped at 10 as a cost guard. | MIT | Farm, not benchmark; no cost measurement or estimate. |
| **astra-rendergrid** (github.com/DrNetzach/astra-rendergrid) | Local multi-machine frame dispatch; benchmarks 1 vs 2 workers per GPU by wall time per frame; resume and verify. | Custom non-commercial ("MITNC-1.1") | Local machines only, no cost, no quality. |
| **blender-render-settings-benchmark** (github.com/freder/…) | Tries device/tiling settings to find the fastest for a `.blend`. | none stated | Speed only, local only. |
| **Scene_Calibration** (github.com/Vikranth-512/Scene_Calibration) | Blender add-on: scene complexity analysis, VRAM estimate, render-time prediction. | GPL-3.0 | In-Blender heuristic prediction; no cloud cost, no quality comparison. |
| **Commercial farm calculators** (GarageFarm, Super Renders Farm, RebusFarm, Fox) | Vendor calculators; advise rendering test frames first. | proprietary | Tied to one vendor's pricing units (GHz-h, OB-h). |

**Honest verdict.** Running Blender on Modal is solved (farmhand, the Modal example, the bridge). Comparing GPUs on standard scenes is solved (Open Data; farmhand's GPU guide already derives "per dollar" from it). "Render a few test frames, then extrapolate" is common advice and exists in Nimbus for Colab. We found no open, backend-neutral tool that combines: your own scene, cold start measured separately, cost reconciled with real billing, a job estimate with a stated interval, a sample/GPU sweep judged against a quality reference, an enforced money budget, and reproducible manifests. That combination is RenderBench's reason to exist. The audience is niche; RenderBench should present itself as "measure before you farm" and point to farmhand and Flamenco for the actual production render.

### Name check (2027-01-01)

- PyPI: `renderbench` and `render-bench` return 404 (free). Also free: `blendbench`, `rendertally`, `framecost`, `rendercost`, `renderledger`.
- GitHub search `renderbench`: 10 repositories, none Blender-related or well known (0 to 2 stars): a Minecraft benchmark, an iOS chart benchmark, a Unity URP benchmark, `Reflex-1bit/renderbench-paper` (LLM agents writing GPU kernels, academic), and others.
- Conclusion: no known collision; the name is generic, so search results will be shared with unrelated projects. Alternatives if wanted: **`framecost`**, **`rendertally`**, **`blendbench`** (GitHub has one inactive 0-star repo `matthewcieplak/blendbench`). We continue with RenderBench.

## 3. Concepts

- **Scene**: a `.blend` file (user's or built-in) plus a scene name inside it.
- **Config**: normalised render settings that affect output: engine, samples, adaptive threshold, denoiser, resolution, percentage, device type, backend, GPU type, Blender version. Identified by `config_id`, a short hash of the normalised settings.
- **Task**: one frame rendered once with one config. A repeat is a separate task.
- **Container group**: tasks that share one process/container start. The first task in a group pays the cold start.
- **Run**: one invocation of `renderbench bench`: a plan of tasks, a manifest, a result, a run directory.
- **Reference**: a config (usually high samples) whose frames are the ground truth for quality metrics.

## 4. CLI

Entry point `renderbench` (also `python -m renderbench`). Standard library `argparse`, no CLI framework.

```text
renderbench version          (also renderbench --version)
renderbench doctor   [--backend local|modal] [--blender PATH]
renderbench inspect  SCENE.blend [--deep] [--blender PATH] [--json]
renderbench scenes   list | build NAME|all --out DIR [--backend local|modal] [--blender PATH]
                     [--paid --budget USD [--yes]]   (required with --backend modal)
renderbench bench    SCENE.blend | --scene NAME   [options]
renderbench estimate RUN_DIR --frames RANGE [--parallel N] [--frames-per-container K] [--config ID] [-o PATH]
renderbench compare  RUN_DIR [RUN_DIR ...] [--reference RUN_DIR:CONFIG]
renderbench report   RUN_DIR [--format html|md|json|csv] [-o PATH]
renderbench reconcile RUN_DIR
renderbench pricing  show [--provider modal]
renderbench schema   manifest|result|estimate
```

Examples:

```sh
# What is in this file? Header only, Blender is not started.
renderbench inspect product.blend

# Free local sweep: 3 stratified frames, three sample counts, a 1024-sample reference, 2 repeats.
renderbench bench product.blend --backend local --frames 1-450 --sample-frames 3 \
    --samples 16,32,48 --reference-samples 1024 --repeat 2 --preset reel-1080x1920

# Plan a Modal run without spending anything (default when --paid is missing).
renderbench bench product.blend --backend modal --gpu L4,L40S --frames 1-450 --sample-frames 5 --dry-run

# Paid: explicit flag and budget; stops before the budget can be exceeded.
renderbench bench product.blend --backend modal --gpu L40S --frames 1-450 --sample-frames 5 \
    --samples 48 --paid --budget 0.50 --parallel 5

# Whole job estimate from that run: 450 frames, 10 containers, 45 frames each.
renderbench estimate runs/2027-01-01T104500Z-7f3a --frames 1-450 --parallel 10 --frames-per-container 45

# Replace estimated cost by billed cost once Modal's hourly billing interval has closed.
renderbench reconcile runs/2027-01-01T104500Z-7f3a

renderbench compare runs/A runs/B --reference runs/A:cfg-9c1e
renderbench report runs/2027-01-01T104500Z-7f3a --format html
```

`bench` options: `--frames` (`1,120,240` or `1-450`), `--sample-frames N` with `--seed` (stratified sampling), `--frames-per-container K` (default: one container group per config and repeat), `--preset`, `--samples a,b,c`, `--resolution WxH`, `--resolution-percentage`, `--device cpu|gpu`, `--gpu TYPE[,TYPE]` (Modal), `--repeat N`, `--reference-samples N`, `--backend`, `--out DIR` (default `./runs`), `--parallel N`, `--budget USD`, `--paid`, `--confirm-budget`, `--timeout SECONDS` (per task, default 600), `--dry-run`, `--yes`, `--allow-version-mismatch`, `--allow-missing-assets`, `--scene-name NAME`, `--min-ssim`, `--min-psnr`, `--blender PATH` (local), `--blender-version X.Y.Z` (Modal image; only versions with a pinned tarball hash).

`estimate` spreads the frames evenly over `--parallel` containers unless `--frames-per-container` is given; `-o` also writes the estimate document.

Presets (overridable): `draft` (50 %, 16 spp), `preview` (100 %, 32 spp), `final` (100 %, 128 spp), `reel-1080x1920` (1080x1920, 48 spp), `uhd-2160x3840` (2160x3840, 64 spp). All with Cycles and the scene's own denoiser setting unless overridden.

Exit codes: `0` ok, `1` error, `2` usage error or refused (for example paid run without `--paid`/`--budget`), `3` stopped by budget, `4` checks failed (empty or broken output, missing assets, version mismatch without override).

There is no config file: every option is a flag.

## 5. Run directory

```text
runs/<run_id>/                 run_id = UTC timestamp + 4 hex, e.g. 2027-01-01T104500Z-7f3a
  manifest.json                what was asked, environment, tariff table, uploads (schema renderbench/manifest 1.0)
  result.json                  measurements, checks, cost (schema renderbench/result 1.0)
  events.jsonl                 raw runner events, redacted
  frames/<config_id>/f0120_r1.png
  logs/task-0001.log           Blender output, redacted
  report.html  report.md  results.csv
```

The source `.blend` is never written to. RenderBench copies it into a temporary work directory, hashes the source before and after, and fails the run if the hash changed.

## 6. Data model and schemas

All files carry `schema` and `schema_version` (`MAJOR.MINOR`). Minor versions only add optional fields; readers accept unknown minor versions and refuse unknown majors. JSON Schema files ship in `src/renderbench/schemas/` and are printed by `renderbench schema`. Money is a decimal string in USD (never a float). Times are seconds as floats; timestamps are UTC ISO 8601.

### 6.1 Manifest (`renderbench/manifest` 1.0)

```json
{
  "schema": "renderbench/manifest",
  "schema_version": "1.0",
  "run_id": "2027-01-01T104500Z-7f3a",
  "created_at": "2027-01-01T10:45:00Z",
  "tool": {"name": "renderbench", "version": "0.1.0"},
  "input": {
    "filename": "product.blend",
    "sha256": "…",
    "size_bytes": 812345,
    "header": {"file_version": 503, "format_version": 1, "pointer_size": 8, "endian": "little", "compression": "zstd"},
    "scene": "Scene",
    "builtin_scene": null
  },
  "plan": {
    "frames": [37, 181, 402],
    "frame_selection": {"range": "1-450", "method": "stratified", "n": 3, "seed": 7},
    "repeat": 2,
    "configs": [{"config_id": "cfg-9c1e", "engine": "CYCLES", "samples": 48, "resolution": [1080, 1920],
                 "resolution_percentage": 100, "denoiser": "scene", "device": "GPU", "role": "candidate"}],
    "container_groups": [[0, 1, 2]]
  },
  "backend": {"name": "modal", "gpu": "L40S", "cpu_cores": 2.0, "memory_gib": 8.0, "region": null,
              "blender_version": "5.3.1", "image": {"strategy": "blender-tarball", "sha256": "…"}},
  "limits": {"paid": true, "budget_usd": "0.50", "max_parallel": 5, "task_timeout_s": 300, "retries": 0},
  "pricing": {"table_id": "modal-2027-01-01", "retrieved": "2027-01-01", "source": "https://modal.com/pricing", "sha256": "…"},
  "uploads": [{"name": "product.blend", "size_bytes": 812345, "sha256": "…"},
              {"name": "runner.py", "size_bytes": 9120, "sha256": "…"}],
  "environment": {"host_os": "macOS-27.0-arm64", "python": "3.12.x", "renderbench_deps": {"numpy": "2.x", "pillow": "13.x"}}
}
```

Paths are stored as basenames; full paths, which can contain user names, are never recorded.

### 6.2 Result (`renderbench/result` 1.0)

```json
{
  "schema": "renderbench/result",
  "schema_version": "1.0",
  "run_id": "2027-01-01T104500Z-7f3a",
  "status": "completed",
  "stop_reason": null,
  "groups": [{
    "group": 0, "config_id": "cfg-9c1e", "cold": true, "tasks": [0, 1, 2],
    "timings_s": {"queue_and_cold_start": 11.8, "blender_start": 1.9, "scene_load": 0.7,
                  "warmup_render": 6.9, "first_frame_excess": 2.5, "container_body": 24.6,
                  "local_roundtrip": 36.4},
    "cost": {"kind": "estimated", "amount_usd": "0.0210", "billable_s": {"gpu": 38.4}}
  }],
  "tasks": [{
    "task_id": 0, "config_id": "cfg-9c1e", "frame": 37, "repeat": 1, "group": 0, "cold": true,
    "timings_s": {"render": 4.4, "save": 0.1},
    "gpu": {"source": "nvidia-smi", "name": "NVIDIA L40S", "util_mean": 0.91, "util_max": 1.0, "mem_max_mib": 2210},
    "output": {"file": "frames/cfg-9c1e/f0037_r1.png", "sha256": "…", "width": 1080, "height": 1920,
               "checks": {"decodes": true, "size_matches": true, "uniform": false, "black_fraction": 0.02}},
    "warnings": [],
    "cost": {"kind": "estimated", "amount_usd": "0.0050",
             "billable_s": {"gpu": 7.1, "cpu_core_s": 14.2, "memory_gib_s": 56.8},
             "basis": {"pricing_table": "modal-2027-01-01"}}
  }],
  "checks": {"blender_version_runtime": "5.3.1", "file_newer_than_runtime": false,
             "missing_assets": [], "source_unchanged": true},
  "cost_total": {"kind": "estimated", "amount_usd": "0.0312",
                 "includes": ["container_startup", "render", "idle_scaledown"],
                 "excludes": ["image_build", "volume_storage", "egress"]},
  "quality": [{"config_id": "cfg-9c1e", "reference": "cfg-ref1", "frames": 3,
               "psnr_db": {"mean": 39.2, "min": 37.9}, "ssim": {"mean": 0.987, "min": 0.981},
               "repeat_noise_psnr_db": 44.1, "bitwise_identical_repeats": false}]
}
```

`cost.kind` is one of `billed` (from the provider's billing data), `allocated` (a billed total split over tasks in proportion to billable seconds), `estimated` (tariff table) or `none` (local runs). The schema also reserves `user_supplied`, unused in v1. Reports always print the kind next to the amount.

### 6.3 Estimate (`renderbench/estimate` 1.0)

Records the inputs (run_id, config_id, N, k, P), the point estimate and interval for billable seconds, wall time and cost, the confidence level, the method name (`t-interval-fpc-bonferroni`), sample sizes, and the list of assumptions (section 8.4).

## 7. Backends

### 7.1 Interface

```python
class Backend(Protocol):
    name: str
    paid: bool

    # execute groups (payload: input, spec, timeout_s); yield (index, raw outcome, round trip s).
    # A paid backend calls ledger.reserve(index) before and ledger.settle(index, s) after each group.
    def run_groups(
        self, jobs: list[tuple[int, dict]], ledger: Ledger | None
    ) -> Iterator[tuple[int, dict, float]]: ...

    def cancel(self) -> None: ...
```

Everything else (plan, manifest, preflight, checks, costs, quality, reports) is backend-independent and lives in `bench.py`, `budget.py` and `report.py`, so both backends produce identical documents. The raw outcome of a group is plain data (events, redacted log, PNG bytes per task, GPU samples, timings), which is what makes `allow_pickle=False` possible on Modal.

Both backends execute the same **runner contract**: a separate Blender process started as

```text
blender --background --factory-startup --disable-autoexec --python <renderbench runner.py> -- --task-file tasks.json
```

The runner is RenderBench's own file, never a script from the `.blend`. It checks the file version against the running Blender *before* opening (a newer file is refused unless allowed), opens the *copy* with `bpy.ops.wm.open_mainfile(filepath=…, load_ui=False, use_scripts=False)`, applies the config overrides, renders one **warm-up** frame (section 8.3), renders the group's frames, saves each render result as PNG, and prints one JSON object per line prefixed `RB_EVENT ` (start, loaded, warmup_done, frame_done, warning, error, done) with monotonic timings. The host parses only lines with that prefix; everything else is log text. The runner never saves the `.blend`.

The `loaded` event carries the probe data: Blender version, scene, render settings, linked libraries, images, fonts, sounds and volumes that are neither packed nor on disk, and whether the file contains text blocks marked to auto-register or drivers with Python expressions. `inspect --deep` runs the same runner with zero frames.

**Scripts stay off, and the user is told.** A scene that relies on Python drivers or registered scripts renders differently with scripts disabled. The result then carries the warning `scripts_disabled: this file contains N Python drivers / M auto-run text blocks; they were NOT run, so the render may differ from what the author intended`. RenderBench never offers a switch to enable them.

### 7.2 Local

- Blender path from `--blender`, `RENDERBENCH_BLENDER`, `PATH`, then platform defaults (`/Applications/Blender.app/Contents/MacOS/Blender`, `C:\Program Files\Blender Foundation\Blender X.Y\blender.exe`).
- One process per container group; per-task timeout; the whole process tree is killed on timeout or Ctrl-C.
- GPU metrics: `nvidia-smi` sampling (Linux, Windows) when present; otherwise `source: "unavailable"`. macOS has no unprivileged GPU utilisation API, so it is reported unavailable rather than guessed.
- Cost: `none`.
- Tested on the development Mac only against a **fake Blender** (`tests/fakes/fake_blender.py`) that speaks the runner contract. Real Blender runs happen in CI (Linux) and on Modal.

### 7.3 Modal

- One **ephemeral app per run**: `modal.App(f"renderbench-{run_id}", tags={"renderbench_run": run_id, "renderbench_version": v}, include_source=False)`, started with `app.run(name=…)` and stopped when the run ends, fails or is cancelled. The image gets only the `.py` files of the `renderbench` package (`add_local_python_source`), which hold no secrets.
- One function per GPU type in the run, defined at run time with `serialized=True` (so each run gets its own time limits); the container image uses the caller's Python minor version, which serialized functions require. Groups on the same GPU type share that function and its timeout (the largest group's). `ModalGateway` in `backends/modal_backend.py` is the only code that imports `modal`; offline tests replace it with a fake gateway and a fake `modal` module.
- The render function is a **restricted function** because the `.blend` is untrusted: `restrict_modal_access=True` (no access to other Modal resources or APIs), `block_network=True` (no outbound network while the file is opened and rendered), `allow_pickle=False` (inputs and outputs are plain `bytes`/`dict`/`list`/`str`/numbers, so a compromised container cannot send back a pickle that runs code on the user's machine; the caller also sets `MODAL_ALLOW_PICKLE=0`, and the SDK documents that the function's own code is still pickled with `serialized=True`, in the other direction), `single_use_containers=True` (a fresh container per group; nothing from one file leaks into the next, and every group is a real cold start).
- Resources: explicit `cpu=(4, 4)` and `memory=(8192, 8192)` MiB, request equal to limit. Modal bills CPU and memory on the higher of request and usage (modal.com/docs/guide/resources); with limit = request the billed amount is known in advance.
- Time limits: `startup_timeout=120` s for container start and `timeout` for execution, derived from the task timeout after the budget preflight (7.4); `retries=0`; `max_containers = --parallel`; `scaledown_window=2`, the documented minimum (modal.com/docs/guide/cold-start). Inside the function, RenderBench's own process timeout stops Blender before Modal's timeout, so the log of a hung render still comes back.
- Image: `debian_slim` plus the official Blender Linux release for the requested version, downloaded from download.blender.org at image build time and checked against a pinned SHA-256 (5.3.1: `32949925325bb85ee4273ea4c05841aa7abad81c5549c1543409f6824bc182fe`, 405,880,728 bytes). Network is allowed during the build, never in the render function. No bpy wheel in v1. Limits of reproducibility: the Blender tarball is pinned by hash, but the `debian_slim` base image and the apt packages (`SYSTEM_PACKAGES`) are not pinned to versions, so a later build can differ in those; the manifest records the Blender version seen at runtime, and repeat runs are compared with `repeat_noise_psnr_db`, not assumed identical.
- Upload: only the `.blend` copy (or the name of a built-in scene, which the container generates itself), listed with size and hash before the run. Sent as a function argument. No local environment variables or secrets are sent.
- Result: plain data returned by the call, kept below Modal's 2 MiB inline limit. A larger result would need a blob upload from the container, which `restrict_modal_access` forbids, and Modal refuses generators (which could stream it) with `allow_pickle=False`; both protections stay. Frames therefore come back in task order up to about 1.75 MiB per container group; later frames come back as size and SHA-256 with their timings (`output.checks.returned: false`) and an `output_limit` warning names them. Timings and costs stay complete; quality and compare use returned frames only. The log is capped to its last 64 KiB. Fewer frames per container or a lower resolution returns every frame. A single frame above the limit cannot be returned on Modal in v1.
- Memory: Blender is stopped at 85% of the container's memory with a `memory_limit` error, because Modal retries an input whose container was killed for memory.
- Timing: the container reports its body duration and the runner timings; `queue_and_cold_start = local_roundtrip − container_body`. This avoids comparing clocks across machines.
- GPU metrics: `nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader,nounits -lms 500` runs inside the container during the render (Modal's GPU docs mention `nvidia-smi`).
- Real cost: `modal.Workspace.from_context().billing.report(start=…, end=…, resolution="h", tag_names=["renderbench_run"])` (SDK 1.7; the older `modal.billing.workspace_billing_report` is deprecated there), filtered on the run's tag. Modal offers billing reports **only on Team and Enterprise plans** (modal.com/docs/guide/billing), reports full hours only, and the report is before credits. On other plans, or before the hour has closed, `reconcile` says so and the cost stays `estimated`.
- **Image builds.** The first run per Blender version triggers an image build (download and unpack about 400 MB). Modal bills it to the run's app, as CPU time: about 0.002 USD for the Blender 5.3.1 image in phase 2 (section 18.2). RenderBench cannot time-limit or measure a build, so the ledger reserves a fixed, labelled allowance of 0.02 USD for it from the start, and every paid plan and report says so. A larger or slower build (another Blender version, a slow download) can cost more than the allowance; `reconcile` shows the billed amount, build included.
- RenderBench never reads `~/.modal.toml` or token environment variables itself; the Modal SDK handles authentication. `doctor` reports only whether a Modal config file or the token environment variable *names* exist; it opens neither.

### 7.4 Budget enforcement

Applies to every paid backend. A paid run requires both `--paid` and `--budget USD`. Without them the command prints the plan and exits with code 2. Budgets above 25 USD additionally require `--confirm-budget`, to catch typos.

1. **Preflight worst case.** Per group: `worst = rate × (startup_timeout + timeout + slack + scaledown_window)` with `slack = 10 s` (Modal: functions "may run a handful of seconds longer" than their timeout) and `timeout = blender_start_allowance (90 s) + scene_build (60 s, built-in scenes only) + transfer_margin (20 s) + (tasks_in_group + 1 warm-up) × task_timeout`. `rate` is GPU + 4 cores + 8 GiB from the tariff table. The run's worst case is the sum over groups plus the image build allowance. If it exceeds the budget, RenderBench lowers `task_timeout` to fit (not below 30 s) or refuses with the numbers.
2. **Hard platform limits.** Each call gets that `startup_timeout` and `timeout`; Modal stops the container at those limits independently of our process.
3. **Parallelism cap.** `max_containers = --parallel`; a group is only dispatched if the ledger has room for its worst case.
4. **Ledger.** Before dispatching a group: `spent + worst(in flight) + worst(next) ≤ budget`, otherwise stop with `stop_reason: "budget"` and exit code 3. `spent` uses the measured billable time of finished groups.
5. **Cancellation.** Ctrl-C or a budget stop dispatches nothing new and stops the ephemeral app, which stops what still runs in it.
6. **No retries** (`retries=0`; a retry multiplies cost).
7. **Confirmation.** A paid run shows the plan, the upload list and the worst case, then asks before spending; without a terminal it needs `--yes`.

What this guarantees: RenderBench's own **estimate** of the worst case stays within the budget, assuming the tariff table, limit = request for CPU and memory, and no region or non-preemptible surcharge. It does **not** guarantee the invoice: an image build above its allowance, a price change, a platform overrun beyond the slack, or an input that Modal retries after an internal failure can make the real amount differ. Modal retries an input whose container was killed (observed in phase 2: 8 attempts after an out-of-memory kill, with `retries=0`); to keep that out of normal runs, the render function stops Blender at 85% of the container's memory and records a `memory_limit` error, so the container itself is not killed. A failure inside Modal can still be retried and billed; the worst case assumes one attempt per group. Each plan and report says this, and `reconcile` shows the real amount where Modal's billing data is available.

## 8. Cost and uncertainty model

### 8.1 Tariff table

`src/renderbench/data/pricing/modal-2027-01-01.toml`, read from https://modal.com/pricing on 2027-01-01 (per second, Functions): B300 0.002497, B200 0.002081, H200 0.001386, H100 0.001192, RTX PRO 6000 0.000942, A100-80GB 0.000747, A100-40GB 0.000608, L40S 0.000553 (= 1.99 USD/h), A10 0.000275, L4 0.000206, T4 0.000150 USD per GPU-second; CPU 0.0000131 USD per physical core-second (minimum 0.125 core); memory 0.00000222 USD per GiB-second (minimum 128 MiB). The page also states that load time, processing time and the idle window before scale-down (default 60 s) are billed. Every table has `id`, `provider`, `retrieved`, `source`, `currency`, and RenderBench warns when a table is older than 60 days.

### 8.2 Run cost

For one container group on Modal:

```text
billable_s = local_roundtrip + scaledown_window
cost       = billable_s × (gpu_rate + cpu_cores × cpu_rate + memory_gib × memory_rate) × multiplier
```

This is the ledger's figure, and it stays on the whole round trip on purpose: the ledger may count too high, never too low. `local_roundtrip` includes time spent queueing for capacity, which Modal does not bill, and the container start, which Modal partly bills (section 18.2: 0.1 to 8.4 s per container beyond the time inside it). So a run's estimated cost leans high, far high during a queue; `reconcile` shows the difference where billing data is available. The job estimate (8.3) separates the two. The group cost is split over its tasks in proportion to their render time (kind `estimated`). Locally, cost is `none`.

### 8.3 Job estimate with interval

**First frame.** The first frame a container renders is slower than the rest: kernels are loaded or compiled and scene data is built. If that excess stayed in the per-frame time, a long job would be overestimated, because it is paid once per container, not once per frame. The runner therefore renders the group's first frame twice: a warm-up render, then the measured render. The excess is `first_frame_excess = warmup_render − render(same frame)` (clamped at zero in the model, recorded raw). It belongs to the container overhead. Per-frame times only use warm renders. The warm-up costs one extra frame per group during benchmarking; in a real job there is no extra frame, only the excess, which is what the overhead models.

Inputs from a run, for one config: mean warm render-and-save time per sampled frame `r_i` (repeats averaged first, i = 1..n), and two overheads per container (j = 1..m):

- wall overhead `w_j = local_roundtrip − scene_build − warmup_render − Σ(render + save of its tasks) + max(0, first_frame_excess)`: everything a real job waits for once per container, including queueing, container start and transfers;
- inside overhead `i_j`: the same with the time measured inside the container (`container_body`) in place of `local_roundtrip`: Blender start, file load and the first-frame excess, without queueing, container start or transfers.

Waiting for capacity is not billed, but part of the container start is (section 18.2). That part `b` is not measurable from the outside, so it enters as an observed range with its source: 0.1 to 8.4 s per container, median 1.5 s, over 9 runs with 33 containers on Modal T4 (`BILLED_START_S`: low 0, point 1.5, high 8.4). When the benchmark run itself has been reconciled and the bill lists the GPU, the run's own billed container seconds give one more value, `(billed GPU seconds − Σ container_body) / groups`, which widens the range if needed and becomes the point value. Job: N frames, k frames per container, P parallel containers, C = ceil(N / k) containers, W = ceil(C / P) waves.

```text
billable_s = C × (ī + b) + N × r̄        (cost; b: point, low or high of the range)
wall_s     ≈ W × (w̄ + k × r̄)             (wall time; includes the starts seen in the run)
```

If a container start in the run exceeded 30 s (cold starts on T4 took 5 to 12 s in phase 2), the estimate warns that the run waited for capacity: the wall time includes that wait, the cost does not, and another run may wait longer or not at all. Cost amounts below 1 USD are given to 0.0001 USD.

Interval (method `t-interval-fpc-bonferroni`):

- Per-frame render time: Student-t interval on the mean at 95 %, with finite population correction because the N frames are a finite population: `r̄ ± t(0.975, n−1) × (s_r / √n) × √((N − n) / (N − 1))`. Frames are chosen by stratified sampling over the range (one random frame per equal stratum, seeded), so content that changes along the timeline is covered.
- Overhead: Student-t interval on the mean of `i_j` (cost) and of `w_j` (wall time) at 95 %.
- The job bounds add the lower bounds and the upper bounds; the cost bounds also take the low and high end of the billed-start range. By Bonferroni, two 95 % intervals combine to at least 90 % joint coverage of the measured parts under the model's assumptions; the billed start is an observed range, not a probability, and the label says so.
- With n < 2 or m < 2 there is no interval: the report shows a point estimate labelled "no interval (too few samples)" and suggests how many frames to add. With n < 5 the interval is labelled "low confidence".
- Cost bounds = billable bounds × rates.

### 8.4 Assumptions printed with every estimate

Sampled frames represent the range; frames are independent; same backend, GPU type, Blender version and settings as the run; cost: waiting for capacity is not billed and the billed part of each container start lies in the stated range; wall time: container starts and waits like those in the run (GPU concurrency is plan-limited, for example 10 on Modal Starter); list prices from the named table; no retries; `wall_s` ignores download time. Sections 18.5 to 18.7 record how the estimate did against full jobs. Two trials prove nothing about coverage in general.

### 8.5 Not extrapolated

Sample counts, resolutions and GPU types that were not measured are not estimated: adaptive sampling and denoising make render time non-linear in samples. Open Data device ratios may later be offered as a clearly labelled "scaled, not measured" hint; not in v1.

## 9. Quality measure

- Compared images: the 8-bit sRGB PNG output (what gets delivered), same frame, same backend and device type as the reference. Comparing across device types (CPU vs GPU) is allowed but flagged, because the noise pattern differs.
- **PSNR** (dB) on RGB in [0, 1]; identical images give `inf`, reported as such.
- **SSIM** on luminance (Rec. 709 weights), Gaussian window 11x11 with σ = 1.5, K1 = 0.01, K2 = 0.03, data range 1 (Wang et al. 2004). Implemented with NumPy (separable filter, valid region only, so a 5-pixel border is ignored); tests cross-check it against a direct, unoptimised implementation of the formula.
- Per config the report lists mean and minimum over frames, plus a difference map (section 9.1).
- "Good enough" is a user threshold (`--min-ssim`, `--min-psnr`). Defaults SSIM ≥ 0.98 and PSNR ≥ 38 dB are starting points to tune, not perceptual claims.
- **Reproducibility** per config: repeats are compared to each other. Equal SHA-256 means bitwise identical; otherwise PSNR between repeats gives the noise floor. A quality difference smaller than that noise floor is reported as "not distinguishable".

### 9.1 What the report shows, in order

Both report.md and report.html open with the answer, so a reader who stops after the first block still has it:

1. **The answer.** The cheapest candidate that passes, by whole-job cost (or wall time on a free backend), with its readable name ("48 samples, T4") and the config id small beside it. If none passes, the closest one by lowest PSNR, said plainly. Then what the whole job would cost and take (the frame range the sample was drawn from, spread over `--parallel` containers; section 8), how sure that is in words, any queue warning, what "passes" means with the thresholds used (with the defaults: no gross error, not "looks the same"), and what this benchmark run itself cost, estimated or billed.
2. **Candidate next to reference** (HTML only). Per candidate, the sampled frame where it differs most from the reference: both renders as downscaled JPEG previews, and below them the absolute luminance difference on a calm light-to-dark ramp, full at 32 of 255 levels, with a scale bar. In dark mode the map and its bar are inverted so "no difference" is dark.
3. **Cost and quality** (HTML only). An inline SVG scatter of whole-job cost (or time) against lowest PSNR, with the pass line; both axes are zoomed to the points and say so.
4. **Tables**, each in its own horizontally scrolling box, with yes/no instead of booleans; then warnings, run facts and the per-group timings.

The HTML is one file with no external assets, fonts or scripts: previews, maps and the chart are data URIs and inline SVG, and it follows `prefers-color-scheme`. Every string that can come from a `.blend`, a file name or a log is escaped (HTML in report.html, and raw HTML is escaped in report.md too); a test renders a run whose file name is an `<img onerror>` tag. The layout was checked in Chrome at 1280 and 390 px wide, light and dark, without horizontal page scrolling.

## 10. Detection of broken input and output

- **Blender version.** The `.blend` header is read without Blender. Two documented layouts: 12 bytes `BLENDER` + pointer char (`_` 4-byte, `-` 8-byte) + endianness (`v` little, `V` big) + 3 digits (e.g. `405`); and 17 bytes `BLENDER` + `17` + `-` + `01` + `v` + 4 digits (e.g. `0405`). Compressed files (zstd magic `28 B5 2F FD`, gzip `1F 8B`) are decompressed just far enough to read the header when a decompressor is available (zstd is in the standard library from Python 3.14); otherwise the version comes from the probe. A file newer than the runtime Blender fails the run (exit 4) unless `--allow-version-mismatch`, because opening a newer file in an older Blender can silently drop data.
- **Missing assets.** The probe lists images, fonts, sounds, volumes and libraries that are neither packed nor found on disk. Missing assets fail the run unless `--allow-missing-assets`. Only the single `.blend` goes to Modal, so the message names each missing file and the fix: in Blender, *File > External Data > Pack Resources* (and *Make Local* for linked libraries), save, and run again.
- **Broken or empty output.** Each PNG must exist, decode, have the expected size, not be uniform (std dev below a small epsilon), and not be more than 99 % pure black or fully transparent. Failures are per task and set exit code 4.
- **Source changed.** SHA-256 before and after the run must match.

## 11. Threat model

Assets: the user's cloud credentials, money, the user's files and machine, and the honesty of reported numbers.

| Threat | Mitigation | Residual risk |
|---|---|---|
| `.blend` with embedded Python (text blocks with "register", Python drivers, app handlers) | Blender always started with `--factory-startup --disable-autoexec`; runner opens with `use_scripts=False`; the probe reports text blocks and drivers but never runs them. | Blender's file parser itself may have memory-safety bugs. Locally there is no sandbox; Modal gives container isolation. Documented. |
| Our runner being replaced by a file-supplied script | The runner path comes from the installed package, passed with `--python`; nothing from the `.blend` is executed. | Tampered installation (out of scope). |
| Credential leakage into logs, reports, manifests | RenderBench never reads credential files; every persisted text goes through a redaction filter (env var names matching `TOKEN`, `SECRET`, `KEY`, `PASSWORD`, `AUTH`; Modal token id/secret patterns); tests scan whole run directories for planted fake secrets. | A secret with an unrecognisable shape printed by Blender itself. |
| Personal data in logs | Blender prints absolute paths. The same filter replaces the home directory with `~`, the user name with `<user>` and temporary work directories with `<work>`; tests plant a fake home path and user name and scan the run directory. | A user name that also occurs as an ordinary word is replaced there too (harmless). |
| Compromised container returns a malicious payload | `allow_pickle=False`: results are plain data, never unpickled; PNG bytes are decoded with Pillow and size-checked. | Image decoder bugs in Pillow. |
| Untrusted file reaches the network | `block_network=True` and `restrict_modal_access=True` on the render function; single-use containers. | None known on Modal; locally there is no network isolation. |
| Hidden uploads | Upload list with names, sizes and hashes printed before any remote run and stored in the manifest; no telemetry; network only to the selected backend. | None known. |
| Runaway cost | Section 7.4: explicit `--paid` + `--budget`, preflight worst case, platform timeout, parallelism cap, ledger, no retries, cancellation. | Prices that changed since the table date; usage above requests; the table's age is shown by `doctor` and `pricing show`, the real amount by `reconcile`. |
| Source file damage | Work on a copy; hash before and after; runner never saves. | None known. |
| Path traversal via scene or object names in output paths | Output names are built from integers and config ids only; names from the file are never used in paths. | None known. |
| Script injection in HTML reports | All strings from the `.blend` and logs are HTML-escaped; no external assets or scripts in reports. | None known. |
| Supply chain | Few dependencies, upper-bounded; `uv.lock` with hashes; Blender tarball verified by pinned SHA-256. | Compromise of a pinned upstream release. |
| Misleading numbers | Every cost has a kind; every estimate has a method, sample sizes and assumptions; unverified features are marked experimental. | Users ignoring labels. |

## 12. Built-in scenes

Three to five original, light product scenes generated by Python scripts that run inside Blender (so they are GPL-licensed, see section 14). No client files, no recognisable characters, no music, no text fonts, no external textures (procedural materials only), no secrets.

Three scenes, generated by one script (`scenes/build.py`): `ceramic_mug` (glossy coated glaze, lathe body with a handle), `glass_bottle` (transmission: glass shell, liquid, metal cap) and `cardboard_box` (procedural wave-and-noise texture with bump, glossy tape). `metal_watch_case` and `soap_bar` were cut: three scenes already cover diffuse, glossy, transmission and procedural texture. Each is a 15-second turntable at 30 fps (450 frames, one linear turn, so the loop is seamless) at 1080x1920, Cycles with 48 samples, OpenImageDenoise and a fixed seed, lit by three area lights on a floor, like our product videos. The scene manifest also records the turntable angle at the halfway frame (180° when the turn is linear). `renderbench scenes build` writes the `.blend` plus a scene manifest (script SHA-256, Blender version, seed, object and material counts, render settings, output `.blend` SHA-256). Generated `.blend` files are not committed; scene manifests are, in `docs/scenes/`, as built by the CI job with real Blender (artifact `scene-manifests`); a unit test fails when `build.py` changes and they are not rebuilt. The generated scenes are published as CC0. Building needs Blender, so on the development Mac scenes are built only on Modal or in CI.

## 13. Repository layout

```text
pyproject.toml  uv.lock  LICENSE  LICENSES/GPL-3.0-or-later.txt  README.md
docs/DESIGN.md
src/renderbench/
  __init__.py  __main__.py  cli.py
  blendfile.py        header parsing without Blender
  frames.py           frame ranges and stratified sampling
  models.py           schema names, JSON Schema loading, version checks
  schemas/            JSON Schema files (manifest, result, estimate)
  config.py           presets
  plan.py             configs, tasks, container groups
  execute.py          runs one group: writes tasks.json, starts Blender, parses events (used locally and inside the Modal container)
  gpumon.py           nvidia-smi sampler (absent on CPU and macOS)
  bench.py            turns raw group outcomes into the run directory, result document and warnings
  pricing.py          tariff tables
  data/pricing/       modal-2027-01-01.toml
  budget.py           preflight worst case, ledger
  estimate.py         job estimate and interval
  quality.py          PSNR, SSIM, output checks
  redact.py           secret redaction
  report.py           json, csv, markdown, html reports; compare
  backends/           base.py, local.py, modal_backend.py (imports modal lazily)
  blender_side/       runner.py, with the probe    (GPL-3.0-or-later, imports bpy)
  scenes/             build.py generates every built-in scene  (GPL-3.0-or-later, imports bpy)
tests/
  unit/  integration/  fakes/fake_blender.py  e2e/
```

## 14. Licensing and the GPL

- Blender is GPL (the source tree's `COPYING`: GNU GPL, "not available under other licenses"; source files carry `GPL-2.0-or-later`). The Blender Extensions Platform requires add-ons to be GPL-3.0-or-later (Blender manual, "Extension Licenses"). The manual also states that the GPL covers the Blender application, not the artwork made with it.
- The **CLI** (everything outside `blender_side/` and `scenes/`) never imports `bpy`. It starts Blender as a separate program and exchanges files and JSON lines on stdout. We read that as communication at arm's length between separate programs, so the CLI is **MIT**.
- Files that **import `bpy`** and run inside Blender (`blender_side/`, `scenes/`, and the test helper `tests/e2e/make_tricky_blend.py`) are licensed **GPL-3.0-or-later**, with SPDX headers. This is the conservative reading, in line with Blender's own extension policy. (farmhand and Modal's example publish bpy-importing code under MIT; we do not rely on that.)
- The package licence expression is `MIT AND GPL-3.0-or-later` (PEP 639), with both licence texts shipped. Distributing the wheel means complying with the GPL for those files; their source is the distributed file itself.
- Generated scene `.blend` files and example renders: CC0.
- The Blender binary is downloaded by the user's own Modal image build or installed by the user; RenderBench does not redistribute Blender.
- Project lead alternative: license the whole project GPL-3.0-or-later, which removes the split at the cost of MIT for the CLI.

This is our reading, not legal advice.

## 15. Dependencies

Python ≥ 3.12 (NumPy 2.6 requires it; `tomllib` is in the standard library).

| Package | Use | Licence | Constraint |
|---|---|---|---|
| numpy | SSIM/PSNR, output checks | BSD-3-Clause (and bundled 0BSD/MIT/CC0 parts) | `>=2.1,<3` |
| pillow | PNG decode/encode | MIT-CMU | `>=11,<14` |
| modal (extra `modal`) | Modal backend | Apache-2.0 | `>=1.7,<2` |
| pytest (dev) | tests | MIT | dev group |
| ruff (dev) | lint/format | MIT | dev group |
| jsonschema (dev) | validate examples against the shipped schemas | MIT | dev group |

CLI, reports (HTML, Markdown, CSV, JSON), config and schemas use only the standard library. Build backend: `uv_build` (MIT OR Apache-2.0). Ranges are bounded in `pyproject.toml` so the package installs next to other tools; exact versions with hashes are pinned in the committed `uv.lock`, which CI and the recommended `uv tool install` path use.

## 16. Test plan per layer

| Layer | What | How | Where |
|---|---|---|---|
| Unit | header parser (both layouts, compressed magic, garbage), frame ranges and stratified sampling (seeded), presets and flag merging, models round trip and schema validation, version refusal on unknown major, tariff table validation (id, date, source required; age warning), cost arithmetic in Decimal, estimate intervals against hand-computed cases, budget preflight and ledger (refuse, lower timeout, stop), PSNR/SSIM properties and reference values, output checks (uniform, black, transparent, wrong size), redaction, HTML escaping, CLI parsing and exit codes | pytest, no Blender, no network | dev Mac and CI |
| Integration | local backend end to end with the fake Blender: normal run, crash, hang (timeout), empty image, missing-asset report, newer file version; source hash unchanged; run directory complete; reports generated; no planted secret appears anywhere in the run directory | pytest with `tests/fakes/fake_blender.py` | dev Mac and CI |
| Modal adapter (offline) | plan to calls mapping, function options and image (fake `modal` module), timeouts derived from the budget, refusal without `--paid`/`--budget`/`--yes`, upload listing, only plain data across the boundary, Modal errors as group errors, ledger stop, billing-report parsing | fake gateway (`tests/fakes/fake_modal.py`); an autouse fixture makes any real Modal call fail | dev Mac and CI |
| E2E Blender | build built-in scenes, tiny CPU renders (e.g. 64x64, 4 spp), probe and runner against real Blender | official Blender Linux tarball, pinned SHA-256, cached; `@pytest.mark.blender`, opt-in via `RENDERBENCH_BLENDER` | CI (Linux) only, never on the dev Mac |
| E2E Modal (paid) | small real runs with `--paid --budget` (at most 0.50 USD each), then `reconcile` after the billing hour | the CLI itself, run by hand and logged in section 18; never in CI | Modal |
| Method validation | estimate coverage on a full 450-frame turntable | documented experiment in phase 2 | Modal or CI |

## 17. Decisions (project lead, 2027-01-01)

1. Modal image: official Blender tarball with pinned SHA-256; no bpy wheel in v1.
2. Licence: MIT for the CLI, GPL-3.0-or-later for code that runs inside Blender.
3. Name: RenderBench.
4. SSIM 0.98 and PSNR 38 dB are starting values; section 18 adds what the sweep on the built-in scenes showed.

## 18. Verification log (phases 2 and 3)

All runs on 2027-01-01 with Blender 5.3.1 (pinned tarball), Modal SDK 1.7.1, GPU T4, 4 cores and 8 GiB per container, through `renderbench bench --backend modal --paid --budget 0.50` unless noted. Costs: RenderBench's estimate, and Modal's billing report (`reconcile`, before credits) once the hour had closed.

### 18.1 Runs

| # | Run (UTC) | Purpose | Worst case | Estimated | Billed | Outcome |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 10:42 | first tiny render, `ceramic_mug` 270x480, 16 vs 64 spp, 1 frame | 0.2588 | 0.0068 | 0.0053 | ok |
| 2 | 10:44 | network and input-size check (separate script, 0.25 cores), wrong setup | n/a | n/a | 0.0001 | never returned (the function's code was not in the image); about 36 container-seconds billed; stopped after 13 minutes |
| 3 | 10:57 | same, fixed (`serialized=True`): 1 MB and 64 MB inputs, 256 MiB | n/a | n/a | 0.0002 | network blocked; 64 MB input killed for memory, retried 8 times |
| 4 | 11:01 | 64 MB input with 1 GiB | n/a | n/a | 0.00004 | arrived |
| 5 | 11:03 | sweep `glass_bottle` 540x960, 16/32/48 vs 512 spp, 3 frames | 0.4976 | 0.0250 | 0.0252 | ok |
| 6 | 11:04 | sweep `ceramic_mug`, same | 0.4976 | 0.0244 | 0.0185 | ok |
| 7 | 11:05 | sweep `cardboard_box`, same | 0.4976 | 0.0564 | 0.0201 | ok |
| 8 | 11:06 | low samples `glass_bottle`, 1/2/4/8 vs 512 spp | 0.4980 | 0.0430 | 0.0194 | ok |
| 9 | 11:07 | low samples `cardboard_box`, same | 0.4980 | 0.0678 | 0.0176 | ok |
| 10 | 11:09 | repeat: `glass_bottle` 48 spp twice in fresh containers, vs 512 | 0.4997 | 0.0474 | 0.0154 | ok |
| 11 | 11:10 | 450-frame trial, step 1: 6 sampled frames in 3 containers, 216x384, 16 spp | 0.4991 | 0.0566 | 0.0053 | ok |
| 12 | 11:12 | step 2: all 450 frames, 3 containers of 150, `--timeout 2.8` | 0.4988 | 0.0908 | 0.0868 | rendered, but results lost (AuthError 401, see 18.2) |
| 13 | 11:17 | step 2 retried twice with a generator | 0.4988 | 0 | 0 | refused by the SDK before anything started |
| 14 | 11:21 | step 2 with the output limit (18.2) | 0.4988 | 0.0921 | 0.0866 | 450/450 ok, 73 frames returned |

Total: estimated 0.51 USD, billed 0.30 USD (limit for the phase: 2.00 USD, 0.50 per run). Afterwards `modal app list` showed only these `renderbench-*` apps, all stopped.

Phase 3, same setup (limit for phases 2 and 3 together: 2.00 USD, 0.50 per run):

| # | Run (UTC) | Purpose | Worst case | Estimated | Billed | Outcome |
| --- | --- | --- | --- | --- | --- | --- |
| 15 | 12:30 | `scenes build cardboard_box --backend modal` (first real build on Modal, behind the same `--paid --budget` gate as `bench`) | 0.0349 | n/a | 0.0001 | ok: a 648 KB `.blend` in 10 s; CPU and memory only, the image was already built |
| 16 | 12:31 | the `.blend` from run 15, uploaded like a user's own file: 16 and 48 vs 512 spp, 540x960, 4 frames, 2 per container ([docs/example](example/)) | 0.4982 | 0.0308 | 0.0189 | 12/12 ok |
| 17 | 12:32 | second 450-frame trial, step 1: 6 sampled frames in 3 containers, 216x384, 16 spp | 0.4991 | 0.0295 | 0.0062 | ok |
| 18 | 12:34 | step 2: all 450 frames, 3 containers of 150, `--timeout 2.8` | 0.4592 | 0.0929 | 0.0829 | 450/450 rendered, 75 frames returned (output limit) |

Total phase 3: billed 0.11 USD; phases 2 and 3 together 0.41 USD. Refused before anything started: a 16/32/48 vs 512 sweep in 8 containers (worst case 0.60 USD) and the full job without `--timeout` (3.17 USD, since the automatic task timeout never goes below 30 s). Afterwards all `renderbench-*` apps were stopped.

### 18.2 Items that were marked (verify)

| Item | Outcome |
| --- | --- |
| `scaledown_window=2` is accepted | Confirmed (every run). |
| Input size limits | 1 MB and 64 MB plain-bytes inputs arrived (64 MB took 37 s, mostly upload). The upper limit was not determined. |
| `nvidia-smi` in Modal GPU containers | Confirmed: available on T4 (8 samples in a 14 s container). |
| `block_network=True` | Confirmed: no route to 1.1.1.1 and no DNS from inside the function. |
| `serialized=True` with `allow_pickle=False` | Confirmed: works; inputs and results are plain data. |
| Billing report on the account's plan | Confirmed: `Workspace.billing.report` returns hourly rows per app with the run's tag and cost per resource (CPU, memory, GPU, network egress). |
| Modal bills usage above the request | Not observed for render containers: in the hour with a cached image, billed CPU was 4 cores times the billed GPU time in every run. The extra CPU in run 1 is the image build (below). |
| Modal bills the container start we observe | Partly. Waiting for capacity is not billed: in run 11 each container waited 67 to 95 s and 8 s of GPU time was billed per container. Part of the start is billed: billed GPU time was 0.1 to 8.4 s per container more than the time measured inside the container, median 1.5 s (9 runs with complete timings, 33 containers; an earlier version of this row said 1 to 6 s, a miscount corrected in phase 3). RenderBench's estimate counts the whole round trip plus 2 s; without a queue (runs 1, 5, 6, 12, 14) that was between 0.7% under and 32% over the bill, with a queue far over (run 11: 0.0566 estimated, 0.0053 billed). The round trip stays the basis: the time inside the container plus 2 s would have been under the bill in 3 of the 9 runs, and the ledger must not undercount. The job estimate separates the two since phase 3 (section 8.3). |
| Image builds are billed | Yes, to the app, as CPU: run 1, the only run that built the image, was billed about 128 core-seconds more than 4 cores times its GPU time (0.0017 USD, within the 0.02 USD allowance); runs with the cached image show no such excess. Build time was about a minute (app created 10:42:28, run finished 10:43:58). |
| FLIP licence | Not applicable: FLIP was cut from v1. |

### 18.3 Found in the real runs, not foreseen in the design

- **Result size.** With `restrict_modal_access`, a function result above Modal's 2 MiB inline limit fails (the blob upload gets AuthError 401), after the work was done and billed (run 12). Generators cannot stream it with `allow_pickle=False`, and Modal also refuses `retries` on generators. RenderBench now keeps results below the limit and withholds later frames (section 7.3).
- **Retries despite `retries=0`.** An input whose container was killed for memory was retried 8 times (run 3). RenderBench stops Blender at 85% of the container memory so this does not happen in normal runs (section 7.4).
- **Network egress** is billed (0.00005 USD in run 1); the tariff table does not include it.
- **Container start** (round trip minus the time inside the container) was 5 to 9 s in runs 1, 5, 6 and 14, and 39 to 95 s in runs 7 to 11, between 11:05 and 11:12 UTC (waiting for capacity; not billed, see 18.2).
- **Warm-up.** On T4 with OptiX the warm-up render took 1.8 to 2.2 s and the first measured frame was still about 1.0 to 1.3 s slower than the rest: counted as container overhead, as designed.
- **Reproducibility.** The same config in two fresh containers gave images that were not bitwise identical but nearly so: PSNR 92.5 dB between the repeats (run 10).

### 18.4 Thresholds (SSIM 0.98, PSNR 38 dB)

Minimum over 3 sampled frames against 512 spp, 540x960, OpenImageDenoise on (the scenes' setting):

| Scene | 1 spp | 2 spp | 4 spp | 8 spp | 16 spp | 32 spp | 48 spp |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `glass_bottle` SSIM / PSNR | 0.9856 / 35.98 | 0.9894 / 38.02 | 0.9923 / 39.95 | 0.9946 / 42.03 | 0.9963 / 43.93 | 0.9972 / 45.31 | 0.9975 / 46.18 |
| `cardboard_box` | 0.9972 / 49.22 | 0.9984 / 52.73 | 0.9988 / 54.65 | 0.9991 / 55.78 | 0.9993 / 57.32 | 0.9994 / 58.47 | 0.9995 / 58.96 |
| `ceramic_mug` | | | | | 0.9989 / 49.69 | 0.9991 / 50.08 | 0.9992 / 51.41 |

With denoising, the starting values accept almost everything: only 1 spp on `glass_bottle` fails, on PSNR; SSIM 0.98 never decided. So on denoised product shots these thresholds mean "no gross error", not "looks the same". The values stay as defaults (the project lead's decision); the report prints them next to every verdict, and users who need a visual match should set stricter ones. Three scenes at half resolution are too few to choose better defaults.

### 18.5 The 450-frame trial

Step 1 sampled 6 frames in 3 containers; `renderbench estimate --frames 1-450 --parallel 3` then gave, with at least 90% joint coverage under its assumptions: billable 654 s [487, 821], wall time 216 s [160, 272], cost 0.14 USD [0.11, 0.18]. Step 2 rendered all 450 frames in 3 containers: billable 418 s, wall time 140 s, estimated cost 0.092 USD (billed 0.0866 USD).

**The interval did not cover the outcome.** Time per frame was close (0.92 s sampled, 0.83 s in the full run); the miss came from container start: 67 to 95 s per container in step 1 (waiting for capacity), 7 to 9 s in step 2. The estimate assumes no queueing for capacity, and step 1 broke that assumption without RenderBench noticing. One trial proves nothing about coverage in either direction; this one shows that a sample run during a capacity queue makes the estimate too high.

### 18.6 Runs 11 and 14 recomputed with the phase 3 estimate

After phase 2 the estimate was changed (section 8.3): cost now uses the time inside the container plus the observed billed-start range, wall time the whole round trip. Recomputed from the same run 11 files, for the same job (450 frames, 150 per container, 3 in parallel):

| | Phase 2 estimate | Phase 3 estimate | Run 14, measured |
| --- | --- | --- | --- |
| Billable seconds | 654 [487, 821] | 423 [370, 493] | 393 billed GPU seconds |
| Cost (USD) | 0.14 [0.11, 0.18] | 0.0932 [0.0815, 0.1085] | 0.0866 billed |
| Wall time (s) | 216 [160, 272] | 216 [160, 272], with a warning that run 11 waited for capacity (starts up to 95 s) | 140 |

With run 11's own bill counted (reconciled, 0.76 s billed start per container) the cost point is 0.0927 with the same bounds. Cost and billable time now fall inside the interval; wall time still does not, and the estimate now says why. **This is no evidence for the new method:** the change was made after seeing these runs and recomputed on the same data. Section 18.7 is the test with an estimate fixed before the job ran.

### 18.7 Second trial, estimate fixed before the job ran

Scene `cardboard_box` (not the mug of 18.5), same job shape: 450 frames, 216x384, 16 spp, 150 frames per container, 3 in parallel. Step 1 (run 17) sampled 6 frames in 3 containers. The estimate was saved at 12:33:42 UTC, before step 2 started, with its SHA-256 recorded (e7d2d13f2e8b3e7df6f617fbfa024eb3866d1826b74ab12b9b22cb1ab6359b85). It carried the warning that step 1 had container starts of up to 37 s, which points to waiting for capacity.

| | Estimate (12:33:42) | Run 18, measured | Inside? |
| --- | --- | --- | --- |
| Billable seconds | 401.8 [348.0, 471.8] | 376.0 billed GPU seconds | yes |
| Cost (USD) | 0.0885 [0.0766, 0.1039] | 0.0829 billed | yes |
| Wall time (s) | 168.8 [151.0, 186.6] | 139.4 | **no, lower** |

Cost and billable time fell inside the interval; the point values were about 7% high. Wall time did not: step 1 waited 36 to 37 s per container start, step 2 only 12 to 13 s, and the estimate takes its starts from step 1. The warning named exactly this risk, but the number was still outside its interval. Billed GPU time was within about 1 s of the measured time inside the containers (377.1 s), so the billed part of the start was close to zero here; runs 16 and 17 gave 0.4 and 3.2 s per container, inside the range used (0 to 8.4 s).

What this shows: one trial where the cost interval, fixed in advance, covered the bill. What it does not show: that the 90% claim holds in general, or anything for other GPUs, longer frames or larger jobs. Wall time depends on Modal's queue and is not predicted well from a sample run that waited; the estimate says so instead of hiding it.

