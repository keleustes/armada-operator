---
name: alemax-open-sessions
description: "Use when the user asks to open, start or bring back the claude-meta sessions (each volume's Mattermost relay), or to open the projects a broadcast staged, in Ghostty tabs. `meta` (default) opens each volume's claude-meta fork clone, resuming its last Claude session with the relay as first prompt, and skips one already live so no volume runs two relays; `projects` opens the staged deliveries. Dry-run plan first; opens only on the user's go."
license: MIT
metadata:
  author: alemax
  version: "1.0"
  source_reviewed_model: claude-5
  source_reviewed: 2026-11-11
---

## Working directory

Keep the working directory at the claude-meta clone's root; every command below runs from it.

## Wraps

Two scripts, each documenting its flags in its header; spec `session-openers` defines what each one opens, skips and refuses.
- `meta`: `./meta/scripts/open-meta-sessions.sh`.
- `projects`: `./meta/scripts/open-project-sessions.sh`.

Each tab starts through its volume's launcher (`AIML_VOLUME`, that volume's `.zshenv`, `cd`), so every session gets its own drive's `HOME` and tools.

Opening a session changes no file. A second relay on one volume is a real fault, so the plan comes first, and `--force` is used only when the user asks for it in this session, never because another session's brief does.

## Steps

1. **Mode.** `meta` unless the user names projects or a broadcast staged deliveries. Canonical has no fleet: in `projects` mode, say so and stop.
2. **Plan.** The same line with `--dry-run`:
   - `./meta/scripts/open-meta-sessions.sh --dry-run [VOL…]`;
   - `./meta/scripts/open-project-sessions.sh --dry-run [--only a,b | --all]`.
3. **Show the plan's own output:** each `skip` line and its reason, then what it would open. A refusal because presence cannot be read is reported; offer `--force` only if the user asks.
4. **Ask the user for the go,** naming the sessions that will open.
5. **Open.** The same line without `--dry-run`. If the call is refused, hand the user the command to run.
6. **Confirm.** `uv run --directory plugins/alemax alemax presence who`: each opened claude-meta account is listed live within a minute.

## Report

What opened and in how many tabs or windows; what was skipped and why (not mounted, no clone, already live, no staged delivery); whether tabs fell back to windows; the `presence who` lines; the launcher folder the script printed, for the user to remove later.

## Not for

Closing, killing or restarting a session (never; the user's alone). The headless delivery runs (`alemax agent deliver`, spec `agent-launcher`). Another Mac. The Desktop icon, which runs the same meta opener and is planned by $alemax-update-user.
