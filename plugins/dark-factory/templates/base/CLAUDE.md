@AGENTS.md

<!-- Claude Code reads the project's rules from AGENTS.md (the import above), the same file Codex reads.
     Put Claude-only notes below this comment; everything for every agent goes into AGENTS.md. -->


For Claude development, start the full plugin's `python3 <plugin>/scripts/claude_dev.py claude` and delegate implementation to its builder. The launcher selects the coordinator and supplies its per-session tool fence.
