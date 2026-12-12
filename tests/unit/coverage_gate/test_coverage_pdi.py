"""PDI contract, describe output, and receipt schema validation."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _load_gate():
    spec = importlib.util.spec_from_file_location("coverage_gate_pdi", PROJECT_ROOT / "scripts" / "coverage_gate.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _validator(schema_name: str) -> Draft202012Validator:
    schema = json.loads((PROJECT_ROOT / ".pdi" / "schemas" / schema_name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_contract_json_capability_and_utility() -> None:
    contract = json.loads((PROJECT_ROOT / ".pdi" / "contract.json").read_text(encoding="utf-8"))
    assert contract["contract_schema"] == "1.1"
    assert contract["product"]["name"] == "pytest-cuke"
    assert contract["product"]["display_name"] == "pytest-bdd-ng"
    capabilities = {item["name"]: item["version"] for item in contract["capabilities"]}
    assert capabilities["coverage.gate"] == "1.0"
    utilities = {item["name"]: item for item in contract["utilities"]}
    assert utilities["coverage.gate"]["command"] == ["python3", "scripts/coverage_gate.py", "describe"]
    assert utilities["coverage.gate"]["schema"] == ".pdi/schemas/coverage-gate-describe.json"
    assert utilities["coverage.gate"]["acceptance"] != "passed"


def test_describe_command_output_validates() -> None:
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "coverage_gate.py"), "describe"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    errors = sorted(_validator("coverage-gate-describe.json").iter_errors(payload), key=lambda e: list(e.path))
    assert errors == []
    assert payload["capability"] == {"name": "coverage.gate", "version": "1.0"}
    assert len(payload["gated_profiles"]) == 16


@pytest.mark.parametrize(
    "outcome",
    ["passed", "test_failed", "run_incomplete", "foreign_or_stale_data", "measurement_missing", "under_floor"],
)
def test_receipt_shape_validates_for_every_outcome(outcome: str) -> None:
    gate = _load_gate()
    receipt = gate.new_receipt(
        token="abc123abc123-x-0123456789ab",
        profile="py314-pytestlatest-coverage-lin",
        expected_revision="a" * 40,
        observed_revision="a" * 40,
        revision_match=True,
        started_at="2026-01-01T00:00:00Z",
        command=["python", "-m", "pytest"],
    )
    receipt["outcome"] = outcome
    receipt["exit_code"] = gate.EXIT_CODES[outcome]
    receipt["fragments"]["expected"] = [
        {"role": "parent"},
        {"role": "promised_child", "slot": "installed-wheel-consumer", "expected": 1},
    ]
    receipt["promised_children"] = [
        {
            "id": "installed-wheel-consumer",
            "kind": "provisioned",
            "expected": 1,
            "observed": 0,
            "status": "not_launched",
            "instances": [],
        }
    ]
    errors = sorted(_validator("coverage-receipt.json").iter_errors(receipt), key=lambda e: list(e.path))
    assert errors == []


def test_preflight_receipt_written_and_validates(tmp_path: Path) -> None:
    work = tmp_path / "runs"
    result = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "coverage_gate.py"),
            "run",
            "--profile",
            "not-a-gated-profile",
            "--revision",
            "HEAD",
            "--work-dir",
            str(work),
            "--",
            "python",
            "-c",
            "pass",
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 2
    receipts = sorted(work.glob("*/receipt.json"))
    assert len(receipts) == 1
    receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
    assert receipt["outcome"] == "run_incomplete"
    assert receipt["run"]["phase"] == "preflight"
    errors = sorted(_validator("coverage-receipt.json").iter_errors(receipt), key=lambda e: list(e.path))
    assert errors == []


def test_checked_in_promised_children_manifests_validate() -> None:
    gate = _load_gate()
    for profile in gate.PROOF_PROFILES:
        path = PROJECT_ROOT / "config" / "coverage" / "promised-children" / f"{profile}.json"
        manifest, diagnostics = gate.load_promised_manifest(path, profile)
        assert diagnostics == []
        assert manifest is not None
        assert [(c.id, c.kind) for c in manifest.children] == [("installed-wheel-consumer", "provisioned")]
