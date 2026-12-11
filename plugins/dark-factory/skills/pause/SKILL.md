---
name: pause
description: Pause a project's development on this server — show everything that runs for it (sessions, stands, units, agent processes, nightly jobs, cloud routines), keep production running, stop the rest after the owner's yes and leave a mark that /dark-factory:resume brings back from. Use on "pause development", "development paused", "stop everything for this project", "put the project on hold", "разработка на паузе".
---

# Skill `pause` — development paused

> Factory operations. The mechanics are the plugin's `scripts/fleet.py pause` (pause.py); its counterpart is
> `/dark-factory:resume`. Linux server provisioned with systemd user units.

**Never stopped:** production. That means the On-call and its watch, the production monitor, and whatever the project's
`scripts/pause.sh inventory` marks `prod`. **Kept by default:** the development session. Idle, it spends nothing,
and the owner says "resume" in it from claude.ai. `--stop-session` stops it too: then resuming needs another session
or a shell on the server.

## Steps

1. **Which project.** Take the one named, or the current checkout's directory name; it must be a line in
   `~/.config/dark-factory/projects`.
2. **The dry run:** `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fleet.py" pause --project <slug>`. It stops nothing and
   prints three groups: what will stop, what is kept, and what cannot be stopped from here.
3. **The cloud routines.** List the account's triggers with the RemoteTrigger tool (`list`). The project's routines
   are the enabled recurring ones whose source repository is the project's `origin`
   (`git -C <checkout> remote get-url origin`). Add them to the report as "will be disabled".
4. **Show the owner everything in one message** and ask two things:
   - yes or no to the pause;
   - keep the development session (default) or stop it too.

   Wait for the answer. Stop nothing before it.
5. **After the yes:**
   - Disable each of the project's routines with RemoteTrigger (`update`, `enabled: false`), noting their ids.
   - Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fleet.py" pause --project <slug> --apply --routines <id,…>`,
     adding `--stop-session` if the owner said so.
   - The snapshot is written first, then each item stops. Run from the project's own development session with
     `--stop-session`, that session ends last, after the report.
6. **Report.** Show the output as it is, then one line: "Resume with /dark-factory:resume". If a line says `✗`, name
   its next step: `pause.sh stop` failed → its log; a unit → `systemctl --user status <unit>`.

## Archive (to save disk)

Phase 2 of this change adds `fleet.py archive`. Until then, offer only `fleet.py gc --project <slug>`, which removes
merged worktrees and branches as a dry run, then `--apply` after a yes. Never remove an unmerged branch or a
database here.

## Don'ts

- Don't stop anything before the owner's yes, and never production.
- Don't stop processes by name or pattern: the tool stops only what it recorded (pid and start time).
- Don't pause a project that is not on this server's list. Don't pause several projects in one call.
