#!/usr/bin/env python3
"""Development paused / resumed: stop what a project runs for development on this server, keep production, and bring
it back later. Called through `fleet.py pause|resume --project X [--apply]`; the skills /dark-factory:pause and
/dark-factory:resume show the dry run first and apply after the owner's yes.

  pause (dry run)   what runs, in three groups: will stop, kept (production), cannot stop from here
  pause --apply     the snapshot first (~/.local/state/dark-factory/paused/<slug>.json, the paused mark), then:
                    preview and temp stands, `scripts/pause.sh stop`, the stand updater, the remote control, the
                    nightly jobs' tmux server, other agent processes in the project's checkouts, and the development
                    session last (from inside it: without blocking, after everything else)
  resume --apply    the mark removed, `provision` of the project's units, `scripts/pause.sh start`; the report names
                    the cloud routines to enable again and anything that did not come back

Kept, never stopped: the On-call and its watch, the production monitor, whatever `pause.sh inventory` marks prod.
The project's optional scripts/pause.sh <step> holds its stack: `inventory` prints one line per item, "dev <text>" or
"prod <text>"; `stop` and `start` act on its dev-only processes (the main stand, its containers).
While the mark is there: provision writes no development units for the project, status and the watch show
"paused" instead of a session that is down, the janitor opens no session in it, stand.py starts no stand of it.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

import fleet
import stand

SCRIPT = "scripts/pause.sh"
DEV_SUFFIXES = ("-stand.timer", "-stand.service", "-rc.service")  # stopped in this order; the session after all
KEPT_SUFFIXES = ("-desk.service", "-desk-watch.timer")
AGENTS = {"claude": "Claude Code", "codex": "Codex", "agy": "Antigravity", "antigravity": "Antigravity"}
PROC = Path("/proc")


# ---------- facts ----------

def unit_on(name: str) -> bool:
    """The unit file is there and the unit is enabled or active. `is-enabled` exits 0 for a static unit too (a
    service its timer starts), which runs nothing by itself: only "enabled" counts."""
    if not (fleet.UNIT_DIR / name).exists():
        return False
    code, out = fleet.sh(["systemctl", "--user", "is-enabled", name])
    return (code == 0 and out.strip() == "enabled") or fleet.sh(["systemctl", "--user", "is-active", name])[0] == 0


def jobs_running(p: fleet.Project) -> bool:
    return fleet.sh(["tmux", "-L", p.jobs_sock, "has-session"])[0] == 0


def project_stands(p: fleet.Project) -> list[dict]:
    """The preview and temp stands stand.py runs for the project (records whose project is its main checkout)."""
    out = []
    for kind in ("preview", "temp"):
        for path in sorted((stand.STATE / kind).glob("*.json")):
            rec = stand.read(path) or {}
            if rec.get("project") == str(p.path) and stand.alive(rec):
                out.append({"kind": kind, "branch": rec.get("branch"), "worktree": rec.get("worktree"),
                            "record": str(path)})
    return out


def proc_start(pid: int) -> str | None:
    """Field 22 of /proc/<pid>/stat: with the pid it names one process, not a reused pid (as stand.py)."""
    try:
        return (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def own_cgroup(pid: int | str = "self") -> str:
    try:
        return (PROC / str(pid) / "cgroup").read_text()
    except OSError:
        return ""


def environ(pid: int | str) -> dict:
    try:
        raw = (PROC / str(pid) / "environ").read_bytes()
    except OSError:
        return {}
    return dict(kv.split("=", 1) for kv in raw.decode(errors="replace").split("\0") if "=" in kv)


def fleet_session(p: fleet.Project, pid: int | str) -> bool:
    """A session the fleet runs for the project: in its units' cgroup, in one of its tmux servers (tmux may move
    each pane into a scope of its own, so the cgroup alone misses them), or a role session such as the On-call
    (DF_ROLE, whatever tmux server it shares). Those stop with their unit, or are production: never by pid."""
    units = tuple(f"{p.sock}{s}" for s in ("-session.service", "-rc.service", "-desk.service"))
    if any(u in own_cgroup(pid) for u in units):
        return True
    env = environ(pid)
    if env.get("DF_ROLE"):
        return True
    sock = os.path.basename(env.get("TMUX", "").split(",", 1)[0])
    return sock in (p.sock, f"{p.sock}.rc", p.jobs_sock)


def agent_processes(p: fleet.Project) -> list[dict]:
    """Agent CLIs (Claude Code, Codex, Antigravity) whose working directory is in the project's checkout or its
    worktrees, other than the fleet's own sessions (fleet_session). Recorded with their start time."""
    root = str(p.path)
    out = []
    for d in PROC.iterdir():
        if not d.name.isdigit():
            continue
        try:
            comm = (d / "comm").read_text().strip()
            cwd = os.readlink(d / "cwd")
        except OSError:
            continue
        if comm not in AGENTS or not (cwd == root or cwd.startswith(root + "/")):
            continue
        if fleet_session(p, d.name):
            continue
        out.append({"pid": int(d.name), "start": proc_start(int(d.name)), "agent": AGENTS[comm], "cwd": cwd})
    return out


def script_lines(p: fleet.Project) -> tuple[list[str], list[str]] | None:
    """(dev, prod) lines of `pause.sh inventory`; None without the script."""
    s = p.path / SCRIPT
    if not s.is_file():
        return None
    code, out = fleet.sh(["bash", str(s), "inventory"], cwd=p.path, timeout=60)
    dev, prod = [], []
    for ln in out.splitlines():
        tag, _, text = ln.strip().partition(" ")
        (prod if tag == "prod" else dev if tag == "dev" else []).append(text.strip())
    if code != 0:
        dev.append(f"(pause.sh inventory exited {code})")
    return dev, prod


def inventory(p: fleet.Project, stop_session: bool = False) -> dict:
    """The development session is kept unless stop_session: idle it spends nothing (the janitor hands it nothing while
    paused), and it is where the owner says "resume" from claude.ai."""
    stop, keep = [], []
    for s in DEV_SUFFIXES + ("-session.service",):
        name = f"{p.sock}{s}"
        if unit_on(name):
            if s == "-session.service" and not stop_session:
                keep.append({"kind": "unit", "name": f"{name} (the development session: resume from it; "
                                                     "--stop-session stops it too)"})
            else:
                stop.append({"kind": "unit", "name": name})
    for st in project_stands(p):
        stop.append({**st, "stand": st["kind"], "kind": "stand", "name": f"{st['kind']} stand ({st['branch']})"})
    if jobs_running(p):
        stop.append({"kind": "jobs", "name": f"nightly jobs' sessions (tmux -L {p.jobs_sock})"})
    for pr in agent_processes(p):
        stop.append({"kind": "process", "name": f"{pr['agent']} pid {pr['pid']} in {pr['cwd']}", **pr})
    lines = script_lines(p)
    if lines:
        stop += [{"kind": "script", "name": t} for t in lines[0]]
        keep += [{"kind": "script", "name": t} for t in lines[1]]
    for s in KEPT_SUFFIXES:
        if unit_on(f"{p.sock}{s}"):
            keep.append({"kind": "unit", "name": f"{p.sock}{s}"})
    if p.monitor.is_file():
        keep.append({"kind": "monitor", "name": "production monitor (its own cron watchdog)"})
    cannot = ["cloud sessions open in claude.ai on this project: close them there",
              "the project's recurring cloud routines: the skill disables them through the trigger API"]
    notes = [] if lines is not None else [
        f"no {SCRIPT}: the main stand's processes and containers are not touched (write the script to cover them)"]
    return {"stop": stop, "keep": keep, "cannot": cannot, "notes": notes}


def report(p: fleet.Project, inv: dict) -> str:
    out = [f"{p.name} — development pause", "", "Will stop:"]
    out += [f"  - {i['name']}" for i in inv["stop"]] or ["  (nothing runs for development)"]
    out += ["", "Kept:"] + ([f"  - {i['name']}" for i in inv["keep"]] or ["  (none)"])
    out += ["", "Cannot stop from here:"] + [f"  - {c}" for c in inv["cannot"]]
    out += [f"\n{n}" for n in inv["notes"]]
    return "\n".join(out)


# ---------- the mark ----------

def mark_path(p: fleet.Project) -> Path:
    return fleet.PAUSED_DIR / f"{p.slug}.json"


def write_mark(p: fleet.Project, snap: dict) -> None:
    path = mark_path(p)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1))
    tmp.replace(path)


# ---------- pause ----------

def stop_process(pr: dict) -> bool:
    """SIGTERM only the process recorded: same pid and start time (a reused pid is someone else)."""
    if not pr.get("start") or proc_start(pr["pid"]) != pr["start"]:
        return False
    try:
        os.kill(pr["pid"], signal.SIGTERM)
        return True
    except OSError:
        return False


def pause(p: fleet.Project, apply: bool, routines: list[str] | None = None, stop_session: bool = False) -> int:
    if fleet.paused(p):
        print(f"{p.name} is already paused since {fleet.paused(p).get('paused_at')}: /dark-factory:resume brings it back")
        return 0
    inv = inventory(p, stop_session)
    print(report(p, inv))
    if not apply:
        print("\nDry run: nothing stopped. Apply after the owner's yes: fleet.py pause --project "
              f"{p.slug} --apply{' --stop-session' if stop_session else ''}")
        return 0
    session = f"{p.sock}-session.service"
    snap = {"slug": p.slug, "name": p.name, "paused_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "by": os.environ.get("FACTORY_ROLE") or os.environ.get("USER", ""),
            "units": [i["name"] for i in inv["stop"] if i["kind"] == "unit"],
            "stands": [{"kind": i["stand"], "branch": i.get("branch"), "worktree": i.get("worktree")} for i in inv["stop"] if i["kind"] == "stand"],
            "processes": [{k: i[k] for k in ("pid", "agent", "cwd")} for i in inv["stop"] if i["kind"] == "process"],
            "routines": routines or [], "script": None, "session_kept": not stop_session}
    write_mark(p, snap)  # first: a crash from here on leaves a mark resume can work from
    bad = 0
    print("\nStopping:")
    for i in inv["stop"]:
        if i["kind"] == "stand":
            stand.drop(Path(i["record"]), stand.read(Path(i["record"])))
            print(f"  ✓ {i['name']}")
    s = p.path / SCRIPT
    if s.is_file():
        code, out = fleet.sh(["bash", str(s), "stop"], cwd=p.path, timeout=300)
        snap["script"] = {"stop": code}
        print(f"  {'✓' if code == 0 else '✗'} {SCRIPT} stop{'' if code == 0 else f' exited {code}: ' + fleet.last(out)}")
        bad |= code != 0
    units = [u for u in snap["units"] if u != session]
    if units:
        bad |= fleet.run(["systemctl", "--user", "disable", "--now", *units], False)
    if any(i["kind"] == "jobs" for i in inv["stop"]):
        fleet.sh(["tmux", "-L", p.jobs_sock, "kill-server"])
        print("  ✓ nightly jobs' sessions")
    for i in inv["stop"]:
        if i["kind"] == "process":
            print(f"  {'✓' if stop_process(i) else '·'} {i['name']}")
    write_mark(p, snap)
    if session in snap["units"]:
        if session in own_cgroup():  # this very session: it ends here, after the report is out
            print(f"\n{p.name} is paused. This development session stops now.")
            sys.stdout.flush()
            bad |= fleet.run(["systemctl", "--user", "disable", session], False)
            bad |= fleet.run(["systemctl", "--user", "stop", "--no-block", session], False)
            return 1 if bad else 0
        bad |= fleet.run(["systemctl", "--user", "disable", "--now", session], False)
    print(f"\n{p.name} is paused. /dark-factory:resume brings it back.")
    return 1 if bad else 0


# ---------- resume ----------

def resume(p: fleet.Project, apply: bool, source: list[str] | None = None) -> int:
    snap = fleet.paused(p)
    if not snap:
        print(f"{p.name} is not paused")
        return 0
    print(f"{p.name} — paused since {snap.get('paused_at')}; coming back:")
    for u in snap.get("units") or []:
        print(f"  - {u}")
    if (p.path / SCRIPT).is_file():
        print(f"  - {SCRIPT} start")
    for r in snap.get("routines") or []:
        print(f"  - cloud routine {r} (enable it again through the trigger API)")
    print("  Preview and temp stands are not started again: they are on request.")
    if not apply:
        print(f"\nDry run: nothing started. Apply after the owner's yes: fleet.py resume --project {p.slug} --apply")
        return 0
    mark = mark_path(p)
    mark.rename(mark.with_suffix(".resumed"))  # provision reads the mark: it must be gone first; kept for the record
    bad = fleet.provision([p], dry=False, source=source)
    s = p.path / SCRIPT
    if s.is_file():
        code, out = fleet.sh(["bash", str(s), "start"], cwd=p.path, timeout=600)
        print(f"{'✓' if code == 0 else '✗'} {SCRIPT} start{'' if code == 0 else f' exited {code}: ' + fleet.last(out)}")
        bad |= code != 0
    missing = [u for u in snap.get("units") or [] if not unit_on(u)]
    for u in missing:
        print(f"✗ {u} did not come back: systemctl --user status {u}")
    if snap.get("routines"):
        print("Enable again through the trigger API: " + ", ".join(snap["routines"]))
    print(f"\n{p.name}: development resumed." if not (bad or missing) else f"\n{p.name}: resumed with problems above.")
    return 1 if bad or missing else 0
