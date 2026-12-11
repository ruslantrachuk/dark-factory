# Tasks: development paused, development resumed

Spec: `proposal.md` and `design.md` in this directory. Each phase is its own PR.

- [x] **1. Pause and resume of sessions and stands** (path full, build mode session).
  - `fleet.py pause --project X [--apply]` and `fleet.py resume --project X [--apply]`;
  - the snapshot and the paused mark;
  - the mark read by provision, status, the watch, the janitor and the feed;
  - `stand.py` refuses to start a stand of a paused project;
  - the project's optional `scripts/pause.sh inventory|stop|start`;
  - skills `pause` and `resume` (the routines through the trigger API, the yes before apply);
  - the docs and the README skill list.

  Tests:
  - the dry run changes nothing;
  - apply writes the snapshot before stopping, and stops the session last;
  - the desk is kept;
  - provision skips a paused project's development units;
  - the watch sends no "down" notice for it;
  - the janitor opens no session in it;
  - resume provisions and clears the mark;
  - a reused pid is not stopped;
  - with no `pause.sh` the tool reports what it did not touch.
- [x] **2. Archive** (phase 2): `fleet.py archive --project X [--apply] [--db dump|keep]`, `pause.sh archive|restore`,
  freed space shown, the database dumped and checked before the drop and restored by resume, and the base
  template's `pause.sh` skeleton.

  Tests:
  - unmerged and unpushed branches are never removed;
  - the drop happens only after a non-empty dump;
  - resume restores the dump.
- [x] **2b. Cron and the production watchdog** (found on a live project):
  - the project's dev cron lines are paused by commenting them with a dated marker and restored by resume;
    production cron lines (the monitor's watchdog) stay;
  - resume checks that the production watchdog writes again (a fresh log line), not only that its cron line exists;
  - the prod-monitor module's `status` does not count a commented-out cron line as installed.
- [x] **3. Pilot in one project**: two full pause → archive (`--db keep`) → resume cycles; database drop and restore covered by tests only.
