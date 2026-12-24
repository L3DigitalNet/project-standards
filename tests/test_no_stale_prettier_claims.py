from __future__ import annotations

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent


def test_root_readme_names_format_workflow() -> None:
    text = (_REPO / "README.md").read_text(encoding="utf-8")
    assert "Prettier is copy-adopt (no workflow)" not in text
    assert "format.yml" in text  # the Markdown Tooling surface names the new workflow


def test_agent_instructions_do_not_call_prettier_workflowless() -> None:
    text = (_REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert "Prettier is copy-adopt (no workflow)" not in text
    assert "Markdown Tooling" in text
