# Handoff State

## Current focus

- v5.31.0 is published (`main` `c95b507b`). The next 5.x release on `testing` limits each family to its newest three versions (#294).
- `AGENTS.md` is the only instruction file here and in 20 consumers (`instruction_files = "agents-md"`, ADR 0032).
- All 21 managed consumers are on 5.31.0 defaults. Reconcile on that release before upgrading even if selectors are already `latest`.
- Owner decisions remain open for #129 and the `mcp==2.2.0` pin review (#295).

## Active incidents

- None.
