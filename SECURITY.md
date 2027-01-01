# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub's private vulnerability reporting: open
the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue
for a security problem. If private reporting is unavailable, email info@studiofanoos.nl
(subject: RenderBench security report) instead.

Include what you did, what happened, the RenderBench version (`renderbench --version`) and, if a
file is involved, how to make a harmless file that shows the problem. We aim to reply within a week.

## What is in scope

RenderBench treats every `.blend` as untrusted. Reports are especially welcome about:

- a `.blend` that runs code despite `--factory-startup --disable-autoexec` and scripts disabled;
- text from a `.blend`, a file name or a log that is not escaped in a report;
- a way to make RenderBench spend more on a paid backend than its budget check allows
  (see DESIGN.md section 7.4 for what the budget does and does not bound);
- credentials or paths leaking into a run directory, report or log.

## What is not

- Local runs are not sandboxed: Blender runs with your user's permissions (DESIGN.md section 1).
  Render untrusted files on Modal or in a virtual machine.
- Container isolation on Modal is Modal's, not ours.

## Supported versions

Only the latest commit on `main` is supported while RenderBench is alpha.
