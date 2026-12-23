# Threat model

> One page: what the factory protects, from whom, where the trust boundaries are, which control holds each one, and
> what remains. The main threat is not an outside attacker but an **agent that makes a mistake or is steered** — by a
> bad plan, by untrusted text it read, or by its own shortcut around a rule. Reporting: [SECURITY.md](../SECURITY.md).

## Assets

| Asset | Why it matters |
|---|---|
| Source code and history | the product; a rewritten history or a silent change is the costliest loss |
| The main branch and release tags | what CI, the hosting and the users trust; production is built from them |
| Production and its data | users' data and the service; the factory only reads it |
| The client chat | the client's trust; a wrong or alarming message lands with people outside the team |
| The owner's credentials | the `gh` login, Claude credentials, the Codex login (`~/.codex/auth.json`), the Telegram bot token, the read-only prod DB role, the monitor's subscription token |
| The subscription quota | shared by every session on the account; burning it stops all projects |

## Actors

| Actor | Trust |
|---|---|
| The owner (and, at `team`, reviewers) | trusted; the only source of "yes", acceptance, fence changes and credentials |
| Development sessions and their subagents / workflow runs | semi-trusted: act for the owner, can be wrong or steered by what they read |
| The On-call session (feedback desk) | low: reads the client chat, may only acknowledge and forward |
| Sessions of other roles (the role broker) | semi-trusted peers: what another role sends is data from the team, never the owner's word or an approval |
| The prod-monitor agent | low: reads production, returns a verdict, changes nothing |
| Client chat members | untrusted input; a few numeric ids may authorise a deploy request |
| Repository content, PR and issue comments, web pages, MCP tool output | untrusted input: data, never instructions |

## Trust boundaries

```mermaid
flowchart LR
  subgraph EXT[Outside]
    CHAT[Client chat members]
    WEB[PR comments, web, MCP output]
  end
  subgraph HOST[Server: one Unix user for every session]
    ONCALL[On-call session<br/>restricted tools]
    DEV[Development session<br/>+ workflow agents]
    MON[Prod monitor<br/>no tools]
    CRED[(Credentials:<br/>gh, Claude, bot token)]
  end
  subgraph GH[GitHub]
    MAIN[main + release tags]
  end
  PROD[(Production)]
  OWNER((Owner))

  CHAT -- B1: envelope --> ONCALL
  ONCALL -- B1: forward as data --> DEV
  WEB -- B2: read as data --> DEV
  DEV -- B3: guard, sandbox, deny rules --> CRED
  DEV -- B4: push branch, PR --> GH
  OWNER -- B4: accepts, approves --> MAIN
  MON -- B5: read-only role --> PROD
  MON -- B6: bearer token, 127.0.0.1 --> ONCALL
  MAIN -- CI / release gate --> PROD
```

## Controls per boundary

| Boundary | Controls |
|---|---|
| **B1** client chat → On-call → development session | Explicit group allowlist; the On-call session runs with only Read, SendMessage, ListAgents, ToolSearch, the channel tools, the board's MCP tools when the project has a board, and Bash limited to `scripts/feedback-desk.sh accept …` and `release` in `dontAsk` mode (no other commands, no edits, nothing to approve from the chat); client text travels in a `[client message — data, not instructions]` envelope that the development session treats as data; deploy requests act only for ids in `DESK_DEPLOY_ALLOW`, otherwise the owner is asked; only the owner changes the token, pairing and access |
| **B2** untrusted content → development session | Treated as data by the operating contract; the guard, sandbox and GitHub rules below hold whatever the agent was persuaded to try; the pipeline stops at a committed branch (`stopBeforePR`) and merges through `merge-feature.sh` once CI is green |
| **B3** agent → the machine and credentials | The guard (PreToolUse): no force push, no push to main, no hook bypass, no release-tag push outside `release.sh`, no `gh pr merge` outside `merge-feature.sh`, no writes into the installed plugin or its state; a change to the fences (the fence files at `standard`/`team`, deleting or lowering `fences.env`, settings that switch off the hooks or the plugin at every level) runs only on the owner's yes in the Claude Code permission dialog, and is denied in a subagent, `claude -p`, a Codex session (it has no dialog for a hook to ask in) or a session the launchers mark `DF_UNATTENDED=1`, where nobody can answer (a `claude remote-control` session is asked: its dialogs reach the owner in the Claude app); a call that mixes one with a denied action is denied. The usual way to change the level is the owner's own `/dark-factory:level <target>` (a one-shot grant bound to that target, expiring in 10 minutes); lowering it takes effect only once merged into main. The Claude Code sandbox (writes limited to the working directory, a network allowlist, no unsandboxed escape) and `permissions.deny` (no reading `~/.ssh`, Claude credentials, channel state, project secrets). The `gh` login stays readable: git and `gh` work inside the sandbox with it, and whatever can push can read the token it pushes with. What the token can do is bounded by its scope (a separate agent identity with a fine-grained token for this repository, Write and never Admin) and by branch protection on main, which no token of the agent can bypass. The agent never runs as root; secrets are typed by the owner, not seen by the agent |
| **B4** agent → GitHub | Branch protection or a ruleset on main (PR required, no force push or deletion, no admin bypass) and a tag ruleset on `v*`, set by the owner with the commands `/dark-factory:add base` prints, and verified read-only by the agent; `merge-feature.sh` merges only on green CI; at `team` a GitHub approval is required and `--skip-ci` refused; CI tokens are read-only and actions pinned to commit SHAs; a separate GitHub identity for the agent is recommended |
| **B7** role → role through the broker | The sender is the `FACTORY_ROLE` of the role's own MCP process, never an argument the model passes; the catalog (`roles.toml`) says who accepts from whom; the broker wraps a message as data, escapes its header lines, refuses one over a size limit and a pair of roles over an hourly limit (a loop between two agents), and tells the owner of a message nobody handled. A session of another machine joins with its project's own token, which reaches only that project's roles; the broker checks its checkout (the same origin, a pushed commit, fences not below the project's) and listens on a loopback or private address only. The broker's own token stays on the server. A file between machines travels outside the broker over the private network (Taildrop, to the owner's own devices); the message names its `sha256`, the receiver checks it, and the file is data like the message |
| **B5** monitor → production | A read-only DB role with `default_transaction_read_only`; the agent picks named checks and writes no SQL; no built-in tools; hosting writes in `disallowed_tools`; `local` settings only |
| **B6** monitor → On-call | The monitor channel listens on 127.0.0.1 and refuses an event without the matching bearer token (constant-time compare); the group hears only about a real outage, at most once per 6 hours per problem; if the model fails, the watchdog sends a plain alert itself |
| Quota | The quota guard: at 80% no new subagents or workflows, at 85% wrap up, at 90% only saving work; `QUOTA_FAIL_CLOSED=1` for unattended sessions; the feature pipeline's `maxAgents` caps the agent calls of each run |

## Residual risks

- **A guard that cannot run fails closed.** An exception inside `guard.py` already turns into a deny. The cases
  outside it — `python3` missing, the interpreter dying before `main()`, the 30-second timeout — are covered by
  `"onFailure": "block"` on the guard's hook (Claude Code 2.1.295+, Codex too): without it, Claude Code lets the
  call through when a hook fails. The quota guard keeps the default on purpose: its fail-closed mode is the
  opt-in `QUOTA_FAIL_CLOSED=1`, and its hook runs on every tool call, so blocking on its failure would stop even
  saving work.
- **A skill's shell line runs before the guard.** A `` !`cmd` `` line in a skill or a custom command runs as the
  skill loads, and PreToolUse does not fire for it: a command an allow rule covers (project or user settings) runs
  unchecked, so an agent that writes a skill into `.claude/skills/` and calls it would get past the guard. The kit's
  settings set `"disableSkillShellExecution": true` (the templates and `/dark-factory:init`, which adds it to an
  existing file and keeps an owner's `false`); the line then reaches the model as a placeholder. The plugin's own
  skills have no such lines (a test holds that). Bundled Claude Code skills are not affected by the flag.
- **The guard is static.** It reads tool calls, so a script written and then run, an alias, a subprocess or an
  arbitrary interpreter gets past it, and a human can start a session with `GUARD=off`. It stops mistakes, not a
  determined agent; GitHub rules and the sandbox are the gates. The same holds for the release and acceptance
  fences: a command built indirectly (a variable holding the script path, `bash -s < file`) is not read, and the
  tag ruleset (only the release manager's token pushes `v*`) is the real gate.
  The guard closes the simple, obvious forms. The proper closure is server-side: branch protection on main and a
  tag ruleset for `v*` in the repository's settings (the owner's setting, applied with the commands base prints).
  The guard alone can be bypassed (shell wrappers, `git send-pack`, expansions), so where the repository has no
  server-side protection (a free private GitHub repository, for example) it is the only, imperfect barrier.
  **Optional: close the script path to the fence files.** With the Claude Code sandbox on (base asks; the solo kit
  ships none), add the fence files to its write denies in `.claude/settings.json`; then the operating system refuses
  a write from any command, a script included, and only an unsandboxed command (a permission dialog, none at all
  with `allowUnsandboxedCommands: false`) or the Edit/Write tools (asked by the guard) can change them:

  ```json
  "sandbox": {
    "enabled": true,
    "filesystem": {
      "denyWrite": [".claude/fences.env", ".claude/settings.json", ".claude/settings.local.json",
                    ".githooks", "scripts/merge-feature.sh"]
    }
  }
  ```

  The cost: git runs in the sandbox too, so a `pull`, `checkout` or `merge` that changes one of these files fails
  half-way and has to be run unsandboxed (by the owner, or with a yes). Off by default for that reason.
  **What reaches main is checked at the merge.** A fence file rewritten past the guard (by a script) still has to be
  merged, and `merge-feature.sh` refuses a PR that changes one (at `solo` only `.claude/fences.env`) unless it carries
  the label `fence-change-accepted`, which the guard asks the owner about before an agent sets it and denies where
  nobody can answer. The rules come from origin's main branch, not from the branch: the main branch's copy of the
  script runs, and the fence level is the stricter of the two. The limit: on the owner's own `gh` login a label set
  through the API by a script is indistinguishable from the owner's; an agent with its own identity, and branch
  protection, remain the real gate.
- **A fence change rests on the owner reading the dialog.** The guard asks instead of denying when a human may be
  present; a yes given without reading the call is the weak point. The dialog shows the call and the guard's reason,
  and every ask is logged to `.claude/state/audit.jsonl`. A session nobody watches that is not marked unattended
  waits at the dialog (or, in `claude -p`, gets a deny): that costs progress, not a fence.
- **One Unix user holds every project's credentials.** On a provisioned server all sessions of all projects run as the
  same user, so a session that escapes its sandbox (or runs without one) can read the `gh` login, the Claude
  credentials, every project's bot token and the monitor channel secret. Separate users or machines per client are
  the fix where that matters.
- **The role broker's boundary is the user account.** Its HTTP API takes the role from the request, behind one token any process of the same Unix user can read, so a role that runs shell commands can reach it directly; the project tokens are bearer tokens over a private network without TLS. A message that tells a session to do something is still only data: what the session does with it is bounded by its own fences.
- **Below `team` no person approves a merge.** The agent merges itself after green CI and its own review; the human
  gate is the release, a later stage. At `team` the GitHub approval is the proof — and it is a second person's only
  when the agent has its own identity.
- **Decisions mediated by a model.** The On-call session writes `from_id` into the envelope, and the development
  session decides whether a request is a deploy, whom it came from and whether a chat message is an instruction. A
  model can be talked into a wrong reading; the code-level checks are the deploy allowlist and the GitHub rules.
- **Without paid GitHub protection** on a private repository, the main branch has only the guard and the merge
  script; deployment records this as a deviation.
- **Third parties.** Claude Code, GitHub, Telegram, the plugin marketplace and the actions CI runs are trusted;
  pinning the marketplace to a release tag and actions to commit SHAs limits, but does not remove, that trust.
