"""Regression tests for spec lint/validate overflow recovery (issue #257).

The provider result bound (`RESULT_LIMIT_BYTES`, ADR 0025) caps one result
frame. These tests pin that a corpus whose *measured* serialized frame crosses
that bound still reports every finding, while the bound itself, the fast path,
and fail-closed behaviour stay unchanged. Sizes are measured from the real
provider output, never assumed from a finding count, because finding strings
have no schema length bound.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import project_standards.specs.cli as spec_cli
from project_standards.control_plane import provider_subprocess
from project_standards.control_plane.bootstrap import initialize_control_plane
from project_standards.control_plane.command_resolution import selected_command
from project_standards.control_plane.diagnostics import ControlPlaneError
from project_standards.control_plane.distribution import InstalledDistribution
from project_standards.control_plane.locking import LockMode
from project_standards.control_plane.provider_subprocess import (
    RESULT_LIMIT_BYTES,
    ProviderResultTooLargeError,
)
from project_standards.control_plane.provider_worker import authoritative_provider_input
from project_standards.control_plane.providers import (
    ProviderInvocation,
    ProviderResult,
    ProviderResultTooLarge,
    invoke_provider,
    invoke_provider_in_child,
)
from project_standards.package_contract.payload import JsonObject, JsonValue, ProviderOperation
from project_standards.specs.cli import run
from tests.test_spec_selected_routing import (
    _enable_selected,  # pyright: ignore[reportPrivateUsage]
    _installed_distribution,  # pyright: ignore[reportPrivateUsage]
)

_LATEST = "1.11"
# Every unknown `## 9NN.` heading yields one validate SV-SECTION finding and
# every placeholder line one lint SL-PLACEHOLDER finding, so one generator can
# push both operations past the bound with documents that each still fit.
_LINES_PER_DOCUMENT = 450
_DOCUMENTS = 6
_OVERSIZED_LINES = 2_400


def spec_text(number: int, lines: int) -> str:
    body = "".join(
        f"## {900 + index}. Unknown section {index}\n<fill in section {index}>\n"
        for index in range(lines)
    )
    return (
        f"---\nspec_id: SPEC-{number:04d}\nprofile: light\nstatus: draft\n---\n"
        f"# Synthetic {number}\n{body}"
    )


def consumer(tmp_path: Path, version: str = _LATEST) -> tuple[Path, InstalledDistribution]:
    repo = tmp_path / "consumer"
    repo.mkdir()
    distribution = _installed_distribution(tmp_path, version=version)
    initialize_control_plane(repo, "5", distribution=distribution)
    _enable_selected(repo, distribution)
    (repo / "docs/specs").mkdir(parents=True)
    return repo, distribution


def write_corpus(repo: Path, documents: int, lines: int) -> list[str]:
    names: list[str] = []
    for number in range(documents):
        name = f"docs/specs/spec-{number:02d}.md"
        (repo / name).write_text(spec_text(number, lines), encoding="utf-8")
        names.append(name)
    return names


def measured_frame_bytes(
    repo: Path,
    distribution: InstalledDistribution,
    operation: ProviderOperation,
    only: str | None = None,
) -> int:
    """Return the exact byte length of the direct-dispatch result frame.

    Mirrors `provider_worker._run_python_capsule`'s response and `main`'s
    serialization, executed in-process so the measurement itself is not capped.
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
        "output_notice": None,
        "findings": [],
    }
    return len(json.dumps(frame, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def run_cli(
    argv: list[str],
    repo: Path,
    distribution: InstalledDistribution,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str, str]:
    code = run(argv, repo=repo, distribution=distribution)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def forced_split(monkeypatch: pytest.MonkeyPatch, *, fail_on_call: int | None = None) -> list[int]:
    """Make every multi-document call overflow, delegating single documents.

    Lets merge semantics be compared against an uncapped single call at a few
    KB instead of a few hundred, and records each call's batch size.
    """
    sizes: list[int] = []
    real: Callable[[ProviderInvocation], ProviderResult] = invoke_provider

    def fake(invocation: ProviderInvocation) -> ProviderResult:
        documents = invocation.snapshots["documents"]
        assert isinstance(documents, list)
        sizes.append(len(documents))
        if fail_on_call is not None and len(sizes) == fail_on_call:
            raise ControlPlaneError("provider failed with ValueError (synthetic)")
        if len(documents) > 1:
            raise ProviderResultTooLarge(
                ProviderResultTooLargeError(RESULT_LIMIT_BYTES + 1, exact=True), recoverable=True
            )
        return real(invocation)

    monkeypatch.setattr(spec_cli, "invoke_provider", fake)
    return sizes


@pytest.mark.parametrize("verb", ["lint", "validate"])
def test_aggregate_overflow_reports_every_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], verb: str
) -> None:
    repo, distribution = consumer(tmp_path)
    names = write_corpus(repo, _DOCUMENTS, _LINES_PER_DOCUMENT)
    operation = ProviderOperation(verb)
    # The real crossing, measured: the whole corpus overflows while each fits.
    assert measured_frame_bytes(repo, distribution, operation) > RESULT_LIMIT_BYTES
    for name in names:
        assert measured_frame_bytes(repo, distribution, operation, only=name) < RESULT_LIMIT_BYTES
    # This is the pre-#257 failure: one whole-corpus call is refused by type.
    with selected_command(
        repo, "project-spec", distribution, mode=LockMode.READ, require_reconciled=False
    ) as selected:
        assert selected is not None
        built = authoritative_provider_input(selected, operation, provider_id=verb)
        assert built is not None
        with pytest.raises(ProviderResultTooLarge) as refused:
            invoke_provider(
                ProviderInvocation(
                    repo=selected.repo,
                    payload=selected.payload,
                    standard_id="project-spec",
                    version=selected.resolved,
                    provider_id=verb,
                    operation=operation,
                    effective_config=selected.effective_config,
                    snapshots=built,
                )
            )
    assert refused.value.exact
    assert refused.value.observed == measured_frame_bytes(repo, distribution, operation)

    code, out, err = run_cli([verb, "--strict", "--json"], repo, distribution, capsys)
    assert (code, err) == (1, "")
    merged = json.loads(out)

    per_file: list[JsonValue] = []
    for name in names:
        single_code, single_out, _ = run_cli([verb, "--json", name], repo, distribution, capsys)
        assert single_code == (0 if verb == "lint" else 1)
        per_file.extend(json.loads(single_out))
    assert merged == per_file
    assert [item["file"] for item in merged] == names
    assert all(item["findings"] for item in merged)

    again = run_cli([verb, "--strict", "--json"], repo, distribution, capsys)
    assert again == (1, out, "")


def test_aggregate_overflow_non_strict_lint_exits_zero_with_text_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, distribution = consumer(tmp_path)
    names = write_corpus(repo, _DOCUMENTS, _LINES_PER_DOCUMENT)

    code, out, err = run_cli(["lint"], repo, distribution, capsys)

    assert (code, err) == (0, "")
    for name in names:
        assert f"WARN {name}" in out
    assert out.count("[SL-PLACEHOLDER]") == _DOCUMENTS * _LINES_PER_DOCUMENT


@pytest.mark.parametrize("verb", ["lint", "validate"])
def test_under_cap_corpus_takes_the_single_call_fast_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    verb: str,
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 3, 5)
    sizes: list[int] = []
    real = invoke_provider

    def counting(invocation: ProviderInvocation) -> ProviderResult:
        documents = invocation.snapshots["documents"]
        assert isinstance(documents, list)
        sizes.append(len(documents))
        return real(invocation)

    def no_merge(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("an under-cap corpus reached the chunk merge")

    monkeypatch.setattr(spec_cli, "invoke_provider", counting)
    monkeypatch.setattr(spec_cli, "_merged_chunks", no_merge)

    code, out, _err = run_cli([verb, "--json"], repo, distribution, capsys)

    assert sizes == [3]
    assert code in {0, 1}
    assert len(json.loads(out)) == 3


@pytest.mark.parametrize("version", ["1.1", _LATEST])
@pytest.mark.parametrize("verb", ["lint", "validate"])
def test_forced_split_merge_equals_the_uncapped_single_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    version: str,
    verb: str,
) -> None:
    """Covers repeated explicit paths and payloads that omit `checks` (1.1)."""
    repo, distribution = consumer(tmp_path, version)
    names = write_corpus(repo, 4, 3)
    # Named twice, sorted adjacent, and split across chunks by the bisection
    # (index 1 and 2 of five), so a plain concatenation would interleave wrongly.
    argv = [verb, "--json", names[0], names[1], names[1], names[2], names[3]]
    for flags in ([], ["--strict"]):
        reference = run_cli([*argv, *flags], repo, distribution, capsys)
        with monkeypatch.context() as patch:
            sizes = forced_split(patch)
            split = run_cli([*argv, *flags], repo, distribution, capsys)
        assert split == reference
        assert sizes[0] == 5
        assert sizes.count(1) == 5
    text_reference = run_cli([verb, *argv[2:]], repo, distribution, capsys)
    with monkeypatch.context() as patch:
        forced_split(patch)
        assert run_cli([verb, *argv[2:]], repo, distribution, capsys) == text_reference
    if version == "1.1":
        assert "checks" not in json.loads(reference[1])[0]


def test_mid_sequence_failure_exits_two_with_no_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 4, 3)
    # Call 1 is the whole corpus, 2 the first half, 3 its first document: the
    # failure lands after one chunk has already succeeded.
    forced_split(monkeypatch, fail_on_call=4)

    code, out, err = run_cli(["lint", "--strict", "--json"], repo, distribution, capsys)

    assert (code, out) == (2, "")
    assert "ValueError" in err


@pytest.mark.parametrize("verb", ["lint", "validate"])
def test_single_document_overflow_names_file_size_and_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], verb: str
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    big = "docs/specs/spec-99.md"
    (repo / big).write_text(spec_text(99, _OVERSIZED_LINES), encoding="utf-8")
    observed = measured_frame_bytes(repo, distribution, ProviderOperation(verb), only=big)
    assert observed > RESULT_LIMIT_BYTES

    # Text mode included: a measured overflow that ends the run prints nothing.
    for flags in ([], ["--strict"], ["--json"], ["--json", "--strict"]):
        code, out, err = run_cli([verb, *flags], repo, distribution, capsys)
        assert (code, out) == (2, "")
        assert big in err
        assert f"{observed} bytes" in err
        assert f"{RESULT_LIMIT_BYTES}-byte" in err


def test_misbehaving_oversized_frame_fails_closed_with_the_typed_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Oversized bytes that are not a result are refused before decoding."""
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    monkeypatch.setattr(
        provider_subprocess,
        "_PYTHON_WORKER_BOOTSTRAP",
        "import os, sys\nos.write(int(sys.argv[1]), b'x' * 400000)\nos._exit(0)\n",
    )

    calls = counted(monkeypatch)

    code, out, err = run_cli(["lint", "--strict", "--json"], repo, distribution, capsys)

    assert (code, out) == (2, "")
    assert "at least" in err
    assert f"{RESULT_LIMIT_BYTES}-byte" in err
    # The parent's own refusal is never recoverable: no split, no retry.
    assert calls == [2]


def test_chunks_reporting_different_checks_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    calls: list[int] = []
    real = invoke_provider

    def fake(invocation: ProviderInvocation) -> ProviderResult:
        calls.append(1)
        documents = invocation.snapshots["documents"]
        assert isinstance(documents, list)
        if len(documents) > 1:
            raise ProviderResultTooLarge(
                ProviderResultTooLargeError(RESULT_LIMIT_BYTES + 1, exact=True), recoverable=True
            )
        result = real(invocation)
        if len(calls) == 3:
            output: JsonObject = dict(result.structured_output or {})
            output["checks"] = ["shared-boilerplate"]
            return ProviderResult(
                result.effect,
                findings=result.findings,
                output_notice=result.output_notice,
                structured_output=output,
            )
        return result

    monkeypatch.setattr(spec_cli, "invoke_provider", fake)

    code, out, err = run_cli(["lint", "--json"], repo, distribution, capsys)

    assert (code, out) == (2, "")
    assert "different checks" in err


def counted(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the batch size of every real provider call the CLI makes."""
    sizes: list[int] = []
    real = invoke_provider

    def spy(invocation: ProviderInvocation) -> ProviderResult:
        documents = invocation.snapshots["documents"]
        assert isinstance(documents, list)
        sizes.append(len(documents))
        return real(invocation)

    monkeypatch.setattr(spec_cli, "invoke_provider", spy)
    return sizes


def test_the_transport_cap_is_the_adr_value() -> None:
    # A literal, not the imported constant: a coordinated change to the cap and
    # the tests derived from it must still fail here (ADR 0025 / ADR 0030).
    assert RESULT_LIMIT_BYTES == 262_144


# Replaces the worker bootstrap with the real worker whose provider fails with a
# message larger than the cap on every multi-document batch, and succeeds alone.
_FAILING_BATCH_BOOTSTRAP = (
    "import project_standards.control_plane.provider_worker as worker\n"
    "real = worker._run_python_capsule\n"
    "def patched(request):\n"
    "    if len(request['capsule']['input']['snapshots']['documents']) > 1:\n"
    "        raise ValueError('boom ' + 'x' * 400000)\n"
    "    return real(request)\n"
    "worker._run_python_capsule = patched\n"
    "raise SystemExit(worker.main())\n"
)


@pytest.mark.parametrize("flags", [["--json"], ["--strict"]])
def test_an_oversized_provider_failure_is_never_recovered_into_a_clean_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    monkeypatch.setattr(provider_subprocess, "_PYTHON_WORKER_BOOTSTRAP", _FAILING_BATCH_BOOTSTRAP)
    calls = counted(monkeypatch)

    code, out, err = run_cli(["lint", *flags], repo, distribution, capsys)

    assert (code, out) == (2, "")
    assert "boom" in err
    assert "transport limit" not in err
    assert calls == [2]


@pytest.mark.parametrize(
    "frame",
    [
        pytest.param({"observed": False}, id="boolean-size"),
        pytest.param({"observed": -1}, id="negative-size"),
        pytest.param({"observed": 10}, id="size-under-limit"),
        pytest.param({"observed": 999_999, "limit": 1}, id="other-limit"),
        pytest.param({"observed": 999_999, "kind": "Forged"}, id="other-kind"),
    ],
)
def test_malformed_worker_overflow_fails_closed_without_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    frame: dict[str, object],
) -> None:
    repo, distribution = consumer(tmp_path)
    write_corpus(repo, 2, 3)
    forged = json.dumps(
        {
            "status": "error",
            "code": "provider-result-too-large",
            "kind": "ResultTooLarge",
            "limit": RESULT_LIMIT_BYTES,
            **frame,
        }
    )
    monkeypatch.setattr(
        provider_subprocess,
        "_PYTHON_WORKER_BOOTSTRAP",
        f"import os, sys\nos.write(int(sys.argv[1]), {forged.encode()!r})\nos._exit(0)\n",
    )
    calls = counted(monkeypatch)

    code, out, err = run_cli(["lint", "--json"], repo, distribution, capsys)

    assert (code, out) == (2, "")
    assert "at least" in err
    assert calls == [2]


def test_upgrade_json_keeps_its_envelope_for_a_single_document_overflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, distribution = consumer(tmp_path)
    big = "docs/specs/huge.md"
    (repo / big).write_text(spec_text(99, _OVERSIZED_LINES), encoding="utf-8")

    code, out, err = run_cli(
        ["upgrade", big, "--to", "standard", "--json"], repo, distribution, capsys
    )

    assert code == 2
    assert err == ""
    envelope = json.loads(out)
    assert (envelope["ok"], envelope["code"]) == (False, "config_error")
    assert big in envelope["error"]
    assert f"{RESULT_LIMIT_BYTES}-byte" in envelope["error"]
