Consumer brief, round {round}: move to {library} {release} ({repo}).

On a branch cut from origin/main, in one PR:
1. Raise your language floor first, in its own commit, when your section below names one.
2. Move every pin form of {library} to {release}, then update: `{update}`
3. Run the shared steps:
{steps}
4. Run your checks: {checks}
5. Land by PR; the operator approves the merge.

A failure inside {library}'s own code goes to the producer ({producer}) with the failing check and the error; wait for a fixed tag, never patch the library locally. Bypass no check.

Your own extra steps, from your simulation:
{sections}
