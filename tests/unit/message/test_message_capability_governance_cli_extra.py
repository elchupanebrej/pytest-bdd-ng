from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytest_cuke import message_capability_governance_cli as cli
from pytest_cuke.model.message_capability import MessageCapability
from pytest_cuke.model.message_capability_inventory import capability_inventory_to_dict
from pytest_cuke.model.message_converter import make_test_run_finished, make_test_run_started
from pytest_cuke.model.message_types import message_to_dict


def _capability(capability_id: str, **overrides: object) -> MessageCapability:
    values: dict[str, object] = {
        "capability_id": capability_id,
        "baseline_release": "28.0.0",
        "name": "Field",
        "description": "A field.",
        "category": "core",
        "affects": frozenset({"emitted_envelope_payload"}),
        "source_reference": "Envelope.json#/properties/x",
    }
    values.update(overrides)
    return MessageCapability(**values)  # type: ignore[arg-type]


def _write_inventory(
    path: Path,
    baseline: str,
    capabilities: tuple[MessageCapability, ...],
) -> Path:
    path.write_text(
        json.dumps(capability_inventory_to_dict(capabilities, baseline_release=baseline)),
        encoding="utf-8",
    )
    return path


def _write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_messages(path: Path) -> Path:
    messages = (make_test_run_started(1), make_test_run_finished(2))
    path.write_text(
        "".join(json.dumps(message_to_dict(message)) + "\n" for message in messages),
        encoding="utf-8",
    )
    return path


def test_inventory_loading_reports_missing_malformed_and_untyped_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["checklist", "--capabilities", str(tmp_path / "missing.json")]) == 2
    assert "cannot read capability inventory" in capsys.readouterr().err

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{not-json", encoding="utf-8")
    assert cli.main(["checklist", "--capabilities", str(malformed)]) == 2
    assert "cannot read capability inventory" in capsys.readouterr().err

    array_payload = _write_json(tmp_path / "array.json", [])
    assert cli.main(["checklist", "--capabilities", str(array_payload)]) == 2
    assert "capability inventory must be a JSON object" in capsys.readouterr().err

    missing_baseline = _write_json(tmp_path / "no-baseline.json", {"capabilities": []})
    assert cli.main(["checklist", "--capabilities", str(missing_baseline)]) == 2
    assert "capability inventory is missing baseline_release" in capsys.readouterr().err


def test_validate_decision_writes_stdout_and_creates_output_parent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    decisions_file = _write_json(
        tmp_path / "decisions.json",
        [{"capability_id": "attachment.body", "status": "Implemented", "release_target": "28.0.0"}],
    )
    expected = {
        "decisions": [
            {
                "capability_id": "attachment.body",
                "release_target": "28.0.0",
                "status": "Implemented",
            }
        ]
    }

    assert cli.main(["validate-decision", "--input", str(decisions_file)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == expected

    output = tmp_path / "nested" / "dir" / "normalized.json"
    assert (
        cli.main(
            ["validate-decision", "--input", str(decisions_file), "--output", str(output)]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert json.loads(output.read_text(encoding="utf-8")) == expected


def test_write_failures_report_errors_and_clean_staging_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decisions_file = _write_json(
        tmp_path / "decisions.json",
        [{"capability_id": "attachment.body", "status": "Implemented"}],
    )
    blocking_parent = tmp_path / "blocking-file"
    blocking_parent.write_text("x", encoding="utf-8")
    output_under_file = blocking_parent / "out.json"

    assert (
        cli.main(
            [
                "validate-decision",
                "--input",
                str(decisions_file),
                "--output",
                str(output_under_file),
            ]
        )
        == 2
    )
    assert "cannot write output" in capsys.readouterr().err

    destination = tmp_path / "out.json"
    real_replace = os.replace

    def failing_replace(source: object, target: object) -> None:
        if Path(source).name.startswith(".out.json."):  # type: ignore[arg-type]
            raise OSError("disk full")
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(cli.os, "replace", failing_replace)
    assert (
        cli.main(
            [
                "validate-decision",
                "--input",
                str(decisions_file),
                "--output",
                str(destination),
            ]
        )
        == 2
    )
    assert "cannot write output" in capsys.readouterr().err
    assert not destination.exists()
    assert not [path for path in tmp_path.iterdir() if path.name.startswith(".out.json.")]


def test_output_alias_rejection_checks_resolved_and_samefile_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decisions_file = _write_json(
        tmp_path / "decisions.json",
        [{"capability_id": "attachment.body", "status": "Implemented"}],
    )
    original = decisions_file.read_text(encoding="utf-8")

    assert (
        cli.main(
            [
                "validate-decision",
                "--input",
                str(decisions_file),
                "--output",
                str(decisions_file),
            ]
        )
        == 2
    )
    assert "resolves to input file" in capsys.readouterr().err
    assert decisions_file.read_text(encoding="utf-8") == original

    hardlink = tmp_path / "hardlink.json"
    os.link(decisions_file, hardlink)
    assert (
        cli.main(
            [
                "validate-decision",
                "--input",
                str(decisions_file),
                "--output",
                str(hardlink),
            ]
        )
        == 2
    )
    assert "resolves to input file" in capsys.readouterr().err

    distinct_output = _write_json(tmp_path / "output.json", {"decisions": []})

    def failing_samefile(first: object, second: object) -> bool:
        raise OSError("stat failed")

    monkeypatch.setattr(cli.os.path, "samefile", failing_samefile)
    assert (
        cli.main(
            [
                "validate-decision",
                "--input",
                str(decisions_file),
                "--output",
                str(distinct_output),
            ]
        )
        == 2
    )
    assert "cannot compare output path" in capsys.readouterr().err


def test_baseline_diff_loading_validates_shape_and_fields(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inventory = _write_inventory(
        tmp_path / "inventory.json",
        "28.0.0",
        (_capability("attachment.body"),),
    )
    invalid_cases = [
        ([], "baseline diff must be a JSON object"),
        ({"previous_baseline": "27.0.0"}, "baseline diff is missing required baseline metadata"),
        (
            {
                "previous_baseline": "27.0.0",
                "current_baseline": "28.0.0",
                "added_capability_ids": "nope",
            },
            "baseline diff field 'added_capability_ids' must be an array of strings",
        ),
        (
            {
                "previous_baseline": "27.0.0",
                "current_baseline": "28.0.0",
                "changed_capability_ids": ["ok", 3],
            },
            "baseline diff field 'changed_capability_ids' must be an array of strings",
        ),
    ]
    for index, (payload, pattern) in enumerate(invalid_cases):
        diff_file = _write_json(tmp_path / f"bad-diff-{index}.json", payload)
        exit_code = cli.main(
            [
                "checklist",
                "--capabilities",
                str(inventory),
                "--baseline-diff",
                str(diff_file),
            ]
        )
        assert exit_code == 2
        assert pattern in capsys.readouterr().err

    valid_diff = _write_json(
        tmp_path / "valid-diff.json",
        {
            "previous_baseline": "27.0.0",
            "current_baseline": "28.0.0",
            "added_capability_ids": ["attachment.body"],
            "changed_decision_ids": ["attachment.body@28.0.0"],
        },
    )
    exit_code = cli.main(
        [
            "checklist",
            "--capabilities",
            str(inventory),
            "--baseline-diff",
            str(valid_diff),
            "--format",
            "json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["baseline_release"] == "28.0.0"
    assert payload["entries"][0]["delta"] == "added"

    defaults_diff = _write_json(
        tmp_path / "defaults-diff.json",
        {"previous_baseline": "27.0.0", "current_baseline": "28.0.0"},
    )
    assert (
        cli.main(
            [
                "checklist",
                "--capabilities",
                str(inventory),
                "--baseline-diff",
                str(defaults_diff),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["entries"][0]["delta"] == "unchanged"


def test_checklist_json_and_markdown_include_decisions_and_scope(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inventory = _write_inventory(
        tmp_path / "inventory.json",
        "28.0.0",
        (
            _capability("attachment.body"),
            _capability("attachment.hidden", affects=frozenset()),
        ),
    )
    decisions = _write_json(
        tmp_path / "decisions.json",
        {
            "decisions": [
                {
                    "capability_id": "attachment.body",
                    "status": "Implemented",
                    "release_target": "28.0.0",
                    "comment": "done",
                }
            ]
        },
    )
    scope = tmp_path / "scope.txt"
    scope.write_text("# required\n\nattachment.body\n", encoding="utf-8")

    assert (
        cli.main(
            [
                "checklist",
                "--capabilities",
                str(inventory),
                "--decisions",
                str(decisions),
                "--mandatory-capabilities-file",
                str(scope),
                "--format",
                "json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["baseline_release"] == "28.0.0"
    assert [entry["capability_id"] for entry in payload["entries"]] == ["attachment.body"]
    assert payload["entries"][0]["status"] == "Implemented"
    assert payload["entries"][0]["delta"] == "unchanged"
    assert payload["entries"][0]["release_blocker"] is False
    assert payload["summary"] == {"total_capabilities": 1, "unresolved_blockers": 0}

    assert (
        cli.main(
            [
                "checklist",
                "--capabilities",
                str(inventory),
                "--decisions",
                str(decisions),
                "--mandatory-capabilities-file",
                str(scope),
                "--format",
                "markdown",
            ]
        )
        == 0
    )
    markdown = capsys.readouterr().out
    assert markdown.startswith("# Cucumber Messages 28.0.0 governance checklist\n")
    assert "Baseline: `28.0.0`" in markdown
    assert "| `attachment.body` | Implemented | unchanged | no | done |" in markdown


def test_diff_command_reports_changes_and_rejects_baseline_mismatches(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = _write_inventory(
        tmp_path / "previous.json",
        "27.0.0",
        (
            _capability("attachment.a", description="old", baseline_release="27.0.0"),
            _capability("attachment.old_only", baseline_release="27.0.0"),
        ),
    )
    current = _write_inventory(
        tmp_path / "current.json",
        "28.0.0",
        (
            _capability("attachment.a", description="new"),
            _capability("attachment.new_only"),
        ),
    )
    previous_decisions = _write_json(
        tmp_path / "previous-decisions.json",
        [
            {"capability_id": "attachment.a", "status": "Implemented", "release_target": "next-release"},
            {"capability_id": "attachment.removed_decision", "status": "Implemented"},
        ],
    )
    current_decisions = _write_json(
        tmp_path / "current-decisions.json",
        [
            {
                "capability_id": "attachment.a",
                "status": "Partly-Applicable",
                "release_target": "next-release",
                "comment": "partial language/runtime model support",
                "decision_owner": "owner",
                "evidence_refs": ["test://fixture"],
                "reviewed_at": "2026-11-01T00:00:00+00:00",
            },
            {"capability_id": "attachment.added_decision", "status": "Implemented"},
        ],
    )

    assert (
        cli.main(
            [
                "diff",
                "--previous-baseline",
                "27.0.0",
                "--current-baseline",
                "28.0.0",
                "--previous",
                str(previous),
                "--current",
                str(current),
                "--previous-decisions",
                str(previous_decisions),
                "--current-decisions",
                str(current_decisions),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["previous_baseline"] == "27.0.0"
    assert payload["current_baseline"] == "28.0.0"
    assert payload["added_capability_ids"] == ["attachment.new_only"]
    assert payload["changed_capability_ids"] == ["attachment.a"]
    assert payload["removed_capability_ids"] == ["attachment.old_only"]
    assert payload["added_decision_ids"] == ["attachment.added_decision@next-release"]
    assert payload["changed_decision_ids"] == ["attachment.a@next-release"]
    assert payload["removed_decision_ids"] == ["attachment.removed_decision@next-release"]

    mismatch_previous = cli.main(
        [
            "diff",
            "--previous-baseline",
            "26.0.0",
            "--current-baseline",
            "28.0.0",
            "--previous",
            str(previous),
            "--current",
            str(current),
        ]
    )
    assert mismatch_previous == 2
    assert "previous inventory baseline '27.0.0' does not match requested '26.0.0'" in capsys.readouterr().err

    mismatch_current = cli.main(
        [
            "diff",
            "--previous-baseline",
            "27.0.0",
            "--current-baseline",
            "29.0.0",
            "--previous",
            str(previous),
            "--current",
            str(current),
        ]
    )
    assert mismatch_current == 2
    assert "current inventory baseline '28.0.0' does not match requested '29.0.0'" in capsys.readouterr().err


def test_sync_command_builds_inventory_from_explicit_schema_dir_and_rejects_alias(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    schema_dir = tmp_path / "schemas"
    schema_dir.mkdir()
    envelope = schema_dir / "Envelope.schema.json"
    envelope.write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "testRunStarted": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "inventory.json"

    assert (
        cli.main(
            [
                "sync",
                "--baseline-release",
                "28.0.0",
                "--schema-dir",
                str(schema_dir),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["baseline_release"] == "28.0.0"
    assert [item["capability_id"] for item in payload["capabilities"]] == ["test_run_started.id"]

    original_envelope = envelope.read_text(encoding="utf-8")
    assert (
        cli.main(
            [
                "sync",
                "--baseline-release",
                "28.0.0",
                "--schema-dir",
                str(schema_dir),
                "--output",
                str(envelope),
            ]
        )
        == 2
    )
    assert "resolves to input file" in capsys.readouterr().err
    assert envelope.read_text(encoding="utf-8") == original_envelope


def test_report_rejects_baseline_mismatch_and_reports_installed_inventory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inventory = _write_inventory(
        tmp_path / "inventory.json",
        "28.0.0",
        (_capability("attachment.body"),),
    )
    messages_file = _write_messages(tmp_path / "messages.ndjson")

    exit_code = cli.main(
        [
            "report",
            "--messages-file",
            str(messages_file),
            "--input-kind",
            "runtime",
            "--capabilities",
            str(inventory),
            "--baseline-release",
            "27.0.0",
        ]
    )
    assert exit_code == 2
    assert "requested baseline '27.0.0' does not match inventory baseline '28.0.0'" in capsys.readouterr().err

    exit_code = cli.main(
        [
            "report",
            "--messages-file",
            str(tmp_path / "missing.ndjson"),
            "--input-kind",
            "runtime",
            "--baseline-release",
            "27.0.0",
        ]
    )
    assert exit_code == 2
    assert "baseline '27.0.0' is not available in the installed schemas" in capsys.readouterr().err

    report_output = tmp_path / "installed-report.md"
    exit_code = cli.main(
        [
            "report",
            "--messages-file",
            str(messages_file),
            "--input-kind",
            "synthetic",
            "--format",
            "markdown",
            "--output",
            str(report_output),
        ]
    )
    assert exit_code == 0
    markdown = report_output.read_text(encoding="utf-8")
    assert markdown.startswith("# Cucumber Messages capability report (")
    assert "Observation source: `synthetic`" in markdown
    assert "## Scope" in markdown
    capsys.readouterr()


def test_report_markdown_gate_failure_returns_one_without_stderr_failures(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    capability_id = "test_step_started.test_step_id"
    inventory = _write_inventory(
        tmp_path / "inventory.json",
        "28.0.0",
        (_capability(capability_id),),
    )
    scope = tmp_path / "scope.txt"
    scope.write_text(capability_id + "\n", encoding="utf-8")
    messages_file = _write_messages(tmp_path / "messages.ndjson")
    report_output = tmp_path / "report.md"

    exit_code = cli.main(
        [
            "report",
            "--messages-file",
            str(messages_file),
            "--input-kind",
            "runtime",
            "--capabilities",
            str(inventory),
            "--mandatory-capabilities-file",
            str(scope),
            "--require-fully-governed",
            "--format",
            "markdown",
            "--output",
            str(report_output),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.err == ""
    markdown = report_output.read_text(encoding="utf-8")
    assert "## Gate result" in markdown
    assert "\nFailed\n" in markdown
    assert capability_id in markdown


def test_format_report_handles_empty_observed_fields_and_proof_fields() -> None:
    report: dict[str, object] = {
        "baseline_release": "28.0.0",
        "summary": {"total": 2, "unresolved": 1},
        "scope": {"mandatory_capability_ids": [], "runtime_required_capability_ids": []},
        "observations": {"source_kind": "runtime", "record_count": 0, "capability_ids": []},
        "decisions": [
            {
                "capability_id": "attachment.a",
                "release_target": "28.0.0",
                "status": "Pending",
                "comment": "line|one\nline two",
            },
            {
                "capability_id": "attachment.b",
                "release_target": "28.0.0",
                "status": "Partly-Applicable",
                "decision_owner": "owner",
                "reviewed_at": "2026-11-01T00:00:00+00:00",
                "evidence_refs": ["ref-1", "ref-2"],
                "hard_limitation": "limit|value",
                "recheck_trigger": "next release",
            },
        ],
        "gates": {"passed": False, "failures": ["attachment.a is unresolved"]},
        "capabilities": [
            {
                "capability_id": "attachment.a",
                "status": "Pending",
                "observed_runtime": False,
                "observed_sample": False,
            }
        ],
    }

    markdown = cli._format_report(report, "markdown")

    assert "# Cucumber Messages capability report (28.0.0)" in markdown
    assert "- Total: 2" in markdown
    assert "## Scope" in markdown
    assert "## Observed fields" in markdown
    assert "- None" in markdown
    assert "| `attachment.a` | 28.0.0 | Pending | line\\|one line two |" in markdown
    assert "### Proof for `attachment.b`" in markdown
    assert "### Proof for `attachment.a`" not in markdown
    assert "- `decision_owner`: owner" in markdown
    assert "- `evidence_refs`: ref-1, ref-2" in markdown
    assert "- `hard_limitation`: limit\\|value" in markdown
    assert "- `recheck_trigger`: next release" in markdown
    assert "Failed" in markdown
    assert "- attachment.a is unresolved" in markdown
    assert "| `attachment.a` | Pending | no | no |" in markdown
    assert json.loads(cli._format_report(report, "json")) == report


def test_unknown_capability_command_returns_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(ValueError, match="unknown capability governance command: bogus"):
        cli._run_action(SimpleNamespace(capability_command="bogus"))

    exit_code = cli.run_capability_governance_command(
        SimpleNamespace(capability_command="bogus", output=None)
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "cuke messages capabilities bogus: error: unknown capability governance command: bogus" in captured.err
