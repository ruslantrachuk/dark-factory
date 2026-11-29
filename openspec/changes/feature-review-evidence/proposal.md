# Preserve approved behaviour through implementation and review

A phase that takes the small path can reach its builder with only the task list marked as the specification. A missing plan critic can count as approval, and a successful fix step can clear every critical finding, including a disputed one. These cases can all reach the person accepting the branch.

## Acceptance scenarios

- When a project has the coordinator module and its lead receives a coding task or repair, the lead hands the approved work to a separate builder. When no builder can run, the lead reports the blocker before editing product code or tests. A builder may plan implementation details and code its own assigned slices. A project without the module keeps a session that edits the project itself.

- When a phase takes the small path or is split into chunks, the builder can read the same approved scenarios and decisions as on the full path. It knows the phase and the scope of the current chunk.
- When a required critic returns no decision, one retry can recover. If the decision is still missing, the run reports the failure before creating build tasks. A deliberate skip remains distinguishable from approval.
- When one of the requested review lenses is missing or invalid, the result identifies an incomplete review.
- When a reviewer reads a feature, they start with the approved scenarios and identify implementation and test evidence or an outstanding manual check. A missing scenario is visible even if its implementation is entirely absent from the diff.
- When a builder reports two critical findings fixed and an independent reader can confirm only one, the other finding stays open in the handoff. An unavailable check cannot close a finding.
- When preparing a large feature, the spec owner examines a smaller solution and checks what a reader can infer from the document alone. Factual checks against the repository follow that reading.

Use the existing review roles, agent budgets and PR description. When a run exhausts its budget, report the unfinished checks. For a retrospective trial, use the original proposal from a real misunderstanding and reveal the acceptance decision only after the reader has described the expected behaviour.
