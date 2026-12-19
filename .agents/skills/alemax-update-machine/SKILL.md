---
name: alemax-update-machine
description: "Use when doctor-user.sh names `update-machine.sh plan`, or the user asks to install what a running drive's declared profiles are missing, or to declare a profile. Preview each install, name every upgrade for its own approval, and apply only the plan id the user approves. When Homebrew's sandbox cannot read the prefix (Homebrew/brew#24614), plans only the prefix's brew.env. Never upgrades or uninstalls."
license: MIT
metadata:
  author: alemax
  version: "1.0"
  source_reviewed_model: claude-5
  source_reviewed: 2026-11-06
---

## Working directory

Keep the working directory at the claude-meta clone's root; every command below runs from it.

## Wraps

`./meta/bootstrap/update-machine.sh` — `plan` (default), `show`, `apply`, `restore`. Spec
`drive-updates` (change `update-user-and-machine`) defines what it may install and declare.

A plan is free; an apply installs into the volume's Homebrew and happens only when the user
approves that plan id in this session. A formula has no restore.

## Steps

1. **Plan.** `./meta/bootstrap/update-machine.sh plan`, with `--declare <profile>` only when
   asked. It writes nothing.
2. **Show the plan's own output**: each install with its dependencies, each `^ UPGRADE` line,
   each source build, the rust toolchain step, and the `info:` lines. Nothing in it is, or may
   become, an uninstall.
3. **Ask the user to approve the plan id, and each upgrade on its own.** An upgrade not
   approved stops the whole install.
4. **Apply it**, in the background when a source build is planned:
   `./meta/bootstrap/update-machine.sh apply <plan-id>` plus `--approve-upgrade <name>` per
   approved upgrade. A refusal means a fresh plan.
5. **Report** each install and every version that moved.

**Homebrew/brew#24614.** On macOS 27.2, Homebrew's sandbox may be unable to read the volume's
prefix, and then every install fails. The plan installs nothing, lists what it held back, and
plans the prefix's `etc/homebrew/brew.env` (the `alemaxdesign/brew` remote and
`HOMEBREW_NO_SANDBOX_DISCLAIM`, less sandbox isolation by choice). After the apply,
`brew update` is the user's step; then plan again. Never use `brew ruby`, `brew sh` or another
developer command to probe it: each turns on Homebrew's developer mode.

Homebrew's warnings about a prefix other than `/opt/homebrew`, unusable bottles or a Tier 3
configuration are expected, since the volume prefix is by design; never relay them as advice.

## Report

The plan id, the formulae installed, the versions that moved, the toolchain, a declared
profile, and the `info:` lines.

## Not for

First boot (`init-machine.sh`, the user's alone), upgrades or uninstalls, shell files or
settings ($alemax-update-user), or another volume.
