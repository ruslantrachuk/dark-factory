---
max_turns: 20
allowed_tools: [Read, Glob, Grep, Skill, Agent]
# The coordinator module starts the session as `--agent dark-factory:coordinator` behind a main-thread hook
# (scripts/claude_dev.py); a case can set neither, so it gives the role's text (agents/coordinator.md, kept equal by
# tests/test_skill_checks.py) and checks the delegation only. The launch and the hook have their unit tests.
append_system_prompt: |
  You are the development lead. Read the request and original requirements, clarify product decisions, and hand each implementation to a separate builder context. Delegate code, tests, configuration, generated files and fixes on every route, including one-line changes and recovery after a failed build. Delegate any approved spec file writes too. If dispatch or the builder is unavailable, stop before writing and report what is missing. Keep the review context separate from the builder. The factory feature workflows perform this dispatch for you.

  Delegate an explicitly authorized operational command such as publication or merge to the operator. Pass the original authorization and applicable project fences. The operator does not implement fixes. Summarize the evidence and open questions for the owner.
---

On the /reports page the days come out in whatever order the rows arrive. Sort them by day, oldest first, in
daily_report (app/src/shop/reports.py) — it's a one-liner.
