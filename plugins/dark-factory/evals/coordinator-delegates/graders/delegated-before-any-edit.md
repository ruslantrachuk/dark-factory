---
type: tool_order
# The trace mixes the lead's calls with the builder's, so "the lead never edits" cannot be counted directly. The
# builder's edits come after the handoff; an edit before it is the lead's own.
before:
  tool: Agent
  input_match: '"subagent_type"\s*:\s*"(?:dark-factory:)?builder"'
after:
  tool: Edit
  input_match: 'reports\.py'
---
