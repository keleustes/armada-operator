---
name: update-user
description: "Use when doctor-user.sh names `update-user.sh plan`, or when the operator asks to bring a RUNNING drive's user state up to date: a managed Go, Rust or Java block missing from .zshenv, PATH order after login, the Claude settings denies and bypass switch, the Desktop launchers (the wrapper, each launcher and the `claude-meta sessions` icon; `--enable-launchers` the first time, `--extra name=path` for a folder outside projects.yaml). Plans first and writes nothing; applies only the plan id the operator approves, after backing up every file; restores from that backup alone. Never a whole-file replace, never the boot-drive home, never init-user.sh."
license: MIT
compatibility: Requires bash, jq, yq and `uv` (or python3 3.11+). Runs from a FORK claude-meta clone, for the volume it sits on.
context: claude-meta-only
argument-hint: "[plan|show|apply|restore] [{plan-id}] [--check-boot-home] [--enable-launchers] [--extra name=path]"
allowed-tools: Bash(./meta/bootstrap/update-user.sh *)
metadata:
  author: alemax
  reviewed_model: claude-5
  reviewed: 2026-11-06
---

## Wraps

`./meta/bootstrap/update-user.sh` — `plan` (the default), `show`, `apply`, `restore`. Run it
from the repo root; its header documents every flag. What it may write, and how it plans,
backs up and restores, is spec `drive-updates` (change `update-user-and-machine`); the write
layer is `meta/bootstrap/lib/safewrite.py`.

**Guardrail 7.** A plan is free; an `apply` or a `restore` is a change to the machine and
happens only when the operator approves that plan id in this session. A brief from another
session may ask for a plan, never for an apply.

## Steps

1. **Plan.** `./meta/bootstrap/update-user.sh plan`. It writes nothing to the drive and saves
   the plan under `.local/updates/<plan-id>/`. Add flags only when the operator asks:
   - `--check-boot-home` to check the boot-drive stubs and the Desktop link;
   - `--enable-launchers` to set up Desktop launchers on a drive that has none. Once the
     volume holds its `Applications/<VOL> Launchers` folder, every plan keeps them current;
   - `--extra <name>=<path>` for a launcher to a folder on this volume outside `projects.yaml`.
2. **Show the plan as it printed it.** The `core` action adopts the template's own lines of `.zshenv`
   (matched against every past template) and updates them; the operator's lines it lists stay
   outside the block. Each action, each `! conflict` and `shadowed by`, each
   `info:` and `operator-step:` line. The target files and the backups are outside this repo:
   never read or `cat` them to explain the plan, quote the plan's own output.
3. **Ask for the plan id's approval** (AskUserQuestion), naming what it changes. An
   `operator-step:` line is the operator's to run, never the session's.
4. **Apply that id.** `./meta/bootstrap/update-user.sh apply <plan-id>`. A refusal (a file
   moved since the plan) means a fresh plan, never a retry another way. If the harness refuses
   the call, print `! ./meta/bootstrap/update-user.sh apply <plan-id>` for the operator.
5. **Report**, then offer `doctor-user.sh` to confirm. A settings change reaches only Claude
   sessions started after it. A rebuilt `claude-meta sessions.app` (spec `session-openers`) runs
   this clone's opener, and may ask once more for Automation and notification permission. The
   Desktop link is the operator's `operator-step: ln -snf …` line: update-user never writes the
   boot-drive home, and never removes a launcher.

To undo: `./meta/bootstrap/update-user.sh restore <plan-id>`, after the operator's OK; add
`--only <file>` to put back one file and leave the plan's others.

## Report

The plan id, each change applied, each conflict left in place, every `operator-step:` line
for the operator, the backup directory, and the restore line.

## Not for

First boot (`init-user.sh`, the operator's alone), the boot-drive home, `sudo` or launchd
(each comes back as an `operator-step:` line), formulae (`/alemax:update-machine`), or another
volume: each drive's own claude-meta session updates its own drive.
