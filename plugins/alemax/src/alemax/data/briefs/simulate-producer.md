Round {round} for {library}: simulate the release you would announce. Read only: no branch, no version bump, no tag, no commit.

Reply to claude-meta with these lines, and nothing else:
base: <tag or sha you simulated on> <origin/main sha>
release: <the tag you would announce, in the profile's form: {tag_form}>
version: <the version {version_source} would carry>
changelog: <one line per change a consumer will notice>
step: <one line per step every consumer must run after moving the pin; none if none>
floor: <the language floor the release needs, as {floor}; none if unchanged>
