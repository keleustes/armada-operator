---
name: alemax-repin-consumers
description: "Use when a library project in the fleet is about to release and its consumers should move to the new tag, when the user asks which pins are behind, or when a manual release needs a check round. Run the release round from this volume's claude-meta: open the library and its consumers, ask other volumes for theirs, wait on presence, send roster, ping and simulation, and build the briefs the user approves before the library announces. Pin-only bumps can go unattended with `repin run --headless`."
license: MIT
metadata:
  author: alemax
  version: "3.0"
  source_reviewed_model: claude-5
  source_reviewed: 2026-11-05
---

## Working directory

Keep the working directory at the claude-meta clone's root; every command below runs from it.
`alemax` is the packaged CLI under `plugins/alemax/`. This runs only in a claude-meta clone:
it reads that volume's `projects.yaml`.

## Wraps

`alemax agent repin` — `plan`, `open`, `roster`, `order`, `reply`, `status`, `brief`, `check`,
and `run --headless`, run as `uv run --directory plugins/alemax alemax agent repin <action>`.
Specs `consumer-repin-runner` and `library-consumer-map` define the round and the map.

The verbs write every order and send none. Each block names its recipient and a channel: an
`@account` goes by `uv run --directory plugins/alemax alemax presence send --to @account "<text>"`,
a `uds:` socket by the harness's session messaging when it has one. Save each answer to a file
and record it with `repin reply`.

## Steps

1. **Which library:** named by the user, or from `repin plan`'s stale edges.
2. **Open,** after `repin open <library> --dry-run`: `repin open <library>`, producer first, live
   sessions reused. Note the round id.
3. **Other volumes:** send each `repin order <round> peer-meta` block; record each answer as
   `repin reply <round> <volume>/claude-meta peer-meta`.
4. **Presence:** `repin roster <round> --wait 5`; exit 3 names who is not live, and the user
   decides whether to go on without them.
5. **Roster, ping, simulate:** `repin order <round> <kind>` for each, send every block, record
   the answers, and read `repin status <round>`. Go on only when every live consumer answered
   the ping.
6. **Briefs:** `repin brief <round> producer|consumer|peer-meta`; show each to the user and send
   it only on their word.
7. **The release:** the producer runs $alemax-advertise-release and each consumer
   $alemax-consume-release. Keep the tally with `repin status`, and check the origins at the
   end: PRs merged, the tag on the release PR's merge commit, clones level with `origin/main`.
8. **Superseding:** `repin order <round> hold --superseded <old> --next <new>` before the new tag
   is announced.

A check round changes nothing: `repin check <library>`, then record the producer's answer with
`repin reply <round> <producer> check`. Unattended pin-only bumps: `repin plan`, then
`repin run --headless` (after `--dry-run` and the user's OK); only `stale` edges start a session.

## Report

The round id, who is live, the ping and simulation tally, each brief and the user's answer,
then per consumer its PR and pin or its blocker; for a check round, the agreement table.

## Not for

Editing a project from the claude-meta clone, opening another volume's projects, or cutting a
release.
