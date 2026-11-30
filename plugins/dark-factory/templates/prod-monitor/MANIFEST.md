# prod-monitor — module manifest

> **Prod monitoring by an agent**: once a minute a watchdog, with no model, looks at a snapshot of the prod DB and
> the release; on an anomaly or at a scheduled slot it wakes the monitor — an agent on the Claude Agent SDK that only
> reads (DB, hosting, gh, http), checks against the incident catalogue and returns a verdict; the On-call agent carries
> a real outage to the feedback group and the development session. Installed **on top of base and On-call (feedback-desk)**.
>
> **Status: experimental.** Not yet proven on a real outage.
> Next to it is the [observability](../observability/MANIFEST.md) module (metrics, dashboard, cloud alerts): there the
> signal is a metric threshold, here it is an agent that reads logs and data and writes to people in plain language.
> Practice — [Observability](https://github.com/ruslantrachuk/dark-factory/blob/main/docs/practices/observability.md); investigating what was found —
> [Incident investigation](https://github.com/ruslantrachuk/dark-factory/blob/main/docs/practices/incidents.md).

> **Seam:** production data snapshot = Postgres (`psycopg`, a read-only role); client chat fallback = the Telegram Bot API; hosting = the read tools in `project.py`; runtime = cron with `flock`, Bun for the channel (`channel/server.ts`), the Claude Agent SDK with a subscription token. To use another tool, rewrite `checks.py collect()`, `deliver.py` (`post_telegram_direct`) and `HOSTING_READ` in `project.py`.

## Why

Prod outages tend to be reported by users: for example, scheduled jobs stop going out for a day and nothing in the
loop notices (a stuck task scheduler). Cloud alerts only catch what already has a metric, and they speak the language
of metrics. The monitor agent looks where a developer would look (hosting logs, queues in the DB, the release), knows
the project's known background noise, and writes to the group only about a real outage — in plain text.

## Contents

| Artifact | What it does |
|---|---|
| `scripts/ops/prod_monitor/project.py` | **project-specific, fill in**: name, prod URL, paths outside the repo, the `SNAPSHOT_SQL` snapshot and `RULES`, agent checks `CHECKS`, hosting tools (read / forbidden), project description and inspection order for the agent |
| `scripts/ops/prod_monitor/incidents.md` | **project-specific**: catalogue of incidents and background — name, signs, verdict, step |
| `scripts/ops/prod_monitor/watchdog.py` | watchdog (cron once a minute): when to wake the monitor, fallback alert without a model |
| `scripts/ops/prod_monitor/checks.py`, `rules.py` | prod DB snapshot via a read-only role + failed release; rule helpers `count_at_least`, `seconds_above`, `stale_after` |
| `scripts/ops/prod_monitor/monitor.py` | agent on the Claude Agent SDK: no built-in tools, `local` settings only, writes to hosting forbidden by list, a spend cap per pass; JSON verdict |
| `scripts/ops/prod_monitor/guards.py` | what the agent's output may reach: `http_probe` only on the prod host, the group text capped and stripped of URLs and secret-like strings |
| `scripts/ops/prod_monitor/verdict.py` | verdict parsing; the same problem (by `key`) is repeated at most once per 6 h; `resolved` only after crit |
| `scripts/ops/prod_monitor/deliver.py` | monitor channel with the shared secret → if it refuses, warn/crit/resolved straight to the group via Bot API (`sendMessage` only) |
| `scripts/ops/prod_monitor/channel/` | Claude Code Channels channel on Bun: POST from 127.0.0.1 with `Authorization: Bearer <secret>` → event in the On-call session |
| `scripts/ops/prod_monitor/prod-monitor.sh` | `install` / `up` / `status` / `test` / `run` / `down`; copy outside the checkout, venv, channel secret, mcp.json, desk.env from the On-call config, cron |
| `scripts/ops/prod_monitor/status.d/<name>.sh` | **project-specific, optional**: the project's own `status` checks (`✓`/`✗` lines, 20 s at most), shown last under `project check <name>:` — so the script is never forked |
| `scripts/ops/prod_monitor/setup-token.sh` | one-year subscription token (`claude setup-token`) — run by the owner, the token is never printed |
| `scripts/ops/prod_monitor/test_prod_monitor.py` | rules, when to wake, what to send, the channel secret, the output guards, agent isolation — `python -m pytest scripts/ops/prod_monitor` |
| `.agents/skills/prod-monitor/SKILL.md` | bring-up from scratch, routine actions, owner decisions, non-standard cases |
| `.claude/feedback-desk/ROLE.monitor.md` | append to the On-call role: two inbound channels and the item about monitor events |

Channel support in the On-call agent itself lives in the feedback-desk module (`DESK_MONITOR_MCP` in `config.env`,
the development channels flag and the confirmation in `feedback-desk.sh`).

## Properties (do not change without a reason)

- **The model is called rarely.** Minute checks are a script; the agent runs when the set of anomalies changes,
  once an hour while one persists, and at three scheduled slots a day. The subscription quota is shared with all
  sessions (see the quota guard of the dark-factory plugin).
- **The monitor fixes nothing.** No built-in tools (`tools=[]`), writes to hosting are in `disallowed_tools`,
  the DB is a read-only role plus `default_transaction_read_only`, the agent writes no SQL — it picks a check by name.
- **The agent's output is checked in code before it leaves the loop.** It reads logs and rows that outsiders can
  write into, so a prompt injection is possible. `http_probe` builds `PROD_URL + path` and refuses any path that is
  not `^/[^@\s\\]*$` or whose URL would not keep PROD_URL's scheme, host and port (`@attacker.example/?d=…` would
  otherwise send a request to another host). `message_for_group` goes to the client through `group_text`: at most
  6 lines and 600 characters, URLs, `user:pass@host`, key prefixes, `token=`/`password:` values and long opaque
  strings replaced with `[removed]` (`guards.py`, tests next to it).
- **A spend cap per pass.** `max_budget_usd` (`--max-budget-usd`, `PROD_MONITOR_MAX_BUDGET_USD`, default 1.0 in
  `project.py`): a pass that runs past it ends without a verdict, and the watchdog alerts without a model.
- **`local` settings only.** The `user` source loads `plugin:telegram`, which on start kills the reader of the bot
  token — the On-call agent loses Telegram. Project settings, and with them the dark-factory plugin's hooks (the quota guard), are not loaded by the monitor either.
- **The alert gets through without a model.** If the monitor crashed, hung, or the quota is exhausted, the watchdog
  sends the anomalies itself; if the channel did not accept, straight to the group.
- **The group hears only about a real outage.** No "all good", no risks; known background goes into the catalogue,
  not the group; the same problem at most once every 6 hours.
- **Runs from a copy outside the checkout** — switching branches in the main checkout does not break the loop.
- **Only the monitor can post to the channel.** `install` generates `state/prod_monitor/channel.token` (0600) once and
  writes it into `mcp.json` (0600); `server.ts` refuses `/event` without the matching bearer token (constant-time
  compare) or when it has no token. Another process on the machine cannot inject events into the On-call session.
- **Nothing in the loop deploys.** A "Deploy" reply in the group reaches the development session as a deploy request;
  by default it asks the owner. Only if the owner opted in (`DESK_DEPLOY_FROM_CHAT=llm-checked` in the feedback-desk
  `config.env`, with its risk) does it act for an id that `feedback-desk.sh deploy-allowed` accepts.
- **The monitor channel needs the owner's yes.** It is a development channel: the On-call loads it only with
  `DESK_ACCEPT_DEV_CHANNEL=1` in the feedback-desk `config.env` (why — the feedback-desk manifest).

## Dependencies

The feedback-desk module (the On-call agent is running); Claude Code with Channels; Bun; uv and Python 3.12; `gh`
logged in; cron; a Claude subscription (token from `claude setup-token`); a read-only prod DB role; a hosting MCP in the
local Claude Code config (`<your hosting>`). The prod DB is currently Postgres (psycopg); another snapshot source means
your own `collect()` in `checks.py`, through the canon.

## Setup by /dark-factory:add monitor

One command plus the read-only database role. Needs On-call (`/dark-factory:add on-call`) running.

**Only the owner can (one list, up front):**

1. **A read-only role in the production database.** The agent writes the `CREATE ROLE … LOGIN` and `GRANT SELECT` statements for
   exactly the tables the snapshot reads, and the role gets `default_transaction_read_only = on`; the owner chooses the password,
   runs the statements with an admin login and writes `PROD_RO_DATABASE_URL=…` into `~/.config/<project>/prod-watch.env`
   (mode 0600). The agent never sees the URL. **A prod without a database the monitor can read** (an app on this
   machine that writes a JSON-lines error log) skips this step: `project.py` defines `snapshot(now)` over the log
   with the helpers of `sources.py`, and no access file is needed.
2. **The hosting's read tools** as an MCP server in the *local* Claude Code config of the main checkout
   (`claude mcp add … --scope local`, with a read-scoped token the owner holds). The agent names the server.
3. **The subscription token**, once a year: `scripts/ops/prod_monitor/setup-token.sh` in the owner's own terminal.
4. **One yes:** the monitor channel is a development channel, so the On-call session loads it only with
   `--dangerously-load-development-channels` and a confirmation on every start. On "yes" the agent sets
   `DESK_ACCEPT_DEV_CHANNEL=1` in the feedback-desk `config.env`, and `up` answers that dialog itself, only when it
   lists exactly `server:monitor`.

**The agent:**

1. Copies `scripts/ops/prod_monitor/`, the `prod-monitor` skill and `.claude/feedback-desk/ROLE.monitor.md`
   (`<plugin root>/scripts/add-module.sh monitor`, dry run first) and runs `python -m pytest scripts/ops/prod_monitor`.
2. Fills in `project.py` from the project: `PROJECT`, `PFX` (the On-call's `<pfx>`), `REPO`, `PROD_URL` (deploy
   configuration, README), the readiness path, the description and inspection order of the agent's `PROMPT`; the
   hosting tool names (`HOSTING_READ`/`HOSTING_WRITE`) from `claude mcp list`. The header of `prod-monitor.sh`: `<pfx>`,
   `<project>` and a free channel port (8790, 8791 … — one per project on the machine).
3. **Drafts the project knowledge for the owner to edit** — it says plainly that these are drafts:
   `SNAPSHOT_SQL` and `RULES` from the schema (models or migrations: job and queue tables with a status and a timestamp,
   scheduled tasks, outbound messages), covered by a test next to them; `incidents.md` from the history (`git log` of
   fixes and reverts, `docs/` runbooks, postmortems, closed bug tasks: the signs, the verdict, the step) and the known
   background noise, without which the monitor alarms the group. The owner reviews both before the first run.
4. Appends `ROLE.monitor.md` to the On-call's `ROLE.md` (the development session name, the background).
5. Adds a line to the project's `AGENTS.md`, in a project section outside the `dark-factory:canon` block (§Environment
   is canon and is replaced on upgrade — e.g. "Project settings"): the loop, `prod-monitor.sh status`, deploy from the group
   only via `feedback-desk.sh deploy-allowed`.
6. **Server:** the watchdog is a cron entry (`prod-monitor.sh up` installs it) and needs no unit; the On-call session
   that carries the channel is the fleet's (`fleet.py provision`, dry run first, if On-call is not registered yet).
7. Status check: `prod-monitor.sh up` → `test` (a message arrives in the group) → `status` (every item ✓) → `run`
   (the first real verdict, ~40 s; false warns go into `incidents.md`).

What a stopped monitor, a reboot and the day-to-day look like is in the `prod-monitor` skill the project now has.

## Not covered (deliberately)

- A process that runs as the same user can read the channel secret; the secret separates other users and services,
  not code running under the owner's account.
- Autostart after reboot — shared with feedback-desk (`feedback-desk.sh up` also brings up the channel).
- Snapshot sources — Postgres (`SNAPSHOT_SQL`) or a project function over a local JSON-lines log (`sources.py`);
  hosting other than through the MCP in `project.py` is not generalised.

## Abandon criterion

The module is removed if within a month a prod outage was again found by users before the monitor, or the group got
false alarms more often than real ones (the background catalogue does not help) — then hold the loop differently
(observability alerts).

## Design notes

Everything project-specific lives in `project.py` and `incidents.md`; watchdog rules are helpers over the snapshot
row; the group, the plugin state directory, the development session and the port come from the On-call config
(`desk.env`, `mcp.json`); `setup-token` is in bash; directories outside the repo are keyed by `<pfx>`/`<project>`.

## Open questions

- [ ] verification on a real outage and after a Claude Code auto-update;
- [ ] second project — revisit the `project.py` interface.
