"""`alemax release` — the project-side half of a release round (change agent-repin-consumers,
spec `consumer-repin-runner`). `/alemax:advertise-release` runs it in the library,
`/alemax:consume-release` in each consumer; neither body names a stack-specific command,
because everything that differs by language comes from here.

    profile [--json]
        This project's stack, detected from the files at its root, and that stack's profile:
        version source, tag form, pin forms, update and lock, checks, language floor, publish.
    pins <library> [--json]
        Every pin of <library> in this checkout's tracked build files: file, stack, form,
        package and ref. <library> is a repo `<owner>/<name>`, a bare name, or a Go module
        path (which matches that module only, never a sibling module of the same repo).
    merged <pr> [--tag vX.Y.Z] [--json]
        Whether release PR <pr> shows MERGED on this project's origin, and its merge commit,
        the one commit a release tag may go on (design D3b). With --tag, also where that tag
        already points, locally and on origin.

Runs in a project clone and refuses on a claude-meta clone (Guardrail 4). It reads only: the
working tree, `git ls-remote`, and `gh pr view` against origin. It writes, tags, pushes and
announces nothing; those are lines the session runs deliberately.

Exit codes: 0 done (pins found; PR merged and the tag absent or on the merge commit) ·
1 refused (no stack profile matches; no pin of the library; the PR is not merged on origin;
the tag is on another commit and must be deleted before any announcement).
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

from .. import pins as pins_mod
from ..io import ERROR, OK, die
from ..repo import origin_url, require_project

ROOT_FILE_LIMIT = 256 * 1024
"""Root files larger than this are not build files; skipping them keeps detection cheap."""


def _run(root: Path, *cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), cwd=root, capture_output=True, text=True)


def root_files(root: Path) -> dict[str, str]:
    """{name: text} for every small text file at the project root — what a profile detects
    from. No list of build-file names lives here: that knowledge is the profiles'."""
    out = {}
    for p in sorted(root.iterdir()):
        if p.is_file() and p.stat().st_size <= ROOT_FILE_LIMIT:
            try:
                out[p.name] = p.read_text(encoding="utf-8")
            except UnicodeDecodeError, OSError:
                continue
    return out


def profile_of(root: Path) -> dict[str, Any]:
    """The stack profile for this project, through `alemax.stacks` (change 1.4)."""
    from .. import stacks

    name = stacks.detect(root_files(root))
    if not name:
        die("no stack profile matches this project's build files")
    return stacks.load(name)


def tracked_build_files(root: Path) -> list[str]:
    """Tracked build files, root and nested (a Go library can hold several modules)."""
    listed = _run(root, "git", "ls-files")
    names = set(pins_mod.build_files())
    return sorted(rel for rel in listed.stdout.splitlines() if Path(rel).name in names)


def matches(pin: pins_mod.Pin, library: str) -> bool:
    lib = library.strip().lower().strip("/")
    if "." in lib.split("/", 1)[0]:  # a Go module path: that module, exactly
        return lib in (pin.package.lower(), pin.url.lower())
    if "/" in lib:
        return pin.repo == lib
    return pin.repo.split("/")[-1] == lib or pin.package.lower() == lib


def pins_of(root: Path, library: str) -> list[dict[str, str]]:
    out = []
    for rel in tracked_build_files(root):
        text = (root / rel).read_text(encoding="utf-8")
        for stack, pin in pins_mod.pins_in({Path(rel).name: text}):
            if matches(pin, library):
                out.append(
                    {
                        "file": rel,
                        "stack": stack,
                        "form": pin.form,
                        "package": pin.package,
                        "ref": pin.ref,
                    }
                )
    return out


def origin_repo(root: Path) -> str:
    repo = pins_mod.repo_of(origin_url(root))
    if not repo:
        die("this clone has no GitHub origin to ask about the PR")
    return repo


def pr_state(root: Path, repo: str, pr: str) -> dict[str, Any]:
    """`gh pr view` against ORIGIN, named explicitly: a bare `gh` in a fork asks the upstream
    repository, which is how a PR was once looked for in the wrong place."""
    done = _run(root, "gh", "pr", "view", pr, "--repo", repo, "--json", "state,mergeCommit,url")
    if done.returncode != 0:
        die(f"gh pr view {pr} --repo {repo} failed: {(done.stderr or '').strip()[:200]}")
    return json.loads(done.stdout)


def tag_commit(root: Path, tag: str) -> dict[str, str | None]:
    """Where `tag` points, peeled to its commit, locally and on origin (None when absent)."""
    local = _run(root, "git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}")
    remote = _run(root, "git", "ls-remote", "--tags", "origin", f"refs/tags/{tag}*")
    on_origin = None
    for line in remote.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if ref == f"refs/tags/{tag}^{{}}" or (ref == f"refs/tags/{tag}" and on_origin is None):
            on_origin = sha
    return {"local": local.stdout.strip() or None, "origin": on_origin}


def merged(root: Path, pr: str, tag: str | None) -> tuple[int, dict[str, Any]]:
    repo = origin_repo(root)
    view = pr_state(root, repo, pr)
    sha = (view.get("mergeCommit") or {}).get("oid")
    res: dict[str, Any] = {"pr": pr, "repo": repo, "state": view.get("state"), "merge_commit": sha}
    if view.get("state") != "MERGED" or not sha:
        res["verdict"] = "not-merged"
        return ERROR, res
    if tag:
        where = tag_commit(root, tag)
        res["tag"] = {"name": tag, **where}
        wrong = [w for w in (where["local"], where["origin"]) if w and w != sha]
        if wrong:
            res["verdict"] = "tag-elsewhere"
            return ERROR, res
    res["verdict"] = "merged"
    return OK, res


def _show(value: Any) -> str:
    if isinstance(value, list):
        return " · ".join(str(v) for v in value) or "(none)"
    return str(value) if value not in ("", None) else "(none)"


def cmd_profile(a: argparse.Namespace) -> int:
    prof = profile_of(require_project())
    if a.json:
        print(json.dumps(prof, indent=2))
    else:
        print(f"stack {prof.get('name')}")
        for key, value in prof.items():
            if key != "name":
                print(f"  {key:<15} {_show(value)}")
    return OK


def cmd_pins(a: argparse.Namespace) -> int:
    found = pins_of(require_project(), a.library)
    if a.json:
        print(json.dumps({"library": a.library, "pins": found}, indent=2))
    elif found:
        for p in found:
            print(f"{p['file']:<32} {p['stack']:<7} {p['form']:<11} {p['package']}  {p['ref']}")
    if not found:
        if not a.json:
            print(f"no pin of {a.library} in this checkout's build files")
        return ERROR
    return OK


def cmd_merged(a: argparse.Namespace) -> int:
    code, res = merged(require_project(), a.pr, a.tag)
    if a.json:
        print(json.dumps(res, indent=2))
        return code
    sha = res["merge_commit"]
    if res["verdict"] == "not-merged":
        print(f"PR {a.pr} is {res['state']} on {res['repo']}: create no tag, announce nothing")
    elif res["verdict"] == "tag-elsewhere":
        t = res["tag"]
        print(
            f"PR {a.pr} merged as {sha}, but {t['name']} points at local={t['local']} "
            f"origin={t['origin']}: delete it before any announcement, then tag {sha}"
        )
    elif a.tag and (res["tag"]["local"] or res["tag"]["origin"]):
        print(f"PR {a.pr} merged as {sha}; {a.tag} is on that commit")
    else:
        print(f"PR {a.pr} merged as {sha}; tag that commit" + (f" as {a.tag}" if a.tag else ""))
    return code


def register(ap: argparse.ArgumentParser) -> None:
    subs = ap.add_subparsers(dest="subcommand", required=True, metavar="SUBCOMMAND")
    p = subs.add_parser("profile", help="this project's stack and its release profile")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_profile)
    q = subs.add_parser("pins", help="every pin of a library in this checkout's build files")
    q.add_argument("library", help="<owner>/<repo>, a bare name, or a Go module path")
    q.add_argument("--json", action="store_true", help="machine-readable output")
    q.set_defaults(func=cmd_pins)
    m = subs.add_parser("merged", help="is the release PR merged on origin, and on which commit")
    m.add_argument("pr", help="the release PR number or URL")
    m.add_argument("--tag", help="also check where this tag already points")
    m.add_argument("--json", action="store_true", help="machine-readable output")
    m.set_defaults(func=cmd_merged)
