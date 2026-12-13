"""Regression tests for MCP `validate_repo` overflow recovery (issue #267).

The composite path frames each result with both the provider output and its
`ControlFinding` projection, so it crosses ADR 0025's result bound at roughly
half the CLI's finding volume. Sizes below are measured from the real worker
frame shape, never assumed from a finding count.
"""

from __future__ import annotations

import io
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from project_standards.control_plane import provider_worker
from project_standards.control_plane.command_resolution import selected_command
from project_standards.control_plane.distribution import InstalledDistribution
from project_standards.control_plane.locking import LockMode
from project_standards.control_plane.provider_subprocess import RESULT_LIMIT_BYTES
from project_standards.control_plane.provider_worker import authoritative_provider_input
from project_standards.control_plane.providers import (
    ProviderInvocation,
    ProviderResult,
    invoke_provider_in_child,
)
from project_standards.mcp_services.consumer import map_finding, stable_json
from project_standards.mcp_services.providers import (
    ProviderOperationResult,
    ValidationReport,
    validate_repo,
)
from project_standards.package_contract.payload import ProviderOperation
from tests.test_spec_transport_overflow import consumer, write_corpus

_DOCUMENTS = 4
_LINES_PER_DOCUMENT = 150


def placeholder_only_text(number: int, lines: int) -> str:
    """A document whose lint result is huge while its validate result stays tiny."""
    body = "".join(f"<fill in item {index}>\n" for index in range(lines))
    return (
        f"---\nspec_id: SPEC-{number:04d}\nprofile: light\nstatus: draft\n---\n"
        f"# Synthetic {number}\n{body}"
    )


def reference(
    repo: Path,
    distribution: InstalledDistribution,
    operation: ProviderOperation,
    only: str | None = None,
) -> tuple[ProviderResult, int]:
    """Run the provider uncapped in-process and measure the MCP worker frame.

    The frame mirrors `provider_worker._run_request_with_context`'s response
    and `main`'s serialization exactly.
    """
    with selected_command(
        repo, "project-spec", distribution, mode=LockMode.READ, require_reconciled=False
    ) as selected:
        assert selected is not None
        built = authoritative_provider_input(selected, operation, provider_id=operation.value)
        assert built is not None
        documents = built["documents"]
        if only is not None:
            documents = [item for item in documents if item["path"] == only]
        result = invoke_provider_in_child(
            ProviderInvocation(
                repo=selected.repo,
                payload=selected.payload,
                standard_id="project-spec",
                version=selected.resolved,
                provider_id=operation.value,
                operation=operation,
                effective_config=selected.effective_config,
                snapshots={**built, "documents": documents},
            )
        )
    frame = {
        "status": "ok",
        "effect": result.effect.value,
        "output": result.structured_output,
        "output_notice": result.output_notice,
        "findings": [provider_worker._jsonable(asdict(item)) for item in result.findings],  # pyright: ignore[reportPrivateUsage]
    }
    size = len(json.dumps(frame, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    return result, size


def result_for(report: ValidationReport, provider_id: str) -> ProviderOperationResult:
    matches = [item for item in report.results if item.provider_id == provider_id]
    assert len(matches) == 1
    return matches[0]


def test_validate_repo_returns_every_finding_when_the_lint_frame_overflows(
    tmp_path: Path,
) -> None:
    repo, distribution = consumer(tmp_path)
    names = write_corpus(repo, _DOCUMENTS, _LINES_PER_DOCUMENT)
    expected, whole = reference(repo, distribution, ProviderOperation.LINT)
    assert whole > RESULT_LIMIT_BYTES
    for name in names:
        assert reference(repo, distribution, ProviderOperation.LINT, only=name)[1] < (
            RESULT_LIMIT_BYTES
        )

    report = validate_repo(distribution, repo)

    lint = result_for(report, "lint")
    assert lint.status == "completed"
    assert lint.findings == tuple(map_finding(item) for item in expected.findings)
    assert lint.output == stable_json(expected.structured_output)
    assert {item.path for item in lint.findings} == set(names)
    # Diagnostics may carry worker identity (DR-008); every other field is stable.
    again = validate_repo(distribution, repo)
    assert [item.model_copy(update={"diagnostics": ""}) for item in again.results] == [
        item.model_copy(update={"diagnostics": ""}) for item in report.results
    ]


def test_validate_repo_recovers_validate_overflow_too(tmp_path: Path) -> None:
    repo, distribution = consumer(tmp_path)
    names = write_corpus(repo, _DOCUMENTS, _LINES_PER_DOCUMENT)
    expected, whole = reference(repo, distribution, ProviderOperation.VALIDATE)
    assert whole > RESULT_LIMIT_BYTES
    for name in names:
        assert reference(repo, distribution, ProviderOperation.VALIDATE, only=name)[1] < (
            RESULT_LIMIT_BYTES
        )

    validate = result_for(validate_repo(distribution, repo), "validate")

    assert validate.status == "completed"
    assert validate.findings == tuple(map_finding(item) for item in expected.findings)


def test_single_document_overflow_is_isolated_and_names_the_document(tmp_path: Path) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    big = "docs/specs/huge.md"
    (repo / big).write_text(placeholder_only_text(99, 2_000), encoding="utf-8")
    observed = reference(repo, distribution, ProviderOperation.LINT, only=big)[1]
    assert observed > RESULT_LIMIT_BYTES
    expected_validate, validate_size = reference(repo, distribution, ProviderOperation.VALIDATE)
    assert validate_size < RESULT_LIMIT_BYTES

    report = validate_repo(distribution, repo)

    lint = result_for(report, "lint")
    assert lint.status == "provider-result-too-large"
    assert lint.findings == ()
    assert big in lint.diagnostics
    assert f"{observed} bytes" in lint.diagnostics
    assert f"{RESULT_LIMIT_BYTES}-byte" in lint.diagnostics
    validate = result_for(report, "validate")
    assert validate.status == "completed"
    assert validate.findings == tuple(map_finding(item) for item in expected_validate.findings)


def test_under_cap_corpus_is_one_unwindowed_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    import project_standards.mcp_services.providers as services

    windows: list[object] = []
    real = services._worker_call  # pyright: ignore[reportPrivateUsage]

    def spy(*args: Any, **kwargs: Any) -> Any:
        windows.append(kwargs.get("window"))
        return real(*args, **kwargs)

    monkeypatch.setattr(services, "_worker_call", spy)

    report = validate_repo(distribution, repo)

    assert result_for(report, "lint").status == "completed"
    assert windows and all(window is None for window in windows)


def test_window_protocol_refuses_a_changed_corpus_and_bad_ranges() -> None:
    built: dict[str, Any] = {"documents": [{"path": f"d{index}.md"} for index in range(3)]}
    whole, context = provider_worker._windowed_input(built, None)  # pyright: ignore[reportPrivateUsage]
    assert whole is built
    assert context is not None
    assert (context.count, context.single_path) == (3, None)

    window, single = provider_worker._windowed_input(  # pyright: ignore[reportPrivateUsage]
        built, {"start": 1, "stop": 2, "corpus_digest": context.digest}
    )
    assert window["documents"] == [{"path": "d1.md"}]
    assert single is not None
    assert single.single_path == "d1.md"

    with pytest.raises(ValueError, match="changed between"):
        provider_worker._windowed_input(  # pyright: ignore[reportPrivateUsage]
            {"documents": [*built["documents"], {"path": "new.md"}]},
            {"start": 0, "stop": 1, "corpus_digest": context.digest},
        )
    for bad in ({"start": 2, "stop": 2}, {"start": 0, "stop": 4}, {"start": True, "stop": 2}):
        with pytest.raises(ValueError, match="outside"):
            provider_worker._windowed_input(  # pyright: ignore[reportPrivateUsage]
                built, {**bad, "corpus_digest": context.digest}
            )
    with pytest.raises(ValueError, match="documents array"):
        provider_worker._windowed_input({"paths": []}, {"start": 0, "stop": 1})  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("extra", [0, 1])
def test_worker_frame_boundary_is_exact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: int
) -> None:
    """A frame of exactly the limit is transported; one byte more is refused."""
    skeleton = json.dumps({"status": "ok", "blob": ""}, ensure_ascii=False).encode("utf-8")
    response = {"status": "ok", "blob": "y" * (RESULT_LIMIT_BYTES - len(skeleton) + extra)}
    context = provider_worker._DocumentContext(7, "sha256:abc", None)  # pyright: ignore[reportPrivateUsage]

    def fake_run(_request: dict[str, Any]) -> tuple[dict[str, Any], object]:
        return response, context

    monkeypatch.setattr(provider_worker, "_run_request_with_context", fake_run)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"{}")))
    # A regular file, not a pipe: nothing drains a pipe in-process, so a frame
    # above the 64 KiB pipe buffer would block `main` forever. `main` owns and
    # closes the descriptor, exactly as the spawned worker does.
    target = tmp_path / "frame"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    assert provider_worker.main([str(descriptor)]) == 0
    raw = target.read_bytes()
    frame = json.loads(raw)
    if extra:
        assert frame["code"] == "provider-result-too-large"
        assert frame["observed"] == RESULT_LIMIT_BYTES + 1
        assert frame["limit"] == RESULT_LIMIT_BYTES
        assert (frame["document_count"], frame["corpus_digest"]) == (7, "sha256:abc")
    else:
        assert len(raw) == RESULT_LIMIT_BYTES
        assert frame == response
