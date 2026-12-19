Producer brief, round {round}: {library} ({repo}), stack {stack}.

Release to announce: {release} (version {version}).
Changelog:
{changelog}

For the release note, from the consumers' simulations:
{breaks}

Library defects the consumers found:
{bugs}

Steps every consumer runs after moving the pin:
{steps}

Publish: {publish}

Tag only the release PR's merge commit, after the origin shows it merged: `uv run --directory plugins/alemax alemax release merged <pr> --tag {release}` names the commit, or refuses while the PR is open (`/alemax:advertise-release`). Then announce {release} with its changelog to every consumer on the roster.
