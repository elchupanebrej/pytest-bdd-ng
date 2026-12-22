from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from pytest_cuke import heading_validation_cli


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("features_dir")
    heading_validation_cli.configure_validation_parser(parser)
    return parser


def _features_dir(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "features"
    root.mkdir(parents=True)
    for name, content in files.items():
        (root / name).write_text(content, encoding="utf-8")
    return root


def test_validation_parser_defaults_and_options() -> None:
    parser = _parser()

    defaults = parser.parse_args(["features"])
    assert defaults.features_dir == "features"
    assert defaults.include_patterns is None
    assert defaults.json is False
    assert defaults.baseline_audit is False
    assert defaults.policy is False
    assert defaults.fail_on_violation is True

    configured = parser.parse_args(
        [
            "features",
            "--include-pattern",
            "**/*.feature",
            "--include-pattern",
            "**/*.feature.md",
            "--json",
            "--baseline-audit",
            "--policy",
            "--no-fail-on-violation",
        ]
    )
    assert configured.include_patterns == ["**/*.feature", "**/*.feature.md"]
    assert configured.json is True
    assert configured.baseline_audit is True
    assert configured.policy is True
    assert configured.fail_on_violation is False


def test_validation_policy_mode_emits_policy_json_without_scanning(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    namespace = _parser().parse_args([str(tmp_path / "missing"), "--policy"])

    exit_code = heading_validation_cli.run_validation_command(namespace)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert json.loads(captured.out) == {
        "policy_id": "feature-heading-policy-v1",
        "enforced_heading_types": ["feature", "scenario", "scenario_outline"],
        "trim_whitespace": True,
        "empty_name_is_violation": True,
        "snippet_text_excluded": True,
    }
    assert captured.err == ""


def test_validation_scan_text_and_json_report_passing_and_failing_documents(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _features_dir(
        tmp_path,
        {
            "good.feature": "Feature: Good\n  Scenario: Fine\n",
            "blank.feature": "Feature:   \n  Scenario: \n",
        },
    )

    passing = _parser().parse_args([str(root), "--include-pattern", "good.feature"])
    assert heading_validation_cli.run_validation_command(passing) == 0
    assert capsys.readouterr().out == "Heading validation passed for 1 document(s).\n"

    passing_json = _parser().parse_args([str(root), "--include-pattern", "good.feature", "--json"])
    assert heading_validation_cli.run_validation_command(passing_json) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "pass"
    assert payload["documents_scanned"] == 1
    assert payload["violations"] == []

    failing = _parser().parse_args([str(root)])
    assert heading_validation_cli.run_validation_command(failing) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("blank.feature:1: feature: EMPTY_HEADING_TITLE: ")
    assert lines[1].startswith("blank.feature:2: scenario: EMPTY_HEADING_TITLE: ")

    failing_json = _parser().parse_args([str(root), "--json"])
    assert heading_validation_cli.run_validation_command(failing_json) == 1
    failed_payload = json.loads(capsys.readouterr().out)
    assert failed_payload["status"] == "fail"
    assert failed_payload["documents_scanned"] == 2
    assert [violation["line"] for violation in failed_payload["violations"]] == [1, 2]

    advisory = _parser().parse_args([str(root), "--no-fail-on-violation"])
    assert heading_validation_cli.run_validation_command(advisory) == 0
    assert "EMPTY_HEADING_TITLE" in capsys.readouterr().out


def test_validation_baseline_audit_text_and_json_status_and_advisory_mode(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    compliant_root = _features_dir(tmp_path / "compliant", {"good.feature": "Feature: Good\n  Scenario: Fine\n"})
    compliant = _parser().parse_args([str(compliant_root), "--baseline-audit"])
    assert heading_validation_cli.run_validation_command(compliant) == 0
    assert (
        capsys.readouterr().out
        == "policy=feature-heading-policy-v1 violations=0 status=pass\n"
    )

    compliant_json = _parser().parse_args([str(compliant_root), "--baseline-audit", "--json"])
    assert heading_validation_cli.run_validation_command(compliant_json) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["policy_id"] == "feature-heading-policy-v1"
    assert payload["violations_count"] == 0
    assert payload["compliant"] is True

    failing_root = _features_dir(tmp_path / "failing", {"blank.feature": "Feature: \n"})
    failing = _parser().parse_args([str(failing_root), "--baseline-audit"])
    assert heading_validation_cli.run_validation_command(failing) == 1
    assert capsys.readouterr().out == "policy=feature-heading-policy-v1 violations=1 status=fail\n"

    advisory = _parser().parse_args(
        [str(failing_root), "--baseline-audit", "--no-fail-on-violation"]
    )
    assert heading_validation_cli.run_validation_command(advisory) == 0
    assert capsys.readouterr().out == "policy=feature-heading-policy-v1 violations=1 status=fail\n"

    failing_json = _parser().parse_args([str(failing_root), "--baseline-audit", "--json"])
    assert heading_validation_cli.run_validation_command(failing_json) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["violations_count"] == 1
    assert payload["compliant"] is False


def test_validation_scan_errors_return_two_in_text_and_json_modes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "missing"
    text_namespace = _parser().parse_args([str(missing)])
    assert heading_validation_cli.run_validation_command(text_namespace) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "cuke validate: invalid root: invalid feature root"

    json_namespace = _parser().parse_args([str(missing), "--json"])
    assert heading_validation_cli.run_validation_command(json_namespace) == 2
    captured = capsys.readouterr()
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["error"]["kind"] == "invalid_root"
    assert payload["error"]["path"] == missing.resolve().as_posix()
    assert payload["error"]["message"] == "invalid root: invalid feature root"

    audit_namespace = _parser().parse_args([str(missing), "--baseline-audit", "--json"])
    assert heading_validation_cli.run_validation_command(audit_namespace) == 2
    audit_payload = json.loads(capsys.readouterr().out)
    assert audit_payload["error"]["kind"] == "invalid_root"
