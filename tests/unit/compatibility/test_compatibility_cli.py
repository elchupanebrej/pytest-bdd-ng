from __future__ import annotations

import argparse
import json
from pathlib import Path
from textwrap import dedent

import pytest
from attrs import evolve

from pytest_cuke import compatibility_cli
from pytest_cuke.compatibility_cli import (
    configure_compatibility_parser,
    run_compatibility_command,
)

pytestmark = pytest.mark.unit


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(text), encoding="utf-8")
    return path


def _namespace(**overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "config": None,
        "list": False,
        "compatible_only": False,
        "python_version": None,
        "pytest_version": None,
        "expand_tox": False,
        "audit_migration": False,
        "check_environments": False,
        "inventory": None,
        "lane": None,
        "features_root": None,
        "tests_root": None,
        "threshold_percent": None,
        "json": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _matrix_config(tmp_path: Path) -> Path:
    return _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.10", "3.11"]
        pytest-factors = ["8.0", "latest"]
        execution-targets = ["lin"]
        tox-env-template = "py{python}-pytest{pytest}-{target}"
        compatibility-source = "cli-source"
        """,
    )


def test_configure_compatibility_parser_parses_flags_and_destinations() -> None:
    parser = argparse.ArgumentParser(prog="cuke compatibility")
    configure_compatibility_parser(parser)

    defaults = parser.parse_args([])
    assert vars(defaults) == {
        "config": None,
        "list": False,
        "compatible_only": False,
        "python_version": None,
        "pytest_version": None,
        "expand_tox": False,
        "audit_migration": False,
        "check_environments": False,
        "inventory": None,
        "lane": None,
        "features_root": None,
        "tests_root": None,
        "threshold_percent": None,
        "json": False,
    }

    parsed = parser.parse_args(
        [
            "--config",
            "x.toml",
            "--list",
            "--compatible-only",
            "--python",
            "3.12",
            "--pytest",
            "latest",
            "--expand-tox",
            "--audit-migration",
            "--check-environments",
            "--inventory",
            "availability.yaml",
            "--lane",
            "lane-a",
            "--features-root",
            "features",
            "--tests-root",
            "tests",
            "--threshold-percent",
            "90",
            "--json",
        ]
    )
    assert parsed.config == Path("x.toml")
    assert parsed.list is True
    assert parsed.compatible_only is True
    assert parsed.python_version == "3.12"
    assert parsed.pytest_version == "latest"
    assert parsed.expand_tox is True
    assert parsed.audit_migration is True
    assert parsed.check_environments is True
    assert parsed.inventory == Path("availability.yaml")
    assert parsed.lane == "lane-a"
    assert parsed.features_root == Path("features")
    assert parsed.tests_root == Path("tests")
    assert parsed.threshold_percent == 90
    assert parsed.json is True


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {},
            "choose exactly one of --list, --python/--pytest, --expand-tox, "
            "--audit-migration, or --check-environments",
        ),
        (
            {"inventory": Path("inventory.yaml")},
            "--inventory and --lane require --check-environments",
        ),
        (
            {"lane": "lane-a"},
            "--inventory and --lane require --check-environments",
        ),
        (
            {"python_version": "3.11"},
            "pair checks require both --python and --pytest",
        ),
        (
            {"pytest_version": "8.0"},
            "pair checks require both --python and --pytest",
        ),
        (
            {"list": True, "expand_tox": True},
            "choose exactly one of --list, --python/--pytest, --expand-tox, "
            "--audit-migration, or --check-environments",
        ),
    ],
)
def test_run_compatibility_command_rejects_invalid_operation_selection(
    capsys: pytest.CaptureFixture[str],
    overrides: dict[str, object],
    message: str,
) -> None:
    assert run_compatibility_command(_namespace(**overrides)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"cuke compatibility: {message}\n"


def test_environment_operation_emits_json_and_forwards_inventory_and_lane(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    report = {
        "status": "pass",
        "inventory": {"requiredLaneCount": 2, "toxEnvironments": ["a", "b"]},
        "diagnostics": [],
    }
    calls: list[tuple[Path, str | None]] = []

    def fake_check(inventory: Path, *, lane_id: str | None = None) -> dict[str, object]:
        calls.append((inventory, lane_id))
        return report

    monkeypatch.setattr(compatibility_cli, "check_environment_inventory", fake_check)

    status = run_compatibility_command(
        _namespace(
            check_environments=True,
            inventory=tmp_path / "inventory.yaml",
            lane="lane-a",
            json=True,
        )
    )

    captured = capsys.readouterr()
    assert status == 0
    assert json.loads(captured.out) == report
    assert captured.err == ""
    assert calls == [(tmp_path / "inventory.yaml", "lane-a")]


def test_environment_operation_text_reports_diagnostics_and_defaults(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    report = {
        "status": "pass",
        "inventory": {"requiredLaneCount": 3, "toxEnvironments": ["a", "b"]},
        "diagnostics": [
            {"laneId": "lane-x", "message": "all good", "remedy": "none"},
            {},
        ],
    }
    calls: list[tuple[Path, str | None]] = []

    def fake_check(inventory: Path, *, lane_id: str | None = None) -> dict[str, object]:
        calls.append((inventory, lane_id))
        return report

    monkeypatch.setattr(compatibility_cli, "check_environment_inventory", fake_check)

    status = run_compatibility_command(_namespace(check_environments=True))

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out.splitlines() == [
        "environment inventory: pass; required_lanes=3; tox_environments=2",
        "lane-x: all good",
        "  remedy: none",
        "inventory: validation failed",
        "  remedy: review config/env-matrix.yaml",
    ]
    assert captured.err == ""
    assert calls == [(Path("config/env-matrix.yaml"), None)]


def test_environment_operation_reports_failures_and_os_errors(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        compatibility_cli,
        "check_environment_inventory",
        lambda inventory, *, lane_id=None: {"inventory": {}},
    )

    assert run_compatibility_command(_namespace(check_environments=True)) == 2
    captured = capsys.readouterr()
    assert captured.out == "environment inventory: fail; required_lanes=0; tox_environments=0\n"
    assert captured.err == ""

    def fail(inventory: Path, *, lane_id: str | None = None) -> dict[str, object]:
        raise OSError("boom")

    monkeypatch.setattr(compatibility_cli, "check_environment_inventory", fail)
    assert run_compatibility_command(_namespace(check_environments=True)) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "cuke compatibility: boom\n"


def test_configuration_errors_are_printed_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = run_compatibility_command(
        _namespace(config=tmp_path / "missing.toml", list=True)
    )

    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert captured.err.startswith("cuke compatibility: configuration file does not exist:")


def test_matrix_listing_emits_text_and_filtered_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = _matrix_config(tmp_path)

    status = run_compatibility_command(
        _namespace(config=config_path, list=True)
    )
    captured = capsys.readouterr()
    assert status == 0
    assert captured.out.splitlines() == [
        "Python 3.10 / pytest 8.0: excluded (eol_python; targets=lin; source=cli-source)",
        "Python 3.10 / pytest latest: excluded (eol_python; targets=lin; source=cli-source)",
        "Python 3.11 / pytest 8.0: supported (compatible; targets=lin; source=cli-source)",
        "Python 3.11 / pytest latest: supported (compatible; targets=lin; source=cli-source)",
    ]
    assert captured.err == ""

    status = run_compatibility_command(
        _namespace(config=config_path, compatible_only=True, json=True)
    )
    captured = capsys.readouterr()
    assert status == 0
    payload = json.loads(captured.out)
    assert [entry["pythonVersion"] for entry in payload["entries"]] == ["3.11", "3.11"]
    assert [entry["pytestVersion"] for entry in payload["entries"]] == ["8.0", "latest"]
    assert all(entry["isSupported"] for entry in payload["entries"])
    assert all(entry["toxEnvName"] in {"py311-pytest80-lin", "py311-pytestlatest-lin"} for entry in payload["entries"])
    assert captured.err == ""

    status = run_compatibility_command(_namespace(config=config_path, list=True, json=True))
    captured = capsys.readouterr()
    assert status == 0
    assert len(json.loads(captured.out)["entries"]) == 4


def test_pair_check_emits_supported_unsupported_and_incompatible_statuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = _matrix_config(tmp_path)

    assert (
        run_compatibility_command(
            _namespace(config=config_path, python_version="3.11", pytest_version="8.0")
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out == (
        "Python 3.11 / pytest 8.0: supported (compatible) \u2014 supported by the project "
        "and the selected pytest compatibility policy\n"
    )
    assert captured.err == ""

    assert (
        run_compatibility_command(
            _namespace(config=config_path, python_version="3.10", pytest_version="8.0")
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == (
        "Python 3.10 / pytest 8.0: compatible but unsupported by the project (eol_python) "
        "\u2014 the Python version is outside the project's supported range\n"
    )

    assert (
        run_compatibility_command(
            _namespace(config=config_path, python_version="3.11", pytest_version="7.4")
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == (
        "Python 3.11 / pytest 7.4: incompatible (eol_pytest) "
        "\u2014 the pytest version is outside the project's supported range\n"
    )


def test_pair_check_json_reports_invalid_factor_and_unmapped_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = _matrix_config(tmp_path)

    status = run_compatibility_command(
        _namespace(
            config=config_path,
            python_version="bogus",
            pytest_version="8.0",
            json=True,
        )
    )

    captured = capsys.readouterr()
    assert status == 1
    payload = json.loads(captured.out)
    assert payload == {
        "pythonVersion": "bogus",
        "pytestVersion": "8.0",
        "isCompatible": False,
        "isSupported": False,
        "reasonCode": "python_unavailable",
        "executionTargets": ["lin"],
        "compatibilitySource": "cli-source",
        "toxEnvName": None,
        "message": "the Python factor is not a recognized version",
    }
    assert captured.err == ""


def test_pair_check_prints_reason_fallback_for_unknown_reason_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = _matrix_config(tmp_path)
    entry = compatibility_cli.pair_entry(
        compatibility_cli.load_compatibility_config(config_path), "3.11", "8.0"
    )
    unknown = evolve(entry, reason_code="custom_reason")
    monkeypatch.setattr(compatibility_cli, "pair_entry", lambda config, python, pytest_version: unknown)

    status = run_compatibility_command(
        _namespace(config=config_path, python_version="3.11", pytest_version="8.0")
    )

    captured = capsys.readouterr()
    assert status == 0
    assert "supported (custom_reason) \u2014 custom_reason" in captured.out


def test_tox_expansion_text_warns_for_policy_only_and_is_silent_for_targets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = _matrix_config(tmp_path)

    status = run_compatibility_command(
        _namespace(config=config_path, expand_tox=True)
    )
    captured = capsys.readouterr()
    assert status == 0
    assert captured.out.splitlines() == [
        "py311-pytest80-lin",
        "py311-pytestlatest-lin",
    ]
    assert captured.err == (
        "cuke compatibility: expanded names are policy-only; "
        "verify them with `tox list --no-desc`\n"
    )

    project = tmp_path / "targets"
    target_config = _write(
        project / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.10", "3.11", "3.12"]
        pytest-factors = ["8.0", "8.4"]
        tox-env-template = ""
        """,
    )
    _write(
        project / "tox.ini",
        """
        [tox]
        env_list =
            py311-pytest80-lin
            py312-pytest84-mac
            py310-pytest80-lin
        """,
    )

    status = run_compatibility_command(
        _namespace(config=target_config, expand_tox=True)
    )
    captured = capsys.readouterr()
    assert status == 0
    assert captured.out.splitlines() == [
        "py311-pytest80-lin",
        "py312-pytest84-mac",
    ]
    assert captured.err == ""

    status = run_compatibility_command(
        _namespace(config=target_config, expand_tox=True, json=True)
    )
    captured = capsys.readouterr()
    assert status == 0
    assert json.loads(captured.out) == {
        "policyOnly": False,
        "toxEnvNames": ["py311-pytest80-lin", "py312-pytest84-mac"],
    }
    assert captured.err == ""


def test_migration_audit_returns_text_statuses_json_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "project"
    config_path = _write(
        project / "pyproject.toml",
        """
        [tool.pytest.ini_options]
        cuke_features_dir = "specs"

        [tool.pytest-cuke.migration-audit]
        threshold-percent = 80
        """,
    )
    _write(
        project / "specs" / "sample.feature",
        """
        Feature: Sample
          Scenario: One
            Given x
        """,
    )
    _write(
        project / "tests" / "test_extra.py",
        """
        from pytest_cuke import scenario

        @scenario("specs/sample.feature", "Extra")
        def test_extra(): pass
        """,
    )

    status = run_compatibility_command(
        _namespace(config=config_path, audit_migration=True)
    )
    captured = capsys.readouterr()
    assert status == 1
    assert captured.out == (
        "coverage=50.0% threshold=80% scenarios=2 in_features=1 duplicates=0 status=fail\n"
    )
    assert captured.err == ""

    _write(
        project / "checks" / "test_one.py",
        """
        from pytest_cuke import scenario

        @scenario("specs/sample.feature", "One")
        def test_one(): pass
        """,
    )

    status = run_compatibility_command(
        _namespace(
            config=config_path,
            audit_migration=True,
            features_root=Path("specs"),
            tests_root=Path("checks"),
            threshold_percent=100,
        )
    )
    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == (
        "coverage=100.0% threshold=100% scenarios=1 in_features=1 duplicates=0 status=pass\n"
    )
    assert captured.err == ""

    status = run_compatibility_command(
        _namespace(
            config=config_path,
            audit_migration=True,
            tests_root=Path("checks"),
            json=True,
        )
    )
    captured = capsys.readouterr()
    assert status == 0
    payload = json.loads(captured.out)
    assert payload == {
        "totalUserFacingScenarios": 1,
        "userFacingInFeatures": 1,
        "coveragePercent": 100.0,
        "thresholdPercent": 80,
        "thresholdMet": True,
        "duplicatesInTests": 0,
        "featureScenarioIds": ["specs/sample.feature::one"],
        "userFacingTestScenarioIds": ["specs/sample.feature::one"],
        "duplicateScenarioIds": [],
        "identityKind": "feature-path-and-scenario-title",
    }
    assert captured.err == ""

    status = run_compatibility_command(
        _namespace(
            config=config_path,
            audit_migration=True,
            threshold_percent=101,
        )
    )
    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert captured.err == "cuke compatibility: threshold must be an integer from 0 to 100\n"


def test_pair_and_audit_allow_configuration_without_a_matrix_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.migration-audit]
        threshold-percent = 80
        """,
    )

    status = run_compatibility_command(
        _namespace(config=config_path, list=True)
    )
    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert "add [tool.pytest-cuke.compatibility]" in captured.err

    status = run_compatibility_command(
        _namespace(
            config=config_path,
            python_version="3.11",
            pytest_version="8.0",
            json=True,
        )
    )
    captured = capsys.readouterr()
    assert status == 0
    payload = json.loads(captured.out)
    assert payload["isCompatible"] is True
    assert payload["isSupported"] is True
    assert payload["reasonCode"] == "compatible"
    assert captured.err == ""
