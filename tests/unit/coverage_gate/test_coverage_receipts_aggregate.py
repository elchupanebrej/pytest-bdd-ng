"""Coverage aggregate receipt verification (16 gated profiles, exact SHA)."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SHA = "b" * 40


def _aggregator() -> dict:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    try:
        return runpy.run_path(str(PROJECT_ROOT / "scripts" / "aggregate_env_evidence.py"))
    finally:
        sys.path.remove(str(PROJECT_ROOT / "scripts"))


def _receipt(
    profile: str, *, measured: bool = True, outcome: str = "passed", exit_code: int = 0, floor: int = 85
) -> dict:
    return {
        "capability": {"name": "coverage.gate", "version": "1.0"},
        "outcome": outcome,
        "exit_code": exit_code,
        "combined": {"floor": floor},
        "run": {
            "profile": profile,
            "token": "tok",
            "revision": {"expected": SHA, "observed": SHA, "match": True},
        },
        "promised_children": [
            {"id": "installed-wheel-consumer", "status": "measured" if measured else "missing_fragment"}
        ]
        if profile in ("py315-pytestlatest-coverage-lin", "py315-pytestlatest-coverage-win")
        else [],
    }


def _write_receipts(root: Path, profiles: list[str], **kwargs: object) -> None:
    for profile in profiles:
        directory = root / profile / "token-dir"
        directory.mkdir(parents=True)
        (directory / "receipt.json").write_text(json.dumps(_receipt(profile, **kwargs)), encoding="utf-8")  # type: ignore[arg-type]


def test_verify_coverage_receipts_passes_with_all_profiles(tmp_path: Path) -> None:
    aggregator = _aggregator()
    _write_receipts(tmp_path, list(aggregator["GATED_PROFILES"]))
    summary, errors = aggregator["verify_coverage_receipts"](tmp_path, SHA)
    assert errors == []
    assert summary["outcome"] == "passed"
    assert summary["receipt_count"] == 16


def test_verify_coverage_receipts_missing_profile_fails(tmp_path: Path) -> None:
    aggregator = _aggregator()
    profiles = [p for p in aggregator["GATED_PROFILES"] if p != "pypy312-pytestlatest-coverage-lin"]
    _write_receipts(tmp_path, profiles)
    _summary, errors = aggregator["verify_coverage_receipts"](tmp_path, SHA)
    assert any("pypy312-pytestlatest-coverage-lin" in error for error in errors)


def test_verify_coverage_receipts_duplicate_profile_fails(tmp_path: Path) -> None:
    aggregator = _aggregator()
    _write_receipts(tmp_path, list(aggregator["GATED_PROFILES"]))
    extra = tmp_path / "extra" / "receipt.json"
    extra.parent.mkdir()
    extra.write_text(json.dumps(_receipt(aggregator["GATED_PROFILES"][0])), encoding="utf-8")
    _summary, errors = aggregator["verify_coverage_receipts"](tmp_path, SHA)
    assert any("duplicate coverage receipts" in error for error in errors)


def test_verify_coverage_receipts_nonzero_exit_code_fails(tmp_path: Path) -> None:
    aggregator = _aggregator()
    _write_receipts(tmp_path, list(aggregator["GATED_PROFILES"]), exit_code=2)
    _summary, errors = aggregator["verify_coverage_receipts"](tmp_path, SHA)
    assert any("exit_code" in error for error in errors)


def test_verify_coverage_receipts_wrong_floor_fails(tmp_path: Path) -> None:
    aggregator = _aggregator()
    _write_receipts(tmp_path, list(aggregator["GATED_PROFILES"]), floor=50)
    _summary, errors = aggregator["verify_coverage_receipts"](tmp_path, SHA)
    assert any("floor" in error for error in errors)


def test_verify_coverage_receipts_unmeasured_proof_consumer_fails(tmp_path: Path) -> None:
    aggregator = _aggregator()
    _write_receipts(tmp_path, list(aggregator["GATED_PROFILES"]), measured=False)
    _summary, errors = aggregator["verify_coverage_receipts"](tmp_path, SHA)
    assert any("installed-wheel-consumer measured" in error for error in errors)
