"""`alemax deps` — where a library lives and who consumes it, on THIS volume (change
agent-repin-consumers, spec `library-consumer-map`).

    find <library> [--manifest PATH] [--fetch] [--json]
        <library> is a project name, `<volume>/<project>`, or the repo `<owner>/<name>`.
        Prints the producer, when this volume's projects.yaml has it, and every active
        project here that depends on it: declared in `depends_on`, or pinned in a build file
        on origin/main (pyproject.toml, go.mod, pom.xml, Cargo.toml).

Each volume answers for its own projects: run it in every volume's claude-meta clone, or
point `--manifest` at a volume's projects.yaml. It reads `git show origin/main:<file>` as
each clone last fetched it, and writes nothing. `--fetch` fetches each project first, which
moves its remote-tracking refs; it is never the default, because a fetch in every project
clone is a change the operator did not ask for (aiml01's review, 2026-11-06).

Exit codes: 0 done (consumers or not) · 1 no manifest, or not a claude-meta clone without
`--manifest`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import pins as pins_mod
from ..io import ERROR, FOUND, OK, die
from ..repo import is_meta_repo, toplevel
from .collect import ENTRY_RE, FIELD_RE

FETCH_PARALLEL = 8


def read_manifest(path: Path) -> list[dict[str, Any]]:
    """Active rows of a projects.yaml, with `depends_on` as a list (flow or block form)."""
    rows: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    in_list = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if m := ENTRY_RE.match(line):
            cur = {"name": m["name"], "depends_on": []}
            rows.append(cur)
            in_list = False
        elif cur is not None and line.rstrip() == "    depends_on:":
            in_list = True  # block form; FIELD_RE needs a value after the colon
        elif cur is not None and (m := FIELD_RE.match(line)):
            in_list = False
            if m["key"] == "depends_on" and m["val"].startswith("["):
                cur["depends_on"] = [
                    x.strip().strip("'\"").lower()
                    for x in m["val"].strip("[]").split(",")
                    if x.strip()
                ]
            elif m["key"] != "depends_on":
                cur[m["key"]] = m["val"].strip('"')
        elif cur is not None and in_list and line.strip().startswith("- "):
            cur["depends_on"].append(line.strip()[2:].strip().strip("'\"").lower())
    return [r for r in rows if r.get("status") == "active"]


def volume_of(path: str) -> str:
    """The segment after the last `Volumes` in the path (`/Volumes/APP01/...` → app01)."""
    parts = Path(path).parts
    idx = [i for i, p in enumerate(parts) if p == "Volumes" and i + 1 < len(parts)]
    return parts[idx[-1] + 1].lower() if idx else "?"


def _git(path: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)


def origin_repo(path: str) -> str | None:
    got = _git(path, "remote", "get-url", "origin")
    return pins_mod.repo_of(got.stdout.strip()) if got.returncode == 0 else None


def read_project(row: dict[str, Any], fetch: bool) -> dict[str, Any]:
    """Build files at origin/main (falling back to origin/master), never the working tree."""
    out: dict[str, Any] = {**row, "files": {}}
    path = row.get("path", "")
    if not path or not Path(path).is_dir():
        return {**out, "error": f"{path} is not here"}
    if fetch:
        done = _git(path, "fetch", "-q", "origin")
        if done.returncode != 0:
            return {**out, "error": (done.stderr or "git fetch failed").strip()[:200]}
    out["repo"] = origin_repo(path)
    for branch in ("origin/main", "origin/master"):
        if _git(path, "rev-parse", "-q", "--verify", branch).returncode != 0:
            continue
        for name in pins_mod.build_files():
            shown = _git(path, "show", f"{branch}:{name}")
            if shown.returncode == 0:
                out["files"][name] = shown.stdout
        return out
    return {**out, "error": "no origin/main or origin/master"}


def resolve(library: str, rows: list[dict[str, Any]], vol: str) -> tuple[dict | None, str, str]:
    """(producer row or None, repo `owner/name` or `?/name`, address `<vol>/<name>`)."""
    lib = library.strip().lower().rstrip("/")
    head, _, name = lib.rpartition("/")
    name = name or lib
    producer = next((r for r in rows if r["name"].lower() == name), None)
    if producer:
        repo = origin_repo(producer["path"]) or f"{producer.get('ghhandle', '?')}/{name}".lower()
        return producer, repo, f"{vol}/{name}"
    if head and not head.endswith(tuple("0123456789")):  # owner/name, not app01/name
        return None, lib, f"?/{name}"
    return None, f"?/{name}", f"{head or '?'}/{name}"


def same_repo(pin_repo: str, repo: str) -> bool:
    """Exact `owner/name` when both are known; the name alone when either side is `?/name`."""
    if pin_repo.startswith("?/") or repo.startswith("?/"):
        return pin_repo.split("/")[-1] == repo.split("/")[-1]
    return pin_repo == repo


def go_modules_of(path: str) -> dict[str, str]:
    """The library's Go modules at origin/main: every go.mod, root and nested (spec: a Go
    library is matched by module path, per module)."""
    for branch in ("origin/main", "origin/master"):
        listed = _git(path, "ls-tree", "-r", "--name-only", branch)
        if listed.returncode == 0:
            texts = {}
            for rel in listed.stdout.splitlines():
                if rel == "go.mod" or rel.endswith("/go.mod"):
                    shown = _git(path, "show", f"{branch}:{rel}")
                    if shown.returncode == 0:
                        texts[rel] = shown.stdout
            return pins_mod.go_modules(texts)
    return {}


def is_pin_to(stack: str, pin: pins_mod.Pin, repo: str, modules: dict[str, str]) -> bool:
    """Go pins match the library's declared module paths when known (a module path can differ
    from the repo name); every other pin, and Go without a local library, matches the repo."""
    if stack == "go" and modules:
        return pin.package in modules
    return same_repo(pin.repo, repo)


def find(library: str, manifest: Path, fetch: bool) -> dict[str, Any]:
    rows = read_manifest(manifest)
    # The volume the projects live on, not where the manifest file happens to sit.
    vols = [volume_of(r.get("path", "")) for r in rows]
    vol = max(set(vols), key=vols.count) if vols else volume_of(str(manifest.resolve()))
    producer, repo, address = resolve(library, rows, vol)
    modules = go_modules_of(producer["path"]) if producer else {}
    others = [r for r in rows if r is not producer]
    with ThreadPoolExecutor(max_workers=FETCH_PARALLEL) as pool:
        projects = list(pool.map(lambda r: read_project(r, fetch), others))
    consumers, unreadable = [], []
    for p in projects:
        declared = any(d.endswith("/" + address.split("/")[-1]) for d in p.get("depends_on", []))
        found = [
            {
                "stack": stack,
                "form": pin.form,
                "ref": pin.ref,
                "package": pin.package,
                **(
                    {"module": pin.package, "tag_prefix": modules[pin.package]}
                    if pin.package in modules
                    else {}
                ),
            }
            for stack, pin in pins_mod.pins_in(p["files"])
            if is_pin_to(stack, pin, repo, modules)
        ]
        if "error" in p and not declared:
            unreadable.append({"project": p["name"], "error": p["error"]})
            continue
        if found or declared:
            consumers.append(
                {
                    "address": f"{volume_of(p['path'])}/{p['name']}",
                    "path": p["path"],
                    "declared": declared,
                    "pins": found,
                }
            )
    return {
        "library": library,
        "repo": repo,
        "volume": vol,
        "producer": ({"address": address, "path": producer["path"]} if producer else None),
        "consumers": consumers,
        "unreadable": unreadable,
        "fetched": fetch,
    }


def render(res: dict[str, Any]) -> str:
    p = res["producer"]
    rows = [
        f"library {res['library']} (repo {res['repo']}) — answered by volume {res['volume']}",
        f"  producer   {p['address']:<40} {p['path']}" if p else "  producer   not on this volume",
    ]
    for c in res["consumers"]:
        pins = (
            "; ".join(
                f"{x['stack']} {x['form']} "
                + (
                    f"{x['tag_prefix']}{x['ref']}" if "module" in x else x["ref"]
                )  # the module's tag
                for x in c["pins"]
            )
            or "no pin found"
        )
        mark = "declared" if c["declared"] else "undeclared"
        rows.append(f"  consumer   {c['address']:<40} {pins}  [{mark}]")
    for u in res["unreadable"]:
        rows.append(f"  unreadable {u['project']:<40} {u['error']}")
    if not res["consumers"]:
        rows.append("  no consumer on this volume")
    if not res.get("fetched"):
        rows.append("  (origin/main as each clone last fetched it; --fetch to refresh)")
    return "\n".join(rows)


def cmd_find(a: argparse.Namespace) -> int:
    if a.manifest:
        manifest = Path(a.manifest)
    else:
        root = toplevel()
        if not is_meta_repo(root):
            die("deps find runs in a volume's claude-meta clone, or with --manifest", code=ERROR)
        manifest = root / "projects.yaml"
    if not manifest.is_file():
        die(f"no projects.yaml at {manifest}", code=ERROR)
    res = find(a.library, manifest, fetch=a.fetch)
    print(json.dumps(res, indent=2) if a.json else render(res))
    return OK


# --- depends_on: scan (propose) and check (lint) — task 1.5 -------------------------

VOLUME_BRANCH_RE = re.compile(r"^[a-z]+\d+$")
ADDRESS_RE = re.compile(r"^[a-z0-9]+/[A-Za-z0-9._-]+$")


def fleet_index(root: Path) -> dict[str, list[str]]:
    """{owner/name: [<volume>/<project>, ...]} for every volume's active projects, read from the
    fork's per-volume branches (`origin/<volume>:projects.yaml`) — every volume pushes there, so
    no other volume's disk is read. A project active on two volumes lists both."""
    refs = _git(str(root), "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/")
    index: dict[str, list[str]] = {}
    for ref in sorted(refs.stdout.split()):
        vol = ref.removeprefix("origin/")
        if not VOLUME_BRANCH_RE.match(vol):
            continue
        shown = _git(str(root), "show", f"{ref}:projects.yaml")
        if shown.returncode != 0:
            continue
        for row in read_manifest_text(shown.stdout):
            if row.get("ghhandle"):
                key = f"{row['ghhandle']}/{row['name']}".lower()
                index.setdefault(key, []).append(f"{vol}/{row['name']}".lower())
    return index


def address_for(index: dict[str, list[str]], repo: str, here: str) -> str | None:
    """The library's address: this volume's copy first; else the only one; else ambiguous."""
    found = index.get(repo, [])
    local = [a for a in found if a.split("/")[0] == here]
    if local:
        return local[0]
    if len(found) == 1:
        return found[0]
    return f"ambiguous:{'|'.join(found)}" if found else None


def read_manifest_text(text: str) -> list[dict[str, Any]]:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as fh:
        fh.write(text)
    try:
        return read_manifest(Path(fh.name))
    finally:
        Path(fh.name).unlink()


def pin_repo(stack: str, pin: pins_mod.Pin) -> str:
    """The pinned repo as owner/name; a Go module maps through its path."""
    if stack == "go":
        return pins_mod.go_repo(pin.package) or pin.repo
    return pin.repo


def proposals(
    rows: list[dict[str, Any]], index: dict[str, list[str]], fetch: bool
) -> list[dict[str, Any]]:
    """Per active project: what it declares, and what its build files say it depends on."""
    with ThreadPoolExecutor(max_workers=FETCH_PARALLEL) as pool:
        projects = list(pool.map(lambda r: read_project(r, fetch), rows))
    out = []
    for p in projects:
        own = f"{volume_of(p.get('path', ''))}/{p['name']}".lower()
        found, stacks_seen = set(), set()
        for stack, pin in pins_mod.pins_in(p.get("files", {})):
            stacks_seen.add(stack)
            address = address_for(index, pin_repo(stack, pin), own.split("/")[0])
            if address and address != own:
                found.add(address)
        out.append(
            {
                "project": p["name"],
                "address": own,
                "declared": sorted(p.get("depends_on", [])),
                "found": sorted(found),
                "parsed": bool(stacks_seen) or bool(p.get("files")),
                "error": p.get("error"),
            }
        )
    return out


def check_rows(props: list[dict[str, Any]], index: dict[str, list[str]]) -> list[str]:
    """Findings: malformed or unknown entries, undeclared pins, declared deps with no pin."""
    known = {a for addresses in index.values() for a in addresses}
    volumes = {a.split("/")[0] for a in known}
    findings = []
    for p in props:
        for d in p["declared"]:
            if not ADDRESS_RE.match(d):
                findings.append(
                    f"{p['project']}: '{d}' is malformed — <volume>/<project> is required"
                )
            elif d.split("/")[0] not in volumes:
                findings.append(
                    f"{p['project']}: '{d}' names no known volume ({', '.join(sorted(volumes))})"
                )
            elif d not in known:
                findings.append(f"{p['project']}: '{d}' is no project on that volume")
        for d in sorted(set(p["found"]) - set(p["declared"])):
            if d.startswith("ambiguous:"):
                findings.append(
                    f"{p['project']}: pins a library active on several volumes ({d[10:]}); declare the one it means"
                )
            else:
                findings.append(f"{p['project']}: pins {d} but does not declare it")
        if p["parsed"] and not p["error"]:
            for d in sorted(set(p["declared"]) - set(p["found"])):
                if ADDRESS_RE.match(d) and d in known:
                    findings.append(
                        f"{p['project']}: declares {d} but no build file pins it (ok if declared-only, e.g. Java)"
                    )
    return findings


def write_depends_on(manifest: Path, wanted: dict[str, list[str]]) -> int:
    """Set `depends_on: [..]` on each named row, replacing any flow or block form. Returns rows changed."""
    lines = manifest.read_text(encoding="utf-8").splitlines()
    out, changed, i = [], 0, 0
    while i < len(lines):
        m = ENTRY_RE.match(lines[i])
        if not m or m["name"] not in wanted:
            out.append(lines[i])
            i += 1
            continue
        block = [lines[i]]
        i += 1
        while i < len(lines) and not ENTRY_RE.match(lines[i]) and lines[i].startswith("    "):
            block.append(lines[i])
            i += 1
        kept, skip = [], False
        for line in block:
            if line.startswith("    depends_on:"):
                skip = line.rstrip() == "    depends_on:"
                continue
            if skip and line.startswith("      - "):
                continue
            skip = False
            kept.append(line)
        if wanted[m["name"]]:
            kept.append(f"    depends_on: [{', '.join(wanted[m['name']])}]")
        changed += kept != block
        out += kept
    manifest.write_text("\n".join(out) + "\n", encoding="utf-8")
    return changed


def manifest_and_root(a: argparse.Namespace) -> tuple[Path, Path]:
    root = toplevel()
    if a.manifest:
        return Path(a.manifest), root
    if not is_meta_repo(root):
        die("deps runs in a volume's claude-meta clone, or with --manifest", code=ERROR)
    return root / "projects.yaml", root


def cmd_scan(a: argparse.Namespace) -> int:
    manifest, root = manifest_and_root(a)
    rows = read_manifest(manifest)
    index = fleet_index(root)
    props = proposals(rows, index, fetch=a.fetch)
    for p in props:
        if p["found"] != p["declared"]:
            print(
                f"  {p['address']:<40} declared {p['declared'] or '[]'} → proposed {p['found'] or '[]'}"
            )
    todo = {
        p["project"]: [d for d in p["found"] if not d.startswith("ambiguous:")]
        for p in props
        if p["found"] != p["declared"] and not p["error"]
    }
    if not todo:
        print("depends_on already matches the build files")
        return OK
    if not a.apply:
        print(f"{len(todo)} row(s) would change; re-run with --apply on this volume's branch")
        return FOUND
    branch = _git(str(root), "branch", "--show-current").stdout.strip()
    if not VOLUME_BRANCH_RE.match(branch):
        die(
            f"--apply writes projects.yaml: only on a per-volume branch, not '{branch}' (guardrail 3)",
            code=ERROR,
        )
    print(f"wrote depends_on on {write_depends_on(manifest, todo)} row(s) of {manifest}")
    return OK


def cmd_check(a: argparse.Namespace) -> int:
    manifest, root = manifest_and_root(a)
    index = fleet_index(root)
    findings = check_rows(proposals(read_manifest(manifest), index, fetch=a.fetch), index)
    for f in findings:
        print(f"  {f}")
    print(f"deps check: {len(findings)} finding(s)")
    return FOUND if findings else OK


def register(ap: argparse.ArgumentParser) -> None:
    subs = ap.add_subparsers(dest="subcommand", required=True, metavar="SUBCOMMAND")
    for name, func, text in (
        ("scan", cmd_scan, "propose depends_on from build files (--apply writes it)"),
        ("check", cmd_check, "lint depends_on against the build files"),
    ):
        s = subs.add_parser(name, help=text)
        s.add_argument("--manifest", help="a projects.yaml to read (default: this clone's)")
        s.add_argument("--fetch", action="store_true", help="fetch each project first")
        s.add_argument("--no-fetch", action="store_true", help=argparse.SUPPRESS)  # the default
        if name == "scan":
            s.add_argument(
                "--apply", action="store_true", help="write the proposal (per-volume branch only)"
            )
        s.set_defaults(func=func)
    f = subs.add_parser("find", help="where a library lives and who consumes it, on this volume")
    f.add_argument("library", help="project name, <volume>/<project>, or <owner>/<repo>")
    f.add_argument("--manifest", help="a projects.yaml to read (default: this clone's)")
    f.add_argument("--fetch", action="store_true", help="fetch each project first")
    f.add_argument("--no-fetch", action="store_true", help=argparse.SUPPRESS)  # the default
    f.add_argument("--json", action="store_true", help="machine-readable output")
    f.set_defaults(func=cmd_find)
