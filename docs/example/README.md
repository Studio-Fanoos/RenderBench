# Example run

A real RenderBench run on Modal, 2027-01-01, kept as an example of the output. No paths, user names
or account data are in these files.

- `report.html`: the one-file HTML report (open it in a browser; it works offline). It follows the
  system's light or dark mode and fits a phone screen:

  <img src="../images/report-phone-dark.png" alt="The same report on a phone in dark mode" width="260">
- `run/`: the run's `manifest.json`, `result.json`, `results.csv` and `report.md`. The rendered frames
  and logs are left out to keep the repository small, so `renderbench report docs/example/run`
  works but shows no previews.

The scene is the built-in `cardboard_box` (CC0), built on Modal with
`renderbench scenes build cardboard_box --backend modal --paid --budget 0.50` and then benchmarked as
an ordinary uploaded `.blend`:

```sh
renderbench bench cardboard_box.blend --backend modal --gpu T4 --frames 1-450 \
    --sample-frames 4 --frames-per-container 2 --samples 16,48 --reference-samples 512 \
    --resolution 540x960 --parallel 3 --paid --budget 0.50
```

Try the estimate from it (no Blender or Modal account needed):

```sh
renderbench estimate docs/example/run --frames 1-450 --parallel 3 --config cfg-6241df
```

With 4 sampled frames the interval is marked low confidence; 5 or more sampled frames are
recommended. DESIGN.md section 18 lists what this run and the others cost.
