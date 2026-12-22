"""Fast inventory, support-ledger, capability, and public-check tests for environment_matrix."""

from __future__ import annotations

import copy
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from pytest_cuke.compatibility import environment_matrix as em

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]


def _codes(diagnostics: list[dict[str, str]]) -> set[str]:
    return {item["code"] for item in diagnostics}


def _load_repo_document() -> dict[str, Any]:
    document = yaml.safe_load((REPO_ROOT / "config" / "env-matrix.yaml").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


@pytest.fixture(scope="module")
def repo_document_template() -> dict[str, Any]:
    return _load_repo_document()


@pytest.fixture
def repo_doc(repo_document_template: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(repo_document_template)


def _active_tox_listing(document: dict[str, Any]) -> list[str]:
    names: set[str] = set()
    for lane in document.get("lanes", []):
        if not isinstance(lane, dict) or em._status(lane) == "unsupported":
            continue
        names.update(em._split_tox_envs(lane.get("tox_env")))
    for cell in document.get("workflow_cells", []):
        if not isinstance(cell, dict):
            continue
        for environment in cell.get("tox_envs", []):
            if isinstance(environment, str) and environment:
                names.add(environment)
    project = document.get("project")
    if isinstance(project, dict):
        for fragment in project.get("tox_selector_fragments", []) or []:
            if isinstance(fragment, str) and fragment:
                names.add(fragment)
    return sorted(names)


def _write_inventory(tmp_path: Path, document: dict[str, Any] | str) -> Path:
    path = tmp_path / "config" / "env-matrix.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(document, str):
        path.write_text(document, encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def _tox_listing_result(names: list[str], returncode: int = 0, stdout: str | None = None) -> subprocess.CompletedProcess[str]:
    output = "\n".join(names) if stdout is None else stdout
    return subprocess.CompletedProcess(["tox", "list", "--no-desc"], returncode, output, "")


# ---------------------------------------------------------------------------
# _validate_inventory_records
# ---------------------------------------------------------------------------


def _valid_lane(**overrides: Any) -> dict[str, Any]:
    lane: dict[str, Any] = {
        "id": "lane-1",
        "status": "required",
        "runtime": "CPython",
        "python": "3.11",
        "pytest": "9.x",
        "platform": "linux",
        "capability": "core",
        "tox_env": "py311-test",
        "workflow_selector": "cell-1",
        "command": "tox run -e py311-test",
        "prerequisites": [{"type": "python-package", "name": "pytest", "remedy": "install pytest"}],
        "expected_carrier": {
            "kind": "pytest",
            "path": "tests/test_x.py",
            "command": "pytest tests/test_x.py",
        },
    }
    lane.update(overrides)
    return lane


def _valid_cell(**overrides: Any) -> dict[str, Any]:
    cell: dict[str, Any] = {"id": "cell-1", "tox_envs": ["py311-test"]}
    cell.update(overrides)
    return cell


def test_inventory_records_accept_valid_lane_and_cell() -> None:
    assert em._validate_inventory_records([_valid_lane()], [_valid_cell()]) == []


def test_inventory_records_accept_unsupported_lane_without_carrier_or_prerequisites() -> None:
    lane = _valid_lane(
        status="unsupported",
        workflow_selector=None,
        tox_env=None,
        command=None,
        prerequisites=None,
        expected_carrier=None,
        reason="Retained for historical comparison.",
        source_evidence=["https://example.com/issues/1"],
    )

    assert em._validate_inventory_records([lane], []) == []


@pytest.mark.parametrize("lane_id", [None, "", "   ", 3])
def test_inventory_records_require_lane_id(lane_id: Any) -> None:
    diagnostics = em._validate_inventory_records([_valid_lane(id=lane_id)], [])

    assert _codes(diagnostics) == {"lane-id-missing"}


def test_inventory_records_reject_duplicate_lane_id() -> None:
    diagnostics = em._validate_inventory_records([_valid_lane(), _valid_lane()], [])

    assert "duplicate-lane-id" in _codes(diagnostics)


@pytest.mark.parametrize("status", ["experimental", None, 3])
def test_inventory_records_reject_invalid_lane_status(status: Any) -> None:
    diagnostics = em._validate_inventory_records([_valid_lane(status=status)], [])

    assert "invalid-status" in _codes(diagnostics)


def test_inventory_records_reject_overlapping_lane_status_conflict() -> None:
    first = _valid_lane(id="lane-required", status="required", pytest="8.0-8.2")
    second = _valid_lane(id="lane-optional", status="optional", pytest="8.2")

    diagnostics = em._validate_inventory_records([first, second], [])

    conflicts = [item for item in diagnostics if item["code"] == "lane-status-conflict"]
    assert len(conflicts) == 1
    assert conflicts[0]["laneId"] == "lane-optional"
    assert "lane-required" in conflicts[0]["message"]
    assert "8.2" in conflicts[0]["message"]


def test_inventory_records_allow_non_overlapping_or_same_status_pytest_factors() -> None:
    first = _valid_lane(id="lane-required", status="required", pytest="8.0")
    same_status = _valid_lane(id="lane-required-2", status="required", pytest="8.0")
    separate = _valid_lane(id="lane-optional", status="optional", pytest="8.1")

    diagnostics = em._validate_inventory_records([first, same_status, separate], [])

    assert "lane-status-conflict" not in _codes(diagnostics)


@pytest.mark.parametrize("field", ["runtime", "python", "pytest", "platform", "capability"])
def test_inventory_records_report_missing_dimension_fields(field: str) -> None:
    lane = _valid_lane()
    lane[field] = None

    diagnostics = em._validate_inventory_records([lane], [])

    assert "lane-fields-missing" in _codes(diagnostics)
    assert field in next(item["message"] for item in diagnostics if item["code"] == "lane-fields-missing")


@pytest.mark.parametrize("field", ["tox_env", "workflow_selector", "command", "prerequisites", "expected_carrier"])
def test_inventory_records_report_missing_required_lane_fields(field: str) -> None:
    lane = _valid_lane()
    lane[field] = [] if field in {"prerequisites", "expected_carrier"} else None

    diagnostics = em._validate_inventory_records([lane], [])

    assert "required-fields-missing" in _codes(diagnostics)
    message = next(item["message"] for item in diagnostics if item["code"] == "required-fields-missing")
    assert field in message


@pytest.mark.parametrize("field", ["workflow_selector", "tox_env"])
def test_inventory_records_reject_active_selectors_on_unsupported_lane(field: str) -> None:
    lane = _valid_lane(
        status="unsupported",
        reason="retired",
        source_evidence=["https://example.com/issues/1"],
    )
    if field == "workflow_selector":
        lane["workflow_selector"] = "cell-1"
        lane["tox_env"] = None
    else:
        lane["tox_env"] = "py311-test"
        lane["workflow_selector"] = None

    diagnostics = em._validate_inventory_records([lane], [])

    assert "unsupported-lane-selected" in _codes(diagnostics)


@pytest.mark.parametrize("field", ["reason", "source_evidence"])
def test_inventory_records_require_unsupported_reason_and_source(field: str) -> None:
    lane = _valid_lane(
        status="unsupported",
        workflow_selector=None,
        tox_env=None,
        command=None,
        prerequisites=None,
        expected_carrier=None,
        reason="retired",
        source_evidence=["https://example.com/issues/1"],
    )
    lane[field] = None

    diagnostics = em._validate_inventory_records([lane], [])

    expected = "unsupported-reason-missing" if field == "reason" else "unsupported-source-missing"
    assert expected in _codes(diagnostics)


def test_inventory_records_require_prerequisite_list_for_active_lane() -> None:
    diagnostics = em._validate_inventory_records([_valid_lane(prerequisites="pytest")], [])

    assert "prerequisites-invalid" in _codes(diagnostics)


@pytest.mark.parametrize(
    "prerequisite",
    [
        "not-an-object",
        {"type": "python-package", "name": "pytest"},
        {"type": "python-package", "remedy": "install"},
        {"name": "pytest", "remedy": "install"},
        {"type": "python-package", "name": "pytest", "remedy": ""},
    ],
)
def test_inventory_records_require_complete_prerequisite(prerequisite: Any) -> None:
    lane = _valid_lane(prerequisites=[prerequisite, {"type": "python-package", "name": "second", "remedy": "x"}])

    diagnostics = em._validate_inventory_records([lane], [])

    matching = [item for item in diagnostics if item["code"] == "prerequisite-remedy-missing"]
    assert len(matching) == 1


@pytest.mark.parametrize(
    "carrier",
    [None, {}, {"kind": "pytest"}, {"path": "tests/test_x.py"}, {"command": "pytest tests/test_x.py"}],
)
def test_inventory_records_require_runnable_carrier(carrier: Any) -> None:
    diagnostics = em._validate_inventory_records([_valid_lane(expected_carrier=carrier)], [])

    assert "carrier-invalid" in _codes(diagnostics)


@pytest.mark.parametrize("cell_id", [None, "", "   ", 3])
def test_inventory_records_require_cell_id(cell_id: Any) -> None:
    diagnostics = em._validate_inventory_records([], [_valid_cell(id=cell_id)])

    assert _codes(diagnostics) == {"cell-id-missing"}


def test_inventory_records_reject_duplicate_cell_id() -> None:
    diagnostics = em._validate_inventory_records([], [_valid_cell(), _valid_cell()])

    assert "duplicate-cell-id" in _codes(diagnostics)


@pytest.mark.parametrize("tox_envs", [None, [], "py311-test", 3])
def test_inventory_records_require_cell_tox_envs_list(tox_envs: Any) -> None:
    diagnostics = em._validate_inventory_records([], [_valid_cell(tox_envs=tox_envs)])

    assert "cell-tox-envs-missing" in _codes(diagnostics)


# ---------------------------------------------------------------------------
# _validate_support_ledger
# ---------------------------------------------------------------------------


def _historical_reference() -> dict[str, str]:
    return {
        "repository": "elchupanebrej/pytest-bdd-ng",
        "revision": "fb5f16f11f3f66fce97a5eeb5f5a862ab71949ce",
        "tox_file": "tox.ini",
        "workflow_file": ".github/workflows/main.yml",
    }


def _historical_cells() -> list[dict[str, Any]]:
    targets = [
        ("CPython", "3.10", "linux"),
        ("CPython", "3.11", "linux"),
        ("CPython", "3.12", "linux"),
        ("CPython", "3.13", "linux"),
        ("CPython", "3.13", "macos"),
        ("CPython", "3.13", "windows"),
        ("CPython", "3.14", "linux"),
        ("CPython", "3.14", "macos"),
        ("CPython", "3.14", "windows"),
        ("PyPy", "3.11", "linux"),
        ("PyPy", "3.11", "macos"),
        ("PyPy", "3.11", "windows"),
    ]
    return [
        {
            "id": f"historical-{runtime.casefold()}-{python.replace('.', '')}-{platform_name}",
            "runtime": runtime,
            "python": python,
            "platform": platform_name,
            "disposition": "required",
            "source_evidence": ["https://example.com/history"],
        }
        for runtime, python, platform_name in targets
    ]


def _historical_exclusions() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for python, pytest_versions in (
        ("3.12", ("7.0", "7.1", "7.2")),
        ("3.13", ("8.0", "8.1")),
    ):
        for pytest_version in pytest_versions:
            for platform_name in ("linux", "macos", "windows"):
                items.append(
                    {
                        "id": f"historical-exclusion-{python.replace('.', '')}-{pytest_version.replace('.', '')}-{platform_name}",
                        "runtime": "CPython",
                        "python": python,
                        "pytest": pytest_version,
                        "platform": platform_name,
                        "basis": "pytest-python-compatibility",
                        "reason": f"pytest {pytest_version} does not support this Python line.",
                        "source_evidence": ["https://example.com/pytest-changelog"],
                    }
                )
    return items


def _support_case() -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    lanes = [
        _valid_lane(
            id="lane-1",
            workflow_selector="cell-1",
            tox_env="py311-test",
            command="tox run -e py311-test",
        )
    ]
    cells = [{"id": "cell-1", "tox_envs": ["py311-test"]}]
    document = {
        "support_ledger": {
            "schema_version": 1,
            "historical_reference": _historical_reference(),
            "historical_capability_exclusions": [],
            "historical_cells": _historical_cells(),
            "lane_provenance": [
                {
                    "id": "provenance-1",
                    "lane_id": "lane-1",
                    "tox_env": "py311-test",
                    "origin": "historical",
                    "disposition": "required",
                    "source_evidence": ["https://example.com/issues/1"],
                }
            ],
            "exclusions": _historical_exclusions(),
        }
    }
    return document, lanes, cells, {"py311-test"}


def _validate_support(
    document: dict[str, Any],
    lanes: list[dict[str, Any]],
    cells: list[dict[str, Any]],
    tox_environments: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    return em._validate_support_ledger(
        document,
        lanes,
        cells,
        {"py311-test"} if tox_environments is None else tox_environments,
    )


def test_support_ledger_accepts_frozen_history_and_active_provenance() -> None:
    document, lanes, cells, tox_environments = _support_case()

    summary, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert diagnostics == []
    assert summary == {
        "historicalCellCount": 12,
        "laneProvenanceCount": 1,
        "exclusionCount": 15,
        "originCounts": {"historical": 1},
    }


def test_support_ledger_rejects_missing_ledger() -> None:
    summary, diagnostics = em._validate_support_ledger({}, [], [], set())

    assert summary == {
        "historicalCellCount": 0,
        "laneProvenanceCount": 0,
        "exclusionCount": 0,
        "originCounts": {},
    }
    assert _codes(diagnostics) == {"support-ledger-missing"}


def test_support_ledger_rejects_wrong_historical_reference() -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["historical_reference"]["revision"] = "different"

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert _codes(diagnostics) == {"historical-reference-invalid"}


@pytest.mark.parametrize("historical_cells", [None, [], _historical_cells()[:-1]])
def test_support_ledger_requires_twelve_historical_cells(historical_cells: Any) -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["historical_cells"] = historical_cells

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-cell-count-invalid" in _codes(diagnostics)


def test_support_ledger_rejects_malformed_historical_cells() -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["historical_cells"][0] = "not-an-object"

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-cell-invalid" in _codes(diagnostics)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda item: item.update({"runtime": None}),
        lambda item: item.update({"python": ""}),
        lambda item: item.update({"platform": 3}),
        lambda item: item.update({"disposition": "optional"}),
        lambda item: item.update({"source_evidence": []}),
        lambda item: item.update({"source_evidence": ["relative/path"]}),
    ],
)
def test_support_ledger_rejects_invalid_historical_cell_fields(mutate: Callable[[dict[str, Any]], None]) -> None:
    document, lanes, cells, tox_environments = _support_case()
    mutate(document["support_ledger"]["historical_cells"][0])

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-cell-invalid" in _codes(diagnostics)


def test_support_ledger_rejects_duplicate_historical_cell_tuple() -> None:
    document, lanes, cells, tox_environments = _support_case()
    second = document["support_ledger"]["historical_cells"][1]
    first = document["support_ledger"]["historical_cells"][0]
    second.update({"runtime": first["runtime"], "python": first["python"], "platform": first["platform"]})

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-cell-duplicate" in _codes(diagnostics)


@pytest.mark.parametrize("provenance", [None, []])
def test_support_ledger_requires_lane_provenance(provenance: Any) -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["lane_provenance"] = provenance

    summary, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-missing" in _codes(diagnostics)
    assert "lane-provenance-environment-missing" in _codes(diagnostics)
    assert summary["laneProvenanceCount"] == 0


def test_support_ledger_rejects_non_object_lane_provenance() -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["lane_provenance"].append("not-an-object")

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-invalid" in _codes(diagnostics)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda item: item.update({"id": None}),
        lambda item: item.update({"id": ""}),
        lambda item: item.update({"lane_id": None}),
        lambda item: item.update({"tox_env": None}),
        lambda item: item.update({"origin": "legacy"}),
        lambda item: item.update({"disposition": "automatic"}),
        lambda item: item.update({"source_evidence": []}),
        lambda item: item.update({"source_evidence": ["relative/source"]}),
    ],
)
def test_support_ledger_rejects_invalid_lane_provenance_fields(mutate: Callable[[dict[str, Any]], None]) -> None:
    document, lanes, cells, tox_environments = _support_case()
    mutate(document["support_ledger"]["lane_provenance"][0])

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-invalid" in _codes(diagnostics)


def test_support_ledger_rejects_duplicate_provenance_id_and_environment() -> None:
    document, lanes, cells, tox_environments = _support_case()
    original = document["support_ledger"]["lane_provenance"][0]
    document["support_ledger"]["lane_provenance"].append(copy.deepcopy(original))

    summary, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-id-duplicate" in _codes(diagnostics)
    assert "lane-provenance-environment-duplicate" in _codes(diagnostics)
    assert summary["laneProvenanceCount"] == 2
    assert summary["originCounts"] == {"historical": 2}


def test_support_ledger_rejects_duplicate_environment_with_unique_id() -> None:
    document, lanes, cells, tox_environments = _support_case()
    duplicate = copy.deepcopy(document["support_ledger"]["lane_provenance"][0])
    duplicate["id"] = "provenance-2"
    document["support_ledger"]["lane_provenance"].append(duplicate)

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-environment-duplicate" in _codes(diagnostics)
    assert "lane-provenance-id-duplicate" not in _codes(diagnostics)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda document, provenance: provenance.update({"lane_id": "missing-lane"}),
        lambda document, provenance: provenance.update({"tox_env": "py311-unknown"}),
        lambda document, provenance: provenance.update({"tox_env": "py311-other"}),
    ],
)
def test_support_ledger_reports_unresolved_provenance(
    mutate: Callable[[dict[str, Any], dict[str, Any]], None],
) -> None:
    document, lanes, cells, tox_environments = _support_case()
    provenance = document["support_ledger"]["lane_provenance"][0]
    mutate(document, provenance)

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-lane-unresolved" in _codes(diagnostics)


def test_support_ledger_reports_provenance_missing_from_tox_listing() -> None:
    document, lanes, cells, _ = _support_case()
    provenance = document["support_ledger"]["lane_provenance"][0]
    provenance["tox_env"] = "py311-unknown"
    lanes[0]["tox_env"] = "py311-unknown"

    _, diagnostics = _validate_support(document, lanes, cells, {"py311-test"})

    assert "lane-provenance-tox-unresolved" in _codes(diagnostics)


def test_support_ledger_rejects_unsupported_lane_provenance() -> None:
    document, lanes, cells, tox_environments = _support_case()
    unsupported = _valid_lane(
        id="lane-unsupported",
        status="unsupported",
        workflow_selector=None,
        tox_env="py311-test",
        command=None,
        prerequisites=None,
        expected_carrier=None,
        reason="retired",
        source_evidence=["https://example.com/issues/1"],
    )
    lanes.append(unsupported)
    document["support_ledger"]["lane_provenance"][0]["lane_id"] = "lane-unsupported"

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-lane-unresolved" in _codes(diagnostics)


def test_support_ledger_requires_required_provenance_to_be_selected() -> None:
    document, lanes, cells, tox_environments = _support_case()
    lanes[0]["status"] = "optional"
    document["support_ledger"]["lane_provenance"][0]["disposition"] = "required"

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-required-not-selected" in _codes(diagnostics)


def test_support_ledger_requires_required_provenance_environment_in_cells() -> None:
    document, lanes, cells, tox_environments = _support_case()
    cells[0]["tox_envs"] = []

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "lane-provenance-required-not-selected" in _codes(diagnostics)


def test_support_ledger_rejects_manual_provenance_selected_in_ci() -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["lane_provenance"][0]["disposition"] = "manual"

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert _codes(diagnostics) == {"lane-provenance-manual-selected"}


def test_support_ledger_reports_active_environment_without_provenance() -> None:
    document, lanes, cells, tox_environments = _support_case()
    second = _valid_lane(
        id="lane-2",
        tox_env="py311-extra",
        workflow_selector="cell-1",
        command="tox run -e py311-extra",
    )
    lanes.append(second)

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments | {"py311-extra"})

    missing = [item for item in diagnostics if item["code"] == "lane-provenance-environment-missing"]
    assert len(missing) == 1
    assert missing[0]["laneId"] == "lane-2"
    assert "py311-extra" in missing[0]["message"]


def test_support_ledger_reports_orphaned_provenance_environment() -> None:
    document, lanes, cells, _ = _support_case()
    orphan = {
        "id": "provenance-orphan",
        "lane_id": "lane-1",
        "tox_env": "py311-orphan",
        "origin": "added",
        "disposition": "manual",
        "source_evidence": ["https://example.com/issues/2"],
    }
    document["support_ledger"]["lane_provenance"].append(orphan)

    _, diagnostics = _validate_support(document, lanes, cells, {"py311-test", "py311-orphan"})

    assert "lane-provenance-environment-orphaned" in _codes(diagnostics)


@pytest.mark.parametrize("exclusions", [None, [], _historical_exclusions()[:10]])
def test_support_ledger_requires_fifteen_historical_exclusions(exclusions: Any) -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["exclusions"] = exclusions

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-exclusion-count-invalid" in _codes(diagnostics)


def test_support_ledger_rejects_non_object_historical_exclusion() -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["exclusions"][0] = "not-an-object"

    summary, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert _codes(diagnostics) == {"historical-exclusion-invalid"}
    assert summary["exclusionCount"] == 14


@pytest.mark.parametrize(
    "mutate",
    [
        lambda item: item.update({"runtime": None}),
        lambda item: item.update({"python": ""}),
        lambda item: item.update({"pytest": ""}),
        lambda item: item.update({"platform": None}),
        lambda item: item.update({"basis": ""}),
        lambda item: item.update({"reason": " "}),
        lambda item: item.update({"source_evidence": None}),
        lambda item: item.update({"source_evidence": ["ftp://example.com/source"]}),
    ],
)
def test_support_ledger_rejects_invalid_historical_exclusion_fields(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, cells, tox_environments = _support_case()
    mutate(document["support_ledger"]["exclusions"][0])

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-exclusion-invalid" in _codes(diagnostics)


def test_support_ledger_rejects_duplicate_historical_exclusion_tuple() -> None:
    document, lanes, cells, tox_environments = _support_case()
    first = document["support_ledger"]["exclusions"][0]
    second = document["support_ledger"]["exclusions"][1]
    second.update({"runtime": first["runtime"], "python": first["python"], "pytest": first["pytest"], "platform": first["platform"]})

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-exclusion-duplicate" in _codes(diagnostics)


def test_support_ledger_rejects_historical_exclusion_conflicting_with_active_lane() -> None:
    document, lanes, cells, tox_environments = _support_case()
    document["support_ledger"]["exclusions"][0].update(
        {"runtime": "CPython", "python": "3.11", "pytest": "9.x", "platform": "linux"}
    )

    _, diagnostics = _validate_support(document, lanes, cells, tox_environments)

    assert "historical-exclusion-conflict" in _codes(diagnostics)


# ---------------------------------------------------------------------------
# _validate_capability_exclusions
# ---------------------------------------------------------------------------


def _capability_lanes() -> list[dict[str, Any]]:
    return [
        _valid_lane(id="lane-core", runtime="CPython", python="3.11", platform="linux", capability="core"),
        _valid_lane(
            id="lane-optional",
            status="optional",
            runtime="CPython",
            python="3.12",
            platform="linux",
            capability="remote-socket",
            tox_env="py312-remote",
            workflow_selector="cell-2",
            command="tox run -e py312-remote",
        ),
    ]


def _capability_exclusion(**overrides: Any) -> dict[str, Any]:
    exclusion: dict[str, Any] = {
        "id": "capability-1",
        "runtime": "CPython",
        "python": "3.11",
        "platform": "linux",
        "capability": "allure",
        "status": "unsupported",
        "basis": "upstream-dependency-wheel-availability",
        "reason": "Allure dependency has no compatible wheel for this runtime.",
        "source_evidence": ["https://example.com/issues/1"],
    }
    exclusion.update(overrides)
    return exclusion


def test_capability_exclusions_accept_supported_runtime_with_distinct_capability() -> None:
    document = {"capability_exclusions": [_capability_exclusion()]}
    lanes = _capability_lanes()

    summary, diagnostics = em._validate_capability_exclusions(document, lanes)

    assert diagnostics == []
    assert summary == {
        "count": 1,
        "entries": [
            {
                "id": "capability-1",
                "runtime": "CPython",
                "python": "3.11",
                "platform": "linux",
                "capability": "allure",
                "status": "unsupported",
                "basis": "upstream-dependency-wheel-availability",
                "reason": "Allure dependency has no compatible wheel for this runtime.",
                "sourceEvidence": ["https://example.com/issues/1"],
            }
        ],
    }


def test_capability_exclusions_default_to_empty_list_when_absent() -> None:
    summary, diagnostics = em._validate_capability_exclusions({}, _capability_lanes())

    assert summary == {"count": 0, "entries": []}
    assert diagnostics == []


def test_capability_exclusions_reject_non_list() -> None:
    summary, diagnostics = em._validate_capability_exclusions({"capability_exclusions": None}, [])

    assert summary == {"count": 0, "entries": []}
    assert _codes(diagnostics) == {"capability-exclusions-invalid"}


def test_capability_exclusions_reject_non_object_record() -> None:
    document = {"capability_exclusions": ["not-an-object"]}

    summary, diagnostics = em._validate_capability_exclusions(document, _capability_lanes())

    assert summary == {"count": 0, "entries": []}
    assert _codes(diagnostics) == {"capability-exclusion-invalid"}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda item: item.update({"id": None}),
        lambda item: item.update({"id": ""}),
        lambda item: item.update({"runtime": ""}),
        lambda item: item.update({"python": None}),
        lambda item: item.update({"platform": ""}),
        lambda item: item.update({"capability": None}),
        lambda item: item.update({"status": "required"}),
        lambda item: item.update({"basis": " "}),
        lambda item: item.update({"reason": ""}),
        lambda item: item.update({"source_evidence": []}),
        lambda item: item.update({"source_evidence": ["relative"]}),
    ],
)
def test_capability_exclusions_reject_invalid_fields(mutate: Callable[[dict[str, Any]], None]) -> None:
    exclusion = _capability_exclusion()
    mutate(exclusion)
    document = {"capability_exclusions": [exclusion]}

    summary, diagnostics = em._validate_capability_exclusions(document, _capability_lanes())

    assert summary == {"count": 0, "entries": []}
    assert "capability-exclusion-invalid" in _codes(diagnostics)


def test_capability_exclusions_reject_duplicate_id_and_key() -> None:
    exclusion = _capability_exclusion()
    document = {"capability_exclusions": [exclusion, copy.deepcopy(exclusion)]}

    summary, diagnostics = em._validate_capability_exclusions(document, _capability_lanes())

    assert _codes(diagnostics) == {"capability-exclusion-id-duplicate", "capability-exclusion-duplicate"}
    assert summary["count"] == 2


def test_capability_exclusions_reject_duplicate_key_with_unique_id() -> None:
    duplicate = _capability_exclusion(id="capability-2")
    document = {"capability_exclusions": [_capability_exclusion(), duplicate]}

    _, diagnostics = em._validate_capability_exclusions(document, _capability_lanes())

    assert _codes(diagnostics) == {"capability-exclusion-duplicate"}


def test_capability_exclusions_reject_unavailable_runtime_and_active_capability() -> None:
    unavailable = _capability_exclusion(id="capability-macos", platform="macos")
    conflict = _capability_exclusion(id="capability-core", capability="core")
    document = {"capability_exclusions": [unavailable, conflict]}

    summary, diagnostics = em._validate_capability_exclusions(document, _capability_lanes())

    assert _codes(diagnostics) == {"capability-exclusion-runtime-unavailable", "capability-exclusion-conflict"}
    assert summary["count"] == 2


# ---------------------------------------------------------------------------
# _validate_historical_capability_exclusions
# ---------------------------------------------------------------------------


def _historical_capability_record(python: str) -> dict[str, Any]:
    return {
        "id": f"pypy-{python}-windows-debug-mcp",
        "runtime": "PyPy",
        "python": python,
        "platform": "windows",
        "capability": "debug-mcp",
        "status": "unsupported",
        "historical_status": "retired-runtime",
        "basis": "upstream-dependency-wheel-availability",
        "reason": "pywin32 wheels only target CPython.",
        "source_evidence": ["https://pypi.org/project/pywin32/310/"],
    }


def _historical_capability_document() -> dict[str, Any]:
    return {
        "support_ledger": {
            "historical_capability_exclusions": [
                _historical_capability_record("3.10"),
                _historical_capability_record("3.11"),
            ]
        }
    }


def test_historical_capability_exclusions_require_list() -> None:
    summary, diagnostics = em._validate_historical_capability_exclusions({}, [])

    assert summary == {"count": 0, "entries": []}
    assert _codes(diagnostics) == {"historical-capability-exclusions-missing"}


def test_historical_capability_exclusions_reject_non_object_record() -> None:
    document = _historical_capability_document()
    document["support_ledger"]["historical_capability_exclusions"].append("not-an-object")

    summary, diagnostics = em._validate_historical_capability_exclusions(document, [])

    assert summary["count"] == 2
    assert _codes(diagnostics) == {"historical-capability-exclusion-invalid"}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda item: item.update({"id": None}),
        lambda item: item.update({"status": "supported"}),
        lambda item: item.update({"historical_status": "active"}),
        lambda item: item.update({"basis": ""}),
        lambda item: item.update({"reason": " "}),
        lambda item: item.update({"source_evidence": ["relative"]}),
        lambda item: item.update({"runtime": ""}),
    ],
)
def test_historical_capability_exclusions_reject_invalid_fields(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document = _historical_capability_document()
    mutate(document["support_ledger"]["historical_capability_exclusions"][0])

    _, diagnostics = em._validate_historical_capability_exclusions(document, [])

    assert "historical-capability-exclusion-invalid" in _codes(diagnostics)


def test_historical_capability_exclusions_reject_duplicate_id() -> None:
    document = _historical_capability_document()
    items = document["support_ledger"]["historical_capability_exclusions"]
    items[1]["id"] = items[0]["id"]

    _, diagnostics = em._validate_historical_capability_exclusions(document, [])

    assert "historical-capability-exclusion-invalid" in _codes(diagnostics)
    assert "historical-capability-exclusions-invalid" in _codes(diagnostics)


def test_historical_capability_exclusions_reject_extra_key() -> None:
    document = _historical_capability_document()
    extra = _historical_capability_record("3.11")
    extra.update({"id": "pypy-311-linux-debug-mcp", "platform": "linux"})
    document["support_ledger"]["historical_capability_exclusions"].append(extra)

    _, diagnostics = em._validate_historical_capability_exclusions(document, [])

    invalid = [item for item in diagnostics if item["code"] == "historical-capability-exclusions-invalid"]
    assert len(invalid) == 1
    assert "extra=" in invalid[0]["message"]


def test_historical_capability_exclusion_rejects_active_base_runtime() -> None:
    document = _historical_capability_document()
    lanes = [
        {
            "id": "pypy-311-windows",
            "status": "required",
            "runtime": "PyPy",
            "python": "3.11",
            "platform": "windows",
            "capability": "core",
        }
    ]

    _, diagnostics = em._validate_historical_capability_exclusions(document, lanes)

    assert _codes(diagnostics) == {"historical-capability-exclusion-runtime-active"}


# ---------------------------------------------------------------------------
# _validate_optional_integration_inventory
# ---------------------------------------------------------------------------


def _optional_integration_case() -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    environments = [
        "py313-pytest84-allure-lin",
        *(
            f"py314-pytestlatest-{gherkin}-xdist-coverage-{platform_suffix}"
            for gherkin in ("gherkin33", "gherkinlatest")
            for platform_suffix in ("lin", "mac", "win")
        ),
        "py314-debug-mcp",
        "py314-struct-bdd",
    ]
    workflow_cells: list[dict[str, Any]] = [
        {"id": environment, "job": "optional-integrations", "tox_envs": [environment]} for environment in environments
    ]
    lanes: list[dict[str, Any]] = []
    for cell in workflow_cells:
        environment = cell["tox_envs"][0]
        lane: dict[str, Any] = {
            "id": environment,
            "status": "required",
            "runtime": "CPython",
            "python": "3.14",
            "pytest": "9.x",
            "platform": "linux",
            "capability": "optional",
            "workflow_selector": environment,
            "tox_env": environment,
            "command": f"tox run -e {environment}",
            "extras": [],
            "prerequisites": [],
        }
        if "allure" in environment:
            lane["extras"] = ["allure"]
            lane["prerequisites"] = [
                {"type": "python-package", "name": "allure-python-commons-test", "version": "2.16.0"},
                {"type": "command", "name": "uv"},
            ]
        elif "debug-mcp" in environment:
            lane["extras"] = ["debug-mcp"]
            lane["prerequisites"] = [
                {"type": "python-package", "name": package, "version": requirement}
                for package, requirement in (
                    ("mcp-pdb", ">=0.6,<0.7"),
                    ("mcp", ">=1.24,<2"),
                    ("uvicorn", ">=0.34"),
                    ("pydantic", ">=2.0.3"),
                )
            ] + [{"type": "command", "name": "uv"}]
        elif "struct-bdd" in environment:
            lane["extras"] = ["struct-bdd"]
            lane["prerequisites"] = [
                {"type": "python-package", "name": package, "version": "latest"}
                for package in ("hjson", "json5", "pyhocon", "PyYAML")
            ] + [{"type": "command", "name": "uv"}]
        else:
            gherkin = "gherkin-official>=33,<34" if "gherkin33" in environment else "gherkin-official"
            lane["prerequisites"] = [
                {"type": "python-package", "name": "pytest-xdist", "version": "<4"},
                {"type": "python-package", "name": "gherkin-official", "requirement": gherkin},
            ]
        lanes.append(lane)

    document: dict[str, Any] = {
        "project": {"evidence": {"aggregate_groups": ["optional"]}},
        "runtime_policy": {"required_cells": []},
    }
    return document, lanes, workflow_cells


def _validate_optional(
    document: dict[str, Any], lanes: list[dict[str, Any]], workflow_cells: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    return em._validate_optional_integration_inventory(document, lanes, workflow_cells)


def test_optional_integration_inventory_accepts_isolated_lanes() -> None:
    document, lanes, workflow_cells = _optional_integration_case()

    summary, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert diagnostics == []
    assert summary["cellCount"] == 9
    assert summary["environmentCount"] == 9
    assert summary["aggregateGroup"] == "optional"
    assert "py313-pytest84-allure-lin" in summary["environments"]


@pytest.mark.parametrize(
    "document_mutation",
    [
        lambda document: document["project"].pop("evidence"),
        lambda document: document["project"].update({"evidence": {"aggregate_groups": ["serial"]}}),
        lambda document: document["project"].update({"evidence": {"aggregate_groups": "optional"}}),
        lambda document: document.pop("project"),
    ],
)
def test_optional_integration_inventory_requires_optional_evidence_group(
    document_mutation: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    document_mutation(document)

    summary, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-evidence-group-missing" in _codes(diagnostics)
    assert summary["aggregateGroup"] is None


def test_optional_integration_inventory_rejects_wrong_and_duplicate_environments() -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    first = workflow_cells[0]
    second = workflow_cells[1]
    second["tox_envs"] = [first["tox_envs"][0]]

    summary, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-workflow-environments-invalid" in _codes(diagnostics)
    assert summary["environmentCount"] == 9
    assert len(set(summary["environments"])) == 8


def test_optional_integration_inventory_rejects_non_isolated_workflow_cell() -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    workflow_cells[1]["tox_envs"].append("extra-optional-environment")

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-workflow-cell-not-isolated" in _codes(diagnostics)


def test_optional_integration_inventory_rejects_required_runtime_overlap() -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    document["runtime_policy"]["required_cells"] = [
        {"required_ci": {"tox_envs": ["py314-debug-mcp", "py314-struct-bdd"]}}
    ]

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    overlap = [item for item in diagnostics if item["code"] == "optional-workflow-overlaps-required-runtime"]
    assert len(overlap) == 1
    assert "py314-debug-mcp" in overlap[0]["message"]
    assert "py314-struct-bdd" in overlap[0]["message"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda lane: lane.update({"status": "optional"}),
        lambda lane: lane.update({"workflow_selector": "different-cell"}),
    ],
)
def test_optional_integration_inventory_requires_one_matching_required_lane(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    mutate(next(lane for lane in lanes if lane["id"] == "py313-pytest84-allure-lin"))

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-workflow-lane-unresolved" in _codes(diagnostics)


def test_optional_integration_inventory_reports_missing_lane_for_environment() -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    lanes[:] = [lane for lane in lanes if lane["id"] != "py314-debug-mcp"]

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    unresolved = [item for item in diagnostics if item["code"] == "optional-workflow-lane-unresolved"]
    assert len(unresolved) == 1
    assert "py314-debug-mcp" in unresolved[0]["message"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda lane: lane.update({"extras": []}),
        lambda lane: lane.update(
            {
                "prerequisites": [
                    {"type": "python-package", "name": "allure-python-commons-test", "version": "2.15.0"},
                    {"type": "command", "name": "uv"},
                ]
            }
        ),
        lambda lane: lane.update(
            {
                "prerequisites": [
                    {"type": "python-package", "name": "allure-python-commons-test", "version": "2.16.0"}
                ]
            }
        ),
        lambda lane: lane.update({"prerequisites": "not-a-list"}),
    ],
)
def test_optional_integration_inventory_validates_allure_prerequisites(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    mutate(next(lane for lane in lanes if lane["id"] == "py313-pytest84-allure-lin"))

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-allure-prerequisites-invalid" in _codes(diagnostics)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda lane: lane.update({"extras": ["other"]}),
        lambda lane: lane.update({"prerequisites": "not-a-list"}),
        lambda lane: lane.update(
            {
                "prerequisites": [
                    {"type": "python-package", "name": "hjson", "version": "latest"},
                    {"type": "python-package", "name": "json5", "version": "latest"},
                    {"type": "python-package", "name": "pyhocon", "version": "latest"},
                    {"type": "python-package", "name": "PyYAML", "version": "latest"},
                ]
            }
        ),
    ],
)
def test_optional_integration_inventory_validates_struct_bdd_prerequisites(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    mutate(next(lane for lane in lanes if lane["id"] == "py314-struct-bdd"))

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-struct-bdd-prerequisites-invalid" in _codes(diagnostics)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda lane: lane.update({"extras": []}),
        lambda lane: lane.update({"prerequisites": "not-a-list"}),
        lambda lane: lane.update(
            {
                "prerequisites": [
                    {"type": "python-package", "name": "mcp-pdb", "version": ">=0.6,<0.7"},
                    {"type": "python-package", "name": "mcp", "version": ">=1.24,<2"},
                    {"type": "python-package", "name": "uvicorn", "version": ">=0.34"},
                    {"type": "python-package", "name": "pydantic", "version": ">=2.0.3"},
                ]
            }
        ),
    ],
)
def test_optional_integration_inventory_validates_debug_mcp_prerequisites(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    mutate(next(lane for lane in lanes if lane["id"] == "py314-debug-mcp"))

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-debug-mcp-prerequisites-invalid" in _codes(diagnostics)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda lane: lane.update({"extras": ["unexpected"]}),
        lambda lane: lane.update(
            {
                "prerequisites": [
                    {"type": "python-package", "name": "pytest-xdist", "version": ">=4"},
                    {"type": "python-package", "name": "gherkin-official", "requirement": "gherkin-official>=33,<34"},
                ]
            }
        ),
        lambda lane: lane.update(
            {
                "prerequisites": [
                    {"type": "python-package", "name": "pytest-xdist", "version": "<4"},
                    {"type": "python-package", "name": "gherkin-official", "requirement": "gherkin-official"},
                ]
            }
        ),
        lambda lane: lane.update({"prerequisites": "not-a-list"}),
    ],
)
def test_optional_integration_inventory_validates_gherkin_xdist_prerequisites(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    document, lanes, workflow_cells = _optional_integration_case()
    mutate(next(lane for lane in lanes if lane["id"] == "py314-pytestlatest-gherkin33-xdist-coverage-lin"))

    _, diagnostics = _validate_optional(document, lanes, workflow_cells)

    assert "optional-xdist-prerequisites-invalid" in _codes(diagnostics)


# ---------------------------------------------------------------------------
# _classify_tox_listing, _index_cells, _pytest_factors
# ---------------------------------------------------------------------------


def test_classify_tox_listing_separates_concrete_environments_and_fragments() -> None:
    document = {
        "project": {"tox_selector_fragments": ["pytest80", "allure"]},
        "lanes": [
            "not-a-lane",
            {"status": "required", "tox_env": "py311-test"},
            {"status": "unsupported", "tox_env": "ignored-env"},
        ],
        "workflow_cells": ["not-a-cell", {"tox_envs": ["py311-test", 3]}],
    }

    concrete, fragments, diagnostics = em._classify_tox_listing(
        document, ["py311-test", "pytest80", "allure"]
    )

    assert concrete == ["py311-test"]
    assert fragments == ["pytest80", "allure"]
    assert diagnostics == []


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"project": "not-a-dict"},
        {"project": {"tox_selector_fragments": "pytest80"}},
        {"project": {"tox_selector_fragments": ["pytest80", ""]}},
        {"project": {"tox_selector_fragments": ["pytest80", 3]}},
    ],
)
def test_classify_tox_listing_rejects_invalid_selector_fragments(document: dict[str, Any]) -> None:
    concrete, fragments, diagnostics = em._classify_tox_listing(document, ["py311-test"])

    assert fragments == []
    assert concrete == ["py311-test"]
    assert "tox-selector-fragments-invalid" in _codes(diagnostics)


def test_classify_tox_listing_rejects_duplicate_selector_fragments() -> None:
    document = {
        "project": {"tox_selector_fragments": ["pytest80", "pytest80"]},
        "lanes": [],
        "workflow_cells": [],
    }

    _, fragments, diagnostics = em._classify_tox_listing(document, ["pytest80"])

    assert fragments == ["pytest80", "pytest80"]
    assert _codes(diagnostics) == {"tox-selector-fragments-duplicate"}


@pytest.mark.parametrize(
    "document",
    [
        {
            "project": {"tox_selector_fragments": ["pytest80"]},
            "lanes": [{"status": "required", "tox_env": "pytest80"}],
            "workflow_cells": [],
        },
        {
            "project": {"tox_selector_fragments": ["allure"]},
            "lanes": [],
            "workflow_cells": [{"tox_envs": ["allure"]}],
        },
    ],
)
def test_classify_tox_listing_rejects_fragment_used_as_environment(document: dict[str, Any]) -> None:
    _, _, diagnostics = em._classify_tox_listing(document, [])

    assert "tox-selector-fragment-used-as-environment" in _codes(diagnostics)


def test_classify_tox_listing_rejects_unclassified_tox_entries() -> None:
    document = {
        "project": {"tox_selector_fragments": ["pytest80"]},
        "lanes": [{"status": "required", "tox_env": "py311-test"}],
        "workflow_cells": [],
    }

    concrete, _, diagnostics = em._classify_tox_listing(document, ["py311-test", "pytest80", "mystery-env"])

    assert concrete == ["py311-test", "mystery-env"]
    assert _codes(diagnostics) == {"tox-listing-entry-unclassified"}
    assert "mystery-env" in next(item["message"] for item in diagnostics)


def test_pytest_factors_expand_ranges_and_skip_unsupported_values() -> None:
    factors = em._pytest_factors(["8.0-8.2", "8.9-9.0", "9.x", 7, 8.1, True, None, "", "10.0-9.0"])

    assert factors == {"8.0", "8.1", "8.2", "8.9", "9.0", "9.x", "7", "10.0-9.0"}
    assert em._pytest_factors("8.0-8.1") == {"8.0", "8.1"}
    assert em._pytest_factors(None) == set()


def test_index_cells_reports_invalid_tox_environments_and_keeps_last_duplicate() -> None:
    first = {"id": "cell-1", "tox_envs": ["env-1"]}
    second = {"id": "cell-1", "tox_envs": ["ok-env", "", "   ", 3]}
    cells = [{"tox_envs": ["skipped"]}, first, second]
    diagnostics: list[dict[str, str]] = []

    index = em._index_cells(cells, diagnostics)

    assert index == {"cell-1": second}
    assert len(diagnostics) == 3
    assert all(item["code"] == "cell-tox-env-invalid" for item in diagnostics)
    assert all(item["laneId"] == "cell-1" for item in diagnostics)


# ---------------------------------------------------------------------------
# workflow job checking and matrix selection
# ---------------------------------------------------------------------------


_WORKFLOW_JOBS: dict[str, Any] = {
    "jobs": {
        "matrix-select": {
            "outputs": {"full_matrix": "${{ steps.selector.outputs.cells }}"},
            "steps": [
                {
                    "id": "selector",
                    "run": "python scripts/env_matrix.py --job full-matrix --split-tox-envs --github-output",
                }
            ],
        },
        "full-matrix": {
            "needs": "matrix-select",
            "strategy": {
                "matrix": {"cell": "${{ fromJSON(needs.matrix-select.outputs.full_matrix) }}"},
            },
            "steps": [{"run": "echo run"}],
        },
    }
}


def _write_workflow(tmp_path: Path, document: dict[str, Any] | str, name: str = "main.yml") -> Path:
    path = tmp_path / ".github" / "workflows" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(document, str):
        path.write_text(document, encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def test_cell_selected_accepts_matching_matrix_selection(tmp_path: Path) -> None:
    workflow_path = _write_workflow(tmp_path, _WORKFLOW_JOBS)

    assert em._cell_selected(tmp_path, workflow_path, {"job": "full-matrix"}) == (True, "")


def test_cell_selected_accepts_whitespace_variant_expression(tmp_path: Path) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["full-matrix"]["strategy"]["matrix"]["cell"] = (
        "${{  fromJSON( needs.matrix-select.outputs.full_matrix )  }}"
    )
    workflow_path = _write_workflow(tmp_path, workflow)

    assert em._cell_selected(tmp_path, workflow_path, {"job": "full-matrix"}) == (True, "")


def test_cell_selected_rejects_unreadable_or_non_matrix_workflows(tmp_path: Path) -> None:
    missing_path = tmp_path / ".github" / "workflows" / "missing.yml"
    selected, detail = em._cell_selected(tmp_path, missing_path, {"job": "full-matrix"})
    assert selected is False
    assert "cannot be read" in detail

    no_command = _write_workflow(tmp_path, {"jobs": {}}, "no-command.yml")
    selected, detail = em._cell_selected(tmp_path, no_command, {"job": "full-matrix"})
    assert selected is False
    assert "does not generate a matrix" in detail

    invalid = _write_workflow(
        tmp_path,
        "scripts/env_matrix.py --job full-matrix\njobs: [unterminated\n",
        "invalid.yml",
    )
    selected, detail = em._cell_selected(tmp_path, invalid, {"job": "full-matrix"})
    assert selected is False
    assert "is not valid YAML" in detail


@pytest.mark.parametrize(
    "workflow",
    [
        ["scripts/env_matrix.py --job full-matrix"],
        {"note": "scripts/env_matrix.py --job full-matrix", "jobs": []},
        {"note": "scripts/env_matrix.py --job full-matrix", "jobs": {"other": {}}},
        {"note": "scripts/env_matrix.py --job full-matrix", "jobs": {"full-matrix": {}}},
        {"note": "scripts/env_matrix.py --job full-matrix", "jobs": {"full-matrix": {"strategy": {}}}},
        {"note": "scripts/env_matrix.py --job full-matrix", "jobs": {"full-matrix": {"strategy": {"matrix": {}}}}},
        {
            "note": "scripts/env_matrix.py --job full-matrix",
            "jobs": {"full-matrix": {"strategy": {"matrix": {"cell": 123}}}},
        },
    ],
)
def test_cell_selected_requires_matrix_cell_expression(tmp_path: Path, workflow: Any) -> None:
    workflow_path = _write_workflow(tmp_path, workflow, "invalid-matrix.yml")

    selected, detail = em._cell_selected(tmp_path, workflow_path, {"job": "full-matrix"})

    assert selected is False
    assert "has no matrix.cell expression" in detail


def test_cell_selected_requires_single_defined_selector_job(tmp_path: Path) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["full-matrix"]["needs"] = ["matrix-select", "other"]
    path = _write_workflow(tmp_path, workflow)
    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})
    assert selected is False
    assert "must depend on one inventory matrix selector job" in detail

    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    del workflow["jobs"]["full-matrix"]["needs"]
    path = _write_workflow(tmp_path, workflow)
    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})
    assert selected is False
    assert "must depend on one inventory matrix selector job" in detail

    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["full-matrix"]["needs"] = "missing-job"
    path = _write_workflow(tmp_path, workflow)
    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})
    assert selected is False
    assert "depends on an undefined matrix selector job" in detail

    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["note"] = "scripts/env_matrix.py --job full-matrix"
    workflow["jobs"]["matrix-select"] = "not-a-job"
    path = _write_workflow(tmp_path, workflow)
    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})
    assert selected is False
    assert "depends on an undefined matrix selector job" in detail


@pytest.mark.parametrize(
    "mutate",
    [
        lambda selector: selector.pop("steps"),
        lambda selector: selector.pop("outputs"),
        lambda selector: selector.update({"steps": "not-a-list"}),
        lambda selector: selector.update({"outputs": []}),
    ],
)
def test_cell_selected_requires_selector_steps_and_outputs(
    tmp_path: Path, mutate: Callable[[dict[str, Any]], None]
) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["note"] = "scripts/env_matrix.py --job full-matrix"
    mutate(workflow["jobs"]["matrix-select"])
    path = _write_workflow(tmp_path, workflow)

    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})

    assert selected is False
    assert "has no steps or declared outputs" in detail


@pytest.mark.parametrize(
    "selector",
    [
        {"outputs": {"full_matrix": "${{ steps.selector.outputs.cells }}"}, "steps": [{"id": "selector", "run": "echo"}]},
        {
            "outputs": {"full_matrix": "${{ steps.selector.outputs.cells }}"},
            "steps": [
                {"id": "selector", "run": "python scripts/env_matrix.py --job full-matrix"},
                {"id": "second", "run": "python scripts/env_matrix.py --job full-matrix"},
            ],
        },
        {
            "outputs": {"full_matrix": "${{ steps.selector.outputs.cells }}"},
            "steps": [{"id": 3, "run": "python scripts/env_matrix.py --job full-matrix --github-output"}],
        },
        {
            "outputs": {"full_matrix": "${{ steps.selector.outputs.cells }}"},
            "steps": ["not-a-step", {"run": "python scripts/env_matrix.py --job full-matrix"}],
        },
    ],
)
def test_cell_selected_requires_one_matching_selector_step(
    tmp_path: Path, selector: dict[str, Any]
) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["note"] = "scripts/env_matrix.py --job full-matrix"
    workflow["jobs"]["matrix-select"] = selector
    path = _write_workflow(tmp_path, workflow)

    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})

    assert selected is False
    assert "does not run exactly one" in detail


def test_cell_selected_requires_github_output_flag(tmp_path: Path) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["matrix-select"]["steps"][0]["run"] = (
        "python scripts/env_matrix.py --job full-matrix --split-tox-envs"
    )
    path = _write_workflow(tmp_path, workflow)

    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})

    assert selected is False
    assert "must pass --github-output" in detail


@pytest.mark.parametrize(
    "outputs",
    [
        {"full_matrix": "${{ steps.selector.outputs.other }}"},
        {"other": "${{ steps.other.outputs.cells }}"},
        {"full_matrix": "${{ steps.selector.outputs.cells }}", "duplicate": "${{ steps.selector.outputs.cells }}"},
    ],
)
def test_cell_selected_requires_exactly_one_matching_output(
    tmp_path: Path, outputs: dict[str, str]
) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["matrix-select"]["outputs"] = outputs
    path = _write_workflow(tmp_path, workflow)

    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})

    assert selected is False
    assert "does not expose exactly one output" in detail


def test_cell_selected_reports_wrong_consumed_output_and_wrong_expression(tmp_path: Path) -> None:
    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["full-matrix"]["strategy"]["matrix"]["cell"] = (
        "${{ fromJSON(needs.other-job.outputs.other_output) }}"
    )
    path = _write_workflow(tmp_path, workflow)
    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})
    assert selected is False
    assert "consumes matrix output 'other-job'.'other_output'" in detail
    assert "matrix-select" in detail and "full_matrix" in detail

    workflow = copy.deepcopy(_WORKFLOW_JOBS)
    workflow["jobs"]["full-matrix"]["strategy"]["matrix"]["cell"] = "${{ matrix.other }}"
    path = _write_workflow(tmp_path, workflow)
    selected, detail = em._cell_selected(tmp_path, path, {"job": "full-matrix"})
    assert selected is False
    assert "matrix.cell must consume" in detail


def test_workflow_path_supports_custom_and_native_go_parser_workflows(tmp_path: Path) -> None:
    assert em._workflow_path(tmp_path, {"workflow": ".github/workflows/custom.yml", "job": "x"}) == (
        tmp_path / ".github" / "workflows" / "custom.yml"
    )
    assert em._workflow_path(tmp_path, {"workflow": "", "job": "native-go-parser"}) == (
        tmp_path / ".github" / "workflows" / "native-go-parser.yml"
    )
    assert em._workflow_path(tmp_path, {"job": "full-matrix"}) == (
        tmp_path / ".github" / "workflows" / "main.yml"
    )


def test_load_workflow_jobs_handles_missing_invalid_and_valid_files(tmp_path: Path) -> None:
    assert em._load_workflow_jobs(tmp_path / "missing.yml") == set()

    invalid = tmp_path / "invalid.yml"
    invalid.write_text("jobs: [unterminated", encoding="utf-8")
    assert em._load_workflow_jobs(invalid) == set()

    not_mapping = tmp_path / "list.yml"
    not_mapping.write_text("- item\n", encoding="utf-8")
    assert em._load_workflow_jobs(not_mapping) == set()

    jobs_list = tmp_path / "jobs-list.yml"
    jobs_list.write_text("jobs: []\n", encoding="utf-8")
    assert em._load_workflow_jobs(jobs_list) == set()

    valid = _write_workflow(tmp_path, _WORKFLOW_JOBS)
    assert em._load_workflow_jobs(valid) == {"matrix-select", "full-matrix"}


def test_check_workflow_jobs_resolves_valid_jobs_and_reports_missing_job(tmp_path: Path) -> None:
    workflow = _write_workflow(tmp_path, _WORKFLOW_JOBS)
    cells = [
        {"id": "cell-1", "job": "full-matrix", "tox_envs": ["env-1"]},
        {"id": "cell-2", "job": "missing-job", "tox_envs": ["env-2"]},
        {"tox_envs": ["env-3"], "job": "full-matrix"},
    ]
    diagnostics: list[dict[str, str]] = []

    results = em._check_workflow_jobs(tmp_path, cells, diagnostics)

    assert results["cell-1"] == (True, "")
    assert results["cell-2"][0] is False
    assert set(results) == {"cell-1", "cell-2"}
    unresolved = [item for item in diagnostics if item["code"] == "workflow-job-unresolved"]
    assert len(unresolved) == 1
    assert unresolved[0]["laneId"] == "cell-2"
    assert ".github/workflows/main.yml" in unresolved[0]["message"].replace("\\", "/")
    assert "missing-job" in unresolved[0]["message"]
    assert workflow.exists()


def test_check_workflow_jobs_uses_custom_workflow_path(tmp_path: Path) -> None:
    custom = _write_workflow(tmp_path, _WORKFLOW_JOBS, "custom.yml")
    cells = [
        {
            "id": "cell-1",
            "job": "full-matrix",
            "workflow": ".github/workflows/custom.yml",
            "tox_envs": ["env-1"],
        }
    ]
    diagnostics: list[dict[str, str]] = []

    results = em._check_workflow_jobs(tmp_path, cells, diagnostics)

    assert results["cell-1"] == (True, "")
    assert diagnostics == []
    assert custom.exists()


def test_check_workflow_jobs_reports_unreadable_custom_workflow(tmp_path: Path) -> None:
    cells = [
        {
            "id": "cell-1",
            "job": "full-matrix",
            "workflow": ".github/workflows/missing.yml",
            "tox_envs": ["env-1"],
        }
    ]
    diagnostics: list[dict[str, str]] = []

    results = em._check_workflow_jobs(tmp_path, cells, diagnostics)

    assert results == {"cell-1": (False, f"workflow file {tmp_path / '.github' / 'workflows' / 'missing.yml'} cannot be read")}
    unresolved = [item for item in diagnostics if item["code"] == "workflow-job-unresolved"]
    assert len(unresolved) == 1
    assert unresolved[0]["laneId"] == "cell-1"
    assert "missing.yml" in unresolved[0]["message"]


# ---------------------------------------------------------------------------
# _list_tox_environments
# ---------------------------------------------------------------------------


def test_list_tox_environments_returns_none_when_tox_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(em.shutil, "which", lambda name: None)

    assert em._list_tox_environments(tmp_path) == (None, [])


def test_list_tox_environments_parses_tox_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(em.shutil, "which", lambda name: "/opt/tox")
    captured: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        captured.update(kwargs)
        return subprocess.CompletedProcess(
            command,
            0,
            "All environments:\n  py311-test  \n\npy312-test\n",
            "",
        )

    monkeypatch.setattr(em.subprocess, "run", fake_run)

    result, names = em._list_tox_environments(tmp_path)

    assert result is not None and result.returncode == 0
    assert names == ["py311-test", "py312-test"]
    assert captured["command"] == ["/opt/tox", "list", "--no-desc"]
    assert captured["cwd"] == tmp_path
    assert captured["capture_output"] is True
    assert captured["text"] is True
    assert captured["check"] is False
    assert captured["timeout"] == 120


def test_list_tox_environments_preserves_failed_tox_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(em.shutil, "which", lambda name: "/opt/tox")

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "py311-test\n", "tox configuration error\n")

    monkeypatch.setattr(em.subprocess, "run", fake_run)

    result, names = em._list_tox_environments(tmp_path)

    assert result is not None
    assert result.returncode == 1
    assert result.stderr == "tox configuration error\n"
    assert names == ["py311-test"]


@pytest.mark.parametrize(
    "error",
    [OSError("tox disappeared"), subprocess.TimeoutExpired(["tox"], 120)],
)
def test_list_tox_environments_converts_execution_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(em.shutil, "which", lambda name: "/opt/tox")

    def fake_run(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(em.subprocess, "run", fake_run)

    result, names = em._list_tox_environments(tmp_path)

    assert result is not None
    assert result.returncode == 127
    assert names == []
    assert str(error) in result.stderr


# ---------------------------------------------------------------------------
# public check_environment_inventory
# ---------------------------------------------------------------------------


def _copy_repo_inventory(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    inventory_path = tmp_path / "config" / "env-matrix.yaml"
    inventory_path.parent.mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "config" / "env-matrix.yaml", inventory_path)
    workflow = tmp_path / ".github" / "workflows" / "main.yml"
    workflow.parent.mkdir(parents=True)
    shutil.copy2(REPO_ROOT / ".github" / "workflows" / "main.yml", workflow)
    return inventory_path, _load_repo_document()


def _patch_inventory_check(
    monkeypatch: pytest.MonkeyPatch,
    document: dict[str, Any],
    *,
    tox_result: subprocess.CompletedProcess[str] | None = None,
    tox_names: list[str] | None = None,
    workflow_results: dict[str, tuple[bool, str]] | None = None,
) -> None:
    listing = _active_tox_listing(document) if tox_names is None else tox_names
    result = _tox_listing_result(listing) if tox_result is None else tox_result
    monkeypatch.setattr(em, "_list_tox_environments", lambda root: (result, listing))
    if workflow_results is None:
        workflow_results = {
            str(cell["id"]): (True, "")
            for cell in document.get("workflow_cells", [])
            if isinstance(cell, dict) and cell.get("id")
        }
    monkeypatch.setattr(em, "_check_workflow_jobs", lambda root, cells, diagnostics: workflow_results)


def test_check_environment_inventory_passes_for_repository_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inventory_path, document = _copy_repo_inventory(tmp_path)
    _patch_inventory_check(monkeypatch, document)

    report = em.check_environment_inventory(inventory_path)

    assert report["status"] == "pass", report.get("diagnostics")
    assert "diagnostics" not in report
    inventory = report["inventory"]
    assert inventory["path"] == em._display_inventory_path(inventory_path)
    assert inventory["requiredLaneCount"] == sum(em._status(lane) == "required" for lane in document["lanes"])
    assert inventory["toxEnvironments"] == _active_tox_listing(document)
    assert inventory["toxSelectorFragments"] == document["project"]["tox_selector_fragments"]
    assert inventory["configuredToxEnvironments"] == [
        name for name in _active_tox_listing(document) if name not in document["project"]["tox_selector_fragments"]
    ]
    assert inventory["workflowCells"] == document["workflow_cells"]
    assert inventory["supportLedger"]["historicalCellCount"] == 12
    assert inventory["supportLedger"]["laneProvenanceCount"] == len(document["support_ledger"]["lane_provenance"])
    assert inventory["supportLedger"]["exclusionCount"] == 15
    assert inventory["supportLedger"]["historicalCapabilityExclusionCount"] == 2
    assert inventory["runtimeInventory"]["rowCount"] == 1
    assert inventory["runtimeInventory"]["exclusionCount"] == 3
    assert inventory["capabilityExclusions"] == {"count": 0, "entries": []}
    assert inventory["historicalCapabilityExclusions"]["count"] == 2
    assert inventory["runtimePolicy"]["requiredCellCount"] == 17
    assert inventory["runtimePolicy"]["exclusionCount"] == 7
    assert inventory["optionalIntegrations"]["cellCount"] == 9
    assert inventory["optionalIntegrations"]["environmentCount"] == 9
    assert inventory["optionalIntegrations"]["aggregateGroup"] == "optional"
    proof = report["proof"]
    assert proof["tox"]["command"] == ["tox", "list", "--no-desc"]
    assert proof["tox"]["environments"] == inventory["toxEnvironments"]
    assert proof["tox"]["configuredEnvironments"] == inventory["configuredToxEnvironments"]
    assert proof["tox"]["selectorFragments"] == inventory["toxSelectorFragments"]
    assert len(proof["lanes"]) == len(document["lanes"])
    lane_proof = next(item for item in proof["lanes"] if item["id"] == "cpython-311-linux")
    assert lane_proof["ci"] == {
        "workflow": ".github/workflows/main.yml",
        "selector": "cpython-311-linux",
        "selected": True,
    }
    assert lane_proof["tox"]["resolved"] is True
    assert set(proof["activeEnvironment"]) == {"runtime", "python", "pytest", "platform"}


def test_check_environment_inventory_probes_requested_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inventory_path, document = _copy_repo_inventory(tmp_path)
    lane = next(item for item in document["lanes"] if item.get("id") == "cpython-311-linux")
    lane["expected_carrier"] = {
        "kind": "tool",
        "path": "tests/test_probe.py",
        "command": "pytest tests/test_probe.py",
    }
    probe_path = tmp_path / "tests" / "test_probe.py"
    probe_path.parent.mkdir(parents=True)
    probe_path.write_text("def test_probe(): pass\n", encoding="utf-8")
    inventory_path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    _patch_inventory_check(monkeypatch, document)

    report = em.check_environment_inventory(inventory_path, lane_id="cpython-311-linux")

    assert report["status"] == "pass", report.get("diagnostics")
    lane_proof = next(item for item in report["proof"]["lanes"] if item["id"] == "cpython-311-linux")
    assert lane_proof["carrier"]["selected"] is True
    assert lane_proof["carrier"]["selectedCount"] == 1
    assert lane_proof["carrier"]["command"] == "pytest tests/test_probe.py"


def test_check_environment_inventory_reports_unknown_lane_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {
        "project": {"tox_selector_fragments": []},
        "lanes": [
            {
                "id": "lane-1",
                "status": "optional",
                "runtime": "CPython",
                "python": "3.11",
                "pytest": "9.x",
                "platform": "linux",
                "capability": "core",
                "tox_env": "env-1",
                "workflow_selector": None,
                "command": "tox run -e env-1",
                "prerequisites": [],
                "expected_carrier": {"kind": "tool", "command": "python -V"},
            }
        ],
        "workflow_cells": [{"id": "cell-1", "tox_envs": ["env-1"]}],
        "support_ledger": {"lane_provenance": []},
    }
    inventory_path = _write_inventory(tmp_path, document)
    _patch_inventory_check(monkeypatch, document, tox_names=["env-1"], workflow_results={"cell-1": (True, "")})

    report = em.check_environment_inventory(inventory_path, lane_id="missing-lane")

    assert report["status"] == "fail"
    missing = [item for item in report["diagnostics"] if item["code"] == "lane-not-found"]
    assert len(missing) == 1
    assert missing[0]["laneId"] == "missing-lane"
    assert "missing-lane" in missing[0]["message"]
    assert len(report["proof"]["lanes"]) == 1


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        ("lanes: [unterminated", "invalid YAML in"),
        ("- just-a-list\n", "must contain a YAML object"),
    ],
)
def test_check_environment_inventory_rejects_invalid_yaml(
    tmp_path: Path, content: str, fragment: str
) -> None:
    inventory_path = _write_inventory(tmp_path, content)

    report = em.check_environment_inventory(inventory_path)

    assert report["status"] == "fail"
    assert set(report) == {"status", "diagnostics"}
    assert report["diagnostics"][0]["code"] == "invalid-inventory"
    assert report["diagnostics"][0]["laneId"] == "inventory"
    assert fragment in report["diagnostics"][0]["message"]


def test_check_environment_inventory_rejects_missing_file(tmp_path: Path) -> None:
    report = em.check_environment_inventory(tmp_path / "config" / "missing.yaml")

    assert report["status"] == "fail"
    assert report["diagnostics"][0]["code"] == "invalid-inventory"
    assert "No such file" in report["diagnostics"][0]["message"] or "cannot" in report["diagnostics"][0]["message"]


def test_check_environment_inventory_reports_missing_pyyaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inventory_path = _write_inventory(tmp_path, {"lanes": [], "workflow_cells": []})
    original_import = em.importlib.import_module

    def broken_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "yaml":
            raise ImportError(name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(em.importlib, "import_module", broken_import)

    report = em.check_environment_inventory(inventory_path)

    assert report["status"] == "fail"
    assert report["diagnostics"][0]["code"] == "invalid-inventory"
    assert "PyYAML is required" in report["diagnostics"][0]["message"]


def test_check_environment_inventory_reports_missing_lanes_and_workflow_cells(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {"lanes": "not-a-list", "workflow_cells": []}
    inventory_path = _write_inventory(tmp_path, document)
    monkeypatch.setattr(em, "_list_tox_environments", lambda root: (_tox_listing_result([]), []))
    monkeypatch.setattr(em, "_check_workflow_jobs", lambda root, cells, diagnostics: {})

    report = em.check_environment_inventory(inventory_path)

    assert report["status"] == "fail"
    codes = _codes(report["diagnostics"])
    assert {"missing-lanes", "missing-workflow-cells"} <= codes
    missing_lanes = next(item for item in report["diagnostics"] if item["code"] == "missing-lanes")
    missing_cells = next(item for item in report["diagnostics"] if item["code"] == "missing-workflow-cells")
    assert missing_lanes["laneId"] == "inventory"
    assert missing_cells["laneId"] == "inventory"
    assert report["inventory"]["workflowCells"] == []
    assert report["inventory"]["requiredLaneCount"] == 0


def test_check_environment_inventory_reports_tox_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {"lanes": [], "workflow_cells": []}
    inventory_path = _write_inventory(tmp_path, document)
    monkeypatch.setattr(em, "_list_tox_environments", lambda root: (None, []))
    monkeypatch.setattr(em, "_check_workflow_jobs", lambda root, cells, diagnostics: {})

    report = em.check_environment_inventory(inventory_path)

    assert report["status"] == "fail"
    tox_diag = next(item for item in report["diagnostics"] if item["code"] == "tox-unavailable")
    assert tox_diag["laneId"] == "tox"
    assert "tox" in tox_diag["remedy"]
    assert report["inventory"]["toxEnvironments"] == []
    assert report["inventory"]["configuredToxEnvironments"] == []
    assert report["proof"]["tox"]["environments"] == []


@pytest.mark.parametrize(
    ("result", "expected_detail"),
    [
        (subprocess.CompletedProcess(["tox"], 2, "stdout detail", "stderr detail"), "stderr detail"),
        (subprocess.CompletedProcess(["tox"], 2, "stdout-only-detail\n", ""), "stdout-only-detail"),
    ],
)
def test_check_environment_inventory_reports_tox_list_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    result: subprocess.CompletedProcess[str],
    expected_detail: str,
) -> None:
    document = {"lanes": [], "workflow_cells": []}
    inventory_path = _write_inventory(tmp_path, document)
    monkeypatch.setattr(em, "_list_tox_environments", lambda root: (result, []))
    monkeypatch.setattr(em, "_check_workflow_jobs", lambda root, cells, diagnostics: {})

    report = em.check_environment_inventory(inventory_path)

    assert report["status"] == "fail"
    tox_diag = next(item for item in report["diagnostics"] if item["code"] == "tox-list-failed")
    assert expected_detail in tox_diag["message"]
    assert "tox list --no-desc" in tox_diag["remedy"]


def test_check_environment_inventory_uses_relative_display_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {"lanes": [], "workflow_cells": []}
    _write_inventory(tmp_path, document)
    monkeypatch.setattr(em, "_list_tox_environments", lambda root: (_tox_listing_result([]), []))
    monkeypatch.setattr(em, "_check_workflow_jobs", lambda root, cells, diagnostics: {})
    monkeypatch.chdir(tmp_path)

    report = em.check_environment_inventory(Path("config") / "env-matrix.yaml")

    assert report["inventory"]["path"] == "config/env-matrix.yaml"
