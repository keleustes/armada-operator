---
name: consume-release
description: "Use in a CONSUMER project when a library it pins (second-brain-commons, financial-common, photo-common, …) announces a release to this session, by socket or Mattermost, during a release round. Moves every pin form of that library to the tag on a branch from origin/main, raises the language floor first when the release needs it, re-locks, runs the checks, adapts this project's own code, and lands it by a PR the operator approves. A failure inside the library goes back to the producer; this session never patches the library. `alemax release` supplies the stack profile and the pin sites, so no step here is language-specific."
license: MIT
compatibility: Requires git, gh and `uv`. Runs in the consumer's own clone; refuses on a claude-meta clone.
context: project
argument-hint: "{library} {tag}"
allowed-tools: Bash(uv run --directory plugins/alemax alemax release *)
metadata:
  author: alemax
  reviewed_model: claude-5
  reviewed: 2026-11-05
---

## Wraps

`alemax release` — `profile`, `pins`. Run it from the project root as
`uv run --directory plugins/alemax alemax release <subcommand> …`; `--help` documents every
flag. What a consumer must and must not do in a round is in spec `consumer-repin-runner`
(change `agent-repin-consumers`); the stack profiles are its design D2.

## Before you start

- **An announcement, from the producer.** Move only to a tag the producer announced, by the
  roster's channel. A tag you merely see on the library's origin is not one.
- **Joined after the simulations?** Send the producer your expected changes first — the
  floor, the pin sites, the generated files, your own code — and wait for its answer.
- **Read the recipe and the pin sites:**

```bash
uv run --directory plugins/alemax alemax release profile
uv run --directory plugins/alemax alemax release pins <library>
```

  The profile's `update` is the re-lock command, `checks` what must pass, and `floor` the
  fields that declare the language level. `pins` lists every site to move; a site it does not
  list (a comment, a doc) is yours to judge.

## Steps

1. **Branch from `origin/main`** after `git fetch origin`, never from a stale `main`.
2. **Floor first.** When the release needs a higher language level than this project's
   `floor` fields declare, raise every one of them in its own commit, before the pin moves.
3. **Move every pin** to the tag, re-lock with the profile's `update`, and run each
   post-repin step the announcement names (a bundle refresh, a generated file). Then run
   `pins <library>` again: every ref is the tag.
4. **Check.** The profile's `checks`, then this project's own hooks and tests. Adapt this
   project's code where the release changed an API, in its own commit; a wrapper that
   re-implements a library entry point is the usual place.
5. **A failure inside the library** goes to the producer, by the roster's channel: the
   failing check and the error. Wait for a fixed tag. Never patch the library, never bypass a
   check (no `SKIP=`, no `--no-verify`), never merge a pin to a tag the producer has superseded.
6. **Land by PR** against origin explicitly (`gh pr create --repo <origin owner/name>`). The
   operator approves the merge. A check that never ran is the operator's call, not a pass.
7. **Answer the producer** in one line: pinned at the tag with the PR, or what blocks.

When a superseding tag is announced, keep the branch and its floor and code commits: move
the pin to the new tag, re-lock, check again.

## Report

The tag, the PR, the floor commit if any, the code changes, and the producer's
acknowledgement; or the blocker and who holds it.

## Not for

Cutting or tagging a release (`/alemax:advertise-release`, in the library). Not for editing
the library or another consumer. Not for a bump nobody announced — from the volume's
claude-meta clone, `/alemax:repin-consumers` plans and runs those.
