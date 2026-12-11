---
name: resume
description: Resume a paused project's development on this server — bring back its sessions, remote control, stand updater and the project's own dev processes from the pause snapshot, enable its cloud routines again, and say what did not come back. Use on "resume development", "development resumed", "bring the project back", "unpause", "разработка возобновлена".
---

# Skill `resume` — development resumed

> Factory operations. The mechanics are the plugin's `scripts/fleet.py resume` (pause.py); the counterpart of
> `/dark-factory:pause`.

## Steps

1. **Which project:** the one named, or the current checkout's directory name.
2. **The dry run:** `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fleet.py" resume --project <slug>`. It prints what was
   paused and when, and what comes back: the units, `scripts/pause.sh start`, and the cloud routines to enable
   again. A project that is not paused says so; stop there.
3. **Ask the owner yes or no**, in one message with that list.
4. **After the yes:**
   - Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fleet.py" resume --project <slug> --apply`. It removes the mark first,
     provisions the project's units from the current plugin, restores the database if the archive dropped it, runs
     `pause.sh start`, starts the main stand, uncomments the project's cron lines and checks the production monitor.
   - Enable each routine it names with RemoteTrigger (`update`, `enabled: true`).
5. **Report** the output, then one line per `✗` with its next step (`systemctl --user status <unit>`,
   `journalctl --user -u <unit>`, the script's log). The main stand catches up with main on the updater's next
   minute. Preview and temp stands are on request: they are not started.

## From where

The development session is kept on pause by default, so resume runs from it in claude.ai. If it was stopped too, run
resume from another session on the server (the factory session, another project's development session) or from a
shell with the same command.
