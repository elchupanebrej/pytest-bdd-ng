"""Contract checks for the #409 parity evidence ledger."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path

import pytest

LEDGER = Path(__file__).resolve().parents[3] / "docs" / "parity" / "ledger.json"
LEDGER_MD = LEDGER.with_suffix(".md")
REPO_ROOT = LEDGER.parents[2]
CATEGORIES = {
    "proven analogue",
    "agreed replacement/addition",
    "agreed exclusion",
    "unproven gap",
}


def _ledger() -> dict:
    return json.loads(LEDGER.read_text(encoding="utf-8"))


def test_row_identities_and_category_counts_match() -> None:
    ledger = _ledger()
    rows = ledger["rows"]
    assert len(rows) == 219
    assert len({(row["path"], row["line"]) for row in rows}) == 219
    assert [row["id"] for row in rows] == list(range(1, 220))
    assert {row["category"] for row in rows} <= CATEGORIES
    counts = Counter(row["category"] for row in rows)
    assert ledger["counts"] == {"total": 219, **{category: counts[category] for category in CATEGORIES}}


def test_agreed_rows_cite_a_resolvable_numbered_decision() -> None:
    ledger = _ledger()
    decisions = {decision["id"] for decision in ledger["decisions"]}
    agreed = [row for row in ledger["rows"] if row["category"].startswith("agreed")]
    assert agreed
    for row in agreed:
        assert row["decision"] in decisions, row["path"]
        for extra in row.get("also", []):
            assert extra in decisions, row["path"]


def test_unproven_rows_carry_a_reason_and_no_borrowed_evidence() -> None:
    ledger = _ledger()
    unproven = [row for row in ledger["rows"] if row["category"] == "unproven gap"]
    for row in unproven:
        assert row["reason"] and row["reason"].strip(), row["path"]
        assert row["evidence"] is None
        assert row["probe"] is None


def test_proven_rows_have_probe_and_observation() -> None:
    ledger = _ledger()
    for row in ledger["rows"]:
        if row["category"] != "proven analogue":
            continue
        assert row["probe"], row["path"]
        assert row["command"], row["path"]
        assert row["exit"] is not None, row["path"]
        assert row["result"], row["path"]


def test_parity_flag_agrees_with_the_statement() -> None:
    ledger = _ledger()
    unproven = [row for row in ledger["rows"] if row["category"] == "unproven gap"]
    assert ledger["full_parity_claimed"] is False
    assert "No full parity is claimed" in ledger["parity_statement"]
    for row in unproven:
        assert str(row["id"]) in ledger["parity_statement"]


def test_ledger_binds_the_proof_ref_and_wheel() -> None:
    ledger = _ledger()
    assert ledger["final_revision"] == {
        "repo": "elchupanebrej/pytest-bdd-ng",
        "ref": "parity/final-gaps-proof",
        "sha": "aa4a5893571a44a940fd739c1334e62e89babf3c",
        "resolvable": True,
        "resolvable_via": "git ls-remote origin parity/final-gaps-proof",
    }
    assert ledger["wheel"]["built_from"] == ledger["final_revision"]["sha"]
    assert ledger["wheel"]["filename"] == "pytest_cuke-2.3.1-py3-none-any.whl"
    assert len(ledger["wheel"]["sha256"]) == 64
    assert len(ledger["former_unexecuted_rows"]) == 16
    assert len(ledger["nested_docstring_rows"]) == 2


def _validate_wheel_receipt(ledger: dict, root: Path) -> Path:
    receipt = ledger.get("wheel_receipt")
    assert receipt, "the ledger must name the retained wheel acceptance receipt"
    path = root / receipt["path"]
    assert path.is_file(), f"wheel receipt is missing: {path}"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert receipt["sha256"] == digest, f"wheel receipt sha256 does not match {path}"
    assert receipt["wheel_sha256"] == ledger["wheel"]["sha256"], "receipt does not bind the ledger wheel"
    return path


def test_wheel_receipt_binds_the_final_wheel() -> None:
    ledger = _ledger()
    path = _validate_wheel_receipt(ledger, REPO_ROOT)

    text = path.read_text(encoding="utf-8")
    assert ledger["wheel"]["sha256"] in text
    assert ledger["wheel"]["filename"] in text
    assert ledger["final_revision"]["sha"] in text
    assert ledger["wheel_receipt"]["path"] in LEDGER_MD.read_text(encoding="utf-8")


def test_wheel_receipt_digest_mismatch_is_rejected(tmp_path: Path) -> None:
    ledger = _ledger()
    shutil.copy(REPO_ROOT / ledger["wheel_receipt"]["path"], tmp_path / "receipt.md")
    ledger["wheel_receipt"] = ledger["wheel_receipt"] | {"path": "receipt.md", "sha256": "0" * 64}

    with pytest.raises(AssertionError, match="sha256"):
        _validate_wheel_receipt(ledger, tmp_path)


def test_markdown_projection_matches_the_json() -> None:
    ledger = _ledger()
    markdown = LEDGER_MD.read_text(encoding="utf-8")

    assert f"> **{ledger['parity_statement']}**" in markdown

    counts = ledger["counts"]
    for category, count in counts.items():
        if category == "total":
            continue
        assert re.search(rf"^\| {re.escape(category)} \| {count} \|$", markdown, re.MULTILINE), category
    agreed = counts["agreed replacement/addition"] + counts["agreed exclusion"]
    assert f"## Unproven gaps ({counts['unproven gap']})" in markdown
    assert f"## Agreed replacements and exclusions ({agreed})" in markdown

    for decision in ledger["decisions"]:
        assert f"| `{decision['id']}` |" in markdown, decision["id"]

    matrix = markdown.split("## Matrix: 219 external declarations", 1)[1]
    for row in ledger["rows"]:
        match = re.search(rf"^\| {row['id']} \| (.+)$", matrix, re.MULTILINE)
        assert match, row["id"]
        line = match.group(0)
        assert f"| {row['category']} |" in line, row["id"]
        if row["category"].startswith("agreed"):
            assert f"decision {row['decision']}" in line, row["id"]


def test_evidence_is_declared_in_proof_runs() -> None:
    ledger = _ledger()
    proof_runs = ledger["proof_runs"]
    declared_shas = {run["sha"] for run in proof_runs}
    declared_runs = {run["run"] for run in proof_runs}
    for row in ledger["rows"]:
        evidence = row.get("evidence")
        if not evidence:
            continue
        assert evidence["sha"] in declared_shas, (row["id"], evidence["sha"])
        if evidence.get("run") is not None:
            assert evidence["run"] in declared_runs, (row["id"], evidence["run"])
    final_sha = ledger["final_revision"]["sha"]
    assert any(
        run.get("role") == "proof run"
        and run.get("conclusion") == "success"
        and run.get("sha") == final_sha
        for run in proof_runs
    ), f"no successful proof run for final_revision {final_sha}"
