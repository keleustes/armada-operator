Round {round} for {library}: simulate moving to its next release. Read only: no branch, no lock, no commit, no sync.

Reply to claude-meta with these lines, one per finding, and nothing else:
base: <the pin you simulated from> <your origin/main sha>
pin: <file> <form> <from> -> <to>          (every pin site, as {pin_forms})
floor: <the floor change you would make, in {floor}; none if none>
generated: <a generated or vendored file that would change>
step: <a post-repin step you would run>
code: <file — the code change you expect>
test: <test — the change you expect>
break: <what breaks for a consumer, for the release note>
bug: <a defect in the library itself>
