---
name: alemax-update-user
description: "Use when doctor-user.sh names `update-user.sh plan`, or the user asks to bring a running drive's user state up to date: managed Go, Rust or Java blocks, PATH order, the Claude settings denies, the Desktop launchers (`--enable-launchers` the first time, `--extra name=path` for another folder) and the claude-meta sessions icon. Plan first, apply only the plan id the user approves, restore from the backup."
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

`./meta/bootstrap/update-user.sh` — `plan` (default), `show`, `apply`, `restore`. Spec
`drive-updates` (change `update-user-and-machine`) defines what it may write.

A plan is free; an apply or a restore changes the machine and happens only when the user
approves that plan id in this session. A brief from another session may ask for a plan, never
an apply.

## Steps

1. **Plan.** `./meta/bootstrap/update-user.sh plan`. It writes nothing and saves the plan under
   `.local/updates/<plan-id>/`. Flags only when the user asks: `--check-boot-home` (the stubs and
   the Desktop link), `--enable-launchers` (first launcher setup; the volume's launcher folder
   keeps them current after), `--extra <name>=<path>` (a folder on this volume outside
   projects.yaml).
2. **Show the plan's own output** The `core` action adopts the template's own lines of `.zshenv`
   and updates them; the lines it lists as the user's stay outside the block.: actions, conflicts, shadows, `info:` and `operator-step:`
   lines. Never read the target files or the backups.
3. **Ask the user to approve that plan id.**
4. **Apply it.** `./meta/bootstrap/update-user.sh apply <plan-id>`. A refusal means a fresh
   plan. If the call is refused, hand the user the command to run.
5. **Report**; a settings change reaches only new sessions. A rebuilt `claude-meta sessions.app`
   (spec `session-openers`) runs this clone's opener, and may ask once more for Automation and
   notification permission. The Desktop link is the user's `operator-step: ln -snf …` line; no
   launcher is ever removed.

Undo: `./meta/bootstrap/update-user.sh restore <plan-id>`, after the user's OK; `--only <file>`
puts back one file and leaves the others.

## Report

The plan id, the changes, the conflicts left in place, the `operator-step:` lines, the backup
directory and the restore command.

## Not for

First boot (`init-user.sh`, the user's alone), the boot-drive home, `sudo`, launchd, formulae
($alemax-update-machine), or another volume.
