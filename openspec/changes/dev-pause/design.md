# Design: development paused, development resumed

## State

A project is **active** (no mark) or **paused**. The mark is `~/.local/state/dark-factory/paused/<slug>.json`, next
to the other per-user state of the fleet and outside every checkout. It is the server's fact, not the project's:
it does not go into git. The file is the snapshot:

```json
{"slug": "shop", "paused_at": "2026-12-11T12:00:00Z", "by": "Shop server",
 "units": ["df-shop-session.service", "df-shop-rc.service", "df-shop-stand.timer"],
 "stands": [{"kind": "preview", "branch": "feat/x"}, {"kind": "temp", "worktree": "…"}],
 "processes": [{"pid": 123, "agent": "claude", "cwd": "…"}],
 "routines": ["trig_…"],
 "script": {"stop": 0},
 "archive": {"db_dump": "~/.local/share/dark-factory/archive/shop/db-2026-12-11.sql.gz", "freed_mb": 4200}}
```

`units` lists the development units that were enabled, so `resume` knows the project had them. `routines` holds
the ids of the recurring cloud routines that were disabled; only those are enabled again.

## Transitions

```
active ──pause (dry run)──▶ active, report shown
active ──pause --apply──▶ paused
        1. snapshot written (before anything stops, so a crash leaves a resumable mark)
        2. stand.py stop preview, stop temp of each worktree of the project
        3. scripts/pause.sh stop (if present)
        4. systemctl --user disable --now: stand timer, stand service, rc, then the jobs tmux server
        5. other agent processes in the project's checkouts: SIGTERM by pid (recorded with their start time)
        6. the session unit last, only with --stop-session (kept by default: snapshot "session_kept": true);
           from inside it: `systemctl --user stop --no-block`
paused ──archive --apply──▶ paused (snapshot.archive filled)
paused ──resume --apply──▶ active
        1. fleet.py provision --project (units come back from the current plugin, not from the snapshot)
        2. scripts/pause.sh start; restore the database if a dump is recorded
        3. the stand updater runs once (fleet.py stand) so the main stand is on main
        4. the routines enabled again (by the skill, through the trigger API)
        5. the mark removed; the report lists what did not come back
```

Preview and temp stands are not restarted: they are on request.

## Where the paused mark is read

| Reader | Behaviour when paused |
|---|---|
| `fleet.py provision` | skips the rc and stand units of the project, and the session unit unless kept; they stay on disk, disabled; desk units stay |
| `fleet.py status` / `--notify` | one line "paused since …"; the session checked only when kept; no rc/stand checks, so no "down" notice |
| `fleet.py janitor` | gc and leftovers hand-off skipped (no session to take them); queue review skipped; vulnerability check runs, with no fix session (as VULN_FIX=off) |
| `fleet_feed.py` | `projects[].paused: {since, by}` (additive) |
| `stand.py start` | refused for that project with a hint to resume, exit 4 |

## Cloud

- **Routines:** the feed already saves the account's recurring routines (`fleet.py routines`). A routine is the
  project's when its source repository is the project's `origin`. The skill disables them and enables them again
  through the trigger API (RemoteTrigger), because `fleet.py` has no claude.ai credentials. Their ids are recorded
  with `fleet.py pause --note-routines <id,…>`.
- **Cloud sessions:** they cannot be listed or stopped from the server, so the skill tells the owner to close any
  open in claude.ai.

## Why not "unprovision"

`unprovision` removes the desk units, which serve production, and leaves no record to come back from. Pause is a
subset of it with a record and a mark that the other commands respect.

## Archive (phase 2)

- `gc --apply` for the merged items; `leftovers()` listed, never removed.
- `scripts/pause.sh archive` with `ARCHIVE_DIR=~/.local/share/dark-factory/archive/<slug>` and `PAUSE_DB=dump|keep`.
  The project dumps and drops its dev database there, removes its images and volumes, and prints the freed MB.
  The tool checks that the dump file exists and is not empty before it records the drop as done.
- `du` before and after gives the freed space.
- `resume` runs `scripts/pause.sh restore` with the same variables when the snapshot records a dump.

## Risks

- **The pause runs from the session it stops.** The session unit stops last and without blocking, after the
  snapshot is written and the report is printed.
- **A pid is reused.** Processes are recorded with their start time and stopped only when it still matches, the
  same rule as `stand.py`.
- **Provision run by an older plugin** that does not know the mark would bring the units back. Accepted: upgrade
  moves the whole server to one plugin.
