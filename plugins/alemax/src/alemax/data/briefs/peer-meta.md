Release round {round} for {library} ({repo}), from {sender}. Your volume's projects may consume it; the producer is {producer}.

1. Find this volume's consumers: `depends_on` in your projects.yaml first, then `uv run --directory plugins/alemax alemax deps find {library}` for the pins in build files.
2. Open each consumer in Ghostty without starting work: `uv run --directory plugins/alemax alemax agent repin open {library} --round {round} --consumers-only`.
3. Answer {sender} with one line per consumer once it is live, and nothing else:
participant: <volume>/<project> @<account> <socket or -> <pinned ref>

Change nothing in any project.
