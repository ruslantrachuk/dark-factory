#!/usr/bin/env python3
"""Development paused / resumed: stop what a project runs for development on this server, keep production, and bring
it back later. Called through `fleet.py pause|resume --project X [--apply]`; the skills /dark-factory:pause and
/dark-factory:resume show the dry run first and apply after the owner's yes.

  pause (dry run)   what runs, in three groups: will stop, kept (production), cannot stop from here
  pause --apply     the snapshot first (~/.local/state/dark-factory/paused/<slug>.json, the paused mark), then:
                    preview and temp stands, `scripts/pause.sh stop`, the stand updater, the remote control, the
                    nightly jobs' tmux server, other agent processes in the project's checkouts, and the development
                    session last (from inside it: without blocking, after everything else)
  resume --apply    the mark removed, `provision` of the project's units, the database restored when archive
                    dropped it, `scripts/pause.sh start`, the main stand started, the cron lines back; the report
                    names the cloud routines to enable again, anything that did not come back and the monitor's state
  archive           on a paused project, to free disk: merged worktrees and branches (gc), the stale unmerged ones
                    listed only, `pause.sh archive` (the project's images and caches), and the dev database with
                    --db dump (dumped, the dump checked non-empty, then dropped) or --db keep; the freed space shown

Generic, without a project script: the main stand's processes (what runs in df-<slug>-stand.service's cgroup) stop
and start again through that unit; the project's cron lines (those naming its checkout, not the production monitor's)
are commented out with a "#df-paused <slug> " marker and restored by resume.

Kept, never stopped: the On-call and its watch, the production monitor, whatever `pause.sh inventory` marks prod.
The project's optional scripts/pause.sh <step> holds its stack: `inventory` prints one line per item, "dev <text>" or
"prod <text>" or "db <name>"; `stop` and `start` act on its dev-only processes (containers); `archive` removes its
images and caches; `dump <file>`, `drop` and `restore <file>` handle the dev database (ARCHIVE_DIR is set for all).
While the mark is there: provision writes no development units for the project, status and the watch show
"paused" instead of a session that is down, the janitor opens no session in it, stand.py starts no stand of it.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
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
CGROUP = Path("/sys/fs/cgroup")
ARCHIVE_DIR = Path(os.environ.get("DF_ARCHIVE_DIR", Path.home() / ".local/share/dark-factory/archive"))


def cron_mark(p: fleet.Project) -> str:
    return f"#df-paused {p.slug} "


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


def main_stand_pids(p: fleet.Project) -> list[int]:
    """The main stand's processes: stand-update.sh starts them from df-<slug>-stand.service, a oneshot with
    KillMode=process, so they stay in its cgroup after the run."""
    unit = f"{p.sock}-stand.service"
    if not (fleet.UNIT_DIR / unit).exists():
        return []
    group = fleet.sh(["systemctl", "--user", "show", "-p", "ControlGroup", "--value", unit])[1].strip()
    if not group:
        return []
    try:
        return [int(x) for x in (CGROUP / group.lstrip("/") / "cgroup.procs").read_text().split()]
    except (OSError, ValueError):
        return []


def run_script(p: fleet.Project, *args: str, timeout: int = 300) -> tuple[int, str]:
    env = {**os.environ, "ARCHIVE_DIR": str(ARCHIVE_DIR / p.slug)}
    try:
        r = subprocess.run(["bash", str(p.path / SCRIPT), *args], cwd=p.path, capture_output=True, text=True,
                           timeout=timeout, env=env)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def script_lines(p: fleet.Project) -> dict | None:
    """The dev, prod and db lines of `pause.sh inventory`; None without the script."""
    if not (p.path / SCRIPT).is_file():
        return None
    code, out = run_script(p, "inventory", timeout=60)
    lines: dict = {"dev": [], "prod": [], "db": []}
    for ln in out.splitlines():
        tag, _, text = ln.strip().partition(" ")
        if tag in lines:
            lines[tag].append(text.strip())
    if code != 0:
        lines["dev"].append(f"(pause.sh inventory exited {code})")
    return lines


# ---------- cron ----------

def read_crontab() -> str | None:
    """The user's crontab; "" when there is none; None when `crontab -l` fails otherwise (then nothing is written)."""
    if not shutil.which("crontab"):
        return ""
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if r.returncode == 0:
        return r.stdout
    return "" if "no crontab for" in r.stderr + r.stdout else None


def write_crontab(text: str) -> bool:
    return subprocess.run(["crontab", "-"], input=text, capture_output=True, text=True).returncode == 0


def cron_lines(p: fleet.Project, text: str) -> list[str]:
    """Active lines that name the project's checkout, except the production monitor's watchdog."""
    path = re.compile(re.escape(str(p.path)) + r"(?=[/\s;'\"]|$)")
    return [ln for ln in text.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#") and path.search(ln) and "# prod-monitor" not in ln]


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
    pids = main_stand_pids(p)
    if pids:
        stop.append({"kind": "main_stand", "name": f"main stand ({len(pids)} processes of {p.sock}-stand.service)"})
    for ln in cron_lines(p, read_crontab() or ""):
        stop.append({"kind": "cron", "line": ln, "name": f"cron: {ln if len(ln) < 100 else ln[:97] + '...'}"})
    lines = script_lines(p)
    if lines:
        stop += [{"kind": "script", "name": t} for t in lines["dev"]]
        keep += [{"kind": "script", "name": t} for t in lines["prod"]]
    for s in KEPT_SUFFIXES:
        if unit_on(f"{p.sock}{s}"):
            keep.append({"kind": "unit", "name": f"{p.sock}{s}"})
    if p.monitor.is_file():
        keep.append({"kind": "monitor", "name": "production monitor (its own cron watchdog)"})
    cannot = ["cloud sessions open in claude.ai on this project: close them there",
              "the project's recurring cloud routines: the skill disables them through the trigger API"]
    notes = [] if lines is not None else [
        f"no {SCRIPT}: the project's containers and database are not touched (write the script to cover them)"]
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
            "routines": routines or [], "script": None, "session_kept": not stop_session,
            "main_stand": any(i["kind"] == "main_stand" for i in inv["stop"]),
            "cron": [i["line"] for i in inv["stop"] if i["kind"] == "cron"]}
    write_mark(p, snap)  # first: a crash from here on leaves a mark resume can work from
    bad = 0
    print("\nStopping:")
    for i in inv["stop"]:
        if i["kind"] == "stand":
            stand.drop(Path(i["record"]), stand.read(Path(i["record"])))
            print(f"  ✓ {i['name']}")
    s = p.path / SCRIPT
    if s.is_file():
        code, out = run_script(p, "stop")
        snap["script"] = {"stop": code}
        print(f"  {'✓' if code == 0 else '✗'} {SCRIPT} stop{'' if code == 0 else f' exited {code}: ' + fleet.last(out)}")
        bad |= code != 0
    units = [u for u in snap["units"] if u != session]
    if units:
        bad |= fleet.run(["systemctl", "--user", "disable", "--now", *units], False)
    if snap["main_stand"]:  # after its timer is off, so the updater does not start it again
        code = fleet.sh(["systemctl", "--user", "kill", f"{p.sock}-stand.service"])[0]
        print(f"  {'✓' if code == 0 else '✗'} main stand")
        bad |= code != 0
    if snap["cron"]:
        text = read_crontab()
        ours = set(snap["cron"])
        ok = text is not None and write_crontab("".join(
            (cron_mark(p) + ln if ln in ours else ln) + "\n" for ln in text.splitlines()))
        print(f"  {'✓' if ok else '✗'} cron: {len(ours)} line(s) commented out with {cron_mark(p).strip()!r}")
        bad |= not ok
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

def provision_as_server(p: fleet.Project, source: list[str] | None) -> int:
    """Provision with the plugin the server runs (its link), not with this copy: the skill runs from the session's
    plugin, which may be the older release a project is pinned to, and provision would move the whole server's link
    and units to it."""
    server = fleet.PLUGIN_LINK / "scripts/fleet.py"
    if fleet.PLUGIN_LINK.exists() and fleet.PLUGIN_LINK.resolve() != fleet.PLUGIN and server.is_file():
        print(f"provision with the server's plugin ({fleet.PLUGIN_LINK.resolve()})")
        return subprocess.call([sys.executable, str(server), *(source or []), "provision", "--project", p.name])
    return fleet.provision([p], dry=False, source=source)


def resume(p: fleet.Project, apply: bool, source: list[str] | None = None) -> int:
    snap = fleet.paused(p)
    if not snap:
        print(f"{p.name} is not paused")
        return 0
    print(f"{p.name} — paused since {snap.get('paused_at')}; coming back:")
    for u in snap.get("units") or []:
        print(f"  - {u}")
    archived = snap.get("archive") or {}
    if archived.get("db_dropped"):
        print(f"  - the database, from {archived.get('db_dump')}")
    if (p.path / SCRIPT).is_file():
        print(f"  - {SCRIPT} start")
    if snap.get("main_stand"):
        print("  - the main stand")
    if snap.get("cron"):
        print(f"  - {len(snap['cron'])} cron line(s)")
    for r in snap.get("routines") or []:
        print(f"  - cloud routine {r} (enable it again through the trigger API)")
    print("  Preview and temp stands are not started again: they are on request.")
    if not apply:
        print(f"\nDry run: nothing started. Apply after the owner's yes: fleet.py resume --project {p.slug} --apply")
        return 0
    mark = mark_path(p)
    mark.rename(mark.with_suffix(".resumed"))  # provision reads the mark: it must be gone first; kept for the record
    if snap.get("main_stand"):
        # before provision: it enables the stand timer, whose first run would find the old "ok" state for the
        # commit the checkout is on and leave the stand down. A state that is not "ok" makes the updater run
        # stand-update.sh on that commit.
        state = fleet.stand_state_file(p)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"ok": False, "sha": "", "text": "resumed: the main stand starts"}))
    bad = provision_as_server(p, source)
    s = p.path / SCRIPT
    if archived.get("db_dropped") and s.is_file():
        code, out = run_script(p, "restore", str(archived.get("db_dump")), timeout=1800)
        print(f"{'✓' if code == 0 else '✗'} database restored from {archived.get('db_dump')}"
              + ("" if code == 0 else f": {SCRIPT} restore exited {code}: {fleet.last(out)} — the dump is kept"))
        bad |= code != 0
    if s.is_file():
        code, out = run_script(p, "start", timeout=600)
        print(f"{'✓' if code == 0 else '✗'} {SCRIPT} start{'' if code == 0 else f' exited {code}: ' + fleet.last(out)}")
        bad |= code != 0
    if snap.get("main_stand"):
        code = fleet.sh(["systemctl", "--user", "start", "--no-block", f"{p.sock}-stand.service"])[0]
        print(f"{'✓' if code == 0 else '✗'} main stand starting (journalctl --user -u {p.sock}-stand)")
        bad |= code != 0
    text = read_crontab()
    marker = cron_mark(p)
    if text and marker in text:
        ok = write_crontab("".join((ln[len(marker):] if ln.startswith(marker) else ln) + "\n"
                                   for ln in text.splitlines()))
        print(f"{'✓' if ok else '✗'} cron lines back")
        bad |= not ok
    missing = [u for u in snap.get("units") or [] if not unit_on(u)]
    for u in missing:
        print(f"✗ {u} did not come back: systemctl --user status {u}")
    monitor = fleet.check_monitor(p, time.time()) if p.monitor.is_file() else None
    if monitor:
        print(f"{'✓' if monitor[0] else '✗'} production monitor: {monitor[1]}")
    if snap.get("routines"):
        print("Enable again through the trigger API: " + ", ".join(snap["routines"]))
    print(f"\n{p.name}: development resumed." if not (bad or missing) else f"\n{p.name}: resumed with problems above.")
    return 1 if bad or missing else 0


# ---------- archive ----------

def du_mb(path: Path) -> int:
    code, out = fleet.sh(["du", "-sm", str(path)], timeout=600)
    try:
        return int(out.split()[0]) if code == 0 else 0
    except (IndexError, ValueError):
        return 0


def archive(p: fleet.Project, apply: bool, db: str | None = None) -> int:
    """Free disk on a paused project. Nothing unmerged is removed; the database is dropped only after a dump that
    exists and is not empty."""
    snap = fleet.paused(p)
    if not snap:
        print(f"{p.name} is not paused: pause it first (/dark-factory:pause)")
        return 2
    lines = script_lines(p)
    dbs = (lines or {}).get("db", [])
    print(f"{p.name} — archive (paused since {snap.get('paused_at')})\n")
    print("Merged worktrees and branches (gc):")
    fleet.gc([p], apply=False)
    left = fleet.leftovers(p, time.time())
    if left:
        print("Not removed, listed only (unmerged or with changes):")
        print("\n".join(f"  - {x}" for x in left))
    if lines is not None:
        print(f"{SCRIPT} archive: the project's images and caches")
    for name in dbs:
        print(f"Database {name}: --db dump (dumped to {ARCHIVE_DIR / p.slug}, checked, then dropped) or --db keep")
    if lines is None:
        print(f"no {SCRIPT}: containers, images and the database are not touched")
    if not apply:
        print(f"\nDry run: nothing removed. Apply after the owner's yes: fleet.py archive --project {p.slug} --apply"
              + (" --db dump|keep" if dbs else ""))
        return 0
    if dbs and db not in ("dump", "keep"):
        print("\nThe project has a database: say --db dump or --db keep (the skill asks the owner)")
        return 2
    before, bad = du_mb(p.path), 0
    print("\nArchiving:")
    bad |= fleet.gc([p], apply=True)
    rec: dict = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "db_dropped": False}
    if lines is not None:
        code, out = run_script(p, "archive", timeout=1800)
        print(f"  {'✓' if code == 0 else '✗'} {SCRIPT} archive"
              + ("" if code == 0 else f" exited {code}: {fleet.last(out)}"))
        bad |= code != 0
        if db == "dump" and dbs:
            dump = ARCHIVE_DIR / p.slug / f"db-{time.strftime('%Y%m%d-%H%M%S')}.sql.gz"
            dump.parent.mkdir(parents=True, exist_ok=True)
            code, out = run_script(p, "dump", str(dump), timeout=1800)
            size = dump.stat().st_size if dump.is_file() else 0
            if code or not size:
                print(f"  ✗ database dump failed ({fleet.last(out) or 'empty file'}): the database is NOT dropped")
                bad = 1
            else:
                rec["db_dump"] = str(dump)
                code, out = run_script(p, "drop", timeout=600)
                rec["db_dropped"] = code == 0
                print(f"  ✓ database dumped to {dump} ({size // 1024} KB)")
                print("  ✓ database dropped" if code == 0 else f"  ✗ drop exited {code}: {fleet.last(out)}")
                bad |= code != 0
    rec["freed_mb"] = max(before - du_mb(p.path), 0)
    print(f"  freed in the checkout: {rec['freed_mb']} MB (images and volumes are outside it)")
    snap["archive"] = rec
    write_mark(p, snap)
    return 1 if bad else 0
