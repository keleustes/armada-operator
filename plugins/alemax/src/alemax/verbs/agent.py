"""`alemax agent` — start bounded Claude sessions in the right folder (spec `agent-launcher`).

    deliver [--run ID] [--parallel N] [--max-turns N] [--timeout MIN] [--dry-run]
            [--no-post] [--no-tabs]
        For each project a broadcast run delivered to, start a headless session in that
        project's own folder running `/alemax:complete-update` with no human (design D11).
        Wait for all of them, keep each result in this clone's .local/, print a summary,
        post it, and open a Ghostty tab only for a session that needs the operator (D13).

    repin plan
        Read every active project's pins from origin/main:pyproject.toml, resolve each pinned
        base's latest vMAJOR.MINOR.PATCH tag with `git ls-remote`, classify each edge, and
        write `.local/repins/<run-id>.json` (change agent-repin-consumers). Writes nothing else.

    repin run --headless [--run ID] [--base NAME] [--consumer NAME] [--parallel N]
              [--max-turns N] [--timeout MIN] [--dry-run] [--no-post] [--no-tabs]
        Opt-in (design D7): for each consumer with a `stale` edge in a plan, start one
        headless session in its own folder that moves those pins, re-locks, checks and lands
        them by PR, under the repin contract. `major`, `inconsistent` and `unpinned` edges
        start nothing; they are listed as operator decisions.
    repin run --base LIBRARY [--dry-run]
        Without --headless: the interactive round for LIBRARY, which is `repin open LIBRARY`.

Runs in a claude-meta clone, the one whose `/alemax:update-skills` wrote the run record
(`.local/broadcasts/<run-id>.json`, D10). `deliver` never reads a project's repo: each
result is the output of a process this verb started. `repin plan` does read one thing from
each project: it fetches, then reads `origin/main:pyproject.toml` for its pins. Each session is the project's own, in its own
folder with its own settings and plugins (Guardrail 4, as amended by D7), and it merges a
clean delivery to the project's `main` itself (D12).

Each session gets the delivery contract appended to its system prompt (D11), so a project
whose installed complete-update predates these rules still ends with a status line. A
session with no status line is `unclear` and is treated as waiting for the operator. Each
waiting session gets a launcher kept beside the results, and a Ghostty tab that resumes it
with the volume's environment and the headless run's tools (D13).

Exit codes: 0 every run ended `done` or `nothing-to-apply` with no operator step pending
(or a dry run) · 3 a run needs the operator, is unclear, timed out or failed, an operator
step is pending, or a delivered project could not be started · 1 not a claude-meta clone,
or no run record.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import pins as pins_mod
from ..io import ERROR, FOUND, OK, die
from ..repo import is_meta_repo, toplevel
from .collect import active_projects

PROMPT = "/alemax:complete-update"
AUTONOMOUS_ENV = "ALEMAX_AUTONOMOUS"
# The tools a delivery needs: read and edit the checkout, git and gh, re-lock and run the
# project's checks, and the alemax verbs. Anything else is denied in -p, which ends the run
# as needs-operator naming the call (design D11, risks).
ALLOWED_TOOLS = (
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "Bash(git *)",
    "Bash(gh *)",
    "Bash(uv *)",
    "Bash(go *)",
    "Bash(cargo *)",
    "Bash(mvn *)",
    "Bash(make *)",
    "Bash(pre-commit *)",
)
DONE_STATUSES = ("done", "nothing-to-apply")
LINE_STATUSES = ("done", "needs-operator", "nothing-to-apply")
# Each of these leaves a session the operator can resume and finish (design D11, D13).
# A timed-out or turn-capped session needs the operator as much as one that asked: on
# aiml01's first run mobile-env (timeout) and i-m-getting-hired (max-turns) both did.
WAITING_STATUSES = ("needs-operator", "unclear", "timeout", "max-turns")
STEP_PREFIX = "operator-step:"
LAST_MESSAGE_CHARS = 4000
# Set by `uv run` around this verb; a project session must use its own environment.
RUNNER_ONLY_ENV = ("VIRTUAL_ENV",)
MINIMUM_PYTHON_FALLBACK = "3.14"

# The delivery contract travels with the command (design D11), because the session loads
# the project's INSTALLED complete-update, which can predate these rules: aiml01's first
# run came back all `unclear`, every session on a skill with no final line.
CONTRACT = """\
You are completing a meta delivery with no human watching ({env}=1). These rules
override any step of /alemax:complete-update that disagrees with them.
- Never ask. Wherever you would ask, stop as needs-operator.
- Cut your delivery branch from origin/main after `git fetch`, never from the branch the
  clone is on: the floor commits, the pick and the PR all sit on it.
- First, compare `git show origin/main:.meta-version` with the .meta-version on the
  delivery's tip. When they are equal the delivery has already landed (from another
  machine, for one): end `nothing-to-apply: already at <pin>` and change nothing.
- The delivered Python needs {python}, and it runs under `uv run --script`, so only the
  project's own linters meet that floor. If a requires-python, .python-version or ruff
  target-version the project tracks is below {python}, before the pick:
  1. if the project's linters already skip the delivered paths (.agents/, plugins/,
     .claude/, the delivered bin/ files), change nothing and note it;
  2. otherwise exclude those paths in every tool the project configures that walks the
     tree (ruff extend-exclude, the .pre-commit-config.yaml exclude:, since pre-commit
     passes files by name, mypy, pyright, pytest), and commit that alone. You can't
     write .pre-commit-config.yaml: when it needs the exclude, stop as needs-operator
     naming the line;
  3. raise the versions (">={python}", "{python}", "{ruff}") and run `uv lock`, as its
     own commit, only when the project's CI or Makefile runs a delivered script with its
     own python rather than `uv run --script`.
  The project keeps its own Python otherwise. A failing `uv lock` or check stops as
  needs-operator naming the package or check. No .python-version: note it, do not stop.
- Never edit .claude/settings.json or .claude/settings.local.json. For settings run
  `uv run --script bin/reconcile-settings.py apply --stage` and report the cp line it
  prints as an operator step.
- A file you may not edit (.pre-commit-config.yaml, for one): keep git's result when the
  pick merges it cleanly, or take the delivered copy with git when the project's copy
  equals the delivery's base. When the pick's only conflicts are `rev:` lines in
  .pre-commit-config.yaml, those versions are the project's (Dependabot, pre-commit
  autoupdate): `git cherry-pick --abort`, then `git cherry-pick -X ours <the same commit>`.
  Any other conflict in it stops as needs-operator naming the file. Claude Code protects
  it: Edit and a shell redirect into it are refused. Take a whole copy with
  `git checkout <ref> -- <path>` or `git checkout --theirs <path>`; a line it needs
  changed stops as needs-operator naming the line.
- When the project's own linters flag files under a top-level folder the delivery adds
  (.agents/, plugins/), exclude that folder in the project's linter config; never edit
  the delivered files.
- Land a clean delivery by PR, never by a push to main: commit on the delivery branch,
  push it to origin, `gh pr create --repo <origin's owner/name>`, watch its checks, then
  `gh pr merge`. Watch once, in one Bash call with a 600000 ms timeout:
  `gh pr checks <pr> --watch --fail-fast`. A failing check is needs-operator; checks still
  pending after that, or never started (no runner), end
  `needs-operator: checks pending <names>`; never wait a second time. After the merge,
  delete the meta-broadcast/* branch on origin and locally, and remove the broadcast's
  staged worktree with `git worktree remove`.
- On a stop, leave the branch and worktree as they are.
End your final reply with these lines, nothing after them:
operator-step: <command>   (one line per command only the operator may run; none if none)
done: <pin> <merge sha> <pr url> | needs-operator: <the question> | nothing-to-apply: <why>
"""


# --- the run record -----------------------------------------------------------------


def runs_dir(root: Path) -> Path:
    return Path(os.environ.get("BROADCAST_RUNS_DIR") or root / ".local" / "broadcasts")


def load_record(root: Path, run_id: str | None) -> dict[str, Any]:
    base = runs_dir(root)
    if run_id:
        path = base / f"{run_id}.json"
    else:
        records = sorted(base.glob("*.json"))
        if not records:
            die(f"no run record in {base} — run /alemax:update-skills first", code=ERROR)
        path = records[-1]
    if not path.is_file():
        die(f"no run record {path}", code=ERROR)
    record = json.loads(path.read_text())
    record["_path"] = str(path)
    return record


def minimum_python(root: Path) -> str:
    """The Python minimum from the shipped toolchain check, its one machine-readable copy."""
    check = root / "scaffolding" / "templates" / "bin" / "toolchain-check.py"
    try:
        found = re.search(r'"python":\s*"([0-9.]+)"', check.read_text(encoding="utf-8"))
    except OSError:
        found = None
    return found.group(1) if found else MINIMUM_PYTHON_FALLBACK


def contract(python: str) -> str:
    return CONTRACT.format(env=AUTONOMOUS_ENV, python=python, ruff="py" + python.replace(".", ""))


def volume_of(path: str) -> str | None:
    parts = Path(os.path.realpath(path)).parts
    return parts[2] if len(parts) > 2 and parts[1] == "Volumes" else None


# --- one session --------------------------------------------------------------------


def claude_command(
    claude: str,
    max_turns: int,
    python: str = MINIMUM_PYTHON_FALLBACK,
    prompt: str = PROMPT,
    system: str | None = None,
) -> list[str]:
    return [
        claude,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        " ".join(ALLOWED_TOOLS),
        "--max-turns",
        str(max_turns),
        "--append-system-prompt",
        contract(python) if system is None else system,
    ]


def resume_command(claude: str, session_id: str) -> str:
    """The resumed session keeps the headless run's tools (design D13)."""
    return shlex.join(
        [
            claude,
            "--resume",
            session_id,
            "--permission-mode",
            "acceptEdits",
            "--allowedTools",
            " ".join(ALLOWED_TOOLS),
        ]
    )


def final_line(text: str) -> tuple[str, str]:
    """(status, line) from the session's last reply: the last `done|needs-operator|...:` line."""
    for raw in reversed((text or "").strip().splitlines()):
        line = raw.strip().strip("`")
        for status in LINE_STATUSES:
            if line.startswith(status + ":"):
                return status, line
    return "unclear", ""


def operator_steps(text: str) -> list[str]:
    return [
        line.strip().strip("`")[len(STEP_PREFIX) :].strip()
        for line in (text or "").splitlines()
        if line.strip().strip("`").startswith(STEP_PREFIX)
    ]


def run_one(
    project: dict[str, Any], cmd: list[str], timeout_s: int, resume_id: str | None = None
) -> dict[str, Any]:
    # The id is fixed before the start, so a session killed at its time limit, which never
    # writes its result, can still be resumed in a tab (design D13). A resumed session
    # keeps the id it had.
    if resume_id:
        session_id = resume_id
        cmd = [*cmd, "--resume", resume_id]
    else:
        session_id = str(uuid.uuid4())
        cmd = [*cmd, "--session-id", session_id]
    env = {k: v for k, v in os.environ.items() if k not in RUNNER_ONLY_ENV}
    env[AUTONOMOUS_ENV] = "1"
    vol = volume_of(project["path"])
    if vol:
        env["AIML_VOLUME"] = f"/Volumes/{vol}"
    out: dict[str, Any] = {
        "project": project["name"],
        "path": project["path"],
        "session_id": session_id,
    }
    try:
        done = subprocess.run(
            cmd, cwd=project["path"], env=env, capture_output=True, text=True, timeout=timeout_s
        )
    except subprocess.TimeoutExpired:
        return {**out, "status": "timeout", "stop_reason": f"past {timeout_s} s"}
    except OSError as exc:
        return {**out, "status": "failed", "stop_reason": f"{type(exc).__name__}: {exc}"}
    out["exit_code"] = done.returncode
    try:
        result = json.loads(done.stdout or "{}")
    except ValueError:
        result = {}
    text = str(result.get("result", ""))
    status, line = final_line(text)
    if result.get("subtype") == "error_max_turns":
        status = "max-turns"
    elif not result:
        status = "failed"
    out.update(
        status=status,
        line=line,
        last_message=text[-LAST_MESSAGE_CHARS:],
        operator_steps=operator_steps(text),
        session_id=result.get("session_id") or session_id,
        turns=result.get("num_turns"),
        cost_usd=result.get("total_cost_usd"),
        stop_reason=result.get("subtype"),
        stderr_tail=(done.stderr or "")[-500:],
    )
    return out


# --- the operator's tabs (design D13) -------------------------------------------------


def as_applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def waiting_for_operator(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in results if r.get("status") in WAITING_STATUSES and r.get("session_id")]


def volume_home(vol: str) -> Path:
    """The operator's home on a volume, as the Desktop launchers source it."""
    return Path("/Volumes") / vol / "Users" / (os.environ.get("USER") or "")


def launcher_script(title: str, path: str, command: str) -> str:
    """The open-project-sessions.sh launcher: the volume's environment, the folder, a command."""
    lines = ["#!/bin/zsh", f"# {title}"]
    vol = volume_of(path)
    if vol:
        zshenv = shlex.quote(str(volume_home(vol) / ".zshenv"))
        lines += [
            f"export AIML_VOLUME={shlex.quote('/Volumes/' + vol)}",
            f"[[ -f {zshenv} ]] && source {zshenv}",
        ]
    lines += [f"cd {shlex.quote(path)} || exit 1", f"exec {command}"]
    return "\n".join(lines) + "\n"


def launcher_body(r: dict[str, Any], claude: str) -> str:
    """Resume one waiting session (design D13)."""
    return launcher_script(
        f"alemax agent deliver — resume {r['project']}",
        r["path"],
        resume_command(claude, r["session_id"]),
    )


def write_launchers(waiting: list[dict[str, Any]], claude: str, out_dir: Path) -> list[str]:
    """One launcher per waiting session, kept with the run's results."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for r in waiting:
        f = out_dir / f"resume-{r['project']}.sh"
        f.write_text(launcher_body(r, claude))
        f.chmod(0o755)
        paths.append(str(f))
    return paths


def tabs_script(waiting: list[dict[str, Any]], launchers: list[str]) -> str:
    """One Ghostty window, a tab per waiting session, each started by its launcher."""
    lines = ['tell application "Ghostty"', "  activate"]
    for i, (r, cmd) in enumerate(zip(waiting, launchers, strict=True)):
        lines += [
            "  set cfg to new surface configuration",
            f"  set initial working directory of cfg to {as_applescript(r['path'])}",
            f"  set command of cfg to {as_applescript(cmd)}",
            "  set w to new window with configuration cfg"
            if i == 0
            else "  new tab in w with configuration cfg",
        ]
    # Again after the window: one opened by AppleScript can land behind other windows or on
    # another Space, and in a check round the operator saw nothing while every session ran
    # (change agent-repin-consumers, design D5).
    lines += ["  activate", "end tell"]
    return "\n".join(lines) + "\n"


def resume_tabs(results: list[dict[str, Any]], claude: str, out_dir: Path) -> list[str]:
    """Open the tabs (design D13); with nothing waiting, open nothing."""
    waiting = waiting_for_operator(results)
    if not waiting:
        return []
    launchers = write_launchers(waiting, claude, out_dir)
    open_in_ghostty(waiting, launchers)
    return [r["project"] for r in waiting]


def open_in_ghostty(rows: list[dict[str, Any]], launchers: list[str]) -> None:
    """One window, a tab per row, the first row first; one window per row on an older Ghostty."""
    script = tabs_script(rows, launchers)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "tabs.applescript"
        src.write_text(script)
        compiled = subprocess.run(
            ["osacompile", "-o", str(Path(tmp) / "tabs.scpt"), str(src)], capture_output=True
        )
        opened = compiled.returncode == 0 and (
            subprocess.run(
                ["osascript", str(Path(tmp) / "tabs.scpt")], capture_output=True
            ).returncode
            == 0
        )
    if not opened:  # an older Ghostty: one window per session, the launchers' proven call
        for r, cmd in zip(rows, launchers, strict=True):
            subprocess.run(
                [
                    "open",
                    "-na",
                    "Ghostty.app",
                    "--args",
                    f"--working-directory={r['path']}",
                    f"--initial-command={cmd}",
                ],
                capture_output=True,
            )


# --- deliver ------------------------------------------------------------------------


def summary(
    record: dict[str, Any],
    results: list[dict[str, Any]],
    skipped: list[str],
    kind: str = "delivery",
) -> str:
    rows = [f"{kind} run {record['run']} — {len(results)} session(s)"]
    for r in results:
        rows.append(
            f"  {r['status']:<17} {r['project']:<40} {r.get('line') or r.get('stop_reason') or ''}"
        )
    for s in skipped:
        rows.append(f"  {'not started':<17} {s}")
    steps = [(r["project"], s) for r in results for s in r.get("operator_steps") or []]
    if steps:
        rows.append(f"operator steps ({len(steps)}), each run in its project's folder:")
        rows += [f"  {project:<40} {s}" for project, s in steps]
    return "\n".join(rows)


def post_summary(root: Path, text: str) -> None:
    """Post from this clone's own account; Mattermost is optional, so a failure is a note."""
    done = subprocess.run(
        [
            "uv",
            "run",
            "--quiet",
            "--project",
            str(root / "plugins" / "alemax"),
            "alemax",
            "presence",
            "post",
            text,
        ],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        print(f"note: summary not posted ({(done.stderr or done.stdout).strip()[:200]})")


def cmd_deliver(a: argparse.Namespace) -> int:
    root = toplevel()
    if not is_meta_repo(root):
        die(
            "deliver runs in the claude-meta clone whose broadcast wrote the run record", code=ERROR
        )
    record = load_record(root, a.run)
    claude = a.claude or os.environ.get("ALEMAX_CLAUDE") or "claude"
    here = volume_of(str(root))
    targets, skipped = [], []
    for p in record.get("projects", []):
        if p.get("status") != "delivered":
            continue
        if here and volume_of(p["path"]) not in (None, here):
            skipped.append(f"{p['name']} — on another volume; start it from that volume's clone")
            continue
        if not Path(p["path"]).is_dir():
            skipped.append(f"{p['name']} — {p['path']} is not here")
            continue
        targets.append(p)
    cmd = claude_command(claude, a.max_turns, minimum_python(root))
    print(
        f"run {record['run']}: {len(targets)} delivered project(s) to complete ({record['_path']})"
    )
    if a.dry_run:
        shown = shlex.join(c if c != cmd[-1] else "<the delivery contract>" for c in cmd)
        for p in targets:
            print(f"  would run in {p['path']}: {AUTONOMOUS_ENV}=1 {shown} --session-id <new uuid>")
        for s in skipped:
            print(f"  would not start: {s}")
        print("the delivery contract (--append-system-prompt):")
        print("    " + cmd[-1].rstrip("\n").replace("\n", "\n    "))
        return OK
    if not targets:
        print("nothing to start")
        return OK if not skipped else FOUND

    out_dir = runs_dir(root) / record["run"]
    results = execute(targets, lambda _p: cmd, a, out_dir)
    results = rewatch(targets, results, lambda _p: cmd, a, out_dir)
    finish(root, summary(record, results, skipped), results, out_dir, claude, a)
    return verdict(results, bool(skipped))


# --- the shared runner (deliver and repin) -------------------------------------------


def execute(
    targets: list[dict[str, Any]],
    cmd_for: Any,
    a: argparse.Namespace,
    out_dir: Path,
) -> list[dict[str, Any]]:
    """Start one session per target, `a.parallel` at a time; keep each result in out_dir."""
    timeout_s = max(1, int(a.timeout * 60))
    with ThreadPoolExecutor(max_workers=max(1, a.parallel)) as pool:
        results = list(pool.map(lambda p: run_one(p, cmd_for(p), timeout_s), targets))
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in results:
        (out_dir / f"{r['project']}.json").write_text(json.dumps(r, indent=2) + "\n")
    return results


CHECKS_PENDING = "needs-operator: checks pending"
REWATCH_PROMPT = (
    "Your PR's checks were still pending when you stopped. Watch them once more, exactly as "
    "the appended contract says; when they pass, merge and finish the clean-up. End with the "
    "final lines the contract asks for."
)
REWATCH_TURNS = 20


def rewatch_command(cmd: list[str]) -> list[str]:
    """The same command and contract, with the re-watch prompt and a small turn budget."""
    out = list(cmd)
    out[out.index("-p") + 1] = REWATCH_PROMPT
    out[out.index("--max-turns") + 1] = str(REWATCH_TURNS)
    return out


def rewatch(
    targets: list[dict[str, Any]],
    results: list[dict[str, Any]],
    cmd_for: Any,
    a: argparse.Namespace,
    out_dir: Path,
) -> list[dict[str, Any]]:
    """Resume, once, each session that stopped only because its checks were still pending.

    aiml03's run 20261104T233408Z-30f59da stopped 4 of 7 sessions on checks that went green
    a few minutes later; each then needed the operator only to say "merge". One more
    watch after a pause lets those land without a tab.
    """
    delay = getattr(a, "rewatch_after", 0) or 0
    waiting = [
        r
        for r in results
        if r.get("status") == "needs-operator"
        and (r.get("line") or "").startswith(CHECKS_PENDING)
        and r.get("session_id")
    ]
    if not waiting or delay <= 0:
        return results
    print(f"{len(waiting)} session(s) stopped on pending checks; watching again in {delay:g} min")
    time.sleep(delay * 60)
    by_name = {t["name"]: t for t in targets}
    timeout_s = max(1, int(a.timeout * 60))

    def again(r: dict[str, Any]) -> dict[str, Any]:
        t = by_name[r["project"]]
        new = run_one(t, rewatch_command(cmd_for(t)), timeout_s, resume_id=r["session_id"])
        steps = list(dict.fromkeys([*r.get("operator_steps", []), *new.get("operator_steps", [])]))
        return {**new, "operator_steps": steps, "first_line": r.get("line"), "rewatched": True}

    with ThreadPoolExecutor(max_workers=max(1, a.parallel)) as pool:
        redone = {r["project"]: r for r in pool.map(again, waiting)}
    merged = [redone.get(r["project"], r) for r in results]
    for r in merged:
        (out_dir / f"{r['project']}.json").write_text(json.dumps(r, indent=2) + "\n")
    return merged


def finish(
    root: Path,
    text: str,
    results: list[dict[str, Any]],
    out_dir: Path,
    claude: str,
    a: argparse.Namespace,
) -> None:
    """Print and post the summary, and open a tab per session that needs the operator."""
    print(text)
    print(f"results: {out_dir}")
    if not a.no_post:
        post_summary(root, text)
    if not a.no_tabs:
        opened = resume_tabs(results, claude, out_dir)
        if opened:
            print(
                f"opened a Ghostty tab for {len(opened)} session(s) that need you: {', '.join(opened)}"
            )


def verdict(results: list[dict[str, Any]], held: bool) -> int:
    """OK only when every session ended done or nothing-to-apply and nothing is held back."""
    pending = any(r.get("operator_steps") for r in results)
    ok = all(r["status"] in DONE_STATUSES for r in results) and not held and not pending
    return OK if ok else FOUND


# --- repin (change agent-repin-consumers) -------------------------------------------

REPIN_PROMPT = "Move this project's library pins forward, as the appended repin contract says."
REPIN_DECISIONS = ("major", "inconsistent", "unpinned")
FETCH_PARALLEL = 8

# Appended like the delivery contract (design D6): no repin skill is installed in a
# consumer, so the whole instruction travels with the command.
REPIN_CONTRACT = """\
You are moving this project's library pins forward with no human watching ({env}=1).
Move exactly these pins, each to its target release tag:
{moves}
Rules:
- Never ask. Wherever you would ask, stop as needs-operator.
- `git fetch`, then cut a branch `chore/repin-{slug}` from origin/main, never from the
  branch the clone is on. If origin/main already pins every target, end
  `nothing-to-apply: already at <tags>` and change nothing.
- In pyproject.toml change only the ref of each listed pin, in every form the file uses
  for it: the `[tool.uv.sources]` entry's tag or rev, and any `<pkg> @ git+<url>@<ref>`
  dependency string. Change nothing else in the file.
- Re-lock with `uv lock --upgrade-package <pkg>` once per listed package, never a bare
  `uv lock --upgrade`. If the lock diff moves any other package, stop as needs-operator
  naming it.
- Run the project's own checks (`pre-commit run --all-files` when it has a config, and its
  test suite). A failure stops as needs-operator naming the check. Do not change code to
  make a check pass.
- Commit only pyproject.toml and the lock file. Any other change you judge necessary is
  needs-operator, naming the change.
- Land by PR, never by a push to main: push the branch to origin,
  `gh pr create --repo <origin's owner/name>`, then watch its checks once, in one Bash call
  with a 600000 ms timeout: `gh pr checks <pr> --watch --fail-fast`. A failing check is
  needs-operator; checks still pending after that end `needs-operator: checks pending
  <names>`; never wait a second time. When they pass, `gh pr merge --squash
  --delete-branch`.
- Never edit .claude/settings.json or .claude/settings.local.json.
- On a stop, leave the branch as it is.
End your final reply with these lines, nothing after them:
operator-step: <command>   (one line per command only the operator may run; none if none)
done: {done_shape} <merge sha> <pr url> | needs-operator: <the question> | nothing-to-apply: <why>
"""


def repins_dir(root: Path) -> Path:
    return Path(os.environ.get("REPIN_RUNS_DIR") or root / ".local" / "repins")


# A private repo reached over https with no credential must fail, not wait on a prompt.
GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def _git(path: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, env=GIT_ENV)


def read_consumer(p: dict[str, Any]) -> dict[str, Any]:
    """A project's pins from origin/main after a fetch, never its working tree (design D2)."""
    out: dict[str, Any] = {"name": p["name"], "path": p.get("path", "")}
    if not p.get("path") or not Path(p["path"]).is_dir():
        return {**out, "error": f"{p.get('path')} is not here"}
    fetched = _git(p["path"], "fetch", "-q", "origin")
    if fetched.returncode != 0:
        return {**out, "error": (fetched.stderr or "git fetch failed").strip()[:300]}
    own = _git(p["path"], "remote", "get-url", "origin")
    out["repo"] = pins_mod.repo_of(own.stdout.strip()) if own.returncode == 0 else None
    for branch in ("origin/main", "origin/master"):
        shown = _git(p["path"], "show", f"{branch}:pyproject.toml")
        if shown.returncode == 0:
            out["pins"] = [
                vars(pin) for pin in pins_mod.parse_pins(shown.stdout) if pin.repo != out["repo"]
            ]
            return out
        if _git(p["path"], "rev-parse", "-q", "--verify", branch).returncode == 0:
            out["pins"] = []  # the branch exists; it has no pyproject.toml
            return out
    return {**out, "error": "no origin/main or origin/master"}


def read_base(url: str) -> dict[str, Any]:
    listed = subprocess.run(
        ["git", "ls-remote", "--tags", url], capture_output=True, text=True, env=GIT_ENV
    )
    if listed.returncode != 0:
        return {"url": url, "error": (listed.stderr or "git ls-remote failed").strip()[:300]}
    latest = pins_mod.latest_tag(pins_mod.tags_from_ls_remote(listed.stdout))
    if latest is None:
        return {"url": url, "error": "no vMAJOR.MINOR.PATCH release tag"}
    return {"url": url, "latest": latest}


def build_plan(projects: list[dict[str, Any]], run_id: str) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=FETCH_PARALLEL) as pool:
        consumers = list(pool.map(read_consumer, projects))
    urls: dict[str, str] = {}
    for c in consumers:
        for pin in c.get("pins", []):
            urls.setdefault(pin["repo"], pin["url"])
    with ThreadPoolExecutor(max_workers=FETCH_PARALLEL) as pool:
        bases = dict(zip(urls, pool.map(read_base, urls.values()), strict=True))
    edges = []
    for c in consumers:
        by_repo: dict[str, list[dict[str, Any]]] = {}
        for pin in c.get("pins", []):
            by_repo.setdefault(pin["repo"], []).append(pin)
        for repo, found in sorted(by_repo.items()):
            latest = bases[repo].get("latest")
            if latest is None:
                continue
            refs = [pin["ref"] for pin in found]
            edges.append(
                {
                    "base": repo,
                    "consumer": c["name"],
                    "path": c["path"],
                    "packages": sorted({pin["package"] for pin in found}),
                    "forms": {pin["form"]: pin["ref"] for pin in found},
                    "pinned": sorted(set(refs))[0] if len(set(refs)) == 1 else ", ".join(refs),
                    "latest": latest,
                    "verdict": pins_mod.classify(refs, latest),
                }
            )
    return {
        "run": run_id,
        "kind": "repin",
        "bases": bases,
        "edges": edges,
        "unreadable": [{"name": c["name"], "error": c["error"]} for c in consumers if "error" in c],
    }


def plan_table(plan: dict[str, Any]) -> str:
    rows = [f"repin plan {plan['run']} — {len(plan['edges'])} edge(s)"]
    for e in plan["edges"]:
        rows.append(
            f"  {e['verdict']:<13} {e['base']:<40} {e['consumer']:<28} {e['pinned']} → {e['latest']}"
        )
    for repo, b in sorted(plan["bases"].items()):
        if "error" in b:
            rows.append(f"  {'base unread':<13} {repo:<40} {b['error']}")
    for u in plan["unreadable"]:
        rows.append(f"  {'unreadable':<13} {u['name']:<40} {u['error']}")
    counts = {v: sum(e["verdict"] == v for e in plan["edges"]) for v in pins_mod.VERDICTS}
    rows.append("  " + " · ".join(f"{v} {n}" for v, n in counts.items() if n))
    return "\n".join(rows)


def require_meta(root: Path) -> None:
    if not is_meta_repo(root):
        die("repin runs in this volume's claude-meta clone, not in a project", code=ERROR)


def cmd_repin_plan(a: argparse.Namespace) -> int:
    root = toplevel()
    require_meta(root)
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-repin"
    plan = build_plan(active_projects(root), run_id)
    out = repins_dir(root)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{run_id}.json").write_text(json.dumps(plan, indent=2) + "\n")
    print(plan_table(plan))
    print(f"record: {out / f'{run_id}.json'}")
    stale = sum(e["verdict"] == "stale" for e in plan["edges"])
    if stale:
        print("next: alemax agent repin open <library> (the round), or, for pin-only bumps,")
        print(f"      alemax agent repin run --headless --run {run_id}")
    else:
        print("nothing stale to repin")
    return OK


def load_repin(root: Path, run_id: str | None) -> dict[str, Any]:
    base = repins_dir(root)
    path = base / f"{run_id}.json" if run_id else None
    if path is None:
        records = sorted(base.glob("*.json"))
        if not records:
            die(f"no repin plan in {base} — run `alemax agent repin plan` first", code=ERROR)
        path = records[-1]
    if not path.is_file():
        die(f"no repin plan {path}", code=ERROR)
    record = json.loads(path.read_text())
    record["_path"] = str(path)
    return record


def matches(name: str | None, *candidates: str) -> bool:
    return not name or any(c == name or c.endswith("/" + name) for c in candidates)


def repin_contract(moves: list[dict[str, Any]]) -> str:
    lines = [
        f"- {', '.join(m['packages'])} from {m['base']}: {m['pinned']} -> {m['latest']}"
        for m in moves
    ]
    slug = "-".join(f"{m['base'].split('/')[-1]}-{m['latest']}" for m in moves)
    done_shape = ", ".join(f"{m['base'].split('/')[-1]}@{m['latest']}" for m in moves)
    return REPIN_CONTRACT.format(
        env=AUTONOMOUS_ENV, moves="\n".join(lines), slug=slug, done_shape=done_shape
    )


def cmd_repin_run(a: argparse.Namespace) -> int:
    root = toplevel()
    require_meta(root)
    if not a.headless:
        # Spec consumer-repin-runner: without --headless, `run` starts the interactive round.
        if not a.base:
            die(
                "run without --headless starts the interactive round for one library: "
                "--base <library>; the unattended runner is opt-in: --headless",
                code=ERROR,
            )
        from . import repin_round

        return repin_round.cmd_open(
            argparse.Namespace(
                library=a.base,
                round=None,
                consumers_only=False,
                fetch=False,
                no_fetch=True,
                claude=a.claude,
                dry_run=a.dry_run,
                check=False,
            )
        )
    plan = load_repin(root, a.run)
    claude = a.claude or os.environ.get("ALEMAX_CLAUDE") or "claude"
    picked = [
        e
        for e in plan.get("edges", [])
        if matches(a.base, e["base"]) and matches(a.consumer, e["consumer"])
    ]
    decisions = [e for e in picked if e["verdict"] in REPIN_DECISIONS]
    targets: dict[str, dict[str, Any]] = {}
    for e in picked:
        if e["verdict"] == "stale":
            t = targets.setdefault(
                e["consumer"], {"name": e["consumer"], "path": e["path"], "moves": []}
            )
            t["moves"].append(e)
    here = volume_of(str(root))
    skipped = []
    for name, t in list(targets.items()):
        if here and volume_of(t["path"]) not in (None, here):
            skipped.append(f"{name} — on another volume; repin it from that volume's clone")
            del targets[name]
        elif not Path(t["path"]).is_dir():
            skipped.append(f"{name} — {t['path']} is not here")
            del targets[name]
    held = [
        f"{e['consumer']} — {e['base']} {e['pinned']} → {e['latest']}: {e['verdict']}, "
        "an operator decision"
        for e in decisions
    ]
    cmds = {
        n: claude_command(
            claude, a.max_turns, prompt=REPIN_PROMPT, system=repin_contract(t["moves"])
        )
        for n, t in targets.items()
    }
    print(f"repin {plan['run']}: {len(targets)} consumer(s) to move ({plan['_path']})")
    if a.dry_run:
        for n, t in targets.items():
            shown = shlex.join(c if c != cmds[n][-1] else "<the repin contract>" for c in cmds[n])
            print(f"  would run in {t['path']}: {AUTONOMOUS_ENV}=1 {shown} --session-id <new uuid>")
            print("    " + cmds[n][-1].splitlines()[2])
        for s in skipped + held:
            print(f"  would not start: {s}")
        return OK
    if not targets:
        for s in skipped + held:
            print(f"  not started: {s}")
        print("nothing to start")
        return OK if not (skipped or held) else FOUND

    out_dir = repins_dir(root) / plan["run"]
    results = execute(list(targets.values()), lambda p: cmds[p["name"]], a, out_dir)
    results = rewatch(list(targets.values()), results, lambda p: cmds[p["name"]], a, out_dir)
    text = summary(plan, results, skipped + held, kind="repin")
    finish(root, text, results, out_dir, claude, a)
    return verdict(results, bool(skipped or held))


# --- registration -------------------------------------------------------------------


def register(ap: argparse.ArgumentParser) -> None:
    subs = ap.add_subparsers(dest="subcommand", required=True, metavar="SUBCOMMAND")
    d = subs.add_parser("deliver", help="complete a broadcast run's deliveries, headless")
    d.add_argument("--run", help="the run id (default: the newest record)")
    d.add_argument("--parallel", type=int, default=4, help="sessions at a time (default 4)")
    d.add_argument("--max-turns", type=int, default=60, help="per session (default 60)")
    d.add_argument("--timeout", type=float, default=30, help="minutes per session (default 30)")
    d.add_argument("--claude", help="the claude binary (default: $ALEMAX_CLAUDE or claude)")
    d.add_argument("--dry-run", action="store_true", help="print the commands; start nothing")
    d.add_argument("--no-post", action="store_true", help="do not post the summary")
    d.add_argument("--no-tabs", action="store_true", help="do not open tabs for questions")
    d.add_argument(
        "--rewatch-after",
        type=float,
        default=10,
        metavar="MIN",
        help="resume sessions stopped on pending checks once, after MIN minutes (0: never)",
    )
    d.set_defaults(func=cmd_deliver)

    r = subs.add_parser("repin", help="move consumers' library pins to the latest release")
    rsubs = r.add_subparsers(dest="repin_cmd", required=True, metavar="ACTION")
    p = rsubs.add_parser("plan", help="read every pin and write a repin plan; changes nothing")
    p.set_defaults(func=cmd_repin_plan)
    run = rsubs.add_parser(
        "run", help="the round for --base; with --headless, one session per stale consumer"
    )
    run.add_argument(
        "--headless",
        action="store_true",
        help="the unattended runner: one headless session per stale consumer (opt-in)",
    )
    run.add_argument("--run", help="the plan id (default: the newest plan)")
    run.add_argument("--base", help="only this base (owner/name, or name)")
    run.add_argument("--consumer", help="only this consumer")
    run.add_argument("--parallel", type=int, default=4, help="sessions at a time (default 4)")
    run.add_argument("--max-turns", type=int, default=60, help="per session (default 60)")
    run.add_argument("--timeout", type=float, default=30, help="minutes per session (default 30)")
    run.add_argument("--claude", help="the claude binary (default: $ALEMAX_CLAUDE or claude)")
    run.add_argument("--dry-run", action="store_true", help="print the commands; start nothing")
    run.add_argument("--no-post", action="store_true", help="do not post the summary")
    run.add_argument("--no-tabs", action="store_true", help="do not open tabs for questions")
    run.add_argument(
        "--rewatch-after",
        type=float,
        default=10,
        metavar="MIN",
        help="resume sessions stopped on pending checks once, after MIN minutes (0: never)",
    )
    run.set_defaults(func=cmd_repin_run)

    # The round (tasks 2.1 to 2.8): open, roster, order, reply, status, brief, check, gate.
    from . import repin_round  # imported here: repin_round reuses this module's tab code

    repin_round.register(rsubs)
