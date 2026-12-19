---
name: alemax-consume-release
description: "Use in a consumer project when a library it pins announces a release to this session during a release round. Move every pin of that library to the tag on a branch from origin/main, raise the language floor first when needed, re-lock, check, adapt this project's code, and land it by a PR the user approves. Library failures go back to the producer; never patch the library."
license: MIT
metadata:
  author: alemax
  version: "1.0"
  source_reviewed_model: claude-5
  source_reviewed: 2026-11-05
---

## Working directory

Keep the working directory at the consumer project's root; every command below runs from it.
`alemax` is the packaged CLI under `plugins/alemax/`. This refuses on a claude-meta clone.

## Wraps

`alemax release` — `profile`, `pins`, run as
`uv run --directory plugins/alemax alemax release <subcommand>`. Spec `consumer-repin-runner`
(change `agent-repin-consumers`) defines a consumer's part; its design D2 defines the stack
profiles.

## Before you start

- Move only to a tag the producer announced by the roster's channel.
- Joined after the simulations: send the producer your expected floor, pin, generated-file and
  code changes first, and wait.
- `uv run --directory plugins/alemax alemax release profile` gives `update` (re-lock),
  `checks` and `floor`; `uv run --directory plugins/alemax alemax release pins <library>` lists
  every pin site.

## Steps

1. **Branch from `origin/main`** after `git fetch origin`.
2. **Floor first,** in its own commit, when the release needs a higher level than `floor`
   declares.
3. **Move every pin,** re-lock with `update`, run each post-repin step the announcement names,
   then run `pins <library>` again: every ref is the tag.
4. **Check** with `checks`, then this project's hooks and tests; adapt this project's code in
   its own commit.
5. **A failure inside the library** goes to the producer with the failing check and the error.
   Wait for a fixed tag; never patch the library, never bypass a check, never merge a pin to a
   superseded tag.
6. **Land by PR** with `gh pr create --repo <origin owner/name>`; the user approves the merge.
   A check that never ran is the user's call.
7. **Answer the producer** in one line: pinned with the PR, or what blocks.

A superseding tag: keep the branch, move the pin, re-lock, check again.

## Report

The tag, the PR, the floor commit, the code changes and the producer's acknowledgement; or the
blocker.

## Not for

Cutting a release ($alemax-advertise-release), editing the library or another consumer, or a
bump nobody announced ($alemax-repin-consumers in claude-meta).
