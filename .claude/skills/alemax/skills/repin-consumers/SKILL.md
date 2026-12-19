---
name: repin-consumers
description: "Use when a library project in the fleet (second-brain-commons, financial-common, photo-common, …) is about to release and its consumers should move to the new tag, when the operator asks which pins are behind, or when a manual release needs a check round. Runs the release round from this volume's claude-meta: `alemax agent repin` opens the library and its consumers in Ghostty, asks other volumes' claude-meta for theirs, waits on presence, sends the roster, the ping and the simulation, and builds the briefs the operator approves before the library announces. Pin-only bumps can still go unattended with `repin run --headless`. Meta never edits a project."
license: MIT
compatibility: Requires git, gh, `uv`, Ghostty and the `claude` CLI. Runs from a FORK claude-meta clone on its per-volume branch — it reads that volume's projects.yaml.
context: claude-meta-only
argument-hint: "{library} [--check] [--headless]"
allowed-tools: Bash(uv run --directory plugins/alemax alemax agent repin *) Bash(uv run --directory plugins/alemax alemax presence *)
metadata:
  author: alemax
  reviewed_model: claude-5
  reviewed: 2026-11-05
---

## Wraps

`alemax agent repin` — `plan`, `open`, `roster`, `order`, `reply`, `status`, `brief`,
`check`, and `run --headless`. Run it from the repo root as
`uv run --directory plugins/alemax alemax agent repin <action> …`; `--help` documents every
flag. The round's phases, the producer's and consumers' parts and what each may not do are in
spec `consumer-repin-runner`; the library→consumer map is spec `library-consumer-map`.

**Why this session sends:** the verbs write every order but send none, because only a Claude
session can reach another one. Each order block names its recipient and a channel: a socket
(`uds:…`) goes by `SendMessage`, an `@account` by
`uv run --directory plugins/alemax alemax presence send --to @account "<text>"`. Each
answer comes back to this session; save it to a file and record it with `repin reply`.

## Steps

1. **Which library.** The operator names it, or `repin plan` shows the stale edges.
2. **Open,** after a dry run. Each participant gets its own tab, producer first, and a live
   session is reused. Note the round id it prints.

```bash
uv run --directory plugins/alemax alemax agent repin open <library> --dry-run
uv run --directory plugins/alemax alemax agent repin open <library>
```

3. **Other volumes.** Send each `repin order <round> peer-meta` block to that volume's
   claude-meta; record its answer as `repin reply <round> <volume>/claude-meta peer-meta`.
4. **Presence.** `repin roster <round> --wait 5`. Exit 3 names who is not live: ask the operator
   (AskUserQuestion) whether to go on without them. A hidden window is not a failure; presence
   is the proof.
5. **Roster, ping, simulate,** in that order, each by `repin order <round> <kind>` and sending
   every block. Record the answers (`repin reply <round> <address> ping|simulate --file <f>`)
   and read `repin status <round>`: go on only when every live consumer has answered the ping.
   A lost ping is reported by pair, and nothing is announced.
6. **Briefs.** `repin brief <round> producer`, then `consumer`, then `peer-meta`. Show each to
   the operator and send it only on their word (AskUserQuestion).
7. **The release.** On the operator's word the producer runs `/alemax:advertise-release` and
   each consumer `/alemax:consume-release`, talking to each other directly. Keep the tally with
   `repin status <round>`, and check the end on the origins: each PR merged, the tag on the
   release PR's merge commit, each clone level with `origin/main`.
8. **A superseding release.** When consumers are blocked on a library defect and the operator
   chooses a fix release, send `repin order <round> hold --superseded <old> --next <new>`
   before the new tag is announced.

**A check round** verifies a release done by hand and changes nothing: `repin check <library>`
opens and waits, then prints the producer's check order; its answer, recorded with
`repin reply <round> <producer> check`, becomes `check.md`.

**Unattended, for pin-only bumps:** `repin plan`, then `repin run --headless` narrowed with
`--base` or `--consumer`, after `--dry-run` and the operator's OK. Only `stale` edges start a
session; `major`, `inconsistent` and `unpinned` are the operator's decisions. `run` without
`--headless` is step 2.

## Report

The round id, who is live, the ping and simulation tally, each brief and the operator's
answer to it, then per consumer its PR and pin, or its blocker; for a check round, the
agreement table.

## Not for

Editing a project from here — **Guardrail 4**: each change is made by that project's own
session, the producer's with `/alemax:advertise-release` and each consumer's with
`/alemax:consume-release`. Not for opening another volume's projects: that volume's
claude-meta opens its own. Not for cutting or tagging a release.
