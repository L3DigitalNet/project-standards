# Python Tooling family: Agent Summary

Current authority is the Catalog 5 consumer payload [`python-tooling@1.20`](versions/1.20/agent-summary.md). Its [versioned standard](versions/1.20/README.md) wins over this mutable navigation summary.

- Resolve options and resources from the selected immutable payload, never from `.project-standards.yml` under unified authority.
- Let the control plane compose `pyproject.toml`, EditorConfig, VS Code, workflows, and bounded instruction units. Preserve unrelated consumer values.
- Use uv for dependencies and environments, Ruff for formatting, linting, and imports, the selected Pyright-family checker for types, pytest plus coverage.py for tests, and pip-audit for dependency vulnerabilities.
- Treat conflicting claimed TOML keys or tables as a preflight failure; do not replace whole shared containers.
- Exempt a Ruff rule for one path with the typed `ruff.extend_per_file_ignores` option rather than widening `ruff.extend_ignore` repository-wide.
- Select a self-hosted runner pool for the managed Check job with `runner_labels`; empty keeps the GitHub-hosted runner and the byte-identical render.
- Set `ruff.enforce_line_length = true` to gate the declared `line_length` on prose too; `ruff.extend_select` cannot reach `E501`, because Ruff resolves `ignore` last.
- Adopt `build_backend = "uv_build"` with uv 0.11 or later: 1.16 and later render `uv_build>=0.11,<1.0`, and an older uv warns that its version falls outside the requirement.
- Declare a consumer-owned `[project]` table for every adoption, including `build_backend = "none"`, which omits only `[build-system]`. From 1.18 on, `PT-PROJECT-METADATA` blocks without it under every backend, because uv cannot lock or run a `pyproject.toml` that has no `[project]` table.
- Write an undeclared `[tool.pytest.ini_options]` key such as `pythonpath` or `asyncio_mode` directly into the managed table; only `minversion`, `testpaths`, `addopts`, and `markers` are package-owned. Install the plugin through `additional_dev_dependencies` first, because the owned `--strict-config` rejects an ini key whose plugin is missing.
- Run the gate with the managed check script: `scripts/check.py`, or `.standards/packages/python-tooling/check.py` when `script_ownership = "consumer-owned"`. `--fix` applies the Ruff fixes and does not run the gate.
- Every rendered gate runs `pytest -m 'not performance'`, and from 1.19 the managed `markers` key registers `performance`, so the local gate and CI agree. The gate needs at least one collected test; an empty test-root placeholder clears only `PT-DECLARED-ROOT-MISSING`.
- Run the rendered verification gate before claiming completion.
- Disable and migrate through the control plane so reference-counted shared units and central-lock ownership remain correct.

See the [current adoption guide](adopt.md) for exact options, migration, and recovery.
