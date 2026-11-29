# coordinator — module manifest

> **The main conversation leads and never edits.** The development session becomes the read-only `coordinator`
> role. It reads, settles scope with the owner and hands every change to a separate `builder`, a one-line fix and a
> review fix included. A fresh `reviewer` checks the result, and authorized operations such as a merge go to the
> `operator`. Without this module the session edits the project itself, by the same stage skills. Installed by
> `/dark-factory:add coordinator`.
>
> **Status: experimental.** It costs more than a session that edits itself: every change is at least one more agent
> call, and the builder reads the context again.

> **Seam:** agent = Claude Code ≥ 2.1.295 (`--agent`, `--settings` with a `PreToolUse` hook), ≥ 2.1.321 for the Remote
> Control spawner, which forwards `--settings` to the sessions it opens; Codex CLI with permission profiles
> (`[permissions.<name>]`). Another agent needs its own way to keep the main thread read-only.

## Why

A session that plans, builds and reviews in one context grades its own work, and a long thread drifts from the
approved scenarios. Keeping the conversation with the owner apart from the writer makes each handoff explicit: the
builder gets the approved source, phase and slice, and the reviewer reads the requirements independently of the plan.
The price is tokens and one more step for every change; a project chooses it, it is not the default.

## Contents

| Artifact | What it does |
|---|---|
| `.claude/factory/coordinator.env` | the switch, in the main checkout and out of git (the server's setting for the project): while it exists, `fleet.py` starts the development session, the owner's Remote Control sessions and the security-fix sessions through `claude_dev.py` |
| plugin `scripts/claude_dev.py` (not copied) | starts `claude --agent dark-factory:coordinator` (or `claude remote-control`) with the owner's settings plus a `PreToolUse` hook on the main thread: Read, Grep, Glob, Skill, AskUserQuestion, ListAgents, SendMessage, the broker tools, the factory roles through Agent and the feature workflows through Workflow; anything else is denied. Subagents are not fenced. It refuses to start when the full plugin with the coordinator and worker roles is not installed and enabled, or Claude Code is too old |
| plugin roles `coordinator`, `operator` (not copied) | the lead's instructions, and the role that runs an already authorized operation (status, publish a prepared branch, `merge-feature.sh`, a release) and edits nothing |

What changes for the session: no Bash, Edit or Write on the main thread, so a merge, a `gh` call or a scheduled
continuation goes through a subagent or a workflow too. A bare `claude` started by hand in the project is not fenced:
it follows the project's instructions only. The light edition has the same `coordinator` role without the launcher:
`claude --agent dark-factory-lite:coordinator`.

## Codex

The mode works the same way in Codex. With the module the interactive Codex session starts read-only: the project's
`.codex/config.toml` (module `agent-codex`) has the top-level `default_permissions = "dark-factory-lead"`, and
`add-module.sh` sets it, whichever of the two modules comes second. The file is in git, so every machine's Codex
session starts read-only. Codex has no role flag; the plugin's SessionStart hook (`codex_project.py session-start`)
tells the session, at startup and after a compaction, that it is the lead and hands each implementation to the
detached runner (`codex_feature.py run`, which builds in the `dark-factory` profile and reviews with fresh read-only
reviewers). Native child agents inherit the read-only sandbox, so they cannot be its builders. `codex_project.py check`
expects the lead profile while the switch file exists, and the writer profile otherwise. A custom desktop session, a
permission override the user picks or a connector with its own filesystem access has its own boundary: confirm the
read-only profile there before relying on it.

## Setup by /dark-factory:add coordinator

The owner's steps: none, except agreeing to restart the sessions (the ones open from claude.ai end).

1. Check the precondition: the full `dark-factory` plugin is installed and enabled (`claude plugin list`), Claude Code
   2.1.295 or later (2.1.321 for the Remote Control spawner).
2. `add-module.sh coordinator --dry-run`, then the real run: it writes `.claude/factory/coordinator.env` into the main
   checkout.
3. With the `agent-codex` module: the same run sets `default_permissions = "dark-factory-lead"` in
   `.codex/config.toml` (shown as `SET:`; a config without the lead profile is named, not changed: add the profile
   from the plugin's upgrade notes first). Commit the change through the work branch, then
   `codex_project.py setup --project <project>`: it approves the plugin's hooks, the lead's SessionStart one included.
4. On a provisioned server: `fleet.py provision --dry-run` → show the changed `ExecStart` lines → "yes" →
   `provision`. Restart the development session and the Remote Control unit when the owner can end their sessions:
   a running conversation keeps the settings it started with.
5. Status check: the new development session's header names the `coordinator` agent, and an Edit on its main thread
   is denied with "Delegate edits to the separate factory builder". With Codex, `codex_project.py check` passes.

## Abandon criterion

The owner finds the extra agent calls cost more than they catch, or the main thread needs a tool the fence denies too
often. Remove `.claude/factory/coordinator.env`, set `default_permissions = "dark-factory"` back in
`.codex/config.toml`, run `fleet.py provision` and restart the sessions.
