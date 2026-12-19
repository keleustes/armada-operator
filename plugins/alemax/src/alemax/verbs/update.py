"""`alemax update` — the deterministic half of /alemax:complete-update.

Runs in the PROJECT's clone. It finds the delivery, says how it must be applied, and
says what stands in the way. It never commits, branches, pushes or opens a PR: the
skill body does that with git, so every mutation is one the session chose. `result`
prints an autonomous run's final line and, for a question, adds it to the handoff.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path

from .. import git, pins
from ..io import AMBIGUOUS, ERROR, FOUND, OK, emit
from ..repo import foreign_ci_jobs, is_meta_repo, require_project, stacks, toplevel

PLUGIN_MANIFEST = ".claude/skills/alemax/.claude-plugin/plugin.json"
PLUGIN_SKILLS = ".claude/skills/alemax/skills"
FLAT_COMMANDS = ".claude/commands/alemax"
FLAT_SKILL_PREFIX = ".claude/skills/alemax-"
HANDOFFS = (".local/HANDOFF.md", ".local/update-todo.md")
# Set by `alemax agent deliver` (spec agent-launcher, design D12): this run has no human.
AUTONOMOUS_ENV = "ALEMAX_AUTONOMOUS"
# The one final line an autonomous run ends with, which the runner reads.
RESULT_STATUSES = ("done", "needs-operator", "nothing-to-apply")
NEEDS_OPERATOR_HEADING = "## Needs the operator"
SUPERSEDED_HEADING = "## Superseded paths"
BOOTSTRAP_PATHS = (
    ".claude/skills/alemax/skills/complete-update",
    ".claude/skills/alemax/.claude-plugin/plugin.json",
)

BRANCH_RE = re.compile(r"(meta-broadcast/[A-Za-z0-9._/-]+|claude-meta-update)")
# The broadcast run that staged this handoff (spec agent-launcher, design D10); absent
# from a handoff written before run records existed.
RUN_RE = re.compile(r"\*\*run:\*\*\s+`([^`]+)`")
SUPERSEDED_LINE_RE = re.compile(r"^(?P<path>[^\s#][^\s]*)(?:\s+#.*)?$")
# --- context ------------------------------------------------------------------------


def cmd_context(a: argparse.Namespace) -> int:
    root = toplevel()
    meta = is_meta_repo(root)
    autonomous = os.environ.get(AUTONOMOUS_ENV) == "1"
    payload = {
        "root": str(root),
        "is_meta_repo": meta,
        "stacks": stacks(root),
        "autonomous": autonomous,
    }
    plain = (
        f"project={root.name} root={root} stacks={', '.join(payload['stacks']) or 'none detected'}"
    )
    if autonomous:
        plain += (
            "\nautonomous=yes — no human is watching: never ask; end with one"
            " `alemax update result` line (done | needs-operator | nothing-to-apply)"
        )
    if meta:
        plain = (
            "BLOCKED: this is the claude-meta clone — /alemax:complete-update runs in the\n"
            "  PROJECT's own session (Guardrail 4). Meta stages; it never applies."
        )
    emit(payload, as_json=a.json, plain=plain)
    return ERROR if meta else OK


# --- handoff ------------------------------------------------------------------------


def read_handoff(root: Path) -> dict:
    for rel in HANDOFFS:
        path = root / rel
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="ignore")
            m = BRANCH_RE.search(text)
            run = RUN_RE.search(text)
            return {
                "rel": rel,
                "branch": m[1] if m else None,
                "run": run[1] if run else None,
                "text": text,
            }
    return {}


def cmd_handoff(a: argparse.Namespace) -> int:
    root = require_project()
    h = read_handoff(root)
    if a.json:
        emit(h or {"rel": None, "branch": None, "run": None}, as_json=True)
    elif h:
        named = f"  names branch: {h['branch']}" if h["branch"] else ""
        named += f"  run: {h['run']}" if h["run"] else ""
        print(f"handoff: {h['rel']}{named}\n{h['text']}")
    else:
        print(
            "no .local/HANDOFF.md or .local/update-todo.md — `locate` can still find a branch,\n"
            "and a class-M gap is still worth probing before reporting 'already current'."
        )
    return OK if h else FOUND


# --- locate -------------------------------------------------------------------------


def cmd_locate(a: argparse.Namespace) -> int:
    root = require_project()
    named = read_handoff(root).get("branch")
    found: list[str] = []

    for cand in filter(None, [named, "claude-meta-update"]):
        if git.probe(root, "rev-parse", "--verify", "--quiet", cand):
            found.append(cand)
    if not found and a.meta_src:
        git.probe(
            root,
            "fetch",
            a.meta_src,
            "refs/heads/meta-broadcast/*:refs/remotes/metasrc/meta-broadcast/*",
            "--quiet",
        )
        found += git.lines(
            root,
            "for-each-ref",
            "--format=%(refname:short)",
            "refs/remotes/metasrc/meta-broadcast/*",
        )
    if not found:
        git.probe(root, "fetch", "origin", "--quiet")
        found += git.lines(
            root,
            "for-each-ref",
            "--format=%(refname:short)",
            "refs/remotes/origin/meta-broadcast/*",
        )
    found = list(dict.fromkeys(found))

    untracked: list[str] = []
    for b in BOOTSTRAP_PATHS:
        untracked += sorted(git.untracked(root, b))

    def shape(ref: str) -> str:
        return "broadcast" if "meta-broadcast/" in ref else "sync"

    refs = [
        {
            "ref": r,
            "shape": shape(r),
            "verb": "git cherry-pick" if shape(r) == "broadcast" else "git merge --no-ff",
        }
        for r in found
    ]
    payload = {"refs": refs, "named_by_handoff": named, "bootstrap_untracked": untracked}

    if a.json:
        emit(payload, as_json=True)
    else:
        for r in refs:
            print(f"{r['ref']}  shape={r['shape']}  apply with: {r['verb']}")
        if not found:
            print("no update branch found — nothing to apply")
        if len(found) > 1:
            print(
                "\nSeveral refs. Apply the one the HANDOFF names — never 'the first one':\n"
                "  a re-broadcast can leave two refs with IDENTICAL trees and different\n"
                "  .meta-version pins, so picking wrong applies a stale pin with no conflict."
            )
        if untracked:
            print(
                f"\nbootstrap collision: {len(untracked)} untracked path(s) the delivery also carries —"
            )
            print("  `git add` and commit them BEFORE applying, or git refuses the cherry-pick:")
            for u in untracked:
                print(f"    {u}")
    return OK if len(found) == 1 else (AMBIGUOUS if found else FOUND)


# --- preflight ----------------------------------------------------------------------

# Spec toolchain-versions and delivery-hardening D2/D3: before the pick, a project below
# the Python floor keeps its own Python (exclude first, bump last), and the delivery's new
# top-level folders are named with the setting that keeps each linter off them.
FLOOR_CODES = ("T1", "T4")
NOTE_CODES = ("T7",)
CHECKER = "bin/toolchain-check.py"
# A delivered script run by the project's own interpreter, not `uv run --script`: the one
# case where the project's versions must rise (S2, aiml01's review of #385).
OWN_PYTHON_RE = re.compile(r"(?<![\w-])python3?(?:\.\d+)?\s+(?:\./)?(bin/[\w.-]+\.py)")
DELIVERED_PATHS = (".agents/", "plugins/", ".claude/", "the delivered bin/ files")


def run_checker(root: Path, ref: str | None) -> list[dict] | None:
    """The delivery's own `toolchain-check.py` when the ref carries one (it may know a
    check the project's older copy lacks), else the project's. None when neither exists."""
    with tempfile.TemporaryDirectory() as tmp:
        script = root / CHECKER
        if ref and (body := git.probe(root, "show", f"{ref}:{CHECKER}")) is not None:
            script = Path(tmp) / "toolchain-check.py"
            script.write_text(body + "\n", encoding="utf-8")
        if not script.is_file():
            return None
        done = subprocess.run(
            [sys.executable, str(script), "--repo", str(root), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
    try:
        return json.loads(done.stdout)["declarations"]
    except ValueError, KeyError:
        return None


def base_ref(root: Path) -> str:
    """What the delivery is compared with: origin/main, else main, else HEAD."""
    for cand in ("origin/main", "main"):
        if git.probe(root, "rev-parse", "--verify", "--quiet", cand):
            return cand
    return "HEAD"


def top_level(root: Path, ref: str) -> dict[str, str]:
    """Top-level names on `ref`, with `/` after a folder."""
    out = {}
    for line in git.lines(root, "ls-tree", ref):
        meta, name = line.split("\t", 1)
        out[name] = name + "/" if meta.split()[1] == "tree" else name
    return out


def exclude_settings(root: Path) -> list[str]:
    """The linters this project configures that walk the tree, and the setting for each."""
    out = []
    py = root / "pyproject.toml"
    ruff_in_pyproject = py.is_file() and "[tool.ruff" in py.read_text(encoding="utf-8")
    if ruff_in_pyproject or (root / "ruff.toml").is_file() or (root / ".ruff.toml").is_file():
        out.append("ruff: add them to `extend-exclude`")
    if (root / PRE_COMMIT_CONFIG).is_file():
        out.append(
            "pre-commit: add them to the top-level `exclude:` — Claude Code protects the file,"
            " so a headless session stops as needs-operator naming the line"
        )
    return out


def own_python_steps(root: Path) -> list[str]:
    """CI and Makefile lines that run a `bin/*.py` with the project's own python."""
    files = sorted((root / ".github" / "workflows").glob("*.y*ml"))
    files += [p for p in (root / "Makefile", root / "makefile") if p.is_file()]
    out = []
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "uv run" not in line and (m := OWN_PYTHON_RE.search(line)):
                out.append(f"{f.relative_to(root)}:{n} runs {m[1]} with its own python")
    return out


def preflight_report(root: Path, ref: str | None) -> dict:
    decls = run_checker(root, ref) or []
    floor = [d for d in decls if d.get("code") in FLOOR_CODES]
    notes = [d for d in decls if d.get("code") in NOTE_CODES]
    relay = [d for d in decls if d.get("code") and d["code"] not in FLOOR_CODES + NOTE_CODES]
    new_paths: list[str] = []
    if ref:
        have = top_level(root, base_ref(root))
        new_paths = [shown for name, shown in top_level(root, ref).items() if name not in have]
    return {
        "ref": ref,
        "checker": decls != [],
        "floor": floor,
        "bump_because": own_python_steps(root) if floor else [],
        "notes": notes,
        "relay": relay,
        "new_paths": sorted(new_paths),
        "exclude_with": exclude_settings(root) if (floor or new_paths) else [],
    }


def preflight_lines(r: dict) -> list[str]:
    out = [f"preflight: {r['ref'] or 'no delivery ref'}"]
    if not r["checker"]:
        out.append("  no toolchain-check.py on the ref or in bin/ — the floor was not checked")
    if r["floor"]:
        out.append("python floor — exclude first, bump last:")
        out += [
            f"  below  {d['path']}  {d['what']} {d['value']} (minimum {d['minimum']})"
            for d in r["floor"]
        ]
        out.append(
            f"  keep this Python: exclude {', '.join(DELIVERED_PATHS)} from every tool that walks"
            " the tree, as its own commit"
        )
        if r["bump_because"]:
            out.append("  raise the versions too, then `uv lock`, as its own commit, because:")
            out += [f"    {s}" for s in r["bump_because"]]
        else:
            out.append(
                "  no CI or Makefile step runs a delivered script with its own python:"
                " the versions stay"
            )
    for d in r["notes"]:
        out.append(f"note: {d['path']}: {d['code']}: {d['fix']}")
    for d in r["relay"]:
        out.append(
            f"relay: {d['path']}: {d['code']}: {d['stack']} {d['what']} {d['value']} — fix: {d['fix']}"
        )
    if r["new_paths"]:
        out.append(f"new top-level paths in the delivery: {', '.join(r['new_paths'])}")
        out.append("  class-M content: keep the project's own linters off them")
    out += [f"  {s}" for s in r["exclude_with"]]
    if not (r["floor"] or r["new_paths"] or r["notes"] or r["relay"]):
        out.append("  nothing to do before the pick")
    return out


def cmd_preflight(a: argparse.Namespace) -> int:
    root = require_project()
    ref = a.ref
    if not ref:
        named = read_handoff(root).get("branch")
        ref = next(
            (
                c
                for c in filter(None, [named, "claude-meta-update"])
                if git.probe(root, "rev-parse", "--verify", "--quiet", c)
            ),
            None,
        )
    report = preflight_report(root, ref)
    if a.json:
        emit(report, as_json=True)
    else:
        print("\n".join(preflight_lines(report)))
    return FOUND if (report["floor"] or report["new_paths"]) else OK


# --- citrim -------------------------------------------------------------------------


# delivery-hardening D6: a pre-commit hook belongs to a stack by its id, or by what its
# `entry:` runs. A note, never a stop, and never removed headless: Claude Code protects
# `.pre-commit-config.yaml`, so removing one is the operator's edit.
HOOK_STACKS = {
    "rust": (
        re.compile(r"^(cargo-[\w-]+|clippy|rustfmt)$"),
        re.compile(r"\bcargo\s+(fmt|clippy|check|test|build)\b"),
    ),
    "go": (
        re.compile(r"^(golangci-lint[\w-]*|go-[\w-]+|gofmt|goimports)$"),
        re.compile(r"\b(golangci-lint|gofmt|go\s+(vet|build|test|mod|fmt))\b"),
    ),
    "python": (
        re.compile(r"^(ruff[\w-]*|mypy|black|isort|flake8|pyupgrade|pylint)$"),
        re.compile(r"\b(ruff|mypy|pytest)\b"),
    ),
    "xcode": (re.compile(r"^(swiftlint|swiftformat)$"), re.compile(r"\b(swiftlint|xcodebuild)\b")),
    "java": (re.compile(r"^(spotless|checkstyle)[\w-]*$"), re.compile(r"\bmvnw?\b")),
}
HOOK_ID_RE = re.compile(r"^\s*-\s*id:\s*['\"]?([\w.-]+)")
HOOK_ENTRY_RE = re.compile(r"^\s*entry:\s*(.+?)\s*$")


def foreign_hooks(text: str, have: set[str]) -> list[dict]:
    """The hooks that belong only to stacks this project does not have."""
    hooks: list[dict] = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if m := HOOK_ID_RE.match(line):
            hooks.append({"hook": m[1], "line": n, "entry": ""})
        elif hooks and (e := HOOK_ENTRY_RE.match(line)):
            hooks[-1]["entry"] = e[1]
    out = []
    for h in hooks:
        owners = {
            s
            for s, (ids, entries) in HOOK_STACKS.items()
            if ids.match(h["hook"]) or (h["entry"] and entries.search(h["entry"]))
        }
        if owners and not owners & have:
            out.append({"hook": h["hook"], "line": h["line"], "stacks": sorted(owners)})
    return out


def cmd_citrim(a: argparse.Namespace) -> int:
    root = require_project()
    have = set(stacks(root))
    ci = root / ".github" / "workflows" / "ci.yml"
    pc = root / PRE_COMMIT_CONFIG
    hooks = foreign_hooks(pc.read_text(encoding="utf-8"), have) if pc.is_file() else []
    foreign = foreign_ci_jobs(ci.read_text(encoding="utf-8"), have) if ci.is_file() else None
    payload = {
        "stacks_present": sorted(have),
        "foreign_jobs": foreign or [],
        "foreign_hooks": hooks,
        "file": str(ci) if ci.is_file() else None,
    }
    if a.json:
        emit(payload, as_json=True)
        return FOUND if foreign else OK
    print(f"stacks present: {', '.join(sorted(have)) or 'none'}")
    if not ci.is_file():
        print("  no .github/workflows/ci.yml")
    elif foreign is None:
        print("  no `jobs:` block in ci.yml")
    else:
        for f in foreign:
            print(
                f"  ci.yml:{f['line']} job '{f['job']}' is {'/'.join(f['stacks'])}-only — trim it"
            )
        if not foreign:
            print("  every job matches a stack this project has — nothing to trim")
    for h in hooks:
        print(
            f"  {PRE_COMMIT_CONFIG}:{h['line']} hook '{h['hook']}' is "
            f"{'/'.join(h['stacks'])}-only — remove it (an operator edit: Claude Code"
            " protects the file; a note, not a stop)"
        )
    return FOUND if foreign else OK


# --- dependabot ---------------------------------------------------------------------

# The ecosystem each stack's manifest needs in .github/dependabot.yml (spec
# scaffolding-boundary). The stack's entry is appended once, at bootstrap, and a delivery
# merges only the stack-agnostic template, so a project that never had it, or lost it, gets
# no updates for that stack and nothing says so: art-gallery-finder and local-rag-client
# went months without a Python update (app01, 2026-11-05).
ECOSYSTEMS = {"python": "uv", "go": "gomod", "rust": "cargo", "java": "maven"}
MANIFESTS = {"python": "pyproject.toml", "go": "go.mod", "rust": "Cargo.toml", "java": "pom.xml"}
DEPENDABOT = ".github/dependabot.yml"
PRE_COMMIT_CONFIG = ".pre-commit-config.yaml"
# Spec private-repo-free-org: an ssh:// git source is resolvable only through a git registry.
SSH_PREFIXES = ("ssh://", "git@", "git+ssh://")
ENTRY_RE = re.compile(
    r"""^(?P<indent>\s*)-\s*package-ecosystem:\s*["']?(?P<eco>[A-Za-z0-9_-]+)["']?"""
)
KEY_RE = re.compile(r"^(?P<indent>\s*)(?P<key>[A-Za-z_-]+):\s*(?P<val>.*?)\s*$")
ITEM_RE = re.compile(r"^(?P<indent>\s*)-\s*(?P<val>.*?)\s*$")
TOP_KEY_RE = re.compile(r"^(?P<key>[A-Za-z_-]+):")
EXTRAS_RE = re.compile(r"^\s*(?P<pkg>[A-Za-z0-9][A-Za-z0-9._-]*)\s*\[(?P<extras>[^\]]*)\]")


def entry_dir(value: str) -> str:
    d = value.strip().strip("\"'").rstrip("/")
    return "/" + d.lstrip("/") if d else "/"


def inline_list(value: str) -> list[str]:
    """`["a*", 'b']` → [a*, b]; a scalar is a one-item list."""
    inner = value.strip().removeprefix("[").removesuffix("]")
    return [v.strip().strip("\"'") for v in inner.split(",") if v.strip()]


def dependabot_entries(text: str) -> tuple[list[dict], bool]:
    """Each `updates:` entry (ecosystem, directory, whether it names a registry, its
    cooldown excludes), and whether the file has a live top-level `registries:` block.

    A comment is not config: the shipped example of a uv entry is commented, and counting
    it hid the gap. Within an entry, a key's path is the keys above it by indentation, so
    `cooldown:` → `exclude:` → `- "x*"` and `exclude: ["x*"]` read the same.
    """
    entries: list[dict] = []
    top_registries = False
    current: dict | None = None
    path: list[tuple[int, str]] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"\s+#.*$", "", raw)
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if top := TOP_KEY_RE.match(line):
            current = None
            top_registries = top_registries or top["key"] == "registries"
            continue
        if m := ENTRY_RE.match(line):
            current = {
                "ecosystem": m["eco"],
                "directory": "/",
                "registries": False,
                "cooldown_exclude": [],
                "line": n,
            }
            entries.append(current)
            path = []
            continue
        if current is None:
            continue
        if k := KEY_RE.match(line):
            indent = len(k["indent"])
            while path and path[-1][0] >= indent:
                path.pop()
            path.append((indent, k["key"]))
            keys = [key for _, key in path]
            if keys == ["directory"]:
                current["directory"] = entry_dir(k["val"])
            elif keys == ["registries"]:
                current["registries"] = True
            elif keys == ["cooldown", "exclude"] and k["val"]:
                current["cooldown_exclude"] += inline_list(k["val"])
        elif (item := ITEM_RE.match(line)) and [key for _, key in path] == ["cooldown", "exclude"]:
            current["cooldown_exclude"].append(item["val"].strip("\"'"))
    return entries, top_registries


def wanted_entries(root: Path) -> list[dict]:
    """The entries this project's own files call for: one per stack manifest (the root's,
    else each top-level folder's, as the scaffolders write them), and `pre-commit`."""
    out: list[dict] = []
    for stack in stacks(root):
        if stack not in ECOSYSTEMS:
            continue
        manifest = MANIFESTS[stack]
        if (root / manifest).is_file():
            dirs = ["/"]
        else:
            dirs = sorted(f"/{p.parent.name}" for p in root.glob(f"*/{manifest}"))
        out += [{"stack": stack, "ecosystem": ECOSYSTEMS[stack], "directory": d} for d in dirs]
    if (root / PRE_COMMIT_CONFIG).is_file():
        out.append({"stack": "pre-commit", "ecosystem": "pre-commit", "directory": "/"})
    return out


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_strings(text: str) -> list[str]:
    """Every PEP 508 string in `[project]` dependencies, optional groups and
    `[dependency-groups]`; a file that does not parse has none."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    project = data.get("project") or {}
    out = list(project.get("dependencies") or [])
    for group in (project.get("optional-dependencies") or {}).values():
        out += list(group or [])
    for group in (data.get("dependency-groups") or {}).values():
        out += list(group or [])
    return [r for r in out if isinstance(r, str)]


def git_pins(root: Path) -> list[dict]:
    """Each package pyproject.toml pins to a git source: its name, the name Dependabot
    gives it (with the extras it is required with, `pkg[corpus,wiki]`), and whether the
    source is ssh://."""
    py = root / "pyproject.toml"
    if not py.is_file():
        return []
    text = py.read_text(encoding="utf-8")
    extras: dict[str, str] = {}
    for req in requirement_strings(text):
        if m := EXTRAS_RE.match(req):
            extras[normalise(m["pkg"])] = m["extras"].replace(" ", "")
    out: dict[str, dict] = {}
    for p in pins.parse_pins(text):
        ex = extras.get(normalise(p.package))
        entry = out.setdefault(
            p.package,
            {"package": p.package, "name": f"{p.package}[{ex}]" if ex else p.package, "ssh": False},
        )
        entry["ssh"] = entry["ssh"] or p.url.startswith(SSH_PREFIXES)
    return sorted(out.values(), key=lambda e: e["package"])


def excluded(name: str, patterns: list[str]) -> bool:
    return any(fnmatch(name.lower(), pat.lower()) for pat in patterns)


def dependabot_findings(root: Path) -> list[dict]:
    wanted = wanted_entries(root)
    path = root / DEPENDABOT
    if not path.is_file():
        return [{"kind": "no-file"}] if wanted else []
    entries, top_registries = dependabot_entries(path.read_text(encoding="utf-8"))
    have = {(e["ecosystem"], e["directory"]) for e in entries}
    findings = [
        {"kind": "missing", **w} for w in wanted if (w["ecosystem"], w["directory"]) not in have
    ]
    uv = next((e for e in entries if e["ecosystem"] == "uv" and e["directory"] == "/"), None)
    if not uv:
        return findings
    gits = git_pins(root)
    ssh = [g["package"] for g in gits if g["ssh"]]
    if ssh and not (uv["registries"] and top_registries):
        findings.append(
            {
                "kind": "no-registry",
                "packages": ssh,
                "entry_names_registry": uv["registries"],
                "top_level_block": top_registries,
                "line": uv["line"],
            }
        )
    held = [g for g in gits if not excluded(g["name"], uv["cooldown_exclude"])]
    if held:
        findings.append(
            {
                "kind": "no-cooldown-exclude",
                "packages": [g["package"] for g in held],
                "dependabot_names": [g["name"] for g in held],
                "line": uv["line"],
            }
        )
    return findings


def finding_line(f: dict) -> str:
    if f["kind"] == "no-file":
        return (
            f"no {DEPENDABOT} — Dependabot opens nothing for this project; restore the shipped one"
        )
    if f["kind"] == "missing":
        return (
            f"{DEPENDABOT}: no `{f['ecosystem']}` entry for {f['directory']} ({f['stack']}) — "
            f'add one: package-ecosystem "{f["ecosystem"]}", directory "{f["directory"]}", '
            "schedule weekly, open-pull-requests-limit 5"
        )
    if f["kind"] == "no-cooldown-exclude":
        wanted = ", ".join(f'"{p}*"' for p in f["packages"])
        return (
            f"{DEPENDABOT}:{f['line']} git pins outside the uv entry's cooldown exclude "
            f"({', '.join(f['dependabot_names'])}) — for days after each release Dependabot "
            f"proposes the previous tag; add cooldown: default-days 3, exclude [{wanted}] "
            "(the wildcard: Dependabot names a git dependency with its extras)"
        )
    lacking = []
    if not f["top_level_block"]:
        lacking.append("uncomment the top-level `registries:` block")
    if not f["entry_names_registry"]:
        lacking.append("add `registries: [github-private]` to the uv entry")
    return (
        f"{DEPENDABOT}:{f['line']} ssh:// pins ({', '.join(f['packages'])}) need a git registry, "
        f"or every uv run fails — {' and '.join(lacking)}; the pins stay ssh://, and "
        "GH_PRIVATE_DEPS_TOKEN must be in the Dependabot store"
    )


def cmd_dependabot(a: argparse.Namespace) -> int:
    root = require_project()
    findings = dependabot_findings(root)
    if a.json:
        emit({"stacks_present": stacks(root), "findings": findings}, as_json=True)
    else:
        print(f"stacks present: {', '.join(stacks(root)) or 'none'}")
        for f in findings:
            print(f"  {finding_line(f)}")
        if not findings:
            print("  every stack and the hooks have their Dependabot entry — nothing to add")
    return FOUND if findings else OK


# --- stale --------------------------------------------------------------------------


def read_superseded(root: Path) -> list[str]:
    """Paths the delivery says meta no longer ships.

    Inferring supersession from the plugin's own skill names only ever covered the
    alemax family. It cannot see `.claude/commands/review.md`, which meta stopped
    shipping and every project bootstrapped before that still carries — the same
    defect in a second artifact, found independently. Meta cannot compute this either:
    a path that stopped shipping looks exactly like one that never shipped. So the
    delivery carries the list, and a project removes nothing that is not on it.
    """
    handoff = read_handoff(root)
    if not handoff:
        return []
    out: list[str] = []
    in_section = False
    for line in handoff["text"].splitlines():
        if line.startswith("## "):
            in_section = line.strip() == SUPERSEDED_HEADING
            continue
        if not in_section:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if m := SUPERSEDED_LINE_RE.match(stripped):
            out.append(m["path"])
    return out


def matches_superseded(rel: str, patterns: list[str]) -> str | None:
    """The pattern that claims `rel`, or None. A trailing `/` means the whole subtree."""
    for pat in patterns:
        if pat.endswith("/"):
            if rel.startswith(pat) or fnmatch(rel + "/", pat + "*"):
                return pat
        elif fnmatch(rel, pat) or rel == pat or fnmatch(rel, pat.rstrip("/") + "/*"):
            return pat
    return None


def plugin_skill_names(root: Path) -> list[str]:
    d = root / PLUGIN_SKILLS
    if not d.is_dir():
        return []
    try:
        return sorted(p.name for p in d.iterdir() if (p / "SKILL.md").is_file())
    except OSError:
        return []


def is_stub_of(rel: str, supplied: list[str]) -> bool:
    """A stub is `<name>.md` DIRECTLY in the command dir, and `<name>` is a plugin skill.

    Matching `Path(rel).stem` at any depth counted a note at `archive/feedback.md` and a
    `feedback.txt` as the `feedback` stub — and because they then looked accounted-for,
    the directory-wide `git rm -r` was re-enabled over a tree holding more than stubs.
    """
    parent, _, name = rel.rpartition("/")
    return parent == FLAT_COMMANDS and name.endswith(".md") and name[: -len(".md")] in supplied


def superseded_hits(root: Path, patterns: list[str]) -> list[tuple[str, str, bool]]:
    """(path, the pattern that claims it, tracked) for everything the manifest names.

    Scanned over the whole tree, not one directory: the manifest exists precisely
    because supersession is not confined to the family a verb happens to know about.
    """
    if not patterns:
        return []
    tracked = git.tracked(root)
    hits: list[tuple[str, str, bool]] = []
    for rel in sorted(tracked | git.untracked(root)):
        if pat := matches_superseded(rel, patterns):
            hits.append((rel, pat, rel in tracked))
    return hits


def cmd_stale(a: argparse.Namespace) -> int:
    root = require_project()
    patterns = read_superseded(root)
    manifest_hits = superseded_hits(root, patterns)
    entries = sorted(
        [(f, True) for f in git.tracked(root, FLAT_COMMANDS)]
        + [(f, False) for f in git.untracked(root, FLAT_COMMANDS)]
    )

    if not (root / PLUGIN_MANIFEST).is_file():
        emit(
            {"plugin_present": False, "waiting": len(entries)},
            as_json=a.json,
            plain=(
                f"the plugin is not here yet ({PLUGIN_MANIFEST} absent) — nothing to remove.\n"
                f"  {len(entries)} file(s) under {FLAT_COMMANDS}/ are waiting on it.\n"
                "  Apply the delivery first; removing the stubs before it lands leaves no /alemax:* at all."
            ),
        )
        return OK

    supplied = plugin_skill_names(root)
    if not supplied:
        emit(
            {"plugin_present": True, "plugin_skills": []},
            as_json=a.json,
            plain=(
                f"INCOMPLETE: {PLUGIN_MANIFEST} is here but {PLUGIN_SKILLS}/ supplies no skill.\n"
                "  Half a delivery. Do not remove anything — finish or re-request the broadcast first."
            ),
        )
        return ERROR

    stubs = [(f, t) for f, t in entries if is_stub_of(f, supplied)]
    others = [(f, t) for f, t in entries if not is_stub_of(f, supplied)]

    skill_dirs: dict[str, bool] = {}
    flat_tracked = git.tracked(root, FLAT_SKILL_PREFIX + "*")
    for f in sorted(flat_tracked | git.untracked(root, FLAT_SKILL_PREFIX + "*")):
        parts = f.split("/")
        if len(parts) < 3 or not parts[2].startswith("alemax-"):
            continue
        if parts[2][len("alemax-") :] in supplied:
            d = "/".join(parts[:3])
            skill_dirs[d] = skill_dirs.get(d, True) and f in flat_tracked

    found = bool(stubs or skill_dirs)
    payload = {
        "plugin_skills": supplied,
        "stale_commands": [f for f, _ in stubs],
        "stale_skill_dirs": sorted(skill_dirs),
        "unsupplied_commands": [f for f, _ in others],
        "superseded_by_manifest": [
            {"path": rel, "pattern": pat, "tracked": t} for rel, pat, t in manifest_hits
        ],
        "manifest_patterns": patterns,
    }
    found = found or bool(manifest_hits)
    if a.json:
        emit(payload, as_json=True)
        return FOUND if found else OK

    def removal(path: str, is_tracked: bool, recurse: bool = False) -> str:
        # `git rm` only knows tracked paths; an untracked one needs a plain rm.
        r = "-r " if recurse else ""
        return f"    git rm {r}--quiet {path}" if is_tracked else f"    rm {r}-- {path}"

    print(f"plugin supplies {len(supplied)} skill(s) under {PLUGIN_SKILLS}/")
    if stubs:
        print(f"\n{len(stubs)} command stub(s) now shadowed by the plugin's own /alemax:<name>:")
        # Sweep the directory ONLY when it holds nothing but accounted-for stubs.
        if not others and all(t for _, t in stubs):
            print(removal(FLAT_COMMANDS, True, recurse=True))
        else:
            for f, t in stubs:
                print(removal(f, t))
    if skill_dirs:
        print(f"\n{len(skill_dirs)} flat skill dir(s) superseded by the plugin's copy:")
        for d in sorted(skill_dirs):
            print(removal(d, skill_dirs[d], recurse=True))
    if others:
        print(
            f"\n{len(others)} path(s) the plugin does NOT supply — read each, remove nothing blind:"
        )
        for f, t in others:
            print(f"    {f}{'' if t else '  (untracked)'}")
    beyond = [h for h in manifest_hits if not h[0].startswith((FLAT_COMMANDS, FLAT_SKILL_PREFIX))]
    if beyond:
        print(f"\n{len(beyond)} path(s) the delivery says meta no longer ships:")
        for rel, pat, is_tracked in beyond:
            print(f"{removal(rel, is_tracked)}   # {pat}")
    if not patterns:
        print(
            "\nNo superseded-path manifest in the handoff, so only the alemax family was\n"
            "  checked. A delivery that carries one lets this see everything meta dropped."
        )
    if not found:
        print("nothing stale — the flat surface is already gone")
    return FOUND if found else OK


# --- result -------------------------------------------------------------------------


def cmd_result(a: argparse.Namespace) -> int:
    """Print the run's final status line; a needs-operator question also goes in the handoff.

    The line is what `alemax agent deliver` reads from an autonomous run (design D12):
    `done: <pin> <merge sha> <pr url>`, `needs-operator: <the question>` or
    `nothing-to-apply: <why>`. Each `--step` is printed first as `operator-step: <command>`,
    a command only the operator may run (the staged settings `cp`, for one); the runner
    gathers them into one list.
    """
    root = require_project()
    detail = " ".join(a.detail).strip()
    if not detail:
        print("alemax: result needs a detail: the pin and sha, the question, or the reason")
        return ERROR
    line = f"{a.status}: {detail}"
    if a.status == "needs-operator":
        handoff = root / HANDOFFS[0]
        handoff.parent.mkdir(parents=True, exist_ok=True)
        text = handoff.read_text(encoding="utf-8") if handoff.is_file() else ""
        if NEEDS_OPERATOR_HEADING not in text:
            text = text.rstrip("\n") + f"\n\n{NEEDS_OPERATOR_HEADING}\n"
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        handoff.write_text(text.rstrip("\n") + f"\n- {stamp} {detail}\n", encoding="utf-8")
    steps = [s.strip() for s in (a.step or []) if s.strip()]
    plain = "\n".join([*(f"operator-step: {s}" for s in steps), line])
    emit(
        {"status": a.status, "detail": detail, "line": line, "operator_steps": steps},
        as_json=a.json,
        plain=plain,
    )
    return OK


# --- registration -------------------------------------------------------------------

SUBCOMMANDS = {
    "context": (cmd_context, "refuse on the meta-repo; report root and stack"),
    "handoff": (cmd_handoff, "the meta side's briefing and the branch it names"),
    "locate": (cmd_locate, "the update ref, its shape, and the bootstrap collision"),
    "preflight": (
        cmd_preflight,
        "before the pick: the Python floor, and the delivery's new top-level paths",
    ),
    "citrim": (cmd_citrim, "ci.yml jobs belonging to a stack this project does not have"),
    "dependabot": (
        cmd_dependabot,
        "dependabot.yml entries this project's stacks need, and a registry for ssh:// pins",
    ),
    "stale": (cmd_stale, "the flat /alemax:* surface the delivered plugin supersedes"),
    "result": (
        cmd_result,
        "an autonomous run's final line: done | needs-operator | nothing-to-apply",
    ),
}


def register(ap: argparse.ArgumentParser) -> None:
    subs = ap.add_subparsers(dest="subcommand", required=True, metavar="SUBCOMMAND")
    for name, (fn, help_text) in SUBCOMMANDS.items():
        sp = subs.add_parser(name, help=help_text)
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        if name == "result":
            sp.add_argument("status", choices=RESULT_STATUSES)
            sp.add_argument(
                "detail", nargs="*", help="the pin and sha, the question, or the reason"
            )
            sp.add_argument(
                "--step",
                action="append",
                metavar="COMMAND",
                help="a command the operator must run, printed as operator-step: (repeatable)",
            )
        if name == "preflight":
            sp.add_argument("--ref", help="the delivery ref (default: the one the handoff names)")
        if name == "locate":
            sp.add_argument(
                "--meta-src",
                metavar="PATH",
                help="a nearby meta worktree to fetch meta-broadcast/* from",
            )
        sp.set_defaults(func=fn)
