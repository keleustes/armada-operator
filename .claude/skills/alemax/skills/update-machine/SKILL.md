---
name: update-machine
description: "Use when doctor-user.sh names `update-machine.sh plan`, or when the operator asks to install what a RUNNING drive's declared profiles are missing, or to declare a profile. Previews each `brew install` with --dry-run, names every dependency upgrade for its own approval, matches Homebrew aliases, plans the rust toolchain and `--declare`; when Homebrew's sandbox cannot read the prefix (Homebrew/brew#24614) plans no install, only the prefix's brew.env; applies only the plan id the operator approves. Never upgrades, never uninstalls, never updates Homebrew itself, Xcode or claude-code, never init-machine.sh."
license: MIT
compatibility: Requires bash, jq, yq and `uv` (or python3 3.11+). Runs from a FORK claude-meta clone, for the volume it sits on.
context: claude-meta-only
argument-hint: "[plan|show|apply|restore] [{plan-id}] [--declare {profile}] [--approve-upgrade {name}]"
allowed-tools: Bash(./meta/bootstrap/update-machine.sh *)
metadata:
  author: alemax
  reviewed_model: claude-5
  reviewed: 2026-11-06
---

## Wraps

`./meta/bootstrap/update-machine.sh` — `plan` (the default), `show`, `apply`, `restore`. Run
it from the repo root; its header documents every flag. What it may install and declare is
spec `drive-updates` (change `update-user-and-machine`).

**Guardrail 7.** A plan is free; an `apply` installs into the volume's Homebrew and happens
only when the operator approves that plan id in this session. A formula has no restore.

## Steps

1. **Plan.** `./meta/bootstrap/update-machine.sh plan`, with `--declare <profile>` only when the
   operator asks to declare one. It writes nothing.
2. **Show the plan as it printed it.** Each `brew install` with its new dependencies, each
   `^ UPGRADE` line, each source build, the rust toolchain and `rustup default` step (an existing default is never changed), and every `info:` line (a
   Homebrew `rust` keg, a partly installed undeclared profile). Nothing in it is an uninstall,
   and nothing may become one.
3. **Ask for the plan id's approval** (AskUserQuestion), and for each `^ UPGRADE` line on its
   own. An upgrade the operator does not approve stops the whole install.
4. **Apply that id**, in the background with a long timeout when a source build is planned:
   `./meta/bootstrap/update-machine.sh apply <plan-id>` plus one `--approve-upgrade <name>` per
   upgrade the operator approved. A refusal (a formula installed since) means a fresh plan. If
   the harness refuses the call, print the `!` line for the operator.
5. **Report** each install, and every version the apply says moved.

**Homebrew/brew#24614.** On macOS 27.2, Homebrew's sandbox may be unable to read the volume's
prefix, and then every install fails. The plan installs nothing, lists what it held back, and
plans the prefix's `etc/homebrew/brew.env`: the `alemaxdesign/brew` remote and
`HOMEBREW_NO_SANDBOX_DISCLAIM`, which trades sandbox isolation for access to the volume. After
the apply, `brew update` is the operator's step, never this session's; then plan again. Never
work around it with `brew ruby`, `brew sh` or another developer command: each turns on
Homebrew's developer mode.

Homebrew's warnings that the prefix is not `/opt/homebrew`, that some bottles cannot be used,
or that this is a Tier 3 configuration, and its advice to reinstall into the default prefix,
are expected: the volume prefix is by design. Never relay them as advice.

## Report

The plan id, each formula installed, each version that moved, the toolchain installed, a
declared profile, and the `info:` lines.

## Not for

First boot (`init-machine.sh`, the operator's alone), upgrading or uninstalling anything,
shell files or settings (`/alemax:update-user`), or another volume.
