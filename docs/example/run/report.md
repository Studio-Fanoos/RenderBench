# RenderBench: cardboard_box.blend

Run `2027-01-01T123144Z-0778`

**Cheapest setting that passes: 16 samples, T4**

Whole job, 450 frames (1-450), 3 containers at once: about $0.2720 (between $0.2580 and $0.2910), and about 7.0 min from start to finish (6.5 min to 7.4 min).

Estimated from list prices and 4 sampled frames. If the assumptions hold, the real values fall in these ranges at least 90 % of the time. With fewer than 5 sampled frames, treat the ranges as rough.

“Passes” means SSIM at least 0.98 and PSNR at least 38 dB against the reference (512 samples, T4) on every sampled frame. With these default thresholds that means no gross error; it does not mean the frames look the same.

This benchmark run: $0.0189, billed by Modal (before credits).

## Run

- status: completed
- backend: modal, GPU T4
- Blender: 5.3.1
- input: cardboard_box.blend (sha256 2bb6a34caf0a19e8...)
- cost: 0.01894982 USD (billed); includes container_startup, render, idle_scaledown, image_build, egress; excludes credits
- budget: 0.50 USD. The budget bounds RenderBench's own worst-case estimate (tariff table, resources with limit = request, no region or non-preemptible surcharge, one attempt per group), not the invoice.
- Image build: Modal bills it to the run (about 0.002 USD for the Blender 5.3.1 image, measured 2027-01-01). RenderBench cannot measure or stop a build, so the budget reserves a fixed 0.02 USD for it; a larger or slower build can cost more. reconcile shows the billed amount, build included.

## Settings

| setting | id | role | samples | resolution | % | device | GPU | frames ok | render s mean | min | max | overhead s / container | cost USD | SSIM min | SSIM mean | PSNR min dB | PSNR mean dB | passes | repeat noise PSNR dB | bitwise identical repeats |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 16 samples, T4 | cfg-6241df | candidate | 16 | 540x960 | scene | GPU | T4 | 4/4 | 2.582 | 2.520 | 2.714 | 10.663 | 0.005590 | 0.999 | 0.999 | 57.374 | 57.856 | yes | - | - |
| 48 samples, T4 | cfg-f244ce | candidate | 48 | 540x960 | scene | GPU | T4 | 4/4 | 2.791 | 2.728 | 2.856 | 11.346 | 0.005965 | 0.999 | 1.000 | 59.163 | 59.573 | yes | - | - |
| 512 samples, T4 | cfg-2c25b8 | reference | 512 | 540x960 | scene | GPU | T4 | 4/4 | 4.644 | 4.514 | 4.752 | 11.203 | 0.007395 | - | - | - | - | - | - | - |

## Container groups (seconds)

| group | config | tasks | queue_and_cold_start | blender_start | scene_load | warmup_render | first_frame_excess | container_body | local_roundtrip | cost USD | error |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | cfg-6241df | 2 | 7.585 | 2.366 | 0.007 | 3.463 | 0.943 | 11.592 | 19.177 | 0.002868 | - |
| 1 | cfg-6241df | 2 | 6.523 | 2.104 | 0.007 | 3.841 | 1.285 | 11.576 | 18.099 | 0.002722 | - |
| 2 | cfg-f244ce | 2 | 8.427 | 2.152 | 0.008 | 3.862 | 1.006 | 12.592 | 21.020 | 0.003117 | - |
| 3 | cfg-f244ce | 2 | 6.939 | 2.050 | 0.008 | 3.837 | 1.046 | 12.092 | 19.030 | 0.002848 | - |
| 4 | cfg-2c25b8 | 2 | 7.467 | 2.081 | 0.007 | 5.710 | 1.133 | 18.094 | 25.561 | 0.003732 | - |
| 5 | cfg-2c25b8 | 2 | 7.455 | 2.014 | 0.007 | 5.707 | 1.193 | 17.595 | 25.049 | 0.003663 | - |

## Notes

- Quality is measured on the 8-bit PNG output against the reference config on the same device type. A difference smaller than the repeat noise is not distinguishable.
- `passes` uses the thresholds recorded in result.json; they are starting points, not perceptual claims.
