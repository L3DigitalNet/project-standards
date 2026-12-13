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
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pytest

import project_standards.mcp_services.providers as services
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
# Measured MCP lint frame: about 90 KB per 100 lines, so each 200-line document
# fits while two together overflow (both asserted where used).
_TWO_DOCUMENT_LINES = 200


@dataclass(frozen=True, slots=True)
class Call:
    provider_id: str
    window: dict[str, Any] | None
    index: int


type Tamper = Callable[[Call, dict[str, Any]], dict[str, Any]]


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
    window: tuple[int, tuple[int, int]] | None = None,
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
    frame: dict[str, object] = {
        "status": "ok",
        "effect": result.effect.value,
        "output": result.structured_output,
        "output_notice": result.output_notice,
        "findings": [provider_worker._jsonable(asdict(item)) for item in result.findings],  # pyright: ignore[reportPrivateUsage]
    }
    if window is not None:
        # A windowed success also echoes its corpus facts; the digest's length is
        # fixed, so a same-length stand-in keeps the measurement byte-exact.
        count, (start, stop) = window
        frame["document_count"] = count
        frame["corpus_digest"] = "sha256:" + "0" * 64
        frame["document_window_echo"] = [start, stop]
        if stop - start == 1 and only is not None:
            frame["document_path"] = only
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
    # Sorted first of three, so splitting reaches it as window [0, 1).
    observed = reference(repo, distribution, ProviderOperation.LINT, only=big, window=(3, (0, 1)))[
        1
    ]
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


def call_log(monkeypatch: pytest.MonkeyPatch, tamper: Tamper | None = None) -> list[Call]:
    """Record every composite worker call; optionally rewrite its response.

    Rewriting the real response stands in for provider bytes that share the
    result descriptor, exercised through the composite recovery path itself.
    """
    calls: list[Call] = []
    real = services._worker_call  # pyright: ignore[reportPrivateUsage]

    def spy(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        selection = args[2]
        window = kwargs.get("window")
        response, diagnostics = real(*args, **kwargs)
        call = Call(selection.declaration.id, window, len(calls))
        calls.append(call)
        if tamper is not None:
            response = tamper(call, dict(response))
        return response, diagnostics

    monkeypatch.setattr(services, "_worker_call", spy)
    return calls


def test_under_cap_corpus_is_exactly_one_unwindowed_call_per_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    calls = call_log(monkeypatch)

    report = validate_repo(distribution, repo)

    assert result_for(report, "lint").status == "completed"
    for provider_id in ("lint", "validate"):
        mine = [call for call in calls if call.provider_id == provider_id]
        assert [call.window for call in mine] == [None]


def two_document_overflow(tmp_path: Path) -> tuple[Path, InstalledDistribution]:
    """Two documents whose lint frames each fit but together overflow (measured)."""
    repo, distribution = consumer(tmp_path)
    names = write_corpus(repo, 2, _TWO_DOCUMENT_LINES)
    assert reference(repo, distribution, ProviderOperation.LINT)[1] > RESULT_LIMIT_BYTES
    for name in names:
        size = reference(repo, distribution, ProviderOperation.LINT, only=name)[1]
        assert size < RESULT_LIMIT_BYTES
    return repo, distribution


def test_recovery_starts_with_the_halves_of_the_refused_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D = 2 costs 2*D - 2 = 2 further calls, never a repeat of the whole corpus."""
    repo, distribution = two_document_overflow(tmp_path)
    calls = call_log(monkeypatch)

    report = validate_repo(distribution, repo)

    assert result_for(report, "lint").status == "completed"
    lint = [call for call in calls if call.provider_id == "lint"]
    assert [None if c.window is None else (c.window["start"], c.window["stop"]) for c in lint] == [
        None,
        (0, 1),
        (1, 2),
    ]


def test_initial_single_document_overflow_names_the_document(tmp_path: Path) -> None:
    repo, distribution = consumer(tmp_path)
    big = "docs/specs/huge.md"
    (repo / big).write_text(placeholder_only_text(99, 2_000), encoding="utf-8")
    observed = reference(repo, distribution, ProviderOperation.LINT)[1]
    assert observed > RESULT_LIMIT_BYTES

    report = validate_repo(distribution, repo)

    lint = result_for(report, "lint")
    assert lint.status == "provider-result-too-large"
    assert big in lint.diagnostics
    assert f"{observed} bytes" in lint.diagnostics
    assert result_for(report, "validate").status == "completed"


def _first_refusal(update: dict[str, Any]) -> Tamper:
    def tamper(call: Call, response: dict[str, Any]) -> dict[str, Any]:
        if call.provider_id == "lint" and call.window is None:
            assert response["code"] == "provider-result-too-large"
            response.update(update)
        return response

    return tamper


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"observed": -1}, id="negative-size"),
        pytest.param({"observed": RESULT_LIMIT_BYTES}, id="size-not-over-limit"),
        pytest.param({"observed": True}, id="boolean-size"),
        pytest.param({"limit": 1}, id="other-limit"),
        pytest.param({"document_count": 0}, id="zero-count"),
        pytest.param({"document_count": "2"}, id="string-count"),
        pytest.param({"corpus_digest": "forged"}, id="malformed-digest"),
    ],
)
def test_malformed_overflow_facts_fail_closed_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, update: dict[str, Any]
) -> None:
    repo, distribution = two_document_overflow(tmp_path)
    calls = call_log(monkeypatch, _first_refusal(update))

    report = validate_repo(distribution, repo)

    lint = result_for(report, "lint")
    assert lint.status == "provider-result-too-large"
    assert lint.findings == ()
    assert [call.window for call in calls if call.provider_id == "lint"] == [None]
    assert result_for(report, "validate").status == "completed"


def test_a_count_below_the_real_corpus_cannot_omit_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A forged count of 2 for a 3-document corpus disagrees with every window."""
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 3, _TWO_DOCUMENT_LINES)
    calls = call_log(monkeypatch, _first_refusal({"document_count": 2}))

    lint = result_for(validate_repo(distribution, repo), "lint")

    assert lint.status == "provider-frame-invalid"
    assert lint.findings == ()
    assert any(call.window is not None for call in calls if call.provider_id == "lint")


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"document_window_echo": [0, 2]}, id="other-window"),
        pytest.param({"corpus_digest": "sha256:" + "0" * 64}, id="other-digest"),
        pytest.param({"document_count": 3}, id="other-count"),
    ],
)
def test_window_results_must_match_the_first_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, update: dict[str, Any]
) -> None:
    repo, distribution = two_document_overflow(tmp_path)

    def tamper(call: Call, response: dict[str, Any]) -> dict[str, Any]:
        if call.provider_id == "lint" and call.window is not None:
            response.update(update)
        return response

    call_log(monkeypatch, tamper)

    report = validate_repo(distribution, repo)

    lint = result_for(report, "lint")
    assert lint.status == "provider-frame-invalid"
    assert lint.findings == ()
    assert result_for(report, "validate").status == "completed"


def test_an_unexpected_merge_error_is_isolated_to_its_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unpaired surrogate cannot be UTF-8 encoded for the merge sort."""
    repo, distribution = two_document_overflow(tmp_path)

    def tamper(call: Call, response: dict[str, Any]) -> dict[str, Any]:
        if call.provider_id == "lint" and call.window is not None:
            output = dict(response["output"])
            output["findings"] = [*output["findings"], {"path": "\ud800", "identity": "x"}]
            response["output"] = output
        return response

    call_log(monkeypatch, tamper)

    report = validate_repo(distribution, repo)

    assert result_for(report, "lint").status == "provider-invocation-failed"
    assert result_for(report, "validate").status == "completed"
    assert result_for(report, "validate").findings


@pytest.mark.parametrize("code", ["completed", "made-up-code"])
def test_worker_codes_outside_the_taxonomy_are_never_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)

    def tamper(call: Call, response: dict[str, Any]) -> dict[str, Any]:
        if call.provider_id == "lint":
            return {"status": "error", "code": code, "detail": "forged"}
        return response

    call_log(monkeypatch, tamper)

    report = validate_repo(distribution, repo)

    assert result_for(report, "lint").status == "provider-invocation-failed"
    assert result_for(report, "validate").status == "completed"


def test_window_protocol_refuses_changes_ineligible_providers_and_null() -> None:
    absent = provider_worker._ABSENT  # pyright: ignore[reportPrivateUsage]
    windowed = provider_worker._windowed_input  # pyright: ignore[reportPrivateUsage]
    built: dict[str, Any] = {"documents": [{"path": f"d{index}.md"} for index in range(3)]}
    whole, context = windowed(built, absent, eligible=True, config={"a": 1})
    assert whole is built
    assert context is not None
    assert (context.count, context.single_path, context.window) == (3, None, None)

    window, single = windowed(
        built,
        {"start": 1, "stop": 2, "corpus_digest": context.digest},
        eligible=True,
        config={"a": 1},
    )
    assert window["documents"] == [{"path": "d1.md"}]
    assert single is not None
    assert (single.single_path, single.window) == ("d1.md", (1, 2))

    with pytest.raises(ValueError, match="changed between"):
        windowed(
            {"documents": [*built["documents"], {"path": "new.md"}]},
            {"start": 0, "stop": 1, "corpus_digest": context.digest},
            eligible=True,
            config={"a": 1},
        )
    # The effective configuration is part of the digest, not only the documents.
    with pytest.raises(ValueError, match="changed between"):
        windowed(
            built,
            {"start": 0, "stop": 1, "corpus_digest": context.digest},
            eligible=True,
            config={"a": 2},
        )
    for bad in ({"start": 2, "stop": 2}, {"start": 0, "stop": 4}, {"start": True, "stop": 2}):
        with pytest.raises(ValueError, match="outside"):
            windowed(built, {**bad, "corpus_digest": context.digest}, eligible=True)
    with pytest.raises(ValueError, match="refused for this provider"):
        windowed(built, {"start": 0, "stop": 1}, eligible=False)
    with pytest.raises(ValueError, match="not null"):
        windowed(built, None, eligible=True)
    assert windowed(built, absent, eligible=False) == (built, None)


def test_an_oversized_failure_keeps_its_own_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure is bounded, never reclassified as a recoverable overflow (TR1)."""

    def fail(_request: dict[str, Any]) -> tuple[dict[str, Any], object]:
        raise ValueError("boom " + "x" * 400_000)

    monkeypatch.setattr(provider_worker, "_run_request_with_context", fail)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"{}")))
    target = tmp_path / "frame"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    assert provider_worker.main([str(descriptor)]) == 0
    raw = target.read_bytes()

    frame = json.loads(raw)
    assert len(raw) < RESULT_LIMIT_BYTES
    assert (frame["status"], frame["code"], frame["kind"]) == (
        "error",
        "provider-invocation-failed",
        "ValueError",
    )
    assert frame["detail"].startswith("boom ")
    assert "further failure characters omitted" in frame["detail"]


@pytest.mark.parametrize("extra", [0, 1])
def test_worker_frame_boundary_is_exact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: int
) -> None:
    """A frame of exactly the limit is transported; one byte more is refused."""
    skeleton = json.dumps({"status": "ok", "blob": ""}, ensure_ascii=False).encode("utf-8")
    response = {"status": "ok", "blob": "y" * (RESULT_LIMIT_BYTES - len(skeleton) + extra)}
    context = provider_worker._DocumentContext(7, "sha256:" + "a" * 64, None)  # pyright: ignore[reportPrivateUsage]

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
        assert (frame["document_count"], frame["corpus_digest"]) == (7, "sha256:" + "a" * 64)
        assert frame["kind"] == "ResultTooLarge"
    else:
        assert len(raw) == RESULT_LIMIT_BYTES
        assert frame == response
