# RenderBench

Benchmark Blender Cycles renders on cost, quality and reproducibility, locally and on Modal.

**Status: pre-alpha (design phase).** Only the skeleton exists. See [docs/DESIGN.md](docs/DESIGN.md)
for scope, CLI, data model, cost and uncertainty model, threat model and test plan.

Working today: `renderbench inspect FILE.blend` (reads the header without starting Blender),
`renderbench pricing show`, `renderbench schema manifest|result|estimate`, and the paid-run gate
(`bench --backend modal` refuses to run without `--paid` and `--budget`).

## Development

```sh
uv sync
uv run pytest
```

## Licence

MIT, except the scripts that run inside Blender (`src/renderbench/blender_side/`,
`src/renderbench/scenes/`), which are GPL-3.0-or-later. See [LICENSE](LICENSE).
