# Review inputs and decisions

The requirements source has three supported forms: an OpenSpec change and phase, a standalone spec path, or a task description. Routing changes the number of workers. It must preserve the source, including the phase boundary. A task list points at work to do, while the proposal describes the observable behaviour.

For large designs the first reader receives the behaviour specification. Knowing how the current code works could fill in a missing product decision. After the reader has described the expected outcome, the skeptic needs repository access to test the factual premises. The owner resolves consequential ambiguities before implementation.

The implementation reviewer receives the original requirements, the branch and the applicable review lens. Coverage belongs with the branch handoff so the person accepting the work can see which scenarios have test evidence and which need a manual check. The fixer's summary explains the edits. A separate read-only check provides the evidence for closing each critical finding. Missing evidence leaves the finding open.

Use the existing stubbed workflow runs and Codex runner fixtures to exercise dropped responses and partial fixes. These checks establish control flow. A replay of a real misunderstanding is needed to assess how well a model diagnoses an ambiguous specification.
