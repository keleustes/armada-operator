#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""reconcile-settings.py — fold the tracked settings floor into settings.local.json.

A claude-meta-managed repo tracks `.claude/settings-template.json` — the FLOOR of
Claude Code settings every session of the repo needs (spec `settings-template`) —
and never a `.claude/settings.json`. Claude Code reads only `settings.local.json`
(gitignored, yours) and `settings.json`; the floor is inert until this script
folds it in. Each session reconciles its own local file:

  uv run --script bin/reconcile-settings.py check     # 0 in sync · 1 floor entries missing · 2 file error
  uv run --script bin/reconcile-settings.py diff      # unified diff local → reconciled; exit as check
  uv run --script bin/reconcile-settings.py apply     # write the reconciled local file
  uv run --script bin/reconcile-settings.py apply --stage   # write .local/settings.local.proposed.json instead

The floor is never the ceiling. For `permissions.allow`, `permissions.deny`,
`permissions.ask` and every `hooks.<event>` list: each template entry absent from
the local file is APPENDED (template order, exact-string / exact-object match);
a local entry absent from the template is NEVER removed — it is listed as
local-only, a candidate to promote into the floor. One exception: a local hook
entry that runs only hook files the floor ships (`.claude/hooks/<file>`), when the
template's entry for the same event runs that file differently, is SUPERSEDED —
replaced in place by the template's entry, and reported as `~ replaced`. Without
it, a floor that moved scope-guard from `python3 …` to `uv run --script …` left both
entries, and scope-guard ran twice on every call. Every other key is merged
shallowly: added when the local file lacks it, otherwise the local value wins.
Output is deterministic (2-space indent, key order stable, trailing newline).

`.claude/` is a protected path: the harness prompts for the write, or routes it
to the auto-mode classifier, whatever allow rules say. When `apply` is refused —
by the harness before it runs, or by the OS while it runs — `apply --stage`
writes the proposal under `.local/` and prints the one `cp` line the operator
runs. Exit 3 = staged, operator step pending. Before either, the file it is about to
replace is kept under `.local/settings-backups/settings.local.<UTC stamp>.json`: the local
file is in no git, so a backup is the only way back.

Defaults: the template is `<toplevel>/.claude/settings-template.json`; the local
file is `<main checkout>/.claude/settings.local.json`, because Claude Code reads
it at the main checkout's root even in a worktree session. `--template` may name
a tracked `.claude/settings.json` to fold its rules into the local file before
`git rm`-ing it. A `Write(path)`, `NotebookEdit(path)`, `MultiEdit(path)` or
`Glob(path)` rule is accepted by Claude Code but never consulted (only `Edit` and
`Read` path rules are); the script warns when it meets one.

Two parts of the local file come from this machine, not the floor (spec
`session-confinement`, change harden-host-sessions D2/D3):
  - each `.local/scope-allow.txt` line becomes a `permissions.additionalDirectories`
    entry, parsed as scope-guard parses it (`~` expanded, a relative path taken from the
    clone, a trailing `/*` or `/**` dropped). A missing one is added; a local entry is
    never removed;
  - a clone on a volume denies every other volume that has an `.aiml-drive.yaml`:
    `Read(//Volumes/<V>/**)` and `Edit(//Volumes/<V>/**)`, except a volume a scope-allow
    line reaches, since a deny would override that widening. A rule of that exact shape is
    removed only when a scope-allow line now reaches its volume; a rule for a volume that
    is unmounted, or has no `.aiml-drive.yaml`, is kept and reported, because it may be the
    operator's own. `check` counts an addition or a removal as missing.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TEMPLATE_REL = Path(".claude") / "settings-template.json"
LOCAL_REL = Path(".claude") / "settings.local.json"
STAGE_REL = Path(".local") / "settings.local.proposed.json"
# The local file is no git's, so every apply keeps the copy it replaces (k8s01 copied the
# staged file into 23 projects on 2026-11-06 and backed up only 4).
BACKUP_DIR_REL = Path(".local") / "settings-backups"
CP_LINE = "! cp .local/settings.local.proposed.json .claude/settings.local.json"

LIST_KEYS = ("allow", "deny", "ask")
HOOK_FILE_RE = re.compile(r"\.claude/hooks/([A-Za-z0-9_.-]+)")
INERT_RULE_PREFIXES = ("Write(", "NotebookEdit(", "MultiEdit(", "Glob(")
SCOPE_ALLOW_REL = Path(".local") / "scope-allow.txt"
VOLUMES = Path("/Volumes")
DRIVE_MARKER = ".aiml-drive.yaml"
# The exact shape of a generated cross-volume deny: how apply recognises its own rules.
VOLUME_RULE_RE = re.compile(r"^(Read|Edit)\(//Volumes/([^/()*]+)/\*\*\)$")

EXIT_OK = 0
EXIT_MISSING = 1
EXIT_FILE = 2
EXIT_STAGED = 3


class FileError(Exception):
    pass


# --- repo roots -------------------------------------------------------------


def git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    except OSError, subprocess.CalledProcessError:
        return None
    return done.stdout.strip()


def repo_roots() -> tuple[Path, Path]:
    """(toplevel of the cwd's worktree, root of the main checkout).

    Claude Code stores and reads `.claude/settings.local.json` at the MAIN
    checkout's root, resolved through worktrees; the template is read from the
    tree being worked on. Outside a git repo both are the cwd.
    """
    top = git("rev-parse", "--show-toplevel")
    if not top:
        return Path.cwd(), Path.cwd()
    toplevel = Path(top)
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and Path(common).name == ".git":
        return toplevel, Path(common).parent
    return toplevel, toplevel


# --- json in / out ----------------------------------------------------------


def load(path: Path, *, required: bool) -> dict[str, Any]:
    if not path.exists():
        if required:
            raise FileError(f"{path}: not found")
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FileError(f"{path}: {exc.strerror}") from exc
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FileError(f"{path}: invalid JSON — {exc}") from exc
    if not isinstance(data, dict):
        raise FileError(f"{path}: top level must be a JSON object")
    return data


def dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


# --- the reconcile ----------------------------------------------------------


class Report:
    def __init__(self) -> None:
        self.added: list[str] = []  # "+ <where>: <entry>"
        self.replaced: list[str] = []  # "~ <where>: replaced <old> -> <new>"
        self.local_only: list[str] = []  # "= <where> local-only: <entries>"
        self.kept: list[str] = []  # "= <key>: local wins"
        self.warnings: list[str] = []

    @property
    def missing(self) -> int:
        return len(self.added) + len(self.replaced)


def show(value: Any) -> str:
    return value if isinstance(value, str) else canon(value)


def merge_list(
    where: str,
    t_list: Any,
    l_parent: dict[str, Any],
    key: str,
    rep: Report,
    ignore: frozenset[str] = frozenset(),
) -> None:
    t_items = list(t_list or [])
    l_items = list(l_parent.get(key) or [])
    seen = {canon(e) for e in l_items}
    missing = [e for e in t_items if canon(e) not in seen]
    if missing:
        l_parent.setdefault(key, [])
        if l_parent[key] is None:
            l_parent[key] = []
        l_parent[key].extend(copy.deepcopy(missing))
        rep.added.extend(f"+ {where}: {show(e)}" for e in missing)
    t_seen = {canon(e) for e in t_items}
    extra = [e for e in l_items if canon(e) not in t_seen and canon(e) not in ignore]
    if extra:
        rep.local_only.append(
            f"= {where} local-only (candidates to promote): " + ", ".join(show(e) for e in extra)
        )


def merge_permissions(t_perms: Any, merged: dict[str, Any], rep: Report) -> None:
    t_perms = t_perms or {}
    if not isinstance(t_perms, dict):
        rep.warnings.append("WARN template permissions is not an object; ignored")
        return
    l_perms = merged.get("permissions")
    if not isinstance(l_perms, dict):
        l_perms = {}
    for key, t_val in t_perms.items():
        if key in LIST_KEYS:
            # a generated cross-volume deny is this machine's, not a candidate for the floor
            ignore = frozenset(
                canon(e)
                for e in (l_perms.get(key) or [])
                if key == "deny" and isinstance(e, str) and VOLUME_RULE_RE.match(e)
            )
            merge_list(f"permissions.{key}", t_val, l_perms, key, rep, ignore)
        elif key not in l_perms:
            l_perms[key] = copy.deepcopy(t_val)
            rep.added.append(f"+ permissions.{key}: {show(t_val)}")
        elif canon(l_perms[key]) != canon(t_val):
            rep.kept.append(
                f"= permissions.{key}: local wins ({show(l_perms[key])}; template {show(t_val)})"
            )
    if l_perms:
        merged["permissions"] = l_perms


def merge_hooks(t_hooks: Any, merged: dict[str, Any], rep: Report) -> None:
    t_hooks = t_hooks or {}
    if not isinstance(t_hooks, dict):
        rep.warnings.append("WARN template hooks is not an object; ignored")
        return
    l_hooks = merged.get("hooks")
    if not isinstance(l_hooks, dict):
        l_hooks = {}
    for event, t_val in t_hooks.items():
        retire_superseded(f"hooks.{event}", t_val, l_hooks, event, rep)
        merge_list(f"hooks.{event}", t_val, l_hooks, event, rep)
    if l_hooks:
        merged["hooks"] = l_hooks


def hook_files(entry: Any) -> set[str]:
    """The `.claude/hooks/<file>` names a hook entry's commands run."""
    return set(HOOK_FILE_RE.findall(canon(entry)))


def retire_superseded(
    where: str, t_list: Any, l_parent: dict[str, Any], key: str, rep: Report
) -> None:
    """Replace, in place, a local hook entry the floor's own entry supersedes.

    Superseded: the local entry runs only hook files the template ships, and for one of
    them the template's entry differs. The hook file is meta's, so its command is too; a
    hook of the project's own (a file the floor does not ship) is never touched.
    """
    t_items = list(t_list or [])
    l_items = l_parent.get(key)
    if not t_items or not isinstance(l_items, list):
        return
    t_canon = {canon(e) for e in t_items}
    by_file: dict[str, Any] = {}
    for e in t_items:
        for f in hook_files(e):
            by_file.setdefault(f, e)
    out: list[Any] = []
    placed = {canon(e) for e in l_items if canon(e) in t_canon}
    for e in l_items:
        files = hook_files(e)
        if canon(e) in t_canon or not files or not files <= by_file.keys():
            out.append(e)
            continue
        new = by_file[sorted(files)[0]]
        rep.replaced.append(f"~ {where}: replaced {show(e)} -> {show(new)}")
        if canon(new) not in placed:
            out.append(copy.deepcopy(new))
            placed.add(canon(new))
    l_parent[key] = out


def merge_shallow(key: str, t_val: Any, merged: dict[str, Any], rep: Report) -> None:
    if key not in merged:
        merged[key] = copy.deepcopy(t_val)
        rep.added.append(f"+ {key}: {show(t_val)}")
        return
    l_val = merged[key]
    if isinstance(t_val, dict) and isinstance(l_val, dict):
        for sub, sub_val in t_val.items():
            if sub not in l_val:
                l_val[sub] = copy.deepcopy(sub_val)
                rep.added.append(f"+ {key}.{sub}: {show(sub_val)}")
            elif canon(l_val[sub]) != canon(sub_val):
                rep.kept.append(
                    f"= {key}.{sub}: local wins ({show(l_val[sub])}; template {show(sub_val)})"
                )
        return
    if canon(l_val) != canon(t_val):
        rep.kept.append(f"= {key}: local wins ({show(l_val)}; template {show(t_val)})")


def warn_inert_rules(label: str, data: dict[str, Any], rep: Report) -> None:
    perms = data.get("permissions")
    if not isinstance(perms, dict):
        return
    for key in LIST_KEYS:
        for rule in perms.get(key) or []:
            if isinstance(rule, str) and rule.startswith(INERT_RULE_PREFIXES):
                rep.warnings.append(
                    f"WARN {label} permissions.{key}: {rule} — a path rule for this "
                    "tool is accepted but never consulted; only Edit(path) and "
                    "Read(path) are checked"
                )


@dataclass
class Confinement:
    """What this machine adds to the local file: scope-allow paths, volumes to deny."""

    additional: list[str] = field(default_factory=list)
    deny_volumes: list[str] = field(default_factory=list)
    reached: list[str] = field(default_factory=list)  # a scope-allow line reaches it
    present: list[str] = field(default_factory=list)  # carries an .aiml-drive.yaml now


def scope_allow_paths(root: Path, home: str) -> list[str]:
    """scope-allow.txt lines, parsed as scope-guard parses them."""
    try:
        lines = (root / SCOPE_ALLOW_REL).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[str] = []
    for line in (ln.strip() for ln in lines):
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"/\*{1,2}$", "", line)
        if line == "~" or line.startswith("~/"):
            line = home + line[1:]
        if not os.path.isabs(line):
            line = os.path.join(root, line)
        path = os.path.normpath(line)
        if path not in out:
            out.append(path)
    return out


def volume_of(path: str, volumes: Path) -> str | None:
    try:
        rel_parts = Path(path).relative_to(volumes).parts
    except ValueError:
        return None
    return rel_parts[0] if rel_parts else None


def confinement(root: Path, volumes: Path = VOLUMES, home: str | None = None) -> Confinement:
    additional = scope_allow_paths(root, home or os.path.expanduser("~"))
    own = volume_of(str(root), volumes)
    if own is None:  # a clone not on a volume gets no cross-volume denies
        return Confinement(additional, [])
    reached = {v for p in additional if (v := volume_of(p, volumes))}
    try:
        present = sorted(d.name for d in volumes.iterdir() if (d / DRIVE_MARKER).is_file())
    except OSError:
        present = []
    others = [v for v in present if v != own]
    return Confinement(
        additional,
        [v for v in others if v not in reached],
        sorted(v for v in reached if v != own),
        present,
    )


def merge_confinement(c: Confinement, merged: dict[str, Any], rep: Report) -> None:
    perms = merged.get("permissions")
    if not isinstance(perms, dict):
        perms = {}
    dirs = list(perms.get("additionalDirectories") or [])
    for path in c.additional:
        if path not in dirs:
            dirs.append(path)
            rep.added.append(f"+ permissions.additionalDirectories: {path} (scope-allow.txt)")
    if dirs:
        perms["additionalDirectories"] = dirs
    deny = list(perms.get("deny") or [])
    # Remove a volume deny only when a scope-allow line now reaches that volume, since the
    # deny would override the operator's widening. Any other rule of that shape may be the
    # operator's own (a backup or media disk with no .aiml-drive.yaml), or this script's for
    # a drive that is only unplugged; nothing tells them apart, so it stays (app01's review
    # of #400, operator's decision, 2026-11-06).
    for rule in [r for r in deny if isinstance(r, str) and VOLUME_RULE_RE.match(r)]:
        vol = VOLUME_RULE_RE.match(rule)[2]
        if vol in c.reached:
            deny.remove(rule)
            rep.replaced.append(
                f"~ permissions.deny: removed {rule} (scope-allow.txt reaches {vol})"
            )
        elif vol not in c.present:
            rep.kept.append(
                f"= permissions.deny: kept {rule} ({vol} is not mounted, or has no .aiml-drive.yaml)"
            )
    for vol in c.deny_volumes:
        for kind in ("Read", "Edit"):
            rule = f"{kind}(//Volumes/{vol}/**)"
            if rule not in deny:
                deny.append(rule)
                rep.added.append(f"+ permissions.deny: {rule} (another volume)")
    if deny or "deny" in perms:  # an emptied list is written back, not left as it was
        perms["deny"] = deny
    for vol in c.reached:
        rep.kept.append(f"= permissions.deny: no rule for {vol}, which scope-allow.txt reaches")
    if perms:
        merged["permissions"] = perms


def reconcile(
    template: dict[str, Any], local: dict[str, Any], conf: Confinement | None = None
) -> tuple[dict[str, Any], Report]:
    rep = Report()
    merged = copy.deepcopy(local)
    for key, t_val in template.items():
        if key == "permissions":
            merge_permissions(t_val, merged, rep)
        elif key == "hooks":
            merge_hooks(t_val, merged, rep)
        else:
            merge_shallow(key, t_val, merged, rep)
    # local-only hook events the template does not mention at all
    l_hooks = local.get("hooks")
    t_hooks = template.get("hooks") or {}
    if isinstance(l_hooks, dict):
        for event, entries in l_hooks.items():
            if event not in t_hooks and entries:
                rep.local_only.append(
                    f"= hooks.{event} local-only (candidates to promote): "
                    f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}"
                )
    if conf is not None:
        merge_confinement(conf, merged, rep)
    warn_inert_rules("template", template, rep)
    warn_inert_rules("local", local, rep)
    return merged, rep


# --- cli ---------------------------------------------------------------------


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def print_report(rep: Report) -> None:
    for line in rep.added:
        print(f"  {line}")
    for line in rep.replaced:
        print(f"  {line}")
    for line in rep.kept:
        print(f"  {line}")
    for line in rep.local_only:
        print(f"  {line}")
    for line in rep.warnings:
        print(f"  {line}")


def backup(local_path: Path, stage_root: Path) -> Path | None:
    """Copy the current local file under .local/settings-backups/, before anything replaces
    it; None when there is no local file yet."""
    if not local_path.is_file():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    folder = stage_root / BACKUP_DIR_REL
    folder.mkdir(parents=True, exist_ok=True)
    body = local_path.read_bytes()
    # Exclusive create, so two writes in one second keep both "before" files.
    for n in range(1, 1000):
        dest = folder / (
            f"settings.local.{stamp}.json" if n == 1 else f"settings.local.{stamp}-{n}.json"
        )
        try:
            with dest.open("xb") as fh:
                fh.write(body)
        except FileExistsError:
            continue
        return dest
    raise OSError(17, "no free backup name")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="reconcile-settings.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("command", choices=("check", "diff", "apply"))
    ap.add_argument(
        "--template",
        help="the floor (default: <toplevel>/.claude/settings-template.json; "
        "may name a tracked .claude/settings.json to fold it in)",
    )
    ap.add_argument(
        "--local",
        help="the file reconciled (default: <main checkout>/.claude/settings.local.json)",
    )
    ap.add_argument(
        "--stage",
        action="store_true",
        help="apply: write .local/settings.local.proposed.json and print the cp line "
        "instead of touching .claude/",
    )
    args = ap.parse_args(argv)

    toplevel, main_root = repo_roots()
    template_path = Path(args.template).resolve() if args.template else toplevel / TEMPLATE_REL
    local_path = Path(args.local).resolve() if args.local else main_root / LOCAL_REL
    # The staged proposal sits beside the local file's .claude/, never in some other repo.
    stage_root = local_path.parent.parent if local_path.parent.name == ".claude" else main_root
    stage_path = stage_root / STAGE_REL

    try:
        template = load(template_path, required=True)
        local = load(local_path, required=False)
    except FileError as exc:
        print(f"reconcile-settings: error: {exc}", file=sys.stderr)
        return EXIT_FILE

    conf = confinement(stage_root, Path(os.environ.get("RECONCILE_VOLUMES", VOLUMES)))
    merged, rep = reconcile(template, local, conf)
    before = dump(local) if local_path.exists() else ""
    after = dump(merged)

    print(
        f"reconcile-settings: template={rel(template_path, main_root)} "
        f"local={rel(local_path, main_root)}"
        f"{'' if local_path.exists() else ' (absent — will be created)'}"
    )
    print_report(rep)

    if args.command == "check":
        if rep.missing:
            print(
                f"reconcile-settings: {rep.missing} template entr"
                f"{'y' if rep.missing == 1 else 'ies'} missing — run `apply`"
            )
            return EXIT_MISSING
        print("reconcile-settings: in sync")
        return EXIT_OK

    if args.command == "diff":
        diff = list(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=rel(local_path, main_root),
                tofile=rel(local_path, main_root) + " (reconciled)",
            )
        )
        sys.stdout.writelines(diff)
        return EXIT_MISSING if diff else EXIT_OK

    # apply
    if before == after:
        print("reconcile-settings: nothing to do")
        return EXIT_OK
    try:
        kept = backup(local_path, stage_root)
    except OSError as exc:
        print(
            f"reconcile-settings: error: no backup of the local file ({exc.strerror}); nothing written",
            file=sys.stderr,
        )
        return EXIT_FILE
    if kept:
        print(f"reconcile-settings: kept the current file as {rel(kept, stage_root)}")
    if not args.stage:
        try:
            write_text(local_path, after)
        except OSError as exc:
            print(
                f"reconcile-settings: write to {rel(local_path, main_root)} refused "
                f"({exc.strerror}); staging instead",
                file=sys.stderr,
            )
        else:
            print(f"reconcile-settings: wrote {rel(local_path, main_root)}")
            return EXIT_OK
    try:
        write_text(stage_path, after)
    except OSError as exc:
        print(f"reconcile-settings: error: {stage_path}: {exc.strerror}", file=sys.stderr)
        return EXIT_FILE
    print(f"reconcile-settings: staged {rel(stage_path, stage_root)} — operator runs:")
    print(CP_LINE)
    if Path.cwd().resolve() != stage_root.resolve():
        print(f"  (from {stage_root})")
    return EXIT_STAGED


if __name__ == "__main__":
    sys.exit(main())
