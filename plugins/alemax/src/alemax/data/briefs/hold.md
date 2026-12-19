Round {round} for {library}: hold. {superseded} is superseded by {next}, which the producer will announce.

Until then: bypass no check (no SKIP, no --no-verify), and merge no pin to {superseded}. Keep your branch and its floor and code commits; when {next} is announced, move the pin on that same branch to {next}, re-lock, run your checks, and land it by PR.
