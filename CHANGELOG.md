# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/) once 0.1.0 is released.

## Unreleased

Nothing is released yet: no tag, no PyPI package.

### Added

- `renderbench bench` with a local and a Modal backend: sample frames, sweeps over samples,
  resolution and GPU type, repeats, and PSNR/SSIM against a reference.
- Budget preflight and ledger for paid runs (`--paid --budget`), also for
  `scenes build --backend modal`.
- `renderbench estimate`: whole-job cost and wall time from a sample run, with an interval and the
  method stated. Cost counts time in the container plus a billed-start range; wall time also counts
  waiting for capacity and warns when the sample run waited.
- `renderbench reconcile`: the billed amount from Modal's billing report, image build included.
- Reports (Markdown, one-file HTML, CSV, JSON) that open with the answer: the cheapest passing
  setting, what the whole job costs and takes, and how sure that is; the HTML shows renders next to
  the reference with a difference map and a cost-versus-quality chart.
- `inspect`, `doctor`, `scenes list|build`, `compare`, `pricing show`, `schema`.
- Three CC0 built-in scenes and a dated Modal tariff table.

### Known problems

- See "Known limitations" in the README.
