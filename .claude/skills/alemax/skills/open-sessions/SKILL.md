---
name: open-sessions
description: "Use when the operator asks to open, start or bring back the claude-meta sessions (each volume's relay), or to open the projects a broadcast staged, in Ghostty tabs. `meta` (the default) opens each volume's claude-meta fork clone, resuming its last session with `/alemax:mattermost-relay` first, and skips one already live so no volume runs two relays; `projects` opens the staged deliveries with `/alemax:complete-update`. Shows the dry-run plan first and opens only on the operator's go."
license: MIT
compatibility: Requires bash, zsh, Ghostty 1.3 or later for tabs (one window per session otherwise), and `uv` for presence. Runs in a claude-meta clone; `projects` needs a fork clone's projects.yaml.
context: claude-meta-only
argument-hint: "[meta|projects] [--fresh] [--force] [--layout tabs|windows] [VOL…|--only a,b|--all]"
allowed-tools: Bash(./meta/scripts/open-meta-sessions.sh *), Bash(./meta/scripts/open-project-sessions.sh *), Bash(uv run --directory plugins/alemax alemax presence who)
metadata:
  author: alemax
  reviewed_model: claude-5
  reviewed: 2026-11-11
---

## Wraps

Two scripts. Run them from the repo root; each one's header documents its flags. What each one opens, skips and refuses is spec `session-openers`.
- `meta` wraps `./meta/scripts/open-meta-sessions.sh`.
- `projects` wraps `./meta/scripts/open-project-sessions.sh`.

Each tab starts through its volume's launcher: `AIML_VOLUME`, that volume's `.zshenv`, then `cd`. So every session gets its own drive's `HOME` and tools.

Opening a session changes no file and installs nothing. A second relay on one volume is a real fault, though, so the plan comes first, and `--force` is the operator's word only. It is never a brief's.

## Steps

1. **Pick the mode.** The default is `meta`. Use `projects` when the operator names projects, or a broadcast staged deliveries. Canonical has no fleet: in `projects` mode, say so and stop.
2. **Plan.** Run the same line with `--dry-run`:
   - `./meta/scripts/open-meta-sessions.sh --dry-run [VOL…]`;
   - `./meta/scripts/open-project-sessions.sh --dry-run [--only a,b | --all]`.
3. **Show the plan as printed:** each `skip` line with its reason, then the sessions it would open. If the meta opener refuses because presence cannot be read, report that. Offer `--force` only if the operator asks for it.
4. **Ask for the go.** Name the sessions that will open.
5. **Open.** Run the same line without `--dry-run`. If the harness refuses the call, give the operator the line with a leading `!` to run.
6. **Confirm.** Run `uv run --directory plugins/alemax alemax presence who`. Each opened claude-meta account should be listed live within a minute, and each volume should run one relay.

## Report

- What opened, and in how many tabs or windows.
- What was skipped, and why: not mounted, no clone, already live, or no staged delivery.
- Whether the tab layout fell back to windows.
- The `presence who` lines for the accounts opened.
- The launcher folder the script printed. The operator removes it once the sessions are done.

## Not for

- **Closing, killing or restarting a session.** Never; that is the operator's alone (Guardrail 7).
- **The headless delivery runs:** `alemax agent deliver` (spec `agent-launcher`) opens a tab only for a session that needs the operator.
- **Another Mac:** run it there.
- **The Desktop icon.** It runs the same meta opener. `/alemax:update-user` plans and builds the icon.
