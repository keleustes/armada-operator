"""`alemax agent repin` — the release round's deterministic half (change agent-repin-consumers,
tasks 2.1 to 2.8, design D3 to D6).

    open <library> [--check] [--round ID] [--consumers-only] [--dry-run]
        Find the producer and this volume's consumers, then open the ones with no live
        session in one Ghostty window, producer first, and activate Ghostty afterwards. A live
        session is reused. Writes `.local/repins/<round>/round.json`.
    roster <round> [--wait MIN] [--json]
        Wait on presence until every participant is live, then print the roster message every
        participant receives: role, address, account, and socket when it has one.
    order <round> <kind> [--superseded TAG --next TAG] [--json]
        The text to send, one block per recipient: roster · ping · simulate · peer-meta · check
        · hold. The session sends it; this verb only writes it.
    reply <round> <address> <kind> [--file F]
        Record a participant's answer under `.local/repins/<round>/<kind>/`. A peer-meta answer
        adds that volume's consumers to the round; the producer's check answer is `check.md`.
    status <round>
        Who is live, who answered the ping, who simulated, and what is still missing.
    brief <round> <producer|consumer|peer-meta>
        Fill a brief from the roster, the stack profile and the simulations, for the operator
        to approve before it is sent. Written to `.local/repins/<round>/briefs/`.
    check <library> [--wait MIN]
        A check round: open, wait on presence, then print the check order for the producer.

The tag gate of design D3b is the producer's own: `alemax release merged <pr> --tag <tag>`,
run by `/alemax:advertise-release` in the library's clone.

Why a session sends and this verb does not: the session socket protocol is not published,
so only a Claude session can reach another one (`SendMessage`), as with the Mattermost relay.
Everything else, the opening, the waiting, the roster, the templates and the bookkeeping, is
here.

Meta never edits a project. The round writes only under `.local/repins/<round>/` in this
claude-meta clone, plus the launchers beside it.

Exit codes: 0 done · 3 something is still missing (a participant not live, an answer not in)
· 1 not a claude-meta clone, an unknown round, or a library with no producer
on this volume.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

from .. import stacks
from ..io import ERROR, FOUND, OK, die
from ..repo import is_meta_repo, toplevel
from . import agent, deps, presence

ORDERS = ("roster", "ping", "simulate", "peer-meta", "check", "hold")
REPLIES = ("ping", "simulate", "peer-meta", "check")
BRIEFS = ("producer", "consumer", "peer-meta")
PARTICIPANT_RE = re.compile(
    r"^participant:\s+(?P<address>[a-z0-9]+/[A-Za-z0-9._-]+)\s+@(?P<account>\S+)\s+"
    r"(?P<socket>\S+)(?:\s+(?P<pin>\S+))?",
    re.M,
)
PONG_RE = re.compile(r"^(?P<state>pong|lost):\s+(?P<address>\S+)", re.M)
FIELD_RE = re.compile(r"^(?P<key>[a-z]+):\s*(?P<val>.*\S)\s*$", re.M)


# --- the round on disk ------------------------------------------------------------------


def rounds_dir(root: Path) -> Path:
    return Path(os.environ.get("REPIN_RUNS_DIR") or root / ".local" / "repins")


def round_dir(root: Path, round_id: str) -> Path:
    return rounds_dir(root) / round_id


def load_round(root: Path, round_id: str) -> dict[str, Any]:
    path = round_dir(root, round_id) / "round.json"
    if not path.is_file():
        die(f"no round {round_id} in {rounds_dir(root)} — start one with `repin open`", code=ERROR)
    return json.loads(path.read_text())


def save_round(root: Path, rnd: dict[str, Any]) -> Path:
    d = round_dir(root, rnd["round"])
    d.mkdir(parents=True, exist_ok=True)
    (d / "round.json").write_text(json.dumps(rnd, indent=2) + "\n")
    return d


def slug(address: str) -> str:
    return address.replace("/", "--")


def template(name: str) -> str:
    return resources.files("alemax").joinpath("data", "briefs", f"{name}.md").read_text()


def fill(name: str, **values: Any) -> str:
    class Keep(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template(name).format_map(Keep({k: str(v) for k, v in values.items()}))


# --- who is in the round ----------------------------------------------------------------


def here_volume() -> str:
    return presence.volume_from_home(Path.home()) or "local"


def presence_config() -> dict[str, Any]:
    return presence.load_config(Path.home()) or {}


def account_of(volume: str, name: str, path: str, cfg: dict[str, Any]) -> str:
    """The Mattermost account presence provisioned for the folder, else the derived name."""
    for a in cfg.get("accounts", []):
        if a.get("path") and Path(a["path"]) == Path(path):
            return a["username"]
    derived, _ = presence.derive_username(volume, name, cfg.get("aliases", {}))
    return derived or f"{volume}-{name}"


def live_rows() -> list[dict[str, Any]]:
    """Every live presence registration on this Mac, on every volume (design D5)."""
    return [r for r in presence.who_rows(Path.home()) if r.get("alive")]


def find_library(library: str, manifest: Path, fetch: bool) -> dict[str, Any]:
    return deps.find(library, manifest, fetch)


def peer_volumes(root: Path, here: str) -> list[str]:
    """The other volumes with a fleet branch, each answered by its own claude-meta (D6)."""
    vols = {a.split("/")[0] for addrs in deps.fleet_index(root).values() for a in addrs}
    return sorted(v for v in vols if v != here)


def detect_stack(found: dict[str, Any]) -> str:
    counts: dict[str, int] = {}
    for c in found["consumers"]:
        for pin in c["pins"]:
            counts[pin["stack"]] = counts.get(pin["stack"], 0) + 1
    if counts:
        return max(counts, key=lambda s: counts[s])
    if found.get("producer"):
        listed = subprocess.run(
            ["git", "-C", found["producer"]["path"], "ls-tree", "--name-only", "origin/main"],
            capture_output=True,
            text=True,
        )
        return stacks.detect(listed.stdout.split()) or "python"
    return "python"


def mark_live(rnd: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    """Set each participant's live state and socket from presence; return who is missing."""
    missing = []
    for p in rnd["participants"]:
        hit = next(
            (
                r
                for r in rows
                if r["account"] == p["account"] or (p.get("path") and r.get("folder") == p["path"])
            ),
            None,
        )
        if hit:
            p["live"] = True
            p["socket"] = f"uds:/tmp/cc-socks/{hit['pid']}.sock"
        elif p.get("remote_socket"):  # a peer volume reported it, from its own presence
            p["live"] = True
            p["socket"] = p["remote_socket"]
        else:
            p["live"] = False
            p.pop("socket", None)
            missing.append(p["address"])
    for peer in rnd.get("peers", []):
        hit = next((r for r in rows if r["account"] == peer["account"]), None)
        peer["socket"] = f"uds:/tmp/cc-socks/{hit['pid']}.sock" if hit else None
    return missing


# --- open (2.1, 2.7) --------------------------------------------------------------------


def new_round_id(library: str, kind: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{kind}-{library.split('/')[-1]}"


def build_round(
    root: Path, library: str, kind: str, round_id: str, consumers_only: bool, fetch: bool
) -> dict[str, Any]:
    found = find_library(library, root / "projects.yaml", fetch)
    if not found.get("producer") and not consumers_only:
        die(
            f"{library}: its producer is not on this volume — start the round from the "
            "producer's volume, whose claude-meta sends this one the peer-meta order",
            code=ERROR,
        )
    vol = here_volume()
    cfg = presence_config()
    participants = []
    if found.get("producer") and not consumers_only:
        prod = found["producer"]
        name = prod["address"].split("/")[-1]
        participants.append(
            {
                "role": "producer",
                "address": prod["address"],
                "path": prod["path"],
                "account": account_of(vol, name, prod["path"], cfg),
                "volume": vol,
            }
        )
    for c in found["consumers"]:
        name = c["address"].split("/")[-1]
        participants.append(
            {
                "role": "consumer",
                "address": c["address"],
                "path": c["path"],
                "account": account_of(vol, name, c["path"], cfg),
                "volume": vol,
                "pins": c["pins"],
            }
        )
    peers = (
        []
        if consumers_only
        else [{"volume": v, "account": f"{v}-claude-meta"} for v in peer_volumes(root, vol)]
    )
    return {
        "round": round_id,
        "kind": kind,
        "library": library,
        "repo": found.get("repo"),
        "stack": detect_stack(found),
        "producer": (found.get("producer") or {}).get("address"),
        "sender": f"{vol}-claude-meta",
        "created": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "participants": participants,
        "peers": peers,
    }


def to_open(rnd: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Participants on this volume with no live session, producer first (design D3)."""
    mark_live(rnd, rows)
    here = here_volume()
    todo = [p for p in rnd["participants"] if not p["live"] and p["volume"] == here]
    return sorted(todo, key=lambda p: p["role"] != "producer")


def launchers_for(
    todo: list[dict[str, Any]], claude: str, rnd: dict[str, Any]
) -> list[tuple[str, str]]:
    """(file name, body): a plain interactive session, no work started (design D6)."""
    return [
        (
            f"open-{p['address'].split('/')[-1]}.sh",
            agent.launcher_script(
                f"alemax agent repin — round {rnd['round']}, {p['role']} {p['address']}",
                p["path"],
                shlex.quote(claude),
            ),
        )
        for p in todo
    ]


def open_round(root: Path, rnd: dict[str, Any], claude: str, dry_run: bool) -> int:
    rows = live_rows()
    todo = to_open(rnd, rows)
    reused = [p["address"] for p in rnd["participants"] if p["live"]]
    files = launchers_for(todo, claude, rnd)
    d = round_dir(root, rnd["round"])
    paths = [str(d / name) for name, _ in files]
    script = agent.tabs_script(todo, paths) if todo else ""
    print(f"round {rnd['round']}: {rnd['kind']} for {rnd['library']} ({rnd['stack']})")
    for p in rnd["participants"]:
        state = "live, reused" if p["live"] else "opening"
        print(f"  {p['role']:<9} {p['address']:<40} @{p['account']:<26} {state}")
    for peer in rnd["peers"]:
        print(f"  peer      {peer['volume']:<40} @{peer['account']}  (peer-meta order)")
    if dry_run:
        for (_name, body), path in zip(files, paths, strict=True):
            print(f"--- launcher {path}\n{body}", end="")
        if script:
            print(f"--- tab AppleScript\n{script}", end="")
        return OK
    save_round(root, rnd)
    for (_, body), path in zip(files, paths, strict=True):
        Path(path).write_text(body)
        Path(path).chmod(0o755)
    if todo:
        agent.open_in_ghostty(todo, paths)
        print(f"opened {len(todo)} tab(s), producer first; reused {len(reused)} live session(s)")
    print(f"next: alemax agent repin roster {rnd['round']} --wait 5")
    return OK


# --- roster (2.2) -----------------------------------------------------------------------


def roster_text(rnd: dict[str, Any]) -> str:
    rows = []
    for p in rnd["participants"]:
        channel = p.get("socket") or "no socket — Mattermost"
        rows.append(f"- {p['role']}: {p['address']} · @{p['account']} · {channel}")
    return fill(
        "roster",
        round=rnd["round"],
        library=rnd["library"],
        repo=rnd.get("repo"),
        sender=rnd["sender"],
        rows="\n".join(rows),
    )


def wait_for_presence(rnd: dict[str, Any], minutes: float, poll_s: float = 10) -> list[str]:
    deadline = time.monotonic() + max(0.0, minutes) * 60
    while True:
        missing = mark_live(rnd, live_rows())
        if not missing or time.monotonic() >= deadline:
            return missing
        time.sleep(min(poll_s, max(0.0, deadline - time.monotonic())))


# --- orders and replies (2.3, 2.5, 2.6, 2.8) --------------------------------------------


def channel(p: dict[str, Any]) -> str:
    return p.get("socket") or f"@{p['account']}"


def profile_values(rnd: dict[str, Any]) -> dict[str, str]:
    prof = stacks.load(rnd["stack"])
    return {
        "tag_form": prof["tag_form"],
        "version_source": prof["version_source"],
        "pin_forms": ", ".join(prof["pin_forms"]),
        "floor": ", ".join(prof["floor"]),
        "checks": " · ".join(prof["checks"]),
        "publish": prof["publish"] or "none",
    }


def orders(rnd: dict[str, Any], kind: str, superseded: str = "", nxt: str = "") -> list[dict]:
    """One {to, channel, text} per recipient."""
    base = {
        "round": rnd["round"],
        "library": rnd["library"],
        "repo": rnd.get("repo"),
        "sender": rnd["sender"],
        "producer": rnd.get("producer"),
        **profile_values(rnd),
    }
    people = rnd["participants"]
    producer = [p for p in people if p["role"] == "producer"]
    consumers = [p for p in people if p["role"] == "consumer"]
    out = []
    if kind == "roster":
        text = roster_text(rnd)
        out = [{"to": p["address"], "channel": channel(p), "text": text} for p in people]
    elif kind in ("ping", "check"):
        out = [
            {"to": p["address"], "channel": channel(p), "text": fill(kind, **base)}
            for p in producer
        ]
    elif kind == "simulate":
        out = [
            {
                "to": p["address"],
                "channel": channel(p),
                "text": fill(f"simulate-{p['role']}", **base),
            }
            for p in people
        ]
    elif kind == "peer-meta":
        out = [
            {
                "to": f"{peer['volume']}/claude-meta",
                "channel": peer.get("socket") or f"@{peer['account']}",
                "text": fill("peer-meta", **base),
            }
            for peer in rnd.get("peers", [])
        ]
    elif kind == "hold":
        if not (superseded and nxt):
            die("hold needs --superseded <tag> and --next <tag>", code=ERROR)
        text = fill("hold", superseded=superseded, next=nxt, **base)
        out = [{"to": p["address"], "channel": channel(p), "text": text} for p in consumers]
    return out


def record_reply(root: Path, rnd: dict[str, Any], address: str, kind: str, text: str) -> list[str]:
    """Keep the answer; a peer-meta answer adds participants, a check answer is check.md."""
    d = round_dir(root, rnd["round"])
    (d / kind).mkdir(parents=True, exist_ok=True)
    (d / kind / f"{slug(address)}.md").write_text(text if text.endswith("\n") else text + "\n")
    notes = []
    if kind == "peer-meta":
        known = {p["address"] for p in rnd["participants"]}
        for m in PARTICIPANT_RE.finditer(text):
            if m["address"] in known:
                continue
            sock = m["socket"] if m["socket"].startswith("uds:") else None
            rnd["participants"].append(
                {
                    "role": "consumer",
                    "address": m["address"],
                    "path": "",
                    "account": m["account"],
                    "volume": m["address"].split("/")[0],
                    "remote_socket": sock,
                    "pins": [{"ref": m["pin"]}] if m["pin"] else [],
                    "via": address,
                }
            )
            notes.append(f"added {m['address']} (@{m['account']}) from {address}")
        save_round(root, rnd)
    if kind == "check":
        (d / "check.md").write_text(text if text.endswith("\n") else text + "\n")
        notes.append(f"check table saved to {d / 'check.md'}")
    return notes


def answers(root: Path, rnd: dict[str, Any], kind: str) -> dict[str, str]:
    d = round_dir(root, rnd["round"]) / kind
    if not d.is_dir():
        return {}
    return {f.stem.replace("--", "/"): f.read_text() for f in sorted(d.glob("*.md"))}


def pongs(root: Path, rnd: dict[str, Any]) -> dict[str, str]:
    """{consumer address: pong | lost} from the producer's ping answer."""
    out: dict[str, str] = {}
    for text in answers(root, rnd, "ping").values():
        for m in PONG_RE.finditer(text):
            out[m["address"]] = m["state"]
    return out


def status_rows(root: Path, rnd: dict[str, Any]) -> tuple[list[str], list[str]]:
    ping = pongs(root, rnd)
    sims = answers(root, rnd, "simulate")
    rows, missing = [], []
    for p in rnd["participants"]:
        live = "live" if p.get("live") else "not live"
        pong = "-" if p["role"] == "producer" else ping.get(p["address"], "no answer")
        sim = "simulated" if p["address"] in sims else "no simulation"
        rows.append(f"  {p['role']:<9} {p['address']:<40} {live:<9} {pong:<10} {sim}")
        if not p.get("live"):
            missing.append(f"{p['address']} is not live")
        if p["role"] == "consumer" and ping.get(p["address"]) != "pong":
            missing.append(f"{p['address']} has not answered the ping")
        if p["address"] not in sims:
            missing.append(f"{p['address']} has not simulated")
    for peer in rnd.get("peers", []):
        if f"{peer['volume']}/claude-meta" not in answers(root, rnd, "peer-meta"):
            missing.append(f"{peer['volume']}'s claude-meta has not answered the peer-meta order")
    return rows, missing


# --- briefs (2.4) -----------------------------------------------------------------------


def fields(text: str) -> dict[str, list[str]]:
    """`key: value` lines of a simulation answer; `none` values dropped."""
    out: dict[str, list[str]] = {}
    for m in FIELD_RE.finditer(text):
        if m["val"].strip().lower() != "none":
            out.setdefault(m["key"], []).append(m["val"].strip())
    return out


def bullets(items: list[str], empty: str = "none") -> str:
    return "\n".join(f"- {x}" for x in items) if items else f"- {empty}"


def build_brief(root: Path, rnd: dict[str, Any], kind: str) -> str:
    sims = {a: fields(t) for a, t in answers(root, rnd, "simulate").items()}
    prof = stacks.load(rnd["stack"])
    prod = sims.get(rnd.get("producer") or "", {})
    release = (prod.get("release") or ["<release, from the producer's simulation>"])[0]
    version = (prod.get("version") or [release.lstrip("v")])[0]
    consumers = [p for p in rnd["participants"] if p["role"] == "consumer"]
    base = {
        "round": rnd["round"],
        "library": rnd["library"],
        "repo": rnd.get("repo"),
        "stack": rnd["stack"],
        "sender": rnd["sender"],
        "producer": rnd.get("producer"),
        "release": release,
        "version": version,
        **profile_values(rnd),
    }
    if kind == "producer":
        return fill(
            "producer",
            changelog=bullets(prod.get("changelog", [])),
            breaks=bullets(
                [
                    f"{c['address']}: {b}"
                    for c in consumers
                    for b in sims.get(c["address"], {}).get("break", [])
                ]
            ),
            bugs=bullets(
                [
                    f"{c['address']}: {b}"
                    for c in consumers
                    for b in sims.get(c["address"], {}).get("bug", [])
                ]
            ),
            steps=bullets(prod.get("step", [])),
            **{**base, "publish": prof["publish"] or "none — consumers fetch the tag"},
        )
    if kind == "consumer":
        package = next(
            (
                pin.get("package")
                for c in consumers
                for pin in c.get("pins", [])
                if pin.get("package")
            ),
            rnd["library"].split("/")[-1],
        )
        sections = []
        for c in consumers:
            s = sims.get(c["address"])
            if s is None:
                sections.append(
                    f"### {c['address']}\n- no simulation yet: before changing anything, send "
                    f"{rnd['sender']} your expected floor, pin sites, generated files and code changes"
                )
                continue
            lines = [f"floor: {x}" for x in s.get("floor", [])]
            lines += [f"pin: {x}" for x in s.get("pin", [])]
            lines += [f"step: {x}" for x in s.get("step", [])]
            lines += [f"generated: {x}" for x in s.get("generated", [])]
            lines += [f"code: {x}" for x in s.get("code", [])]
            lines += [f"test: {x}" for x in s.get("test", [])]
            sections.append(f"### {c['address']}\n" + bullets(lines))
        return fill(
            "consumer",
            update=stacks.render(prof["update"], package=package, tag=release, version=version),
            steps=bullets(prod.get("step", []), "none beyond the update"),
            sections="\n\n".join(sections) or "none",
            **{**base, "checks": " · ".join(prof["checks"]) + " (or the project's own)"},
        )
    return fill("peer-meta", **base)


# --- commands ---------------------------------------------------------------------------


def root_or_die() -> Path:
    root = toplevel()
    if not is_meta_repo(root):
        die("the round runs in this volume's claude-meta clone, not in a project", code=ERROR)
    return root


def cmd_open(a: argparse.Namespace, kind: str = "release") -> int:
    root = root_or_die()
    kind = "check" if getattr(a, "check", False) else kind
    rid = a.round or new_round_id(a.library, kind)
    rnd = build_round(root, a.library, kind, rid, a.consumers_only, getattr(a, "fetch", False))
    claude = a.claude or os.environ.get("ALEMAX_CLAUDE") or "claude"
    return open_round(root, rnd, claude, a.dry_run)


def cmd_roster(a: argparse.Namespace) -> int:
    root = root_or_die()
    rnd = load_round(root, a.round)
    missing = wait_for_presence(rnd, a.wait)
    save_round(root, rnd)
    if a.json:
        print(json.dumps({"participants": rnd["participants"], "missing": missing}, indent=2))
    else:
        print(roster_text(rnd))
        for m in missing:
            print(f"not live: {m} — ask the operator whether to go on without it")
    return FOUND if missing else OK


def cmd_order(a: argparse.Namespace) -> int:
    root = root_or_die()
    rnd = load_round(root, a.round)
    mark_live(rnd, live_rows())  # a socket changes when a session restarts: use the current one
    save_round(root, rnd)
    out = orders(rnd, a.kind, a.superseded or "", a.next or "")
    d = round_dir(root, rnd["round"]) / "orders"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{a.kind}.json").write_text(json.dumps(out, indent=2) + "\n")
    if a.json:
        print(json.dumps(out, indent=2))
    else:
        for o in out:
            print(f"--- to {o['to']} by {o['channel']}\n{o['text']}")
    return OK if out else FOUND


def cmd_reply(a: argparse.Namespace) -> int:
    root = root_or_die()
    rnd = load_round(root, a.round)
    text = Path(a.file).read_text() if a.file and a.file != "-" else sys.stdin.read()
    for note in record_reply(root, rnd, a.address, a.kind, text):
        print(note)
    print(f"recorded {a.kind} from {a.address}")
    return OK


def cmd_status(a: argparse.Namespace) -> int:
    root = root_or_die()
    rnd = load_round(root, a.round)
    mark_live(rnd, live_rows())
    rows, missing = status_rows(root, rnd)
    print(f"round {rnd['round']} ({rnd['kind']}, {rnd['library']})")
    print(*rows, sep="\n")
    for m in missing:
        print(f"missing: {m}")
    return FOUND if missing else OK


def cmd_brief(a: argparse.Namespace) -> int:
    root = root_or_die()
    rnd = load_round(root, a.round)
    text = build_brief(root, rnd, a.kind)
    d = round_dir(root, rnd["round"]) / "briefs"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{a.kind}.md").write_text(text)
    print(text)
    print(f"--- saved to {d / (a.kind + '.md')}: show it to the operator, send it on their word")
    return OK


def cmd_check(a: argparse.Namespace) -> int:
    root = root_or_die()
    a.round = a.round or new_round_id(a.library, "check")
    a.check = True
    status = cmd_open(a, "check")
    if status != OK or a.dry_run:
        return status
    rnd = load_round(root, a.round)
    missing = wait_for_presence(rnd, a.wait)
    save_round(root, rnd)
    print(roster_text(rnd))
    for o in orders(rnd, "check"):
        print(f"--- check order, to {o['to']} by {o['channel']}\n{o['text']}")
    print(f"then: alemax agent repin reply {rnd['round']} {rnd['producer']} check --file <answer>")
    for m in missing:
        print(f"not live: {m}")
    return FOUND if missing else OK


def register(rsubs: Any) -> None:
    """The round's actions, beside `repin plan` and `repin run`."""

    def opener(p: argparse.ArgumentParser) -> None:
        p.add_argument("library", help="project name, <volume>/<project>, or <owner>/<repo>")
        p.add_argument("--round", help="the round id (default: a new one)")
        p.add_argument("--consumers-only", action="store_true", help="a peer volume's part")
        p.add_argument("--fetch", action="store_true", help="fetch each project first")
        p.add_argument("--no-fetch", action="store_true", help=argparse.SUPPRESS)  # the default
        p.add_argument("--claude", help="the claude binary (default: $ALEMAX_CLAUDE or claude)")
        p.add_argument("--dry-run", action="store_true", help="print launchers and the tab script")

    p = rsubs.add_parser("open", help="open the round's participants, producer first")
    opener(p)
    p.add_argument("--check", action="store_true", help="a check round (nothing changes)")
    p.set_defaults(func=cmd_open)

    p = rsubs.add_parser("roster", help="wait on presence, then print the roster")
    p.add_argument("round")
    p.add_argument("--wait", type=float, default=5, help="minutes to wait (default 5)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_roster)

    p = rsubs.add_parser("order", help="the text to send, one block per recipient")
    p.add_argument("round")
    p.add_argument("kind", choices=ORDERS)
    p.add_argument("--superseded", help="hold: the superseded tag")
    p.add_argument("--next", help="hold: the tag that replaces it")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_order)

    p = rsubs.add_parser("reply", help="record a participant's answer")
    p.add_argument("round")
    p.add_argument("address", help="<volume>/<project>, or <volume>/claude-meta for a peer")
    p.add_argument("kind", choices=REPLIES)
    p.add_argument("--file", help="the answer (default: stdin)")
    p.set_defaults(func=cmd_reply)

    p = rsubs.add_parser("status", help="who is live, answered and simulated")
    p.add_argument("round")
    p.set_defaults(func=cmd_status)

    p = rsubs.add_parser("brief", help="fill a brief for the operator to approve")
    p.add_argument("round")
    p.add_argument("kind", choices=BRIEFS)
    p.set_defaults(func=cmd_brief)

    p = rsubs.add_parser("check", help="a check round: open, presence, the producer's order")
    opener(p)
    p.add_argument("--wait", type=float, default=5, help="minutes to wait (default 5)")
    p.set_defaults(func=cmd_check)
