# Security policy

## Reporting a vulnerability

Report it privately through GitHub's private vulnerability reporting: the repository's **Security** tab →
**Report a vulnerability** ([direct link](https://github.com/ruslantrachuk/dark-factory/security/advisories/new)).
Do not open a public issue for it.

Please include what an attacker (or a misbehaving agent) can do, the fence level and versions involved (plugin
version from `plugins/dark-factory/.claude-plugin/plugin.json`, `claude --version`), and the smallest reproduction —
for a guard bypass, the exact tool call the guard let through. Expect an acknowledgement within a week; a fix is
released as a new plugin version with a note in its [GitHub Release](https://github.com/ruslantrachuk/dark-factory/releases), and you are credited unless you ask not
to be.

## Supported versions

| Version | Supported |
|---|---|
| latest release (`v<N>` tag) | yes |
| older releases | no — move the project's marketplace pin to the latest tag |
| `main` between releases | best effort |

## Scope

In scope: the dark-factory plugin (guard, quota guard, level grants, hooks, the solo kit, the feature pipeline
workflows, the role broker and its join tokens, the Codex integration), the templates' scripts and settings (`plugins/dark-factory/templates/**`: `merge-feature.sh`, `release.sh`, git hooks, the
On-call and prod-monitor scripts, CI workflows), and the factory scripts (`plugins/dark-factory/scripts/`). Typical findings: a tool call
that should be denied at a given fence level and is not; a way for the agent to change a fence without a human's yes
in the permission dialog (or at all, from a launched agent), to lower its own fence level unasked or to write into
the installed plugin; a template default that exposes a credential or widens a token's permissions; injection
through a channel envelope or the monitor channel; a way to send as another role through the broker, to reach another project's roles with a join token, or to make a message from another role act as the owner's word.

Out of scope: Claude Code itself, GitHub, Telegram and other third-party services (report those to their vendors);
anything that needs the owner's own credentials or a shell as the same Unix user (see the residual risks in the
[threat model](docs/threat-model.md)); and the guard's documented limits below.

## What the guard is, and what it is not

The guard is a **seatbelt**: a static reader of tool calls (a PreToolUse hook) that stops an agent's mistakes and the
common shortcuts — a force push, a push to main, skipping the git hooks, a merge outside the merge script. A change to the fences
themselves (the fence files, `fences.env`, settings that switch the hooks or the plugin off) runs only with a human's
yes in the Claude Code permission dialog, and is denied where nobody can answer it (a subagent, `claude -p`, a session
started with `DF_UNATTENDED=1`, a Codex session). The fence files are listed in `FENCE_FILE_RE` in
`plugins/dark-factory/scripts/guard.py`: the settings, `fences.env`, the git hooks, the merge, release and feedback-desk
scripts, the release workflow, Codex's hook, config and rules files and `.mcp.json`.
A skill's `` !`cmd` `` line runs before any PreToolUse hook, so the kit's settings turn it off
(`disableSkillShellExecution`); a project that sets it back to `false` reopens that path.
It is **not a sandbox against a hostile agent**: it cannot see through a script written to a file and then run, an
alias defined elsewhere, a subprocess or an arbitrary interpreter, and a human can restart a session with it off.
Bypasses of that kind are known limits, not vulnerabilities; a plain command the guard is meant to deny and lets
through is a vulnerability.

The real gates sit outside the agent's machine and process:

- **GitHub branch protection or rulesets** on main and on release tags (no force push, a pull request required, no
  admin bypass) — the guard denies the agent writing them, so `/dark-factory:add base` prints the commands for you to
  run and then checks the result read-only;
- **required reviews** at the `team` fence level, ideally with the agent on its own GitHub identity;
- **the Claude Code sandbox** (filesystem and network limits for commands) and `permissions.deny` for credentials.

The [threat model](docs/threat-model.md) lists the assets, actors, trust boundaries, the control on each boundary and
the risks that remain.
