"""Fast runtime-policy, runtime-inventory, and lane-probe tests for environment_matrix."""

from __future__ import annotations

import copy
import importlib.metadata
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from pytest_cuke.compatibility import environment_matrix as em

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]

_EVIDENCE_FIELDS = [
    "python",
    "pytest",
    "platform",
    "architecture",
    "git_sha",
    "command",
    "selected_tests",
    "passed_tests",
    "outcome",
    "job_url",
    "run_url",
]

_RUNTIME_EVIDENCE_FIELDS = {
    "git_sha",
    "job",
    "cell",
    "tox_environment",
    "runtime",
    "python",
    "pytest",
    "platform",
    "platform_name",
    "os_name",
    "os_release",
    "architecture",
    "command",
    "selected_tests",
    "passed_tests",
    "outcome",
    "returncode",
    "job_url",
    "run_url",
}


def _load_repo_document() -> dict[str, Any]:
    document = yaml.safe_load((REPO_ROOT / "config" / "env-matrix.yaml").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


@pytest.fixture(scope="module")
def repo_document_template() -> dict[str, Any]:
    return _load_repo_document()


@pytest.fixture
def policy_doc(repo_document_template: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(repo_document_template)


def _codes(diagnostics: list[dict[str, str]]) -> set[str]:
    return {item["code"] for item in diagnostics}


def _policy_cell(document: dict[str, Any], cell_id: str) -> dict[str, Any]:
    return next(cell for cell in document["runtime_policy"]["required_cells"] if cell.get("id") == cell_id)


def _workflow_cell(document: dict[str, Any], cell_id: str) -> dict[str, Any]:
    return next(cell for cell in document["workflow_cells"] if cell.get("id") == cell_id)


def _validate_policy(document: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    return em._validate_runtime_policy(document, document["lanes"], document["workflow_cells"])


# ---------------------------------------------------------------------------
# _validate_runtime_policy
# ---------------------------------------------------------------------------


def test_runtime_policy_repository_inventory_is_clean(policy_doc: dict[str, Any]) -> None:
    summary, diagnostics = _validate_policy(policy_doc)

    assert diagnostics == []
    assert summary["requiredCellCount"] == 17
    assert summary["exclusionCount"] == 7
    assert summary["pytestMinimum"] == ">=8.0"
    assert summary["latestPytest"] == "9.x"
    assert summary["evidenceFields"] == sorted(em._RUNTIME_POLICY_EVIDENCE_FIELDS)


def test_runtime_policy_missing_returns_default_summary() -> None:
    summary, diagnostics = em._validate_runtime_policy({}, [], [])

    assert summary == {
        "requiredCellCount": 0,
        "exclusionCount": 0,
        "pytestMinimum": None,
        "latestPytest": None,
    }
    assert _codes(diagnostics) == {"runtime-policy-missing"}


def _missing_pytest_policy(document: dict[str, Any]) -> None:
    document["runtime_policy"]["pytest"] = []


def _invalid_pytest_range(document: dict[str, Any]) -> None:
    document["runtime_policy"]["pytest"]["minimum"] = ">=9.0"


def _project_python_mismatch(document: dict[str, Any]) -> None:
    document["project"]["python_requirement"] = ">=3.10"


def _policy_python_mismatch(document: dict[str, Any]) -> None:
    document["runtime_policy"]["python_requirement"] = ">=3.10"


def _empty_required_cells(document: dict[str, Any]) -> None:
    document["runtime_policy"]["required_cells"] = []


def _non_object_required_cell(document: dict[str, Any]) -> None:
    document["runtime_policy"]["required_cells"].append("not-a-cell")


def _duplicate_cell_id(document: dict[str, Any]) -> None:
    duplicate = copy.deepcopy(document["runtime_policy"]["required_cells"][0])
    document["runtime_policy"]["required_cells"].append(duplicate)


def _duplicate_runtime_key(document: dict[str, Any]) -> None:
    duplicate = copy.deepcopy(document["runtime_policy"]["required_cells"][0])
    duplicate["id"] = "duplicate-runtime-key"
    document["runtime_policy"]["required_cells"].append(duplicate)


def _obsolete_cpython_310(document: dict[str, Any]) -> None:
    cell = _policy_cell(document, "cpython-311-linux")
    cell.update({"python": "3.10"})


def _obsolete_pypy_310(document: dict[str, Any]) -> None:
    cell = _policy_cell(document, "pypy-312-linux")
    cell.update({"runtime": "PyPy", "python": "3.10"})


def _obsolete_pypy_311(document: dict[str, Any]) -> None:
    cell = _policy_cell(document, "pypy-312-linux")
    cell.update({"runtime": "PyPy", "python": "3.11"})


def _missing_cell_dimension(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["architecture"] = ""


def _missing_dimension_record(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["product_support"] = None


def _invalid_upstream_status(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["upstream_availability"] = {
        "status": "unavailable",
        "source_evidence": ["https://example.com/upstream"],
    }


def _invalid_upstream_source(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["upstream_availability"] = {
        "status": "available",
        "source_evidence": [],
    }


def _installability_wrong_status(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["installability"] = {
        "status": "optional",
        "acceptance": ["core-install", "core-tests", "examples"],
    }


def _installability_missing_acceptance(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["installability"] = {
        "status": "required-acceptance",
        "acceptance": ["core-install", "core-tests"],
    }


def _product_support_invalid(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["product_support"] = {"status": "experimental"}


def _required_ci_bad_status(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["required_ci"]["status"] = "optional"


def _required_ci_empty_envs(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["required_ci"]["tox_envs"] = []


def _required_ci_unresolved_cell(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["required_ci"]["workflow_cell"] = "missing-cell"


def _required_ci_workflow_cell_mismatch(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["required_ci"]["workflow_cell"] = "cpython-312-linux"


def _required_ci_workflow_setup_mismatch(document: dict[str, Any]) -> None:
    _workflow_cell(document, "cpython-311-linux")["setup_python_input"] = "3.11.9"


def _required_ci_runtime_version_mismatch(document: dict[str, Any]) -> None:
    _policy_cell(document, "graalpy-253-linux")["runtime_version"] = "25.4"


def _required_ci_tox_selection_mismatch(document: dict[str, Any]) -> None:
    _workflow_cell(document, "cpython-311-linux")["tox_envs"] = ["py311-pytestlatest-coverage-lin"]


def _required_ci_lane_unresolved(document: dict[str, Any]) -> None:
    cell = _policy_cell(document, "cpython-311-linux")
    cell["required_ci"]["tox_envs"].append("py311-missing-lane")
    _workflow_cell(document, "cpython-311-linux")["tox_envs"].append("py311-missing-lane")


def _setup_python_missing(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["setup_python"] = {}


def _latest_pytest_missing(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["required_pytest_lines"] = ["8.0.x"]


def _measured_evidence_bad_status(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["measured_evidence"]["status"] = "once"


def _measured_evidence_fields_not_list(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["measured_evidence"]["fields"] = "python"


def _missing_required_cell(document: dict[str, Any]) -> None:
    document["runtime_policy"]["required_cells"].pop(0)


def _missing_pytest_floor_311(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-311-linux")["required_pytest_lines"] = ["9.x"]


def _missing_pytest_floor_312(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-312-linux")["required_pytest_lines"] = ["9.x"]


def _special_graalpy_setup_mismatch(document: dict[str, Any]) -> None:
    _policy_cell(document, "graalpy-253-linux")["setup_python"]["input"] = "graalpy"


def _special_cpython_315_setup_mismatch(document: dict[str, Any]) -> None:
    _policy_cell(document, "cpython-315-linux")["setup_python"]["expected_interpreter"] = "3.15.*"


def _special_graalpy_setup_not_object(document: dict[str, Any]) -> None:
    _policy_cell(document, "graalpy-253-linux")["setup_python"] = None


def _exclusions_missing(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"] = []


def _exclusion_not_object(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"].append("bad-exclusion")


def _exclusion_invalid_reason(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["reason"] = ""


def _exclusion_missing_id(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["id"] = None


def _exclusion_duplicate_id(document: dict[str, Any]) -> None:
    duplicate = copy.deepcopy(document["runtime_policy"]["exclusions"][0])
    document["runtime_policy"]["exclusions"].append(duplicate)


def _exclusion_bad_availability(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["upstream_availability"] = {
        "status": "missing",
        "source_evidence": ["https://example.com/source"],
    }


def _exclusion_bad_installability(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["installability"] = {"status": "incompatible", "reason": ""}


def _exclusion_bad_support(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["product_support"] = {"status": "supported", "reason": "no"}


def _exclusion_bad_required_ci(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["required_ci"]["tox_envs"] = ["py311-test"]


def _exclusion_bad_measured_evidence(document: dict[str, Any]) -> None:
    document["runtime_policy"]["exclusions"][0]["measured_evidence"]["fields"] = []


def _exclusion_conflict_with_active_cell(document: dict[str, Any]) -> None:
    conflict = copy.deepcopy(document["runtime_policy"]["exclusions"][0])
    conflict.update(
        {
            "id": "active-cell-conflict",
            "runtime": "CPython",
            "python": "3.11",
            "platform": "linux",
            "architecture": "x86_64",
        }
    )
    document["runtime_policy"]["exclusions"].append(conflict)


def _extra_canonical_exclusion(document: dict[str, Any]) -> None:
    extra = copy.deepcopy(document["runtime_policy"]["exclusions"][0])
    extra.update(
        {
            "id": "extra-runtime-exclusion",
            "runtime": "CPython",
            "python": "3.99",
            "platform": "all",
            "architecture": "all",
        }
    )
    document["runtime_policy"]["exclusions"].append(extra)


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (_missing_pytest_policy, "runtime-policy-pytest-missing"),
        (_invalid_pytest_range, "runtime-policy-pytest-range-invalid"),
        (_project_python_mismatch, "runtime-policy-python-minimum-mismatch"),
        (_policy_python_mismatch, "runtime-policy-python-minimum-invalid"),
        (_empty_required_cells, "runtime-policy-cells-missing"),
        (_non_object_required_cell, "runtime-policy-cell-invalid"),
        (_duplicate_cell_id, "runtime-policy-cell-id-duplicate"),
        (_duplicate_runtime_key, "runtime-policy-canonical-cells-invalid"),
        (_obsolete_cpython_310, "runtime-policy-obsolete-active-runtime"),
        (_obsolete_pypy_310, "runtime-policy-obsolete-active-runtime"),
        (_obsolete_pypy_311, "runtime-policy-obsolete-active-runtime"),
        (_missing_cell_dimension, "runtime-policy-cell-dimensions-missing"),
        (_missing_dimension_record, "runtime-policy-dimension-missing"),
        (_invalid_upstream_status, "runtime-policy-upstream-evidence-invalid"),
        (_invalid_upstream_source, "runtime-policy-upstream-evidence-invalid"),
        (_installability_wrong_status, "runtime-policy-installability-incomplete"),
        (_installability_missing_acceptance, "runtime-policy-installability-incomplete"),
        (_product_support_invalid, "runtime-policy-product-support-invalid"),
        (_required_ci_bad_status, "runtime-policy-required-ci-invalid"),
        (_required_ci_empty_envs, "runtime-policy-required-ci-invalid"),
        (_required_ci_unresolved_cell, "runtime-policy-workflow-cell-unresolved"),
        (_required_ci_workflow_cell_mismatch, "runtime-policy-workflow-cell-mismatch"),
        (_required_ci_workflow_setup_mismatch, "runtime-policy-workflow-setup-mismatch"),
        (_required_ci_runtime_version_mismatch, "runtime-policy-workflow-runtime-version-mismatch"),
        (_required_ci_tox_selection_mismatch, "runtime-policy-tox-selection-mismatch"),
        (_required_ci_lane_unresolved, "runtime-policy-lane-unresolved"),
        (_setup_python_missing, "runtime-policy-setup-python-missing"),
        (_latest_pytest_missing, "runtime-policy-latest-pytest-missing"),
        (_measured_evidence_bad_status, "runtime-policy-evidence-fields-missing"),
        (_measured_evidence_fields_not_list, "runtime-policy-evidence-fields-missing"),
        (_missing_required_cell, "runtime-policy-canonical-cells-invalid"),
        (_missing_pytest_floor_311, "runtime-policy-pytest-floor-missing"),
        (_missing_pytest_floor_312, "runtime-policy-pytest-floor-missing"),
        (_special_graalpy_setup_mismatch, "runtime-policy-setup-python-mismatch"),
        (_special_cpython_315_setup_mismatch, "runtime-policy-setup-python-mismatch"),
        (_special_graalpy_setup_not_object, "runtime-policy-setup-python-mismatch"),
        (_exclusions_missing, "runtime-policy-exclusions-missing"),
        (_exclusion_not_object, "runtime-policy-exclusion-invalid"),
        (_exclusion_invalid_reason, "runtime-policy-exclusion-invalid"),
        (_exclusion_missing_id, "runtime-policy-exclusion-invalid"),
        (_exclusion_duplicate_id, "runtime-policy-exclusion-invalid"),
        (_exclusion_bad_availability, "runtime-policy-exclusion-dimensions-invalid"),
        (_exclusion_bad_installability, "runtime-policy-exclusion-dimensions-invalid"),
        (_exclusion_bad_support, "runtime-policy-exclusion-dimensions-invalid"),
        (_exclusion_bad_required_ci, "runtime-policy-exclusion-dimensions-invalid"),
        (_exclusion_bad_measured_evidence, "runtime-policy-exclusion-dimensions-invalid"),
        (_exclusion_conflict_with_active_cell, "runtime-policy-exclusion-conflict"),
        (_extra_canonical_exclusion, "runtime-policy-canonical-exclusions-invalid"),
    ],
    ids=lambda value: getattr(value, "__name__", None),
)
def test_runtime_policy_reports_targeted_diagnostic(
    policy_doc: dict[str, Any],
    mutate: Callable[[dict[str, Any]], None],
    expected_code: str,
) -> None:
    mutate(policy_doc)

    _, diagnostics = _validate_policy(policy_doc)

    assert expected_code in _codes(diagnostics), diagnostics


def test_runtime_policy_accepts_absent_project_and_non_object_availability(
    policy_doc: dict[str, Any],
) -> None:
    del policy_doc["project"]
    _policy_cell(policy_doc, "cpython-311-linux")["upstream_availability"] = "available"

    _, diagnostics = _validate_policy(policy_doc)

    assert _codes(diagnostics) == {"runtime-policy-dimension-missing"}


def test_runtime_policy_reports_non_object_dimension_records(policy_doc: dict[str, Any]) -> None:
    cell = _policy_cell(policy_doc, "cpython-311-linux")
    cell["installability"] = None
    cell["required_ci"] = None
    cell["measured_evidence"] = None

    _, diagnostics = _validate_policy(policy_doc)

    assert _codes(diagnostics) == {"runtime-policy-dimension-missing"}


def test_runtime_policy_reports_obsolete_active_lane_but_ignores_unsupported_lane(
    policy_doc: dict[str, Any],
) -> None:
    policy_doc["lanes"].append(
        {
            "id": "legacy-cpython-310",
            "runtime": "CPython",
            "python": "3.10",
            "platform": "linux",
            "status": "required",
        }
    )

    _, diagnostics = _validate_policy(policy_doc)

    obsolete = [item for item in diagnostics if item["code"] == "runtime-policy-obsolete-active-runtime"]
    assert {item["laneId"] for item in obsolete} == {"legacy-cpython-310"}

    policy_doc["lanes"][-1]["status"] = "unsupported"
    _, diagnostics = _validate_policy(policy_doc)
    assert "runtime-policy-obsolete-active-runtime" not in _codes(diagnostics)


def test_runtime_policy_repo_lanes_do_not_use_retired_runtimes(policy_doc: dict[str, Any]) -> None:
    _, diagnostics = _validate_policy(policy_doc)

    assert "runtime-policy-obsolete-active-runtime" not in _codes(diagnostics)


# ---------------------------------------------------------------------------
# _validate_runtime_inventory and validate_record
# ---------------------------------------------------------------------------


_WORKFLOW_TEXT = """\
name: runtime-evidence-fixture
jobs:
  full-matrix:
    runs-on: ubuntu-latest
    steps:
      - name: run
        run: python scripts/run_env_matrix_cell.py --cell "${{ matrix.cell.id }}" --output "artifacts/evidence-${{ matrix.cell.id }}.json"
      - uses: actions/upload-artifact@v4
        with:
          name: evidence-${{ matrix.cell.id }}
          path: artifacts/evidence-${{ matrix.cell.id }}.json
  aggregate-proof:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/download-artifact@v4
        with:
          pattern: evidence-*
      - run: python scripts/aggregate_env_evidence.py
"""


def _runtime_inventory_case(tmp_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    workflow_path = tmp_path / ".github" / "workflows" / "main.yml"
    workflow_path.parent.mkdir(parents=True)
    workflow_path.write_text(_WORKFLOW_TEXT, encoding="utf-8")

    cell: dict[str, Any] = {
        "id": "cell-1",
        "job": "full-matrix",
        "runtime": "CPython",
        "python": "3.11",
        "platform": "linux",
        "architecture": "x86_64",
        "tox_envs": ["py311-test"],
    }
    lanes: list[dict[str, Any]] = [
        {
            "id": "lane-1",
            "status": "required",
            "runtime": "CPython",
            "python": "3.11",
            "pytest": "9.x",
            "platform": "linux",
            "capability": "core",
            "tox_env": "py311-test",
            "workflow_selector": "cell-1",
        }
    ]
    cells = [cell]
    evidence: dict[str, Any] = {
        "job": "full-matrix",
        "cell": "cell-1",
        "tox_environment": "py311-test",
        "artifact_name": "evidence-cell-1",
        "artifact_path": "artifacts/evidence-cell-1.json",
        "required_fields": sorted(_RUNTIME_EVIDENCE_FIELDS),
    }
    row: dict[str, Any] = {
        "id": "row-1",
        "runtime": "CPython",
        "python": "3.11",
        "pytest": "9.x",
        "platform": "linux",
        "architecture": "x86_64",
        "availability": "available",
        "installability": "verified",
        "support": "supported",
        "required_ci": True,
        "result": "recorded_in_evidence",
        "evidence": evidence,
        "exclusion_reason": None,
    }
    exclusion: dict[str, Any] = {
        "id": "exclusion-1",
        "runtime": "CPython",
        "python": "3.10",
        "pytest": "7.x",
        "platform": "linux",
        "architecture": "any",
        "availability": "available",
        "installability": "blocked",
        "support": "unsupported",
        "required_ci": False,
        "result": "not_required",
        "evidence": {"source": "https://example.com/issues/1"},
        "exclusion_reason": "Below the product Python floor.",
    }
    document: dict[str, Any] = {
        "runtime_inventory": {
            "schema_version": 1,
            "rows": [row],
            "exclusions": [exclusion],
        }
    }
    return document, lanes, cells, {"py311-test"}


def _validate_runtime_inventory(
    tmp_path: Path,
    document: dict[str, Any],
    lanes: list[dict[str, Any]],
    cells: list[dict[str, Any]],
    tox_environments: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    return em._validate_runtime_inventory(
        document,
        lanes,
        cells,
        {"py311-test"} if tox_environments is None else tox_environments,
        tmp_path,
    )


def test_runtime_inventory_accepts_valid_row_and_exclusion(tmp_path: Path) -> None:
    document, lanes, cells, tox_environments = _runtime_inventory_case(tmp_path)

    summary, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells, tox_environments)

    assert diagnostics == []
    assert summary["rowCount"] == 1
    assert summary["exclusionCount"] == 1
    assert summary["rows"] == document["runtime_inventory"]["rows"]
    assert summary["exclusions"] == document["runtime_inventory"]["exclusions"]


@pytest.mark.parametrize(
    "runtime_inventory",
    [
        None,
        {"schema_version": 2, "rows": [], "exclusions": []},
        [],
    ],
    ids=("missing", "wrong-schema", "not-object"),
)
def test_runtime_inventory_rejects_invalid_schema(tmp_path: Path, runtime_inventory: Any) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    document["runtime_inventory"] = runtime_inventory

    summary, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert summary == {"rowCount": 0, "exclusionCount": 0, "rows": [], "exclusions": []}
    assert _codes(diagnostics) == {"runtime-inventory-schema-invalid"}


def test_runtime_inventory_rejects_missing_rows_and_non_list_exclusions(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    document["runtime_inventory"]["rows"] = []
    document["runtime_inventory"]["exclusions"] = None

    summary, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert _codes(diagnostics) == {"runtime-inventory-rows-missing", "runtime-inventory-exclusions-invalid"}
    assert summary == {"rowCount": 0, "exclusionCount": 0, "rows": [], "exclusions": []}


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda row: row.update({"id": None}), "runtime-record-id-missing"),
        (lambda row: row.update({"runtime": ""}), "runtime-record-dimension-invalid"),
        (lambda row: row.update({"python": 311}), "runtime-record-dimension-invalid"),
        (lambda row: row.update({"availability": "maybe"}), "runtime-record-enum-invalid"),
        (lambda row: row.update({"installability": None}), "runtime-record-enum-invalid"),
        (lambda row: row.update({"support": "partial"}), "runtime-record-enum-invalid"),
        (lambda row: row.update({"result": "passed"}), "runtime-record-enum-invalid"),
        (lambda row: row.update({"required_ci": "yes"}), "runtime-record-ci-invalid"),
        (lambda row: row.update({"evidence": "artifact.json"}), "runtime-record-evidence-invalid"),
        (lambda row: row.update({"exclusion_reason": "  "}), "runtime-record-reason-invalid"),
        (lambda row: row.pop("architecture"), "runtime-record-fields-missing"),
        (lambda row: row.update({"support": "unsupported"}), "runtime-row-unsupported"),
        (lambda row: row.update({"exclusion_reason": "not supported"}), "runtime-row-has-exclusion-reason"),
        (lambda row: row.update({"required_ci": False, "result": "recorded_in_evidence", "evidence": None}), "runtime-row-evidence-missing"),
        (lambda row: row.update({"required_ci": True, "result": "not_run"}), "runtime-required-evidence-missing"),
        (lambda row: row.update({"required_ci": True, "evidence": None}), "runtime-required-evidence-missing"),
        (lambda row: row["evidence"].update({"job": "other-job"}), "runtime-evidence-target-unresolved"),
        (lambda row: row["evidence"].update({"cell": "missing-cell"}), "runtime-evidence-target-unresolved"),
        (lambda row: row["evidence"].update({"tox_environment": "missing-env"}), "runtime-evidence-target-unresolved"),
        (lambda row: row.update({"runtime": "PyPy"}), "runtime-evidence-dimensions-mismatch"),
        (lambda row: row.update({"python": "3.12"}), "runtime-evidence-dimensions-mismatch"),
        (lambda row: row.update({"platform": "macos"}), "runtime-evidence-dimensions-mismatch"),
        (lambda row: row.update({"architecture": "arm64"}), "runtime-evidence-dimensions-mismatch"),
        (lambda row: row["evidence"].pop("artifact_name"), "runtime-evidence-artifact-missing"),
        (lambda row: row["evidence"].update({"artifact_path": ""}), "runtime-evidence-artifact-missing"),
        (lambda row: row["evidence"].update({"artifact_name": "wrong-name"}), "runtime-evidence-artifact-mismatch"),
        (lambda row: row["evidence"].update({"required_fields": "git_sha"}), "runtime-evidence-fields-incomplete"),
        (lambda row: row["evidence"].update({"required_fields": ["git_sha", 3]}), "runtime-evidence-fields-incomplete"),
        (lambda row: row["evidence"]["required_fields"].remove("run_url"), "runtime-evidence-fields-incomplete"),
        (lambda row: row.update({"optional_integrations": []}), "runtime-optional-integrations-invalid"),
        (lambda row: row.update({"optional_integrations": {"allure": "ok"}}), "runtime-optional-integration-invalid"),
        (lambda row: row.update({"optional_integrations": {"allure": {"compatibility": "maybe", "result": "not_run", "evidence": None}}}), "runtime-optional-compatibility-invalid"),
        (lambda row: row.update({"optional_integrations": {"allure": {"compatibility": "compatible", "result": "skipped", "evidence": None}}}), "runtime-optional-result-invalid"),
        (lambda row: row.update({"optional_integrations": {"allure": {"compatibility": "compatible", "result": "passed", "evidence": "yes"}}}), "runtime-optional-evidence-invalid"),
    ],
)
def test_runtime_inventory_reports_row_diagnostic(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], None],
    expected_code: str,
) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    row = document["runtime_inventory"]["rows"][0]
    mutate(row)

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert expected_code in _codes(diagnostics), diagnostics


def test_runtime_inventory_rejects_non_object_record_and_duplicate_id(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    document["runtime_inventory"]["rows"].append("not-a-record")
    duplicate = copy.deepcopy(document["runtime_inventory"]["rows"][0])
    document["runtime_inventory"]["rows"].append(duplicate)

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert "runtime-record-invalid" in _codes(diagnostics)
    assert "runtime-record-id-duplicate" in _codes(diagnostics)


def test_runtime_inventory_accepts_optional_integrations_and_unrequired_rows(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    row = document["runtime_inventory"]["rows"][0]
    row["optional_integrations"] = {
        "allure": {"compatibility": "incompatible", "result": "failed", "evidence": {"run": "1"}},
        "debug-mcp": {"compatibility": "not_assessed", "result": "not_run", "evidence": None},
    }
    unrequired = copy.deepcopy(row)
    unrequired.update(
        {
            "id": "row-unrequired",
            "required_ci": False,
            "result": "not_run",
            "evidence": None,
            "optional_integrations": {},
        }
    )
    # A supported row without CI evidence still needs an object when recorded.
    unrequired["result"] = "recorded_in_evidence"
    unrequired["evidence"] = {}
    document["runtime_inventory"]["rows"].append(unrequired)

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert diagnostics == []


def test_runtime_inventory_required_evidence_needs_required_lane(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    lanes[0]["status"] = "optional"

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert "runtime-evidence-lane-not-required" in _codes(diagnostics)


def test_runtime_inventory_required_evidence_rejects_missing_lane(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    lanes.clear()

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert "runtime-evidence-lane-not-required" in _codes(diagnostics)


def test_runtime_inventory_required_evidence_rejects_unlisted_tox_env(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells, tox_environments=set())

    assert "runtime-evidence-target-unresolved" in _codes(diagnostics)


def test_runtime_inventory_dimension_check_skips_cell_without_architecture(tmp_path: Path) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    cells[0].pop("architecture")

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert "runtime-evidence-dimensions-mismatch" not in _codes(diagnostics)


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda record: record.update({"support": "supported"}), "runtime-exclusion-status-invalid"),
        (lambda record: record.update({"required_ci": True}), "runtime-exclusion-status-invalid"),
        (lambda record: record.update({"result": "not_run"}), "runtime-exclusion-status-invalid"),
        (lambda record: record.update({"exclusion_reason": None}), "runtime-exclusion-reason-missing"),
        (lambda record: record.update({"exclusion_reason": " "}), "runtime-exclusion-reason-missing"),
        (lambda record: record.update({"evidence": None}), "runtime-exclusion-source-missing"),
        (lambda record: record.update({"evidence": {"source": "file:///tmp/x"}}), "runtime-exclusion-source-missing"),
    ],
)
def test_runtime_inventory_reports_exclusion_diagnostic(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], None],
    expected_code: str,
) -> None:
    document, lanes, cells, _ = _runtime_inventory_case(tmp_path)
    mutate(document["runtime_inventory"]["exclusions"][0])

    _, diagnostics = _validate_runtime_inventory(tmp_path, document, lanes, cells)

    assert expected_code in _codes(diagnostics), diagnostics


# ---------------------------------------------------------------------------
# _runtime_artifact_reference_error helpers
# ---------------------------------------------------------------------------


def _write_workflow(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".github" / "workflows" / "main.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _artifact_case(tmp_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    _write_workflow(tmp_path, _WORKFLOW_TEXT)
    cell = {
        "id": "cell-1",
        "job": "full-matrix",
        "tox_envs": ["py311-test"],
        "runtime": "CPython",
        "python": "3.11",
        "platform": "linux",
        "architecture": "x86_64",
    }
    evidence = {
        "artifact_name": "evidence-cell-1",
        "artifact_path": "artifacts/evidence-cell-1.json",
    }
    return cell, evidence


def test_runtime_artifact_reference_accepts_rendered_upload_and_aggregator(tmp_path: Path) -> None:
    cell, evidence = _artifact_case(tmp_path)

    assert em._runtime_artifact_reference_error(tmp_path, cell, evidence) is None


def test_runtime_artifact_reference_accepts_repository_upload_wrapper(tmp_path: Path) -> None:
    cell, evidence = _artifact_case(tmp_path)
    workflow = yaml.safe_load(_WORKFLOW_TEXT)
    workflow["jobs"]["full-matrix"]["steps"][1]["uses"] = "./.github/actions/upload-evidence"
    _write_workflow(tmp_path, yaml.safe_dump(workflow))

    assert em._runtime_artifact_reference_error(tmp_path, cell, evidence) is None


def test_runtime_artifact_reference_handles_multiline_upload_and_defaults(tmp_path: Path) -> None:
    cell, evidence = _artifact_case(tmp_path)
    workflow = yaml.safe_load(_WORKFLOW_TEXT)
    workflow["jobs"]["full-matrix"]["steps"][1]["with"]["path"] = (
        "\n          artifacts/evidence-${{ matrix.cell.id || 'fallback' }}.json\n"
        "          unrelated/${{ matrix.cell.unknown }}.txt\n"
    )
    workflow["jobs"]["full-matrix"]["steps"][0]["run"] = (
        "python scripts/run_env_matrix_cell.py --output \"artifacts/evidence-"
        "${{ matrix.cell.id || 'fallback' }}.json\""
    )
    workflow["jobs"]["full-matrix"]["steps"][1]["with"]["name"] = "evidence-${{ matrix.cell.id || 'fallback' }}"
    _write_workflow(tmp_path, yaml.safe_dump(workflow))

    assert em._runtime_artifact_reference_error(tmp_path, cell, evidence) is None


def test_runtime_artifact_reference_reports_unreadable_or_invalid_workflow(tmp_path: Path) -> None:
    cell, evidence = _artifact_case(tmp_path)
    workflow_path = tmp_path / ".github" / "workflows" / "main.yml"
    workflow_path.unlink()

    missing = em._runtime_artifact_reference_error(tmp_path, cell, evidence)
    assert missing is not None and "cannot be read" in missing

    workflow_path.write_text("jobs: [unterminated", encoding="utf-8")
    invalid = em._runtime_artifact_reference_error(tmp_path, cell, evidence)
    assert invalid is not None and "cannot be read" in invalid


@pytest.mark.parametrize(
    ("workflow_text", "expected_fragment"),
    [
        ("[]", "has no steps"),
        ("jobs: {}", "has no steps"),
        ("jobs:\n  full-matrix: {}\n", "has no steps"),
        ("jobs:\n  full-matrix:\n    steps: []\n", "must run exactly one"),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output a.json\n"
            "      - run: python scripts/run_env_matrix_cell.py --output b.json\n",
            "must run exactly one",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py\n",
            "does not declare an evidence output path",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output\n",
            "does not declare an evidence output path",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output 'artifacts/other.json'\n",
            "does not match workflow result path",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output artifacts/evidence-cell-1.json\n"
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: evidence-cell-1\n"
            "          path: artifacts/other.json\n",
            "is not uploaded by workflow job",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output artifacts/evidence-cell-1.json\n"
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: evidence-cell-1\n"
            "          path: artifacts/evidence-cell-1.json\n",
            "has no aggregate-proof job",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output artifacts/evidence-cell-1.json\n"
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: evidence-cell-1\n"
            "          path: artifacts/evidence-cell-1.json\n"
            "  aggregate-proof:\n"
            "    steps:\n"
            "      - uses: actions/download-artifact@v4\n"
            "        with:\n"
            "          pattern: evidence-*\n",
            "not consumed by the workflow's environment evidence aggregator",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output artifacts/evidence-cell-1.json\n"
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: evidence-cell-1\n"
            "          path: artifacts/evidence-cell-1.json\n"
            "  aggregate-proof:\n"
            "    steps:\n"
            "      - run: python scripts/aggregate_env_evidence.py\n",
            "not consumed by the workflow's environment evidence aggregator",
        ),
        (
            "jobs:\n  full-matrix:\n    steps:\n"
            "      - run: python scripts/run_env_matrix_cell.py --output artifacts/evidence-cell-1.json\n"
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: evidence-cell-1\n"
            "          path: artifacts/evidence-cell-1.json\n"
            "  aggregate-proof:\n"
            "    steps:\n"
            "      - uses: actions/download-artifact@v4\n"
            "        with:\n"
            "          pattern: other-*\n"
            "      - run: python scripts/aggregate_env_evidence.py\n",
            "is not matched by the aggregate download pattern",
        ),
    ],
)
def test_runtime_artifact_reference_reports_workflow_mismatch(
    tmp_path: Path, workflow_text: str, expected_fragment: str
) -> None:
    cell, evidence = _artifact_case(tmp_path)
    _write_workflow(tmp_path, workflow_text)

    error = em._runtime_artifact_reference_error(tmp_path, cell, evidence)

    assert error is not None
    assert expected_fragment in error


def test_runtime_artifact_reference_ignores_malformed_upload_and_download_steps(tmp_path: Path) -> None:
    cell, evidence = _artifact_case(tmp_path)
    workflow_text = (
        "jobs:\n"
        "  full-matrix:\n"
        "    steps:\n"
        "      - run: python scripts/run_env_matrix_cell.py --output artifacts/evidence-cell-1.json\n"
        "      - uses: actions/upload-artifact@v4\n"
        "        with: not-an-object\n"
        "      - uses: actions/upload-artifact@v4\n"
        "        with:\n"
        "          name: 123\n"
        "          path: artifacts/evidence-cell-1.json\n"
        "      - name: non-dict-placeholder\n"
        "  aggregate-proof:\n"
        "    steps:\n"
        "      - uses: actions/download-artifact@v4\n"
        "        with:\n"
        "          pattern: evidence-*\n"
        "      - uses: actions/download-artifact@v4\n"
        "        with:\n"
        "          pattern: 3\n"
        "      - run: python scripts/aggregate_env_evidence.py\n"
    )
    _write_workflow(tmp_path, workflow_text.replace("- name: non-dict-placeholder", "- plain string"))

    error = em._runtime_artifact_reference_error(tmp_path, cell, evidence)

    assert error is not None
    assert "is not uploaded by workflow job" in error


def test_runtime_artifact_reference_accepts_cell_without_job(tmp_path: Path) -> None:
    cell, evidence = _artifact_case(tmp_path)
    cell.pop("job")

    error = em._runtime_artifact_reference_error(tmp_path, cell, evidence)

    assert error is not None
    assert "has no steps" in error


def test_command_option_value_parses_and_rejects_malformed_commands() -> None:
    assert em._command_option_value("python script.py --output out.json", "--output") == "out.json"
    assert em._command_option_value("python script.py --output", "--output") is None
    assert em._command_option_value("python script.py --other out.json", "--output") is None
    assert em._command_option_value("python 'unterminated --output out.json", "--output") is None


def test_render_matrix_cell_template_handles_defaults_and_missing_values() -> None:
    cell = {"id": "cell-1", "empty": "", "missing": None}

    assert em._render_matrix_cell_template("x-${{ matrix.cell.id }}-${{ matrix.cell.empty || 'fallback' }}", cell) == (
        "x-cell-1-fallback"
    )
    assert em._render_matrix_cell_template("${{ matrix.cell.absent }}", cell) == ""
    assert em._render_matrix_cell_template("literal-text", cell) == "literal-text"


def test_uploads_evidence_artifact_accepts_upstream_and_wrapper_only() -> None:
    assert em._uploads_evidence_artifact({"uses": "actions/upload-artifact@v4"})
    assert em._uploads_evidence_artifact({"uses": "./.github/actions/upload-evidence"})
    assert not em._uploads_evidence_artifact({"uses": "actions/checkout@v4"})
    assert not em._uploads_evidence_artifact("not-a-step")


# ---------------------------------------------------------------------------
# package prerequisite constraint and lane probing
# ---------------------------------------------------------------------------


def test_package_prerequisite_constraint_parses_requirement_and_markers() -> None:
    plain = em._package_prerequisite_constraint({"name": "pytest", "requirement": "pytest>=8.0"})
    assert plain.error is None
    assert plain.applies_to_environment is True
    assert plain.requested == "pytest>=8.0"
    assert plain.specifier is not None and plain.specifier.contains("8.4")

    normalized = em._package_prerequisite_constraint({"name": "Debug_MCP", "requirement": "debug-mcp>=1"})
    assert normalized.error is None

    inactive = em._package_prerequisite_constraint(
        {"name": "pytest", "requirement": "pytest>=8.0; python_version < '3.0'"}
    )
    assert inactive.error is None
    assert inactive.applies_to_environment is False
    assert inactive.specifier is None


@pytest.mark.parametrize(
    ("prerequisite", "fragment"),
    [
        ({"name": "pytest", "requirement": "pytest>>"}, "invalid PEP 508 requirement"),
        ({"name": "pytest", "requirement": "packaging>=20"}, "names 'packaging'"),
    ],
)
def test_package_prerequisite_constraint_rejects_invalid_requirements(
    prerequisite: dict[str, Any], fragment: str
) -> None:
    constraint = em._package_prerequisite_constraint(prerequisite)

    assert constraint.error is not None
    assert fragment in constraint.error
    assert constraint.specifier is None


@pytest.mark.parametrize(
    ("prerequisite", "expected_requested", "contains"),
    [
        ({"name": "pkg"}, None, None),
        ({"name": "pkg", "version": ""}, None, None),
        ({"name": "pkg", "version": "latest"}, None, None),
        ({"name": "pkg", "version": "2.0.0"}, "==2.0.0", "2.0.0"),
        ({"name": "pkg", "version": ">=1,<3"}, ">=1,<3", "2.0"),
    ],
)
def test_package_prerequisite_constraint_parses_version_specs(
    prerequisite: dict[str, Any], expected_requested: str | None, contains: str | None
) -> None:
    constraint = em._package_prerequisite_constraint(prerequisite)

    assert constraint.error is None
    assert constraint.requested == expected_requested
    if contains is not None:
        assert constraint.specifier is not None
        assert constraint.specifier.contains(contains)


def test_package_prerequisite_constraint_rejects_invalid_version_specifier() -> None:
    constraint = em._package_prerequisite_constraint({"name": "pkg", "version": "not-a-version!"})

    assert constraint.error is not None
    assert "invalid version specifier" in constraint.error


def _probe_lane_setup(
    tmp_path: Path,
    prerequisites: list[Any],
    carrier: Any,
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    carrier_path = tmp_path / "tests" / "test_probe.py"
    carrier_path.parent.mkdir(parents=True, exist_ok=True)
    carrier_path.write_text("def test_probe(): pass\n", encoding="utf-8")
    lane = {
        "id": "lane-1",
        "prerequisites": prerequisites,
        "expected_carrier": carrier,
    }
    carrier_proof = em._carrier_declaration(carrier)
    return lane, carrier_proof, tmp_path


def test_probe_lane_accepts_installed_packages_and_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path,
        [
            "ignored",
            {"type": "python-package", "name": "pytest", "version": ">=8"},
            {"type": "python-package", "name": "unconstrained"},
            {"type": "python-package", "name": "inactive", "requirement": "inactive>=1; python_version < '3.0'"},
            {"type": "command", "name": "tox"},
            {"type": "unknown", "name": "ignored"},
        ],
        {"kind": "tool", "path": "tests/test_probe.py", "command": "pytest tests/test_probe.py"},
    )
    monkeypatch.setattr(em.importlib.metadata, "version", lambda name: {"pytest": "8.4.0", "unconstrained": "1.0"}[name])
    monkeypatch.setattr(em.shutil, "which", lambda name: "/usr/bin/tox")

    diagnostics: list[dict[str, str]] = []
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    assert diagnostics == []
    assert carrier_proof["selected"] is True
    assert carrier_proof["selectedCount"] == 1
    assert carrier_proof["command"] == "pytest tests/test_probe.py"


def test_probe_lane_reports_prerequisite_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path,
        [
            {"type": "python-package", "name": "bad-req", "requirement": "bad>>", "remedy": "fix requirement"},
            {"type": "python-package", "name": "missing-pkg", "remedy": "install missing"},
            {"type": "python-package", "name": "pytest", "version": ">=9", "remedy": "upgrade pytest"},
            {"type": "python-package", "name": "weird", "version": ">=1", "remedy": "reinstall weird"},
            {"type": "command", "name": "missing-command", "remedy": "install command"},
        ],
        {"kind": "tool", "path": "tests/test_probe.py", "command": "pytest tests/test_probe.py"},
    )

    def fake_version(name: str) -> str:
        if name == "bad-req":
            return "1.0"
        if name == "missing-pkg":
            raise importlib.metadata.PackageNotFoundError(name)
        if name == "pytest":
            return "8.0.0"
        if name == "weird":
            return "not-a-version"
        raise AssertionError(name)

    monkeypatch.setattr(em.importlib.metadata, "version", fake_version)
    monkeypatch.setattr(em.shutil, "which", lambda name: None)

    diagnostics: list[dict[str, str]] = []
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    by_code = {item["code"]: item for item in diagnostics}
    assert set(by_code) == {
        "package-prerequisite-invalid",
        "package-prerequisite-missing",
        "package-prerequisite-version-mismatch",
        "package-prerequisite-version-invalid",
        "command-prerequisite-missing",
    }
    assert by_code["package-prerequisite-invalid"]["remedy"] == "fix requirement"
    assert by_code["package-prerequisite-missing"]["laneId"] == "lane-1"
    assert by_code["package-prerequisite-version-mismatch"]["remedy"] == "upgrade pytest"
    assert by_code["command-prerequisite-missing"]["remedy"] == "install command"


def test_probe_lane_reports_carrier_validation_failures(tmp_path: Path) -> None:
    diagnostics: list[dict[str, str]] = []
    lane, carrier_proof, project_root = _probe_lane_setup(tmp_path, [], "not-a-carrier")
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)
    assert _codes(diagnostics) == {"carrier-invalid"}

    diagnostics = []
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/missing.py", "command": "pytest"}
    )
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)
    assert _codes(diagnostics) == {"carrier-not-found"}

    diagnostics = []
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py"}
    )
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)
    assert _codes(diagnostics) == {"carrier-command-missing"}

    diagnostics = []
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py", "command": "pytest 'unterminated"}
    )
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)
    assert _codes(diagnostics) == {"carrier-command-invalid"}
    assert "cannot be parsed" in diagnostics[0]["message"]

    diagnostics = []
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py", "command": "python -c pass"}
    )
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)
    assert _codes(diagnostics) == {"carrier-command-invalid"}
    assert "must start with pytest" in diagnostics[0]["message"]


@pytest.mark.parametrize(
    "carrier_command",
    [
        "pytest tests/test_probe.py",
        "pytest.exe tests/test_probe.py",
        "python -m pytest tests/test_probe.py",
        "python3 -m pytest --collect-only -q tests/test_probe.py",
        "python.exe -m pytest --quiet tests/test_probe.py",
    ],
)
def test_probe_lane_runs_collect_only_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, carrier_command: str
) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py", "command": carrier_command}
    )
    calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        assert kwargs["cwd"] == project_root
        return subprocess.CompletedProcess(command, 0, "3/10 items collected\n", "")

    monkeypatch.setattr(em.subprocess, "run", fake_run)
    diagnostics: list[dict[str, str]] = []

    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    assert diagnostics == []
    assert carrier_proof["selected"] is True
    assert carrier_proof["selectedCount"] == 3
    command = calls[0]
    assert command[:3] == [sys.executable, "-m", "pytest"]
    assert "--collect-only" in command
    if "--quiet" in carrier_command:
        assert "--quiet" in command
    else:
        assert "-q" in command
    assert "tests/test_probe.py" in command


def test_probe_lane_inserts_collect_flag_for_explicit_quiet_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py", "command": "pytest --quiet tests/test_probe.py"}
    )
    captured: dict[str, list[str]] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, "tests/test_probe.py::test_probe\n", "")

    monkeypatch.setattr(em.subprocess, "run", fake_run)
    diagnostics: list[dict[str, str]] = []

    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    assert diagnostics == []
    assert captured["command"][:5] == [sys.executable, "-m", "pytest", "--collect-only", "--quiet"]
    assert carrier_proof["selectedCount"] == 1


@pytest.mark.parametrize("error", [OSError("missing python"), subprocess.TimeoutExpired(["pytest"], 180)])
def test_probe_lane_reports_probe_execution_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py", "command": "pytest tests/test_probe.py"}
    )

    def fake_run(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(em.subprocess, "run", fake_run)
    diagnostics: list[dict[str, str]] = []

    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    assert _codes(diagnostics) == {"carrier-probe-failed"}


@pytest.mark.parametrize(
    ("returncode", "output"),
    [
        (1, "ERROR collecting tests\n"),
        (0, "no tests collected\n"),
        (0, ""),
    ],
)
def test_probe_lane_reports_empty_or_failed_collection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
    output: str,
) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "pytest", "path": "tests/test_probe.py", "command": "pytest tests/test_probe.py"}
    )

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, returncode, output, "")

    monkeypatch.setattr(em.subprocess, "run", fake_run)
    diagnostics: list[dict[str, str]] = []

    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    assert _codes(diagnostics) == {"carrier-selection-empty"}
    assert carrier_proof["selected"] is False


def test_probe_lane_tool_carrier_skips_collection(tmp_path: Path) -> None:
    lane, carrier_proof, project_root = _probe_lane_setup(
        tmp_path, [], {"kind": "tool", "path": "tests/test_probe.py", "command": ["python", "-V"]}
    )

    diagnostics: list[dict[str, str]] = []
    em._probe_lane(lane, project_root, carrier_proof, diagnostics)

    assert diagnostics == []
    assert carrier_proof["selected"] is True
    assert carrier_proof["selectedCount"] == 1
    assert carrier_proof["command"] == "python -V"


def test_collected_count_handles_selected_total_and_node_lines() -> None:
    assert em._collected_count("2/10 items collected\n") == 2
    assert em._collected_count("12 tests collected in 0.1s\n") == 12
    assert em._collected_count("tests/test_a.py::test_one\ntests/test_a.py::test_two\n<nodeid>\n") == 2
    assert em._collected_count("nothing to collect\n") == 0


# ---------------------------------------------------------------------------
# _build_lane_proof and small utilities
# ---------------------------------------------------------------------------


def _lane_proof_case(tmp_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, tuple[bool, str]], set[str]]:
    test_path = tmp_path / "tests" / "test_probe.py"
    test_path.parent.mkdir(parents=True, exist_ok=True)
    test_path.write_text("def test_probe(): pass\n", encoding="utf-8")
    lanes: list[dict[str, Any]] = [
        {
            "id": "lane-required",
            "status": "required",
            "runtime": "CPython",
            "python": "3.11",
            "pytest": "9.x",
            "platform": "linux",
            "capability": "core",
            "tox_env": "env-1",
            "workflow_selector": "cell-1",
            "command": "tox run -e env-1",
            "expected_carrier": {"kind": "tool", "path": "tests/test_probe.py", "command": "pytest tests/test_probe.py"},
        },
        {
            "id": "lane-optional",
            "status": "optional",
            "runtime": "CPython",
            "python": "3.12",
            "pytest": "9.x",
            "platform": "linux",
            "capability": "core",
            "tox_env": "env-2",
            "workflow_selector": "cell-2",
            "command": "tox run -e env-2",
        },
        {
            "id": "lane-unsupported",
            "status": "unsupported",
            "runtime": "CPython",
            "python": "3.10",
            "pytest": "7.x",
            "platform": "linux",
            "capability": "core",
            "tox_env": None,
            "workflow_selector": None,
            "reason": "retired",
            "source_evidence": ["https://example.com/issue/1"],
        },
    ]
    cells: dict[str, dict[str, Any]] = {
        "cell-1": {"id": "cell-1", "job": "full-matrix", "tox_envs": ["env-1"]},
        "cell-2": {"id": "cell-2", "job": "full-matrix", "tox_envs": ["env-2"]},
    }
    workflow_results = {"cell-1": (True, ""), "cell-2": (True, "")}
    tox_environments = {"env-1", "env-2"}
    document = {"lanes": lanes}
    return document, lanes, cells, workflow_results, tox_environments


def _build_lane_proof(
    document: dict[str, Any],
    cells: dict[str, dict[str, Any]],
    workflow_results: dict[str, tuple[bool, str]],
    tox_environments: set[str],
    project_root: Path,
    diagnostics: list[dict[str, str]],
    probe_lane_id: str | None = None,
) -> list[dict[str, Any]]:
    return em._build_lane_proof(
        document["lanes"],
        cells,
        workflow_results,
        tox_environments,
        project_root,
        diagnostics,
        probe_lane_id=probe_lane_id,
    )


def test_build_lane_proof_accepts_resolved_lanes(tmp_path: Path) -> None:
    document, _, cells, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    diagnostics: list[dict[str, str]] = []

    proof = _build_lane_proof(
        document,
        cells,
        workflow_results,
        tox_environments,
        tmp_path,
        diagnostics,
        probe_lane_id="lane-required",
    )

    assert diagnostics == []
    by_id = {item["id"]: item for item in proof}
    required = by_id["lane-required"]
    assert required["status"] == "required"
    assert required["tox"] == {
        "environment": "env-1",
        "command": ["tox", "run", "-e", "env-1"],
        "resolved": True,
    }
    assert required["ci"] == {
        "workflow": ".github/workflows/main.yml",
        "selector": "cell-1",
        "selected": True,
    }
    assert required["command"] == {"declared": "tox run -e env-1", "resolved": True}
    assert required["carrier"]["kind"] == "tool"
    assert required["carrier"]["selected"] is True
    assert required["carrier"]["selectedCount"] == 1
    optional_proof = by_id["lane-optional"]
    assert optional_proof["carrier"] == {
        "kind": None,
        "path": None,
        "command": None,
        "selected": None,
        "selectedCount": None,
        "passed": None,
        "skipped": None,
    }
    assert by_id["lane-unsupported"]["tox"]["resolved"] is True


def test_build_lane_proof_reports_unresolved_workflow_and_lane_environments(tmp_path: Path) -> None:
    document, _, cells, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    cells["cell-1"]["tox_envs"].append("env-missing-from-tox")
    document["lanes"][0]["tox_env"] = "env-1,env-missing"
    diagnostics: list[dict[str, str]] = []

    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)

    codes = [item["code"] for item in diagnostics]
    assert "workflow-tox-environment-unresolved" in codes
    assert "tox-environment-unresolved" in codes


def test_build_lane_proof_skips_malformed_workflow_cells(tmp_path: Path) -> None:
    document, _, _, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    cells = {
        "no-id": {"tox_envs": ["env-missing"]},
        "no-envs": {"id": "no-envs", "tox_envs": "not-a-list"},
        "bad-env": {"id": "bad-env", "tox_envs": [3, "env-missing"]},
    }
    diagnostics: list[dict[str, str]] = []

    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)

    unresolved = [item for item in diagnostics if item["code"] == "workflow-tox-environment-unresolved"]
    assert len(unresolved) == 1
    assert unresolved[0]["laneId"] == "bad-env"


def test_build_lane_proof_reports_unrepresented_tox_environments(tmp_path: Path) -> None:
    document, lanes, cells, workflow_results, _ = _lane_proof_case(tmp_path)
    lanes[0]["command"] = "tox run -e env-1,env-command"
    lanes[0]["tox_env"] = "env-1"
    cells["cell-2"]["tox_envs"].append("env-workflow")
    diagnostics: list[dict[str, str]] = []

    _build_lane_proof(
        document,
        cells,
        workflow_results,
        {"env-1", "env-2", "env-command", "env-workflow", "env-orphan"},
        tmp_path,
        diagnostics,
    )

    unrepresented = [item for item in diagnostics if item["code"] == "tox-environment-unrepresented"]
    messages = "\n".join(item["message"] for item in unrepresented)
    assert "env-command" in messages
    assert "lane-required" in messages
    assert "env-workflow" in messages
    assert "cell-2" in messages
    assert "env-orphan" in messages
    assert any(item["laneId"] == "tox-inventory" for item in unrepresented)


def test_build_lane_proof_reports_selector_command_and_selection_problems(tmp_path: Path) -> None:
    document, lanes, cells, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    lanes[0]["workflow_selector"] = "missing-cell"
    lanes[1]["workflow_selector"] = "cell-2"
    lanes[1]["command"] = ""
    workflow_results["cell-2"] = (False, "selector output mismatch")
    diagnostics: list[dict[str, str]] = []

    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)
    assert "workflow-selector-unresolved" in _codes(diagnostics)

    lanes[0]["workflow_selector"] = "cell-1"
    workflow_results["cell-1"] = (False, "selector output mismatch")
    diagnostics = []
    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)

    by_code = {item["code"]: item for item in diagnostics}
    assert "workflow-not-selected" in by_code
    assert "selector output mismatch" in by_code["workflow-not-selected"]["message"]


def test_build_lane_proof_reports_workflow_tox_mismatch_and_unresolved_command(tmp_path: Path) -> None:
    document, lanes, cells, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    cells["cell-1"]["tox_envs"] = ["env-other"]
    lanes[0]["command"] = "tox run -e env-1"
    workflow_results["cell-1"] = (False, "not selected")
    diagnostics: list[dict[str, str]] = []

    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)

    assert "workflow-tox-mismatch" in _codes(diagnostics)
    lanes[0]["command"] = "tox run -e other"
    diagnostics = []
    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)
    assert "lane-command-unresolved" in _codes(diagnostics)
    lanes[0]["command"] = None
    diagnostics = []
    _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)
    assert "lane-command-unresolved" in _codes(diagnostics)


def test_build_lane_proof_optional_lane_without_selector_uses_false_ci(tmp_path: Path) -> None:
    document, lanes, cells, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    lanes[1]["workflow_selector"] = None
    lanes[1]["command"] = None
    diagnostics: list[dict[str, str]] = []

    proof = _build_lane_proof(document, cells, workflow_results, tox_environments, tmp_path, diagnostics)

    optional_proof = next(item for item in proof if item["id"] == "lane-optional")
    assert optional_proof["ci"] == {"workflow": None, "selector": None, "selected": False}
    assert optional_proof["command"] == {"declared": None, "resolved": False}
    assert diagnostics == []


def test_build_lane_proof_default_workflow_missing_result_reports_not_selected(tmp_path: Path) -> None:
    document, lanes, cells, _, tox_environments = _lane_proof_case(tmp_path)
    lanes[1]["workflow_selector"] = None
    diagnostics: list[dict[str, str]] = []

    _build_lane_proof(document, cells, {}, tox_environments, tmp_path, diagnostics)

    not_selected = [item for item in diagnostics if item["code"] == "workflow-not-selected"]
    assert len(not_selected) == 1
    assert not_selected[0]["laneId"] == "lane-required"
    assert "no matrix selection result" in not_selected[0]["message"]


def test_build_lane_proof_probes_only_requested_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document, _, cells, workflow_results, tox_environments = _lane_proof_case(tmp_path)
    probed: list[str] = []

    def fake_probe(lane: dict[str, Any], project_root: Path, carrier_proof: dict[str, Any], diagnostics: list[dict[str, str]]) -> None:
        probed.append(str(lane["id"]))
        carrier_proof["selected"] = True

    monkeypatch.setattr(em, "_probe_lane", fake_probe)
    diagnostics: list[dict[str, str]] = []

    proof = _build_lane_proof(
        document,
        cells,
        workflow_results,
        tox_environments,
        tmp_path,
        diagnostics,
        probe_lane_id="lane-optional",
    )

    assert probed == ["lane-optional"]
    optional_proof = next(item for item in proof if item["id"] == "lane-optional")
    assert optional_proof["carrier"]["selected"] is True


def test_build_lane_proof_skips_workflow_check_when_tox_listing_empty(tmp_path: Path) -> None:
    document, lanes, cells, workflow_results, _ = _lane_proof_case(tmp_path)
    lanes[2]["status"] = "unsupported"
    diagnostics: list[dict[str, str]] = []

    proof = _build_lane_proof(document, cells, workflow_results, set(), tmp_path, diagnostics)

    assert len(proof) == 3
    unresolved = [item for item in diagnostics if item["code"] == "tox-environment-unresolved"]
    assert {item["laneId"] for item in unresolved} == {"lane-required", "lane-optional"}


def test_build_lane_proof_skips_unresolved_for_unsupported_and_handles_missing_tox_env(tmp_path: Path) -> None:
    document, lanes, cells, workflow_results, _ = _lane_proof_case(tmp_path)
    lanes[1]["tox_env"] = None
    lanes[1]["workflow_selector"] = "cell-2"
    diagnostics: list[dict[str, str]] = []

    proof = _build_lane_proof(document, cells, workflow_results, {"env-1"}, tmp_path, diagnostics)

    optional_proof = next(item for item in proof if item["id"] == "lane-optional")
    assert optional_proof["tox"] == {"environment": None, "command": [], "resolved": True}
    assert not any(item["code"] == "tox-environment-unresolved" and item["laneId"] == "lane-optional" for item in diagnostics)


def test_small_helpers_parse_envs_commands_carriers_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert em._split_tox_envs("env-1, env-2 ,,") == ["env-1", "env-2"]
    assert em._split_tox_envs(["env-1", 3, "", " env-2 "]) == ["env-1", "env-2"]
    assert em._split_tox_envs(None) == []
    assert em._tox_run_command([]) == []
    assert em._tox_run_command(["env-1", "env-2"]) == ["tox", "run", "-e", "env-1,env-2"]
    assert em._command_tox_environments("tox run -e env-1,env-2 -eenv-3") == {"env-1", "env-2", "env-3"}
    assert em._command_tox_environments("tox 'unterminated -e env-1") == set()
    assert em._command_tox_environments(["tox", "run", "-e", "env-1"]) == {"env-1"}
    assert em._command_tox_environments(["tox", 3]) == set()
    assert em._command_text("  tox run  ") == "tox run"
    assert em._command_text(["tox", "run"]) == "tox run"
    assert em._command_text(["tox", 3]) == ""
    assert em._command_text(None) == ""
    assert em._is_carrier({"kind": "tool", "command": "python -V"})
    assert em._is_carrier({"kind": "pytest", "path": "tests/test_a.py"})
    assert not em._is_carrier({"kind": "", "path": "tests/test_a.py"})
    assert not em._is_carrier(None)
    assert em._lane_id({"id": " lane "}) == "lane"
    assert em._lane_id({"id": 3}) == ""
    assert em._cell_id({"id": " cell "}) == "cell"
    assert em._cell_id({}) == ""
    assert em._status({"status": " Required "}) == "required"
    assert em._status({"status": 3}) == ""

    relative = tmp_path / "config" / "env-matrix.yaml"
    assert em._display_inventory_path(relative) == relative.as_posix()
    monkeypatch.chdir(tmp_path)
    assert em._display_inventory_path(relative) == "config/env-matrix.yaml"
    outside = Path("/")
    assert em._display_inventory_path(outside) == "/"


def test_active_environment_reports_installed_and_missing_pytest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(em.importlib.metadata, "version", lambda name: "9.2.0")
    assert em._active_environment()["pytest"] == "9.2.0"

    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(em.importlib.metadata, "version", missing)
    active = em._active_environment()
    assert active["pytest"] is None
    assert set(active) == {"runtime", "python", "pytest", "platform"}


def test_active_environment_uses_platform_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(em.importlib.metadata, "version", lambda name: "9.2.0")
    active = em._active_environment()
    assert active["runtime"] == em.platform.python_implementation()
    assert active["python"] == em.platform.python_version()
