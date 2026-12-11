#!/usr/bin/env python3
"""Tests for pause.py and the paused mark in fleet.py, stand.py, vulns.py: python3 tests/test_pause.py"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "dark-factory" / "scripts"))
import fleet  # noqa: E402
import pause  # noqa: E402
import stand  # noqa: E402


def fake_proc(root: Path, pid: int, comm: str, cwd: Path, start: str = "777", cgroup: str = "0::/user.slice\n",
              env: dict | None = None):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "comm").write_text(comm + "\n")
    (d / "cwd").symlink_to(cwd)
    (d / "stat").write_text(f"{pid} ({comm}) S " + " ".join(["0"] * 18) + f" {start} 0\n")
    (d / "cgroup").write_text(cgroup)
    (d / "environ").write_bytes(b"".join(f"{k}={v}\0".encode() for k, v in (env or {"PATH": "/bin"}).items()))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.shop = self.root / "shop"
        (self.shop / "scripts").mkdir(parents=True)
        self.p = fleet.Project("Shop", self.shop, "shop")
        self.units = self.root / "units"
        self.units.mkdir()
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.calls = []  # every systemctl/tmux/bash call, none real
        self.active = set()  # units that answer is-enabled/is-active
        self.static = set()  # units is-enabled calls "static" (exit 0): a service its timer starts
        self.jobs = False
        self.crontab = ""  # the user's crontab as `crontab -l` prints it
        self.stand_group = ""  # ControlGroup of df-shop-stand.service
        for patch in (mock.patch.object(pause, "read_crontab", lambda: self.crontab),
                      mock.patch.object(pause, "write_crontab", self.set_crontab),
                      mock.patch.object(pause, "CGROUP", self.root / "cg"),
                      mock.patch.object(pause, "ARCHIVE_DIR", self.root / "archive"),
                      mock.patch.object(fleet, "FLEET_STATE", self.root / "state/fleet-watch.json"),
                      mock.patch.object(fleet, "PLUGIN_LINK", self.root / "no-link"),  # never the server's
                      mock.patch.object(fleet, "UNIT_DIR", self.units),
                      mock.patch.object(fleet, "PAUSED_DIR", self.root / "paused"),
                      mock.patch.object(stand, "STATE", self.root / "stands"),
                      mock.patch.object(stand, "PAUSED", self.root / "paused"),
                      mock.patch.object(pause, "PROC", self.proc),
                      mock.patch.object(pause, "own_cgroup", self.cgroup),
                      mock.patch.object(fleet, "sh", self.fake_sh),
                      mock.patch.object(fleet, "run", self.fake_run)):
            patch.start()
            self.addCleanup(patch.stop)
        self.own = "0::/user.slice/somewhere-else\n"

    def tearDown(self):
        self.tmp.cleanup()

    def set_crontab(self, text):
        self.crontab = text
        return True

    def stand_procs(self, *pids):
        """The main stand's processes, left in df-shop-stand.service's cgroup by its last run."""
        self.stand_group = "/user.slice/app.slice/df-shop-stand.service"
        d = self.root / "cg" / self.stand_group.lstrip("/")
        d.mkdir(parents=True, exist_ok=True)
        (d / "cgroup.procs").write_text("".join(f"{p}\n" for p in pids))

    def script(self, body):
        s = self.shop / "scripts/pause.sh"
        s.write_text("#!/bin/bash\n" + body)

    def cgroup(self, pid="self"):
        """This process's cgroup is the test's; another pid's is read from the fake /proc."""
        return self.own if pid == "self" else (self.proc / str(pid) / "cgroup").read_text()

    def fake_sh(self, cmd, cwd=None, timeout=20):
        self.calls.append(cmd)
        if cmd[:2] == ["systemctl", "--user"] and cmd[2] == "is-enabled":
            if cmd[3] in self.static:
                return 0, "static"
            return (0, "enabled") if cmd[3] in self.active else (1, "disabled")
        if cmd[:2] == ["systemctl", "--user"] and cmd[2] == "is-active":
            return (0, "active") if cmd[3] in self.active else (3, "inactive")
        if cmd[:3] == ["systemctl", "--user", "show"]:
            return 0, self.stand_group if cmd[-1] == "df-shop-stand.service" else ""
        if cmd[0] == "tmux" and "has-session" in cmd:
            return (0, "") if self.jobs else (1, "")
        if cmd[0] == "bash":
            import subprocess
            r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr
        return 0, ""

    def fake_run(self, cmd, dry):
        self.calls.append(cmd)
        return 0

    def unit(self, *suffixes, active=True):
        for s in suffixes:
            name = f"df-shop{s}"
            (self.units / name).write_text("[Unit]\n")
            if active:
                self.active.add(name)

    def run_pause(self, apply=False, routines=None, stop_session=False):
        with redirect_stdout(io.StringIO()) as out:
            code = pause.pause(self.p, apply, routines, stop_session)
        return code, out.getvalue()

    def systemctl(self):
        return [c for c in self.calls if c[:2] == ["systemctl", "--user"] and c[2] not in ("is-enabled", "is-active", "show")]


class InventoryTest(Base):
    def test_dry_run_shows_groups_and_changes_nothing(self):
        self.unit("-session.service", "-rc.service", "-stand.timer", "-desk.service", "-desk-watch.timer")
        code, out = self.run_pause()
        self.assertEqual(code, 0)
        stop, keep = out.split("Will stop:")[1].split("Kept:")
        self.assertIn("df-shop-session.service", keep)  # kept by default: resume from it
        self.assertIn("df-shop-stand.timer", stop)
        self.assertIn("df-shop-desk.service", keep)
        self.assertNotIn("desk", stop)
        self.assertIn("Cannot stop from here", out)
        self.assertIn("Dry run", out)
        self.assertEqual(self.systemctl(), [])
        self.assertFalse((self.root / "paused").exists())

    def test_a_static_service_its_timer_starts_is_not_running(self):
        self.unit("-stand.service", active=False)
        self.static.add("df-shop-stand.service")
        _, out = self.run_pause()
        self.assertIn("(nothing runs for development)", out)

    def test_without_pause_script_says_what_is_untouched(self):
        _, out = self.run_pause()
        self.assertIn("no scripts/pause.sh", out)

    def test_pause_script_lines_split_dev_and_prod(self):
        (self.shop / "scripts/pause.sh").write_text(
            'case "$1" in inventory) echo "dev main stand (docker compose dev)"; echo "prod api (prod deploy)";; esac\n')
        _, out = self.run_pause()
        stop, keep = out.split("Will stop:")[1].split("Kept:")
        self.assertIn("main stand (docker compose dev)", stop)
        self.assertIn("api (prod deploy)", keep)
        self.assertNotIn("no scripts/pause.sh", out)

    def test_monitor_is_kept(self):
        (self.shop / "scripts/ops/prod_monitor").mkdir(parents=True)
        (self.shop / "scripts/ops/prod_monitor/prod-monitor.sh").write_text("")
        _, out = self.run_pause()
        self.assertIn("production monitor", out.split("Kept:")[1])

    def test_agent_processes_in_the_checkout_outside_the_units(self):
        wt = self.shop / ".claude/worktrees/x"
        wt.mkdir(parents=True)
        fake_proc(self.proc, 101, "claude", wt)
        fake_proc(self.proc, 102, "codex", self.shop)
        fake_proc(self.proc, 103, "claude", self.root)  # another directory
        fake_proc(self.proc, 104, "claude", self.shop, cgroup="0::/user.slice/df-shop-session.service\n")
        fake_proc(self.proc, 105, "bash", self.shop)
        # tmux put each pane in a scope of its own: the cgroup says nothing, the TMUX socket and DF_ROLE do
        scope = "0::/user.slice/app.slice/tmux-spawn-1.scope\n"
        fake_proc(self.proc, 106, "claude", wt, cgroup=scope, env={"TMUX": "/tmp/tmux-1000/df-shop,9,0"})
        fake_proc(self.proc, 107, "claude", self.shop, cgroup=scope, env={"TMUX": "/tmp/tmux-1000/df-shop.rc,9,0"})
        fake_proc(self.proc, 108, "claude", self.shop, cgroup=scope,
                  env={"TMUX": "/tmp/tmux-1000/default,9,0", "DF_ROLE": "on-call"})  # the On-call, a shared server
        fake_proc(self.proc, 109, "claude", self.shop, cgroup=scope, env={"TMUX": "/tmp/tmux-1000/default,9,0"})
        found = sorted(pr["pid"] for pr in pause.agent_processes(self.p))
        self.assertEqual(found, [101, 102, 109])


class ApplyTest(Base):
    def test_apply_writes_the_snapshot_and_stops_the_session_last(self):
        self.unit("-session.service", "-rc.service", "-stand.timer", "-stand.service", "-desk.service")
        seen = []
        real = pause.write_mark
        with mock.patch.object(pause, "write_mark", lambda p, s: (seen.append(len(self.systemctl())), real(p, s))):
            code, out = self.run_pause(apply=True, routines=["trig_1"], stop_session=True)
        self.assertEqual(code, 0)
        self.assertEqual(seen[0], 0)  # the mark is written before anything stops
        snap = fleet.paused(self.p)
        self.assertEqual(snap["routines"], ["trig_1"])
        self.assertIn("df-shop-session.service", snap["units"])
        stops = self.systemctl()
        self.assertEqual(stops[-1], ["systemctl", "--user", "disable", "--now", "df-shop-session.service"])
        self.assertNotIn("df-shop-session.service", stops[0])
        self.assertTrue(all("df-shop-desk.service" not in c for c in stops))
        self.assertIn("is paused", out)

    def test_from_inside_the_session_it_stops_without_blocking(self):
        self.unit("-session.service")
        self.own = "0::/user.slice/user@1000.service/app.slice/df-shop-session.service\n"
        self.run_pause(apply=True, stop_session=True)
        self.assertEqual(self.systemctl()[-2:], [["systemctl", "--user", "disable", "df-shop-session.service"],
                                                 ["systemctl", "--user", "stop", "--no-block",
                                                  "df-shop-session.service"]])

    def test_stands_of_the_project_are_dropped_others_kept(self):
        for name, project in (("1.json", self.shop), ("2.json", self.root / "other")):
            (self.root / "stands/temp").mkdir(parents=True, exist_ok=True)
            (self.root / "stands/temp" / name).write_text(json.dumps(
                {"pid": 1, "start": "s", "project": str(project), "branch": "b", "worktree": str(project)}))
        with mock.patch.object(stand, "alive", lambda rec: True), mock.patch.object(stand, "kill", lambda rec: None):
            self.run_pause(apply=True)
        self.assertFalse((self.root / "stands/temp/1.json").exists())
        self.assertTrue((self.root / "stands/temp/2.json").exists())

    def test_a_reused_pid_is_not_stopped(self):
        fake_proc(self.proc, 201, "claude", self.shop, start="10")
        killed = []
        pr = pause.agent_processes(self.p)[0]
        with mock.patch.object(pause.os, "kill", lambda pid, sig: killed.append(pid)):
            (self.proc / "201/stat").write_text("201 (claude) S " + " ".join(["0"] * 18) + " 99 0\n")  # new process
            self.assertFalse(pause.stop_process(pr))
            (self.proc / "201/stat").write_text("201 (claude) S " + " ".join(["0"] * 18) + " 10 0\n")
            self.assertTrue(pause.stop_process(pr))
        self.assertEqual(killed, [201])

    def test_pause_script_stop_runs_and_its_failure_fails_the_run(self):
        (self.shop / "scripts/pause.sh").write_text('[ "$1" = stop ] && exit 3; exit 0\n')
        code, out = self.run_pause(apply=True)
        self.assertEqual(code, 1)
        self.assertIn("pause.sh stop exited 3", out)
        self.assertEqual(fleet.paused(self.p)["script"], {"stop": 3})

    def test_the_session_is_kept_by_default(self):
        self.unit("-session.service", "-rc.service")
        code, out = self.run_pause(apply=True)
        self.assertEqual(code, 0)
        self.assertIn("df-shop-session.service (the development session", out.split("Kept:")[1])
        self.assertTrue(all("df-shop-session.service" not in c for c in self.systemctl()))
        self.assertIn(["systemctl", "--user", "disable", "--now", "df-shop-rc.service"], self.systemctl())
        self.assertTrue(fleet.paused(self.p)["session_kept"])

    def test_second_pause_is_a_no_op(self):
        self.run_pause(apply=True)
        code, out = self.run_pause(apply=True)
        self.assertEqual(code, 0)
        self.assertIn("already paused", out)


class MarkReadersTest(Base):
    def pause_now(self):
        pause.write_mark(self.p, {"slug": "shop", "paused_at": "2026-12-11T12:00:00Z", "units": []})

    def test_units_for_a_paused_project_keep_only_the_desk(self):
        (self.shop / "scripts/feedback-desk.sh").write_text("")
        (self.shop / "scripts/stand-update.sh").write_text("")
        self.pause_now()
        units = fleet.units_for(self.p, "/bin/claude", "/bin/tmux")
        self.assertEqual(sorted(units), ["df-shop-desk-watch.service", "df-shop-desk-watch.timer",
                                         "df-shop-desk.service"])

    def test_a_kept_session_is_still_provisioned(self):
        pause.write_mark(self.p, {"slug": "shop", "paused_at": "t", "units": [], "session_kept": True})
        units = fleet.units_for(self.p, "/bin/claude", "/bin/tmux")
        self.assertEqual(sorted(units), ["df-shop-session.service"])

    def test_status_shows_paused_and_no_session_check(self):
        self.pause_now()
        with mock.patch.object(fleet, "check_session", side_effect=AssertionError("checked")), \
                mock.patch.object(fleet, "check_quota", return_value=None), \
                mock.patch.object(fleet, "check_plugin", return_value=None), \
                mock.patch.object(fleet, "check_vulns", return_value=None), \
                mock.patch.object(fleet, "check_units", return_value=None), \
                mock.patch.object(fleet, "check_feed", return_value=None), \
                mock.patch.object(fleet, "check_codex", return_value=None), \
                mock.patch.object(fleet, "check_codex_quota", return_value=None), \
                mock.patch.object(fleet, "check_broker", return_value=None), \
                redirect_stdout(io.StringIO()) as out:
            code = fleet.status([self.p])
        self.assertEqual(code, 0)
        self.assertIn("development — paused since 2026-12-11T12:00:00Z", out.getvalue())

    def test_janitor_opens_no_session_and_tells_vulnerabilities_only(self):
        (self.shop / ".beads").mkdir()
        (self.shop / ".beads/metadata.json").write_text("{}")
        (self.shop / "uv.lock").write_text("")
        self.pause_now()
        calls = []
        with mock.patch.object(fleet, "gc", return_value=0), mock.patch.object(fleet, "hand_off"), \
                mock.patch.object(fleet.subprocess, "call", lambda cmd, cwd: calls.append(cmd) or 0), \
                redirect_stdout(io.StringIO()):
            fleet.janitor([self.p])
        self.assertEqual([Path(c[1]).name for c in calls], ["vulns.py"])
        self.assertIn("--tell-only", calls[0])

    def test_hand_off_skips_a_paused_project(self):
        self.pause_now()
        with mock.patch.object(fleet, "JANITOR_STATE", self.root / "janitor.json"), \
                mock.patch.object(fleet, "leftovers", side_effect=AssertionError("read")), \
                mock.patch.object(fleet, "deliver", side_effect=AssertionError("delivered")):
            fleet.hand_off([self.p], 0)

    def test_stand_refuses_a_paused_project(self):
        self.pause_now()
        with self.assertRaises(stand.Stop) as cm:
            stand.refuse_paused(self.shop)
        self.assertEqual(cm.exception.code, stand.REFUSED)
        stand.refuse_paused(self.root / "other")  # not paused: no refusal


class ResumeTest(Base):
    def test_resume_provisions_runs_start_and_clears_the_mark(self):
        (self.shop / "scripts/pause.sh").write_text('[ "$1" = start ] && echo started; exit 0\n')
        pause.write_mark(self.p, {"slug": "shop", "paused_at": "t", "units": ["df-shop-session.service"],
                                  "routines": ["trig_1"]})
        provisioned = []

        def fake_provision(projects, dry, source=None):
            provisioned.append(fleet.paused(projects[0]))  # the mark must be gone by then
            self.unit("-session.service")
            return 0
        with mock.patch.object(fleet, "provision", fake_provision), redirect_stdout(io.StringIO()) as out:
            code = pause.resume(self.p, apply=True)
        self.assertEqual(code, 0)
        self.assertEqual(provisioned, [None])
        self.assertIsNone(fleet.paused(self.p))
        self.assertTrue((self.root / "paused/shop.resumed").exists())
        self.assertIn("trig_1", out.getvalue())
        self.assertIn("development resumed", out.getvalue())

    def test_resume_names_what_did_not_come_back(self):
        pause.write_mark(self.p, {"slug": "shop", "paused_at": "t", "units": ["df-shop-rc.service"]})
        with mock.patch.object(fleet, "provision", return_value=0), redirect_stdout(io.StringIO()) as out:
            code = pause.resume(self.p, apply=True)
        self.assertEqual(code, 1)
        self.assertIn("df-shop-rc.service did not come back", out.getvalue())

    def test_resume_dry_run_keeps_the_mark(self):
        pause.write_mark(self.p, {"slug": "shop", "paused_at": "t", "units": []})
        with redirect_stdout(io.StringIO()):
            pause.resume(self.p, apply=False)
        self.assertIsNotNone(fleet.paused(self.p))

    def test_resume_of_an_active_project(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pause.resume(self.p, apply=True), 0)
        self.assertIn("not paused", out.getvalue())


class CliTest(unittest.TestCase):
    def test_pause_needs_one_project(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "projects"
            f.write_text(f"{d}/a\n{d}/b\n")
            (Path(d) / "a").mkdir()
            (Path(d) / "b").mkdir()
            err = io.StringIO()
            with mock.patch("sys.stderr", err):
                self.assertEqual(fleet.main(["pause", "--projects", str(f)]), 2)
            self.assertIn("--project", err.getvalue())



class ResumeProvisionTest(Base):
    def test_resume_provisions_with_the_servers_plugin_not_its_own(self):
        server = self.root / "server-plugin"
        (server / "scripts").mkdir(parents=True)
        (server / "scripts/fleet.py").write_text("")
        link = self.root / "link"
        link.symlink_to(server)
        self.run_pause(apply=True)
        calls = []
        with mock.patch.object(fleet, "PLUGIN_LINK", link), \
                mock.patch.object(pause.subprocess, "call", lambda cmd: calls.append(cmd) or 0), \
                mock.patch.object(fleet, "provision", lambda *a, **k: self.fail("own provision would move the link")), \
                redirect_stdout(io.StringIO()):
            pause.resume(self.p, True, ["--projects", "/p"])
        self.assertEqual(calls[0][1:], [str(link / "scripts/fleet.py"), "--projects", "/p", "provision",
                                        "--project", "Shop"])


class MainStandAndCronTest(Base):
    CRON = ("0 3 * * * backup\n"
            "7 9 * * * cd {shop} && run-report\n"
            "* * * * * watchdog # prod-monitor /pm\n"
            "5 * * * * {shop}2/other\n")

    def test_the_main_stand_stops_after_its_timer_and_starts_on_resume(self):
        self.unit("-stand.timer")
        (self.units / "df-shop-stand.service").write_text("[Unit]\n")
        self.stand_procs(301, 302)
        _, out = self.run_pause()
        self.assertIn("main stand (2 processes of df-shop-stand.service)", out)
        self.run_pause(apply=True)
        sc = self.systemctl()
        disable = sc.index(["systemctl", "--user", "disable", "--now", "df-shop-stand.timer"])
        self.assertLess(disable, sc.index(["systemctl", "--user", "kill", "df-shop-stand.service"]))
        self.assertTrue(fleet.paused(self.p)["main_stand"])
        fleet.stand_state_file(self.p).parent.mkdir(parents=True, exist_ok=True)
        fleet.stand_state_file(self.p).write_text(json.dumps({"ok": True, "sha": "abc"}))  # before the pause
        seen = []

        def provision(*a, **k):  # what the stand timer provision enables would read on its first run
            seen.append(json.loads(fleet.stand_state_file(self.p).read_text()))
            return 0

        with redirect_stdout(io.StringIO()), mock.patch.object(fleet, "provision", provision):
            pause.resume(self.p, True)
        self.assertFalse(seen[0]["ok"])
        self.assertIn(["systemctl", "--user", "start", "--no-block", "df-shop-stand.service"], self.systemctl())
        state = json.loads(fleet.stand_state_file(self.p).read_text())
        self.assertFalse(state["ok"])  # so the updater runs stand-update.sh on the commit it is already on

    def test_the_project_cron_lines_are_commented_out_and_come_back(self):
        self.crontab = self.CRON.format(shop=self.shop)
        _, out = self.run_pause()
        self.assertIn("cron: 7 9 * * * cd", out)
        self.assertNotIn("backup", out)
        self.assertNotIn("watchdog", out.split("Kept:")[0])  # the production monitor's line stays
        self.assertNotIn("other", out)  # another checkout whose path starts the same
        self.run_pause(apply=True)
        self.assertIn(f"#df-paused shop 7 9 * * * cd {self.shop} && run-report", self.crontab)
        self.assertIn("\n* * * * * watchdog # prod-monitor /pm\n", self.crontab)
        self.assertIn("0 3 * * * backup", self.crontab)
        with redirect_stdout(io.StringIO()), mock.patch.object(fleet, "provision", lambda *a, **k: 0):
            pause.resume(self.p, True)
        self.assertEqual(self.crontab, self.CRON.format(shop=self.shop))

    def test_a_crontab_that_cannot_be_read_is_not_overwritten(self):
        self.crontab = self.CRON.format(shop=self.shop)
        self.run_pause()
        written = []
        with mock.patch.object(pause, "write_crontab", lambda t: written.append(t) or True):
            inv = pause.inventory(self.p)
            with mock.patch.object(pause, "read_crontab", lambda: None), \
                    mock.patch.object(pause, "inventory", lambda *a: inv):
                code, out = self.run_pause(apply=True)
        self.assertEqual(written, [])
        self.assertEqual(code, 1)
        self.assertIn("✗ cron", out)


class ArchiveTest(Base):
    DB_SCRIPT = """case "$1" in
  inventory) echo "dev containers shop-db"; echo "db shop_dev" ;;
  archive) echo images gone ;;
  dump) {dump} ;;
  drop) touch "$ARCHIVE_DIR/dropped" ;;
  restore) cp "$2" "$ARCHIVE_DIR/restored-from" ;;
esac
"""

    def pause_it(self):
        self.run_pause(apply=True)

    def archive(self, apply=True, db=None):
        with redirect_stdout(io.StringIO()) as out, mock.patch.object(fleet, "gc", lambda ps, apply: 0), \
                mock.patch.object(fleet, "leftovers", lambda p, now: ["branch old: not merged"]):
            code = pause.archive(self.p, apply, db)
        return code, out.getvalue()

    def test_archive_needs_a_paused_project(self):
        code, out = self.archive()
        self.assertEqual(code, 2)
        self.assertIn("pause it first", out)

    def test_unmerged_branches_are_listed_and_the_database_must_be_decided(self):
        self.script(self.DB_SCRIPT.format(dump='echo data | gzip > "$2"'))
        self.pause_it()
        code, out = self.archive(apply=False)
        self.assertIn("branch old: not merged", out)
        self.assertIn("Database shop_dev", out)
        code, out = self.archive(apply=True, db=None)
        self.assertEqual(code, 2)  # no default for the database
        self.assertFalse((self.root / "archive/shop/dropped").exists())

    def test_the_database_is_dropped_only_after_a_non_empty_dump_and_resume_restores_it(self):
        self.script(self.DB_SCRIPT.format(dump='echo data | gzip > "$2"'))
        self.pause_it()
        code, out = self.archive(db="dump")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "archive/shop/dropped").exists())
        rec = fleet.paused(self.p)["archive"]
        self.assertTrue(rec["db_dropped"])
        with redirect_stdout(io.StringIO()) as out, mock.patch.object(fleet, "provision", lambda *a, **k: 0):
            pause.resume(self.p, True)
        self.assertIn("database restored", out.getvalue())
        self.assertTrue((self.root / "archive/shop/restored-from").exists())

    def test_an_empty_dump_leaves_the_database(self):
        self.script(self.DB_SCRIPT.format(dump=': > "$2"'))
        self.pause_it()
        code, out = self.archive(db="dump")
        self.assertEqual(code, 1)
        self.assertIn("NOT dropped", out)
        self.assertFalse((self.root / "archive/shop/dropped").exists())
        self.assertFalse(fleet.paused(self.p)["archive"]["db_dropped"])

    def test_keep_leaves_the_database(self):
        self.script(self.DB_SCRIPT.format(dump='echo data | gzip > "$2"'))
        self.pause_it()
        code, out = self.archive(db="keep")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.root / "archive/shop/dropped").exists())


if __name__ == "__main__":
    unittest.main()
