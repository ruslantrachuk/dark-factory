# Development paused, development resumed

## Why

A project's development stops for a while: the client pauses the contract, the owner switches to another project,
or the work waits for a decision. The project then keeps running everything that development needs:

- the development session and the owner's remote control, each spending quota on every wake;
- the dev stand and its updater, previews and agents' temporary stands, with their builds and databases;
- the nightly jobs, which open sessions in the project;
- docker images and volumes, merged branches and worktrees, build caches, all of them taking disk.

Today stopping all of this takes about ten commands across `fleet.py`, `stand.py`, systemd, docker and git. The owner
must also remember what was running so it can come back. Nobody does it, so idle projects keep eating quota and
disk. Doing it by hand also risks touching production: the On-call, the production monitor and the deployed
service must keep running while development sleeps.

## What changes

Two skills and the commands under them.

- **`/dark-factory:pause`** ("development paused"):
  1. **Shows** what runs for the project on this server and in the cloud, grouped as:
     - **will stop**:
       - the remote control (with the sessions open from it);
       - the dev stand's updater and the main stand;
       - the preview and temp stands;
       - other agent sessions in the project's checkouts (Claude, Codex, Antigravity), by pid;
       - the nightly jobs' sessions;
       - the project's recurring cloud routines;
     - **kept**:
       - the On-call and its watch;
       - the production monitor;
       - whatever the project's `scripts/pause.sh inventory` marks as production;
       - by default, the development session: idle it spends nothing, and it is where the owner says "resume" from
         claude.ai. `--stop-session` stops it too;
     - **cannot stop from here**: cloud sessions open on claude.ai. They are listed when known.
  2. **Waits** for the owner's yes. Nothing stops before it.
  3. **Stops** it and writes a snapshot of what was running to `~/.local/state/dark-factory/paused/<slug>.json`.
     From then on the project is **paused**:
     - `provision` writes no development units for it;
     - the watch does not report its session as down;
     - the janitor opens no sessions in it;
     - the status and the feed show "paused since <date>".
  4. **Archives** to save disk, as phase 2. Every class of item gets its own yes, and each yes is shown with the
     space it frees:
     - merged worktrees and branches (`gc`);
     - stale unmerged ones: listed only, never removed;
     - the project's docker images, containers and volumes;
     - build caches;
     - **the database**: dump it to the archive and drop it, or keep it. Always asked, never a default.
- **`/dark-factory:resume`** ("development resumed") brings back what the snapshot holds:
  - provision of the project's units;
  - the main stand through its updater;
  - the project's `scripts/pause.sh start`;
  - the routines enabled again;
  - the database restored from its dump, if one was taken.

  Then it clears the paused mark and shows what came back and what did not.
- **The project's seam: `scripts/pause.sh <step>`**, optional, like `stand.sh`. It holds what depends on the stack:
  - `inventory` prints what the project runs, one line per item, prefixed `dev` or `prod`;
  - `stop` and `start` act on its dev-only processes (the main stand, its containers);
  - `archive` and `restore` handle the docker images, volumes and the database dump, in phase 2.

  Without the script the tool does only the generic part and says what the script would add.
- **The commands:**
  - `fleet.py pause --project X`: shows; with `--apply` it stops and writes the snapshot. The skill shows the dry
    run first and applies after the yes.
  - `fleet.py resume --project X [--apply]`;
  - `fleet.py archive --project X [--apply] [--db dump|keep]`, in phase 2.

## Not in this change

- Stopping cloud sessions open on claude.ai, which have no API from here. They are listed when known; the owner
  closes them.
- Pausing production. That is a separate decision and stays manual.
- Pausing several projects in one call. The skill pauses one project; the owner may repeat it.
- Machines other than this server. The Mac's attended sessions are listed through the broker when it knows them,
  never stopped.

## Acceptance scenarios

- WHEN the owner runs `/dark-factory:pause` THEN the agent shows the three groups and stops nothing until the owner
  says yes.
- WHEN the project has an On-call and a production monitor THEN both are in "kept" and still run after
  the pause.
- WHEN the pause is applied THEN the remote control, stand updater, main stand (through `pause.sh stop`), preview and
  temp stands are stopped, the snapshot lists each of them, and `fleet.py status` shows the project as paused.
- WHEN the pause is applied without `--stop-session` THEN the development session keeps running and provision keeps
  writing its unit.
- WHEN the pause runs from the project's own development session with `--stop-session` THEN that session stops last,
  after the snapshot is written.
- WHEN `fleet.py provision` runs for a paused project THEN it writes no rc or stand units (nor the session unit when
  it was stopped), and keeps the desk units.
- WHEN the watch runs while a project is paused THEN it sends no "session down" notice for it.
- WHEN the janitor runs while a project is paused THEN it opens no queue-review or fix session in it, and still
  reports a critical vulnerability.
- WHEN `/dark-factory:resume` runs THEN everything in the snapshot that is gone is started again, the paused mark is
  cleared, and the agent lists anything that did not come back.
- WHEN the project has no `scripts/pause.sh` THEN pause and resume do the generic part and say the main stand and
  containers were not touched.
- WHEN archive runs THEN a branch with unpushed or unmerged commits is never removed, and the database is dropped
  only after its dump is written and its size checked.

## Decided with the owner

- The development session is kept by default. On a live project whose session was stopped too, it could not be
  brought back quickly from claude.ai. Stopping it is an option the skill asks about.
- Production is never touched: the deployed service, the production monitor and the On-call.
- The main stand (dev) is development: it stops.
- Nothing stops or is deleted without the owner's yes. The database is always asked.
- Cloud sessions on claude.ai are only listed.
