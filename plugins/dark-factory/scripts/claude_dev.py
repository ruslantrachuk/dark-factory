#!/usr/bin/env python3
"""Start a Claude development lead. The launch-specific settings also reach Remote Control's new sessions."""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

COORDINATOR = "dark-factory:coordinator"
WORKERS = {f"dark-factory:{role}" for role in ("builder", "reviewer", "product-owner", "tech-lead", "operator")}
WORKFLOWS = {f"dark-factory:feature-{kind}" for kind in ("auto", "lite", "core")}


def lead_allows(event: dict) -> bool:
    # Claude supplies agent_id only to descendants. agent_type can also be present on the main thread.
    if event.get("agent_id"):
        return True
    tool = event.get("tool_name")
    args = event.get("tool_input") or {}
    if tool in ("Agent", "Task"):
        return args.get("subagent_type") in WORKERS
    if tool == "Workflow":
        return args.get("name") in WORKFLOWS
    return tool in ("Read", "Grep", "Glob", "Skill", "AskUserQuestion", "ListAgents", "SendMessage",
                    "mcp__broker__send", "mcp__broker__inbox", "mcp__broker__done")


def development_settings(owner: dict) -> dict:
    if owner.get("disableAllHooks"):
        raise ValueError("development settings must allow the coordinator hook")
    hooks = dict(owner.get("hooks", {}))
    command = shlex.join([sys.executable, str(Path(__file__).resolve()), "guard"])
    rule = {"hooks": [{"type": "command", "command": command, "onFailure": "block"}]}
    hooks["PreToolUse"] = [*hooks.get("PreToolUse", []), rule]
    return {**owner, "agent": COORDINATOR, "hooks": hooks}


def main(argv: list[str]) -> int:
    if argv == ["guard"]:
        try:
            allowed = lead_allows(json.load(sys.stdin))
        except (ValueError, TypeError, AttributeError):
            allowed = False
        if not allowed:
            print("The development lead coordinates. Delegate edits to the separate factory builder.", file=sys.stderr)
            return 2
        return 0

    if not argv:
        print("Usage: claude_dev.py <claude executable> [remote-control] [Claude options]", file=sys.stderr)
        return 2
    claude, *args = argv
    rc = args[:1] == ["remote-control"]
    binary = shutil.which(claude)
    if not binary:
        print(f"Claude executable unavailable: {claude}", file=sys.stderr)
        return 1
    # Remote Control first forwarded --settings to the sessions it spawns at 2.1.321.
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=False)
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version.stdout)
    minimum = (2, 1, 321) if rc else (2, 1, 295)
    if not match or tuple(map(int, match.groups())) < minimum:
        print("Development coordinator requires Claude Code " + ".".join(map(str, minimum)) + " or later.", file=sys.stderr)
        return 1
    try:
        owner = {}
        if "--settings" in args:
            i = args.index("--settings")
            owner = json.loads(Path(args[i + 1]).read_text())
            del args[i:i + 2]
        if not isinstance(owner, dict):
            raise ValueError("expected a JSON object for --settings")
        if any(arg.partition("=")[0] in {"--settings", "--agent", "--agents", "--bare"} for arg in args):
            raise ValueError("development role and settings are provided by the launcher")
        plugin_id = "dark-factory@dark-factory"
        if owner.get("enabledPlugins", {}).get(plugin_id) is False:
            raise ValueError("the full dark-factory plugin is disabled in these settings")
        listed = subprocess.run([binary, "plugin", "list", "--json"], capture_output=True, text=True, timeout=30)
        entries = json.loads(listed.stdout) if listed.returncode == 0 else []
        installed = [Path(entry["installPath"]) for entry in entries if entry.get("id") == plugin_id
                     and entry.get("enabled") is True and isinstance(entry.get("installPath"), str)]
        roles = ("coordinator", "builder", "reviewer", "operator")
        if not installed or not all(all((path / "agents" / f"{name}.md").is_file() for name in roles) for path in installed):
            raise ValueError("install and enable the full plugin with its coordinator and separate worker roles here")
        settings = development_settings(owner)
        # The spawner reads settings by path when each session starts. Keep this private file for its lifetime.
        with tempfile.TemporaryDirectory(prefix="df-claude-dev-") as tmp:
            config = Path(tmp) / "settings.json"
            config.write_text(json.dumps(settings))
            start = [binary, "remote-control"] if rc else [binary, "--agent", COORDINATOR]
            with subprocess.Popen([*start, "--settings", str(config), *(args[1:] if rc else args)]) as child:
                # Claude handles interactive Ctrl-C. Keep the forwarded settings file until Claude exits.
                previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
                try:
                    return child.wait()
                finally:
                    signal.signal(signal.SIGINT, previous)
    except (OSError, ValueError, TypeError, IndexError, AttributeError, subprocess.TimeoutExpired) as exc:
        print(f"Cannot launch the development coordinator: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
