"""Library pins in a project's `pyproject.toml`, and how far behind they are (spec
`library-consumer-map`, design D1 and D7).

Pure functions, no git: the caller reads `origin/main:pyproject.toml` and the base's tags,
and hands the text here. A pin is matched to its base by the repository (owner/name), never
by the package name, which often differs (`second_brain_commons` in `second-brain-commons`).

Two forms are read, and a consumer often carries both for one base:
- `[tool.uv.sources] <pkg> = { git = "<url>", tag = "<ref>" }`, or `rev = "<ref>"`;
- a PEP 508 string `<pkg>[extras] @ git+<url>@<ref>`, in `[project] dependencies`,
  `[project.optional-dependencies]` or `[dependency-groups]`.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

from . import stacks

TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
# The URL runs to the LAST `@`: an ssh URL carries `git@` before its host.
PEP508_RE = re.compile(
    r"^\s*(?P<pkg>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*@\s*git\+(?P<url>\S+)@(?P<ref>[^@\s;#]+)"
)
REPO_RE = re.compile(r"[:/](?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+?)(?:\.git)?/?$")

VERDICTS = ("current", "stale", "major", "inconsistent", "unpinned")


@dataclass(frozen=True)
class Pin:
    form: str  # uv-source, pep508, go-require, go-replace, cargo-git, maven
    package: str
    repo: str  # owner/name, lower case
    url: str
    ref: str


def repo_of(url: str) -> str | None:
    """`owner/name` for an ssh://, https://, git@host: or git+ URL; None when it has none."""
    found = REPO_RE.search(url.strip())
    if not found:
        return None
    return f"{found['owner']}/{found['name']}".lower()


def _pep508_strings(data: dict) -> list[str]:
    project = data.get("project") or {}
    out = list(project.get("dependencies") or [])
    for group in (project.get("optional-dependencies") or {}).values():
        out += list(group or [])
    for group in (data.get("dependency-groups") or {}).values():
        out += [d for d in group or [] if isinstance(d, str)]
    return [d for d in out if isinstance(d, str)]


def parse_pins(text: str) -> list[Pin]:
    """Every git pin in a pyproject.toml. A file that does not parse yields no pins."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    pins: list[Pin] = []
    sources = ((data.get("tool") or {}).get("uv") or {}).get("sources") or {}
    for pkg, spec in sources.items():
        for entry in spec if isinstance(spec, list) else [spec]:
            if not isinstance(entry, dict) or "git" not in entry:
                continue
            ref = entry.get("tag") or entry.get("rev") or entry.get("branch")
            repo = repo_of(str(entry["git"]))
            if repo and ref:
                pins.append(Pin("uv-source", pkg, repo, str(entry["git"]), str(ref)))
    for dep in _pep508_strings(data):
        if m := PEP508_RE.match(dep):
            repo = repo_of(m["url"])
            if repo:
                pins.append(Pin("pep508", m["pkg"], repo, m["url"], m["ref"]))
    return pins


# --- other stacks (design D2): one parser per build file ------------------------------

GO_LINE_RE = re.compile(r"^\s*(?:require\s+)?(?P<mod>[a-z0-9.-]+\.[a-z]{2,}/\S+)\s+(?P<ver>v\S+)")
GO_REPLACE_RE = re.compile(
    r"^\s*(?:replace\s+)?(?P<old>\S+)(?:\s+\S+)?\s+=>\s+(?P<new>[a-z0-9.-]+\.[a-z]{2,}/\S+)\s+(?P<ver>v\S+)"
)
POM_DEP_RE = re.compile(r"<dependency>(.*?)</dependency>", re.S)


def _tag(block: str, name: str) -> str:
    m = re.search(rf"<{name}>\s*([^<\s]+)\s*</{name}>", block)
    return m[1] if m else ""


def go_repo(module: str) -> str | None:
    """`owner/name` for a github.com module path; a subdir or /vN suffix is dropped."""
    parts = module.split("/")
    if len(parts) >= 3 and parts[0] in ("github.com", "gitlab.com", "bitbucket.org"):
        return f"{parts[1]}/{parts[2]}".lower()
    return None


def parse_go_mod(text: str) -> list[Pin]:
    """`require` lines (single or in a block) and `replace … => <module> <version>`."""
    pins: list[Pin] = []
    for raw in text.splitlines():
        line = raw.split("//", 1)[0]
        if "=>" in line:
            if (m := GO_REPLACE_RE.match(line)) and (repo := go_repo(m["new"])):
                pins.append(Pin("go-replace", m["old"], repo, m["new"], m["ver"]))
        elif (m := GO_LINE_RE.match(line)) and (repo := go_repo(m["mod"])):
            pins.append(Pin("go-require", m["mod"], repo, m["mod"], m["ver"]))
    return pins


def parse_cargo(text: str) -> list[Pin]:
    """Git dependencies in any `*dependencies` table, workspace ones included."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    tables = []
    for key, val in data.items():
        if key.endswith("dependencies") and isinstance(val, dict):
            tables.append(val)
    ws = data.get("workspace") or {}
    if isinstance(ws.get("dependencies"), dict):
        tables.append(ws["dependencies"])
    pins = []
    for table in tables:
        for crate, spec in table.items():
            if isinstance(spec, dict) and "git" in spec:
                ref = spec.get("tag") or spec.get("rev") or spec.get("branch")
                if (repo := repo_of(str(spec["git"]))) and ref:
                    pins.append(Pin("cargo-git", crate, repo, str(spec["git"]), str(ref)))
    return pins


def parse_pom(text: str) -> list[Pin]:
    """Maven dependencies. A pom names no repository, so the repo is inferred: a JitPack
    group `com.github.<owner>` gives `owner/<artifactId>`; otherwise only the artifactId is
    known, recorded as `?/<artifactId>` and matched by name (Java is declared-first, D1)."""
    pins = []
    for block in POM_DEP_RE.findall(text):
        group, artifact, ver = (
            _tag(block, "groupId"),
            _tag(block, "artifactId"),
            _tag(block, "version"),
        )
        if not artifact or not ver:
            continue
        owner = group.split(".", 2)[2] if group.startswith("com.github.") else "?"
        pins.append(Pin("maven", f"{group}:{artifact}", f"{owner}/{artifact}".lower(), group, ver))
    return pins


# The parser per stack is code; which files each stack reads is its profile's data
# (`data/stacks/<stack>.toml`, design D2). A profile with no parser here is declared-only.
PARSERS = {"python": parse_pins, "go": parse_go_mod, "java": parse_pom, "rust": parse_cargo}


def build_files() -> dict[str, str]:
    """{build file name: stack} from the shipped profiles."""
    return {f: name for name, p in stacks.all_profiles().items() for f in p["build_files"]}


def pins_in(files: dict[str, str]) -> list[tuple[str, Pin]]:
    """(stack, pin) for every build file given as {file name: text}."""
    by_file = build_files()
    out = []
    for name, text in files.items():
        stack = by_file.get(name)
        if stack in PARSERS:
            out += [(stack, p) for p in PARSERS[stack](text)]
    return out


SUFFIXED_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)-(?P<line>[A-Za-z]+)[.-](?P<rest>.+)$")


def version(tag: str) -> tuple[int, int, int] | None:
    m = TAG_RE.match(tag.strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def base_version(tag: str) -> tuple[int, int, int] | None:
    """The vX.Y.Z of a plain or suffixed tag (`v0.1.36-kubedge.20260815` → (0, 1, 36))."""
    m = TAG_RE.match(tag.strip()) or SUFFIXED_RE.match(tag.strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def latest_tag(tags: list[str], prefix: str = "") -> str | None:
    """The highest release tag, compared numerically (spec `library-consumer-map`).

    `prefix` selects a nested Go module's own tags (`grpc/go/` for `grpc/go/v0.1.25`); with
    none, path-prefixed tags are left out. Plain `vX.Y.Z` wins; a suffixed tag is a
    pre-release, unless every tag carries the same suffix word — then the library releases
    on that line (`v0.1.36-kubedge.<date>`) and the highest of the line is the latest.
    """
    own = [t[len(prefix) :] for t in tags if t.startswith(prefix) and "/" not in t[len(prefix) :]]
    stable = [(v, t) for t in own if (v := version(t)) is not None]
    if stable:
        return prefix + max(stable)[1]
    suffixed = [(m, t) for t in own if (m := SUFFIXED_RE.match(t))]
    if suffixed and len({m["line"] for m, _ in suffixed}) == 1:
        best = max(suffixed, key=lambda mt: (base_version(mt[1]), mt[0]["rest"]))
        return prefix + best[1]
    return None


def tags_from_ls_remote(output: str) -> list[str]:
    """Tag names from `git ls-remote --tags`, peeled `^{}` duplicates dropped."""
    names = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].startswith("refs/tags/") and not parts[1].endswith("^{}"):
            names.append(parts[1][len("refs/tags/") :])
    return names


def classify(refs: list[str], latest: str) -> str:
    """One verdict for a consumer's pins to one base (spec: each edge carries one verdict)."""
    distinct = sorted(set(refs))
    if len(distinct) > 1:
        return "inconsistent"
    tail = latest.rsplit("/", 1)[-1]  # a nested module's tag carries its path
    pinned, want = base_version(distinct[0]), base_version(tail)
    if pinned is None or want is None:
        return "unpinned"
    if pinned > want or distinct[0] == tail:
        return "current"
    if pinned == want:  # same vX.Y.Z on a suffixed line: compare the suffix
        return "current" if distinct[0] >= tail else "stale"
    return "major" if pinned[0] < want[0] else "stale"


def go_modules(gomod_texts: dict[str, str]) -> dict[str, str]:
    """{module path: tag prefix} from a library's go.mod files, keyed by their repo path
    (`go.mod`, `grpc/go/go.mod`): the root module tags `vX.Y.Z`, a nested one `<dir>/vX.Y.Z`."""
    out = {}
    for rel, text in gomod_texts.items():
        if m := re.search(r"^module\s+(\S+)", text, re.M):
            d = rel.rsplit("/", 1)[0] if "/" in rel else ""
            out[m[1]] = f"{d}/" if d else ""
    return out
