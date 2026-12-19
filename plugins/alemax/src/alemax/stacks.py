"""Stack profiles: what differs by language, as data (change agent-repin-consumers, design D2).

One TOML per stack under `data/stacks/`. The release round, the briefs, the
advertise-release and consume-release skills and dependency discovery read a profile, never
a hard-coded command:

    name · build_files · version_source · tag_form · pin_forms · update · checks · floor · publish

`update` and `tag_form` are templates over {package}, {tag}, {version} and {subdir}.
"""

from __future__ import annotations

import tomllib
from functools import cache
from importlib import resources
from typing import Any

KEYS = (
    "name",
    "build_files",
    "version_source",
    "tag_form",
    "pin_forms",
    "update",
    "checks",
    "floor",
    "publish",
)


@cache
def all_profiles() -> dict[str, dict[str, Any]]:
    """Every shipped profile, by name."""
    out = {}
    for entry in resources.files("alemax").joinpath("data", "stacks").iterdir():
        if entry.name.endswith(".toml"):
            profile = tomllib.loads(entry.read_text(encoding="utf-8"))
            out[profile["name"]] = profile
    return out


def load(name: str) -> dict[str, Any]:
    """One profile; KeyError names the stacks that exist."""
    profiles = all_profiles()
    if name not in profiles:
        raise KeyError(f"no stack profile {name!r}; known: {', '.join(sorted(profiles))}")
    return profiles[name]


def detect(files: dict[str, str] | list[str]) -> str | None:
    """The stack whose build file is present: {file name: text} or a list of names.
    The first profile in name order wins when a repo has several (a polyglot repo)."""
    present = set(files)
    for name, profile in sorted(all_profiles().items()):
        if present & set(profile["build_files"]):
            return name
    return None


def render(template: str, **values: str) -> str:
    """Fill a profile template ({package}, {tag}, {version}, {subdir}); unknown keys stay."""

    class Keep(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(Keep(values))
