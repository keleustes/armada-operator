Check round {round} for {library}: nothing is built, locked, synced, branched, committed or tagged anywhere.

Ask each consumer on the roster, by its channel, for:
- its pins of {library}, every form;
- the version and commit its lock resolves;
- the installed version, read without a sync (for Python, `.venv/bin/python -c "import importlib.metadata as m; print(m.version('<package>'))"`, never through `uv run`);
- whether its local main is level with origin/main.

Then reply to claude-meta with one agreement table: your release tag and commit, then one row per consumer, and a last line `agree: yes` or `agree: no — <who differs>`.
