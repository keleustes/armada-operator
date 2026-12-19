---
name: advertise-release
description: "Use in a LIBRARY project (second-brain-commons, financial-common, photo-common, …) when the operator approves a release for its consumers, after a release round from claude-meta has handed this session the roster. Bumps the version by PR, tags the merge commit only once origin shows the PR merged, publishes when the stack needs it, and announces the tag with a short changelog to every consumer on the roster; then takes bug reports back. `alemax release` supplies this project's stack profile and the merged-on-origin gate, so no step here is language-specific. Never edits a consumer."
license: MIT
compatibility: Requires git, gh and `uv`. Runs in the library's own clone; refuses on a claude-meta clone.
context: project
argument-hint: "{version, e.g. 0.9.7}"
allowed-tools: Bash(uv run --directory plugins/alemax alemax release *)
metadata:
  author: alemax
  reviewed_model: claude-5
  reviewed: 2026-11-05
---

## Wraps

`alemax release` — `profile`, `merged`. Run it from the project root as
`uv run --directory plugins/alemax alemax release <subcommand> …`; `--help` documents every
flag. The round this skill belongs to, and what the producer must and must not do, are in
spec `consumer-repin-runner` (change `agent-repin-consumers`); the stack profiles are its
design D2. Every `git`, `gh`, tag and message below is a line this session runs deliberately.

## Before you start

- **The operator's word, and a roster.** A release is announced only when the operator
  approves it (the round's step 8). The roster names each consumer's address, Mattermost
  account and, on this Mac, its socket. No roster: ask for one; never guess consumers.
- **The profile is the recipe.** Read it first:

```bash
uv run --directory plugins/alemax alemax release profile
```

  `version_source` is where the version lives (for Go it is the tag itself: no bump PR),
  `tag_form` is the tag's shape (a nested Go module tags `<subdir>/vX.Y.Z`), and `publish`,
  when not empty, is a step consumers need before they can pull.

## Steps

1. **A clean `main`.** `git fetch origin`; the working tree clean and `main` level with
   `origin/main`. Anything else is the operator's to settle first.
2. **Bump by PR.** On a branch from `origin/main`, set the version at `version_source`, commit,
   push, and open the PR against origin explicitly (`gh pr create --repo <origin owner/name>`):
   a bare `gh pr create` in a fork targets upstream. The operator approves the merge. A tag
   that exists and was never announced may be announced without a new bump.
3. **Tag only what origin shows merged.** The operator saying "merged" is not enough:

```bash
uv run --directory plugins/alemax alemax release merged <pr> --tag <tag>
```

   Exit 0 names the merge commit: tag that commit (`git tag -a <tag> <sha>`), push the tag, and
   run the check again. Exit 1 with the PR open: tag nothing, say so. Exit 1 with the tag on
   another commit: delete it locally and on origin, with the operator's OK, before anyone is told.
4. **Publish** when the profile's `publish` is not empty, and say where it went.
5. **Announce** to every consumer on the roster, by its socket when it has one, else its
   Mattermost account
   (`uv run --directory plugins/alemax alemax presence send --to @<account> "<text>"`): the
   tag, a short changelog
   (`git log --oneline <previous tag>..<tag>`), any language floor the release raises, every
   post-repin step this library needs (a bundle refresh, a generated file), and the breaking
   notes the consumers' simulations reported. The same text goes to every consumer.
6. **Take bug reports back.** A consumer sends the failing check and the error. Reproduce it
   here; a fix is a new patch release by the same steps, on the operator's word.
7. **A superseding release.** Before announcing it, tell every consumer to bypass no check
   and merge no pin to the superseded tag, and to keep its branch: it moves the pin, nothing else.

## Report

The tag, the merge commit it is on, the publish step if any, and per consumer whether it
received the announcement and how (socket or account); then each bug report and its fix tag.

## Not for

Editing, branching or pinning a consumer — each consumer moves in its own session with
`/alemax:consume-release`. Not for opening the round, the roster or the simulations — that is
`/alemax:repin-consumers` in the volume's claude-meta clone. Never tag a commit the origin
does not show as the release PR's merge commit.
