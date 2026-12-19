---
name: alemax-advertise-release
description: "Use in a library project when the user approves a release for its consumers, after a release round from claude-meta handed this session the roster. Bump the version by PR, tag only the merge commit origin shows, publish when the stack needs it, announce the tag and changelog to every consumer, then take bug reports back. Never edits a consumer."
license: MIT
metadata:
  author: alemax
  version: "1.0"
  source_reviewed_model: claude-5
  source_reviewed: 2026-11-05
---

## Working directory

Keep the working directory at the library project's root; every command below runs from it.
`alemax` is the packaged CLI under `plugins/alemax/`. This refuses on a claude-meta clone.

## Wraps

`alemax release` — `profile`, `merged`, run as
`uv run --directory plugins/alemax alemax release <subcommand>`. Spec `consumer-repin-runner`
(change `agent-repin-consumers`) defines the round and the producer's part; its design D2
defines the stack profiles.

## Before you start

- A release is announced only on the user's word, to the consumers on the roster (address,
  Mattermost account, socket). No roster: ask for one.
- Read the profile: `uv run --directory plugins/alemax alemax release profile`. It gives
  `version_source` (for Go, the tag itself: no bump PR), `tag_form` (a nested Go module tags
  `<subdir>/vX.Y.Z`) and `publish`.

## Steps

1. **Clean `main`.** After `git fetch origin`, the tree is clean and `main` is level with
   `origin/main`.
2. **Bump by PR** from a branch off `origin/main`, opened with
   `gh pr create --repo <origin owner/name>`. The user approves the merge. A tag that was never
   announced may be announced without a new bump.
3. **Tag what origin shows merged.**
   `uv run --directory plugins/alemax alemax release merged <pr> --tag <tag>`: exit 0 names the
   merge commit, so tag it (`git tag -a <tag> <sha>`), push the tag and check again. Exit 1 with
   the PR open: no tag. Exit 1 with the tag elsewhere: delete it, with the user's OK, before
   anyone is told.
4. **Publish** when `publish` is not empty.
5. **Announce** to every consumer: by
   `uv run --directory plugins/alemax alemax presence send --to @<account> "<text>"`, or by its
   socket when the harness can reach one. The text gives the tag, a changelog
   (`git log --oneline <previous tag>..<tag>`), any floor the release raises, each post-repin
   step this library needs, and the consumers' breaking notes.
6. **Bug reports** come back with the failing check and the error; a fix is a new patch
   release by the same steps, on the user's word.
7. **Superseding a release:** first tell every consumer to bypass no check, merge no pin to the
   old tag, and keep its branch.

## Report

The tag and its merge commit, the publish step, who received the announcement and how, then
each bug report and its fix tag.

## Not for

Editing a consumer ($alemax-consume-release runs there), opening the round
($alemax-repin-consumers in claude-meta), or tagging any commit other than the release PR's
merge commit as origin shows it.
