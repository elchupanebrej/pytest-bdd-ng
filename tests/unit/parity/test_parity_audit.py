"""Negative fixtures for the public-artifact parity audit validators (#437)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from scripts.parity_audit import (
    AuditFailure,
    check_agreed_rows,
    check_category_counts,
    check_ci_evidence,
    check_enumeration,
    check_examples,
    check_receipts,
    check_wheel_receipt,
    enumerate_reference,
    fetch_refs,
)

SHA = "a" * 40
WHEEL_SHA = "b" * 64


def _receipt_row(row_id: int, path: str, digest: str) -> dict:
    return {
        "id": row_id,
        "category": "exact analogue",
        "evidence": {"kind": "receipt", "path": path, "sha256": digest},
    }


def test_receipts_validate_against_the_extracted_ledger_tree(tmp_path: Path) -> None:
    target = tmp_path / "docs/parity/evidence/receipt.md"
    target.parent.mkdir(parents=True)
    target.write_text("evidence\n", encoding="utf-8")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    ledger = {
        "rows": [_receipt_row(1, "docs/parity/evidence/receipt.md", digest)],
        "counts": {"total": 1},
    }

    check_receipts(ledger, tmp_path)


def test_receipts_reject_a_missing_receipt(tmp_path: Path) -> None:
    ledger = {
        "rows": [_receipt_row(7, "docs/parity/evidence/absent.md", "0" * 64)],
        "counts": {"total": 1},
    }

    with pytest.raises(AuditFailure, match=r"row 7 receipt missing"):
        check_receipts(ledger, tmp_path)


def test_receipts_reject_a_hash_mismatch(tmp_path: Path) -> None:
    target = tmp_path / "docs/parity/evidence/receipt.md"
    target.parent.mkdir(parents=True)
    target.write_text("evidence\n", encoding="utf-8")
    ledger = {
        "rows": [_receipt_row(8, "docs/parity/evidence/receipt.md", "0" * 64)],
        "counts": {"total": 1},
    }

    with pytest.raises(AuditFailure, match=r"row 8 receipt hash mismatch"):
        check_receipts(ledger, tmp_path)


def _enumeration() -> dict:
    rows = [
        {"path": "01 Tutorial/01 Launch.feature.md", "line": 4, "kind": "Scenario", "title": "Launch"},
        {"path": "03 Scenario/01 Outline.feature.md", "line": 9, "kind": "Scenario Outline", "title": "Outline"},
        {"path": "03 Scenario/01 Outline.feature.md", "line": 20, "kind": "Example", "title": "Example"},
    ]
    return {
        "feature_files": 78,
        "external_declarations": 219,
        "kind_counts": {"Scenario": 203, "Scenario Outline": 2, "Example": 14},
        "nested_docstring_declarations": 2,
        "nested_fenced_declarations": 111,
        "rows": rows,
    }


def _ledger_for_enumeration(rows: list[dict]) -> dict:
    return {"rows": rows}


def test_enumeration_accepts_the_reproduced_counts() -> None:
    enumeration = _enumeration()
    ledger = _ledger_for_enumeration([dict(row) for row in enumeration["rows"]])

    check_enumeration(ledger, enumeration)


def test_enumeration_rejects_a_wrong_declaration_count() -> None:
    enumeration = _enumeration()
    enumeration["external_declarations"] = 218
    ledger = _ledger_for_enumeration([dict(row) for row in enumeration["rows"]])

    with pytest.raises(AuditFailure, match=r"219"):
        check_enumeration(ledger, enumeration)


def test_enumeration_rejects_a_row_that_differs_from_the_ledger() -> None:
    enumeration = _enumeration()
    ledger_rows = [dict(row) for row in enumeration["rows"]]
    ledger_rows[0]["title"] = "Different launch"

    with pytest.raises(AuditFailure, match=r"01 Tutorial/01 Launch.feature.md:4"):
        check_enumeration(_ledger_for_enumeration(ledger_rows), enumeration)


def _ledger_rows(categories: list[str]) -> dict:
    counts = {
        "total": len(categories),
        "exact analogue": 0,
        "semantic analogue": 0,
        "agreed replacement/addition": 0,
        "agreed exclusion": 0,
        "unverified": 0,
    }
    for category in categories:
        if category in counts:
            counts[category] += 1
    return {
        "rows": [{"id": index, "category": category} for index, category in enumerate(categories, 1)],
        "counts": counts,
    }


def test_category_counts_recompute_from_the_rows() -> None:
    ledger = _ledger_rows(["exact analogue", "semantic analogue"])

    check_category_counts(ledger, expected_total=2)


def test_category_counts_reject_a_ledger_total_that_does_not_recompute() -> None:
    ledger = _ledger_rows(["exact analogue", "exact analogue"])
    ledger["counts"]["exact analogue"] = 1

    with pytest.raises(AuditFailure, match=r"counts"):
        check_category_counts(ledger, expected_total=2)


def test_category_counts_reject_an_unknown_class() -> None:
    ledger = _ledger_rows(["probably fine"])

    with pytest.raises(AuditFailure, match=r"row 1"):
        check_category_counts(ledger, expected_total=1)


def _ci_row(**evidence_overrides) -> dict:
    evidence = {
        "kind": "ci-run",
        "run": "100",
        "attempt": 2,
        "sha": SHA,
        "job": "cell",
        "cell": "cell",
        "artifact": "artifact",
        "outcome": "passed",
    }
    evidence.update(evidence_overrides)
    return {"id": 11, "category": "exact analogue", "evidence": evidence}


RUN = {"id": 100, "run_attempt": 2, "conclusion": "success", "head_sha": SHA}
JOBS = [{"name": "cell", "conclusion": "success"}]
ARTIFACTS = [{"name": "artifact", "expired": False}]


def test_ci_evidence_accepts_a_successful_job_and_artifact() -> None:
    check_ci_evidence(_ci_row(), RUN, JOBS, ARTIFACTS)


def test_ci_evidence_rejects_a_failed_job() -> None:
    jobs = [{"name": "cell", "conclusion": "failure"}]

    with pytest.raises(AuditFailure, match=r"row 11 job did not succeed"):
        check_ci_evidence(_ci_row(), RUN, jobs, ARTIFACTS)


def test_ci_evidence_rejects_an_absent_job() -> None:
    with pytest.raises(AuditFailure, match=r"row 11 job absent"):
        check_ci_evidence(_ci_row(job="other"), RUN, JOBS, ARTIFACTS)


def test_ci_evidence_rejects_a_wrong_attempt() -> None:
    with pytest.raises(AuditFailure, match=r"row 11 attempt 1 does not match"):
        check_ci_evidence(_ci_row(attempt=1), RUN, JOBS, ARTIFACTS)


def test_ci_evidence_rejects_an_absent_artifact() -> None:
    with pytest.raises(AuditFailure, match=r"row 11 artifact absent"):
        check_ci_evidence(_ci_row(), RUN, JOBS, [])


def test_ci_evidence_rejects_a_run_whose_sha_differs() -> None:
    run = dict(RUN, head_sha="c" * 40)

    with pytest.raises(AuditFailure, match=r"row 11 run sha"):
        check_ci_evidence(_ci_row(), run, JOBS, ARTIFACTS)


DECISIONS = [{"id": "D1", "text": "Covering decision.", "covers": [1]}]


def _agreed_rows() -> dict:
    return {
        "rows": [
            {
                "id": 1,
                "category": "agreed replacement/addition",
                "decision": "D1",
                "decision_note": "Agreed by the owner.",
                "decision_quote": "Covering decision.",
            }
        ],
        "counts": {"total": 1},
        "decisions": DECISIONS,
    }


def test_agreed_rows_cite_a_decision_that_covers_them() -> None:
    check_agreed_rows(_agreed_rows())


def test_agreed_rows_reject_a_missing_decision_quote() -> None:
    ledger = _agreed_rows()
    del ledger["rows"][0]["decision_quote"]

    with pytest.raises(AuditFailure, match=r"row 1 has no decision_quote"):
        check_agreed_rows(ledger)


def test_agreed_rows_reject_a_quote_not_in_the_decision_text() -> None:
    ledger = _agreed_rows()
    ledger["rows"][0]["decision_quote"] = "unrelated words"

    with pytest.raises(AuditFailure, match=r"not a substring"):
        check_agreed_rows(ledger)


def test_agreed_rows_reject_a_missing_decision_note() -> None:
    ledger = _agreed_rows()
    ledger["rows"][0]["decision_note"] = ""

    with pytest.raises(AuditFailure, match=r"row 1 has no decision_note"):
        check_agreed_rows(ledger)


def test_agreed_rows_reject_a_decision_that_does_not_cover_the_row() -> None:
    ledger = _agreed_rows()
    ledger["decisions"] = [{"id": "D1", "text": "Other row.", "covers": [2]}]

    with pytest.raises(AuditFailure, match=r"row 1"):
        check_agreed_rows(ledger)


EXAMPLE_VALUES = {
    "extension": ".bdd.hjson",
    "mimetype": "application/x.struct_bdd+hjson",
}
EXAMPLE_OBSERVED = "example.bdd.hjson application/x.struct_bdd+hjson"
EXAMPLE_RECEIPT = "docs/parity/evidence/mimetype-examples-evidence.md"


def _examples_ledger(tmp_path: Path) -> dict:
    receipt = tmp_path / EXAMPLE_RECEIPT
    receipt.parent.mkdir(parents=True)
    receipt.write_text(f"wheel {WHEEL_SHA}\n{EXAMPLE_OBSERVED}\n", encoding="utf-8")
    return {
        "final_revision": {"sha": SHA},
        "wheel": {"sha256": WHEEL_SHA},
        "rows": [
            {
                "id": 1,
                "path": "11 Mimetype/02 Edge cases.feature.md",
                "line": 4,
                "kind": "Scenario Outline",
                "title": "StructBDD extension resolves correctly",
            }
        ],
        "examples": {
            "declaration_count": 1,
            "execution_count": 1,
            "rows": [
                {
                    "id": 1,
                    "declaration": {
                        "path": "11 Mimetype/02 Edge cases.feature.md",
                        "line": 4,
                        "title": "StructBDD extension resolves correctly",
                    },
                    "examples_line": 8,
                    "row": 1,
                    "values": dict(EXAMPLE_VALUES),
                    "evidence": {
                        "kind": "probe-receipt",
                        "probe": "mimetype-examples",
                        "command": "<venv>/bin/python scripts/parity_mimetype_examples_probe.py",
                        "result": EXAMPLE_OBSERVED,
                        "receipt": {
                            "path": EXAMPLE_RECEIPT,
                            "sha256": hashlib.sha256(receipt.read_bytes()).hexdigest(),
                        },
                        "sha": SHA,
                        "wheel_sha256": WHEEL_SHA,
                        "outcome": "passed",
                        "observed": EXAMPLE_OBSERVED,
                    },
                }
            ],
        },
    }


def _examples_enumeration() -> dict:
    return {
        "outline_execution_rows": [
            {
                "path": "11 Mimetype/02 Edge cases.feature.md",
                "declaration_line": 4,
                "row_index": 1,
                "values": dict(EXAMPLE_VALUES),
            }
        ]
    }


def _check_examples(ledger: dict, tmp_path: Path) -> None:
    check_examples(
        ledger,
        _examples_enumeration(),
        tmp_path,
        expected_declarations=1,
        expected_executions=1,
    )


def test_examples_rows_are_bound_to_the_proof_revision(tmp_path: Path) -> None:
    _check_examples(_examples_ledger(tmp_path), tmp_path)


def test_examples_rows_reject_evidence_from_another_revision(tmp_path: Path) -> None:
    ledger = _examples_ledger(tmp_path)
    ledger["examples"]["rows"][0]["evidence"]["sha"] = "d" * 40

    with pytest.raises(AuditFailure, match=r"examples row 1.*revision"):
        _check_examples(ledger, tmp_path)


def test_examples_rows_reject_a_probe_without_a_receipt(tmp_path: Path) -> None:
    ledger = _examples_ledger(tmp_path)
    del ledger["examples"]["rows"][0]["evidence"]["receipt"]

    with pytest.raises(AuditFailure, match=r"examples row 1 has no published receipt"):
        _check_examples(ledger, tmp_path)


def test_examples_rows_reject_a_mismatched_receipt_hash(tmp_path: Path) -> None:
    ledger = _examples_ledger(tmp_path)
    ledger["examples"]["rows"][0]["evidence"]["receipt"]["sha256"] = "0" * 64

    with pytest.raises(AuditFailure, match=r"examples row 1 receipt hash mismatch"):
        _check_examples(ledger, tmp_path)


def test_examples_rows_reject_an_observed_line_that_differs_from_the_values(tmp_path: Path) -> None:
    ledger = _examples_ledger(tmp_path)
    ledger["examples"]["rows"][0]["evidence"]["observed"] = "example.bdd.toml application/x.struct_bdd+toml"

    with pytest.raises(AuditFailure, match=r"observed"):
        _check_examples(ledger, tmp_path)


def test_wheel_receipt_must_hash_and_name_the_final_wheel(tmp_path: Path) -> None:
    receipt = tmp_path / "docs/parity/receipts/receipt.md"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(f"wheel {WHEEL_SHA}\nproof {SHA}\n", encoding="utf-8")
    ledger = {
        "final_revision": {"sha": SHA},
        "wheel": {"sha256": WHEEL_SHA},
        "wheel_receipt": {
            "path": "docs/parity/receipts/receipt.md",
            "sha256": hashlib.sha256(receipt.read_bytes()).hexdigest(),
            "wheel_sha256": WHEEL_SHA,
        },
    }

    check_wheel_receipt(ledger, tmp_path)


def test_wheel_receipt_rejects_a_digest_mismatch(tmp_path: Path) -> None:
    receipt = tmp_path / "docs/parity/receipts/receipt.md"
    receipt.parent.mkdir(parents=True)
    receipt.write_text("wheel\n", encoding="utf-8")
    ledger = {
        "final_revision": {"sha": SHA},
        "wheel": {"sha256": WHEEL_SHA},
        "wheel_receipt": {
            "path": "docs/parity/receipts/receipt.md",
            "sha256": "0" * 64,
            "wheel_sha256": WHEEL_SHA,
        },
    }

    with pytest.raises(AuditFailure, match=r"wheel receipt hash mismatch"):
        check_wheel_receipt(ledger, tmp_path)


def test_reference_enumerator_reproduces_the_documented_rules(tmp_path: Path) -> None:
    markdown = tmp_path / "features" / "01 Demo.feature.md"
    markdown.parent.mkdir(parents=True)
    markdown.write_text(
        "# Demo\n\n## Scenario: External\n\n```gherkin\nScenario: Nested\n```\n\n"
        "## Scenario Outline: Outline\n\n### Example: Alias\n",
        encoding="utf-8",
    )
    gherkin = tmp_path / "features" / "02 Plain.feature"
    gherkin.write_text(
        'Feature: Plain\n\n  Scenario: Outer\n\n    """\n    Scenario Outline: Inner\n    """\n',
        encoding="utf-8",
    )

    enumeration = enumerate_reference(tmp_path)

    assert enumeration["feature_files"] == 2
    assert enumeration["external_declarations"] == 4
    assert enumeration["kind_counts"] == {"Scenario": 2, "Scenario Outline": 1, "Example": 1}
    assert enumeration["nested_docstring_declarations"] == 1
    assert enumeration["nested_fenced_declarations"] == 1
    assert enumeration["outline_execution_rows"] == []
    assert [row["title"] for row in enumeration["rows"]] == ["External", "Outline", "Alias", "Outer"]


def test_reference_enumerator_rejects_an_external_feature_outline(tmp_path: Path) -> None:
    markdown = tmp_path / "features" / "01 Plain.feature"
    markdown.parent.mkdir(parents=True)
    markdown.write_text(
        "Feature: Plain\n\n  Scenario Outline: Outline\n\n    Examples:\n      | value |\n      | 1 |\n",
        encoding="utf-8",
    )

    with pytest.raises(AuditFailure, match=r"external \.feature outline"):
        enumerate_reference(tmp_path)


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def test_fetch_refs_accepts_an_explicit_ledger_sha(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _git("init", "-q", "-b", "main", cwd=source)
    _git("config", "user.email", "audit@example.test", cwd=source)
    _git("config", "user.name", "Audit", cwd=source)
    (source / "ledger.json").write_text("{}\n", encoding="utf-8")
    _git("add", "ledger.json", cwd=source)
    _git("commit", "-qm", "first", cwd=source)
    first = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=source, check=True, capture_output=True, text=True
    ).stdout.strip()
    (source / "ledger.json").write_text("{}\n\n", encoding="utf-8")
    _git("commit", "-qam", "second", cwd=source)
    second = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=source, check=True, capture_output=True, text=True
    ).stdout.strip()
    for branch in ("refactoring", "parity/final-gaps-proof"):
        _git("branch", branch, second, cwd=source)

    _, shas = fetch_refs(
        tmp_path / "audit",
        source.as_uri(),
        "refactoring",
        "parity/ledger",
        ledger_sha=first,
    )

    assert shas == {"reference": second, "ledger": first, "proof": second}
