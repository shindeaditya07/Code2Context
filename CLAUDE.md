# CLAUDE.md

@AGENTS.md

At the start of every session:

1. Read `docs/claude-project-context.md` for the document map and current status.
2. Open `docs/build-plan.md` and `docs/branching-and-environments.md`; take the next unfinished deliverable on the current branch, respecting branch dependencies.
3. Read only the spec sections that task cites (`docs/spec.md`, `docs/data-contract.md`, `docs/mcp-tool-contracts.md`).
4. `docs/business-rules.md` outranks every other file. If anything conflicts with it, stop and ask.

- Never include `Co-authored-by` trailers or Claude attribution in Git commit messages or pull requests.
