#!/usr/bin/env python3
"""Independent public-artifact audit of the parity ledger (#437).

The audit reads the reference tree, the ledger, and the evidence tree from the
public product repository. It never reads the private harness or the integration
worktree, so an external auditor can reproduce the parity statement with `git`
and the GitHub CLI only.

    python scripts/parity_audit.py \
        --repo elchupanebrej/pytest-bdd-ng \
        --ledger-sha <pending-sha> \
        --reference-ref refactoring \
        --proof-run 46046187337 \
        --workdir <tmp>/pa-audit \
        --report <tmp>/audit-2026-11-29.md

`--ledger-sha` pins the exact public ledger commit under audit, so the audit
stays reproducible after `parity/ledger` advances to the confirmed ledger.

Exit status 0 means every check passed and the ledger is eligible to move from
`pending_audit` to `confirmed_with_departures`. Exit status 1 names the first
failed check or row and leaves the ledger pending.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

PRODUCT_URL = "https://github.com/elchupanebrej/pytest-bdd-ng"
EVIDENCE_PREFIX = "docs/parity/evidence/"
CATEGORIES = (
    "exact analogue",
    "semantic analogue",
    "agreed replacement/addition",
    "agreed exclusion",
    "unverified",
)
EXPECTED_FILES = 78
EXPECTED_TOTAL = 219
EXPECTED_KINDS = {"Scenario": 203, "Scenario Outline": 2, "Example": 14}
EXPECTED_NESTED_DOCSTRING = 2
EXPECTED_NESTED_FENCED = 111
PROOF_REF = "parity/final-gaps-proof"
WHEEL_RECEIPT_PREFIX = "docs/parity/receipts/"
PRIVATE_MARKERS = (
    "/mnt/",
    "/tmp/",  # noqa: S108 - private-path marker, not a temporary file
    "/home/",
    "pytest-bdd-ng-harness",
    "../pytest-bdd-ng",
)
WINDOWS_PATH_RE = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]")

HEADING_RE = re.compile(r"^(#{1,6})\s+(Scenario Outline|Scenario|Example):\s*(.*?)\s*$")
GHERKIN_RE = re.compile(r"^\s*(Scenario Outline|Scenario|Example):\s*(.*?)\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
DOCSTRING_RE = re.compile(r'^\s*"""')
EXAMPLES_RE = re.compile(r"^#{1,6}\s+Examples?:\s*(.*)$")


class AuditFailure(AssertionError):
    """A check that invalidates the parity claim."""


def fail(message: str) -> None:
    raise AuditFailure(message)


# ---------------------------------------------------------------------------
# Reference enumeration (reproduces the #435/#438 rules from the fetched tree)
# ---------------------------------------------------------------------------


def _scan_reference_file(path: Path) -> tuple[list[dict], list[dict]]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    is_markdown = path.name.endswith(".md")
    external: list[dict] = []
    nested: list[dict] = []
    in_fence = False
    in_doc = False
    for no, line in enumerate(lines, 1):
        if is_markdown:
            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                match = GHERKIN_RE.match(line)
                if match:
                    nested.append(
                        {
                            "line": no,
                            "kind": match.group(1),
                            "title": match.group(2),
                            "reason": "inside fenced code block",
                        }
                    )
                continue
            match = HEADING_RE.match(line)
            if match:
                external.append({"line": no, "kind": match.group(2), "title": match.group(3)})
            continue
        if not in_doc and DOCSTRING_RE.match(line):
            in_doc = True
            continue
        if in_doc and DOCSTRING_RE.match(line):
            in_doc = False
            continue
        match = GHERKIN_RE.match(line)
        if match:
            record = {"line": no, "kind": match.group(1), "title": match.group(2)}
            if in_doc:
                nested.append({**record, "reason": "inside Gherkin DocString"})
            else:
                external.append(record)
    return external, nested


def _feature_outline_lines(path: Path) -> list[int]:
    """External Scenario Outline declarations in a plain .feature file."""
    found: list[int] = []
    in_doc = False
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if DOCSTRING_RE.match(line):
            in_doc = not in_doc
            continue
        if not in_doc and re.match(r"^\s*Scenario Outline:", line):
            found.append(no)
    return found


def _examples_rows(features_root: Path) -> list[dict]:
    """External Scenario Outline execution rows, from the reference text."""
    rows: list[dict] = []
    for path in sorted(features_root.rglob("*.feature")):
        outlines = _feature_outline_lines(path)
        if outlines:
            relative = path.relative_to(features_root).as_posix()
            fail(f"external .feature outline at {relative}:{outlines[0]} is not parsed by the examples audit")
    for path in sorted(features_root.rglob("*.md")):
        if not path.name.endswith(".feature.md"):
            continue
        relative = path.relative_to(features_root).as_posix()
        in_fence = False
        declaration: tuple[int, str] | None = None
        in_examples = False
        examples_name: str | None = None
        header: list[str] | None = None
        block_index = 0
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            match = HEADING_RE.match(line)
            if match:
                declaration = (no, match.group(3)) if match.group(2) == "Scenario Outline" else None
                in_examples, examples_name, header, block_index = False, None, None, 0
                continue
            if declaration is None:
                continue
            examples_match = EXAMPLES_RE.match(line.strip())
            if examples_match:
                in_examples = True
                examples_name = examples_match.group(1) or None
                header = None
                block_index = 0
                continue
            if not in_examples or not line.strip().startswith("|"):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if header is None:
                header = cells
            elif all(set(cell) <= set("-: ") for cell in cells):
                continue
            else:
                block_index += 1
                rows.append(
                    {
                        "path": relative,
                        "declaration_line": declaration[0],
                        "declaration_title": declaration[1],
                        "examples_block": examples_name,
                        "row_index": block_index,
                        "values": dict(zip(header, cells, strict=True)),
                    }
                )
    return rows


def enumerate_reference(ref_root: Path) -> dict:
    """Enumerate the externally declared scenarios in an extracted tree."""
    features_root = ref_root / "features"
    if not features_root.is_dir():
        fail(f"reference tree has no features/ directory: {ref_root}")
    files = sorted(
        path
        for path in features_root.rglob("*")
        if path.is_file() and (path.name.endswith(".feature") or path.name.endswith(".feature.md"))
    )
    rows: list[dict] = []
    nested: list[dict] = []
    for path in files:
        relative = path.relative_to(features_root).as_posix()
        external, excluded = _scan_reference_file(path)
        rows.extend({"path": relative, **record} for record in external)
        nested.extend({"path": relative, **record} for record in excluded)
    kind_counts = {kind: sum(1 for row in rows if row["kind"] == kind) for kind in EXPECTED_KINDS}
    return {
        "feature_files": len(files),
        "external_declarations": len(rows),
        "kind_counts": kind_counts,
        "nested_docstring_declarations": sum(1 for row in nested if row["reason"] == "inside Gherkin DocString"),
        "nested_fenced_declarations": sum(1 for row in nested if row["reason"] == "inside fenced code block"),
        "rows": rows,
        "nested_rows": nested,
        "outline_execution_rows": _examples_rows(features_root),
    }


# ---------------------------------------------------------------------------
# Pure validators
# ---------------------------------------------------------------------------


def check_enumeration(ledger: dict, enumeration: dict) -> None:
    """The public reference tree reproduces the documented 78/219 surface."""
    if enumeration["feature_files"] != EXPECTED_FILES:
        fail(f"reference enumeration has {enumeration['feature_files']} feature files, expected {EXPECTED_FILES}")
    if enumeration["external_declarations"] != EXPECTED_TOTAL:
        fail(
            f"reference enumeration has {enumeration['external_declarations']} external "
            f"declarations, expected {EXPECTED_TOTAL}"
        )
    if enumeration["kind_counts"] != EXPECTED_KINDS:
        fail(f"reference declaration kinds {enumeration['kind_counts']} do not match {EXPECTED_KINDS}")
    if enumeration["nested_docstring_declarations"] != EXPECTED_NESTED_DOCSTRING:
        fail(
            f"reference has {enumeration['nested_docstring_declarations']} nested DocString "
            f"declarations, expected {EXPECTED_NESTED_DOCSTRING}"
        )
    if enumeration["nested_fenced_declarations"] != EXPECTED_NESTED_FENCED:
        fail(
            f"reference has {enumeration['nested_fenced_declarations']} fenced declarations, "
            f"expected {EXPECTED_NESTED_FENCED}"
        )

    index: dict[tuple[str, int], dict] = {}
    for row in ledger["rows"]:
        key = (row["path"], row["line"])
        if key in index:
            fail(f"ledger has duplicate row {row['path']}:{row['line']}")
        index[key] = row
    if len(index) != len(enumeration["rows"]):
        fail(f"ledger has {len(index)} rows but the reference has {len(enumeration['rows'])} external declarations")
    for expected in enumeration["rows"]:
        key = (expected["path"], expected["line"])
        actual = index.get(key)
        if actual is None:
            fail(f"reference row {expected['path']}:{expected['line']} is missing from the ledger")
        for field in ("kind", "title"):
            if actual[field] != expected[field]:
                fail(
                    f"{expected['path']}:{expected['line']} {field} differs: "
                    f"ledger {actual[field]!r}, reference {expected[field]!r}"
                )
    expected_keys = {(row["path"], row["line"]) for row in enumeration["rows"]}
    for key, row in index.items():
        if key not in expected_keys:
            fail(f"ledger row {row['id']} {key[0]}:{key[1]} is not in the reference tree")


def check_category_counts(ledger: dict, expected_total: int = EXPECTED_TOTAL) -> Counter:
    """Every row carries one fidelity class and the ledger counts recompute."""
    counts: Counter = Counter()
    for row in ledger["rows"]:
        category = row.get("category")
        if category not in CATEGORIES:
            fail(f"row {row['id']} has an unknown fidelity class: {category!r}")
        counts[category] += 1
    expected = {category: counts[category] for category in CATEGORIES}
    expected["total"] = len(ledger["rows"])
    if expected["total"] != expected_total:
        fail(f"ledger has {expected['total']} rows, expected {expected_total}")
    if ledger.get("counts") != expected:
        fail(f"ledger counts {ledger.get('counts')} do not recompute from the rows: {expected}")
    if counts["unverified"] != 0:
        fail(f"ledger still has {counts['unverified']} unverified rows")
    return counts


def _contains_private_path(path: str) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in PRIVATE_MARKERS) or bool(WINDOWS_PATH_RE.search(path))


def _check_published_receipt(
    label: str,
    receipt: dict,
    ledger_root: Path,
    prefix: str = EVIDENCE_PREFIX,
) -> Path:
    """A receipt locator is public, stays inside its published tree, and hashes."""
    locator = receipt.get("path") or ""
    if not locator.startswith(prefix):
        fail(f"{label} receipt is not published under {prefix}: {locator!r}")
    if ".." in PurePosixPath(locator).parts:
        fail(f"{label} receipt locator escapes the published tree: {locator}")
    if _contains_private_path(locator):
        fail(f"{label} receipt locator names a private path: {locator}")
    target = ledger_root / locator
    if not target.is_file():
        fail(f"{label} receipt missing: {locator}")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if receipt.get("sha256") != digest:
        fail(f"{label} receipt hash mismatch: {locator}")
    return target


def check_receipt(row: dict, ledger_root: Path) -> None:
    """A row receipt resolves inside the published evidence tree and hashes."""
    _check_published_receipt(f"row {row['id']}", row.get("evidence") or {}, ledger_root)


def check_row_commands(ledger: dict) -> int:
    """Published row and example commands do not name a private path."""
    checked = 0
    for row in ledger["rows"]:
        command = row.get("command") or ""
        if _contains_private_path(command):
            fail(f"row {row['id']} command names a private path: {command}")
        checked += bool(command)
    for row in (ledger.get("examples") or {}).get("rows", []):
        command = (row.get("evidence") or {}).get("command") or ""
        if _contains_private_path(command):
            fail(f"examples row {row['id']} command names a private path: {command}")
    wheel = ledger.get("wheel") or {}
    for field in ("path", "build_command"):
        if _contains_private_path(wheel.get(field) or ""):
            fail(f"ledger wheel {field} names a private path: {wheel.get(field)}")
    return checked


def check_receipts(ledger: dict, ledger_root: Path) -> tuple[int, int]:
    """Every row resolves to receipt or CI evidence; receipts are public."""
    paths: set[str] = set()
    rows = 0
    for row in ledger["rows"]:
        evidence = row.get("evidence")
        if not evidence:
            fail(f"row {row['id']} has no evidence")
        kind = evidence.get("kind")
        if kind == "receipt":
            check_receipt(row, ledger_root)
            paths.add(evidence["path"])
            rows += 1
        elif kind != "ci-run":
            fail(f"row {row['id']} has an unknown evidence kind: {kind!r}")
    return rows, len(paths)


def check_ci_evidence(
    row: dict,
    run: dict | None,
    jobs: list[dict],
    artifacts: list[dict],
    require_artifact: bool = True,
) -> None:
    """A CI locator names the successful attempt, job, and artifact."""
    evidence = row.get("evidence") or {}
    if evidence.get("kind") != "ci-run":
        fail(f"row {row['id']} is not CI evidence")
    run_id = evidence.get("run")
    if run is None:
        fail(f"row {row['id']} cites an unknown run {run_id}")
    if evidence.get("attempt") != run.get("run_attempt"):
        fail(
            f"row {row['id']} attempt {evidence.get('attempt')} does not match "
            f"successful attempt {run.get('run_attempt')}"
        )
    if run.get("conclusion") != "success":
        fail(f"row {row['id']} run {run_id} did not succeed: {run.get('conclusion')}")
    if run.get("head_sha") != evidence.get("sha"):
        fail(f"row {row['id']} run sha {run.get('head_sha')} does not match evidence sha {evidence.get('sha')}")
    if not evidence.get("cell"):
        fail(f"row {row['id']} CI evidence has no cell")
    if evidence.get("outcome") != "passed":
        fail(f"row {row['id']} CI outcome did not pass")
    job_name = evidence.get("job")
    job = next((candidate for candidate in jobs if candidate.get("name") == job_name), None)
    if job is None:
        fail(f"row {row['id']} job absent from run {run_id}: {job_name}")
    if job.get("conclusion") != "success":
        fail(f"row {row['id']} job did not succeed: {job_name} -> {job.get('conclusion')}")
    if require_artifact:
        artifact_name = evidence.get("artifact")
        artifact = next(
            (candidate for candidate in artifacts if candidate.get("name") == artifact_name),
            None,
        )
        if artifact is None:
            fail(f"row {row['id']} artifact absent from run {run_id}: {artifact_name}")


def check_agreed_rows(ledger: dict) -> int:
    """Agreed departures cite a numbered decision that covers the row."""
    decisions = {decision["id"]: decision for decision in ledger["decisions"]}
    agreed = 0
    for row in ledger["rows"]:
        if not row["category"].startswith("agreed"):
            continue
        agreed += 1
        decision = decisions.get(row.get("decision"))
        if decision is None:
            fail(f"row {row['id']} cites unknown decision {row.get('decision')}")
        if not (decision.get("text") or "").strip():
            fail(f"decision {decision['id']} has no text")
        if row["id"] not in decision.get("covers", []):
            fail(f"decision {decision['id']} does not cover row {row['id']}")
        note = (row.get("decision_note") or "").strip()
        if not note:
            fail(f"row {row['id']} has no decision_note")
        if "\n" in note:
            fail(f"row {row['id']} decision_note is not one line")
        quote = (row.get("decision_quote") or "").strip()
        if not quote:
            fail(f"row {row['id']} has no decision_quote")
        if "\n" in quote:
            fail(f"row {row['id']} decision_quote is not one line")
        if quote not in decision.get("text", ""):
            fail(f"row {row['id']} decision_quote is not a substring of decision {decision['id']} text")
    return agreed


def check_examples(
    ledger: dict,
    enumeration: dict,
    ledger_root: Path,
    expected_declarations: int = 2,
    expected_executions: int = 7,
) -> int:
    """The declared Examples rows were executed at the proof revision."""
    examples = ledger.get("examples") or {}
    rows = examples.get("rows") or []
    if examples.get("declaration_count") != expected_declarations:
        fail(f"examples declaration_count is {examples.get('declaration_count')}, expected {expected_declarations}")
    if examples.get("execution_count") != expected_executions:
        fail(f"examples execution_count is {examples.get('execution_count')}, expected {expected_executions}")
    if len(rows) != expected_executions:
        fail(f"examples have {len(rows)} rows, expected {expected_executions}")
    if len({row["id"] for row in rows}) != len(rows):
        fail("examples rows do not have unique ids")

    declared = {(row["declaration"]["path"], row["declaration"]["line"]) for row in rows}
    if len(declared) != expected_declarations:
        fail(f"examples name {len(declared)} declarations, expected {expected_declarations}")

    enumerated = {
        (row["path"], row["declaration_line"], row["row_index"]): row["values"]
        for row in enumeration.get("outline_execution_rows", [])
    }
    if len(enumerated) != expected_executions:
        fail(f"reference enumeration has {len(enumerated)} outline execution rows, expected {expected_executions}")

    ledger_rows = {(row["path"], row["line"]): row for row in ledger["rows"]}
    proof_sha = ledger["final_revision"]["sha"]
    wheel_sha = ledger["wheel"]["sha256"]
    for row in rows:
        declaration = row["declaration"]
        key = (declaration["path"], declaration["line"])
        ledger_row = ledger_rows.get(key)
        if ledger_row is None:
            fail(f"examples row {row['id']} names an unknown declaration {key}")
        if ledger_row["kind"] != "Scenario Outline" or ledger_row["title"] != declaration["title"]:
            fail(f"examples row {row['id']} declaration {key} does not match the ledger")
        execution_key = (declaration["path"], declaration["line"], row["row"])
        if enumerated.get(execution_key) != row["values"]:
            fail(f"examples row {row['id']} values do not match the reference table")
        if row.get("examples_line", 0) <= declaration["line"]:
            fail(f"examples row {row['id']} examples line precedes its declaration")
        evidence = row.get("evidence") or {}
        if evidence.get("sha") != proof_sha:
            fail(
                f"examples row {row['id']} evidence is not at the proof revision: {evidence.get('sha')} != {proof_sha}"
            )
        if evidence.get("outcome") != "passed":
            fail(f"examples row {row['id']} outcome did not pass")
        if evidence.get("kind") == "probe-receipt":
            if evidence.get("wheel_sha256") != wheel_sha:
                fail(f"examples row {row['id']} probe does not bind the final wheel")
            if not evidence.get("probe") or not evidence.get("command"):
                fail(f"examples row {row['id']} probe records no command")
            receipt = evidence.get("receipt") or {}
            try:
                receipt_path = _check_published_receipt(f"examples row {row['id']}", receipt, ledger_root)
            except AuditFailure as error:
                fail(f"examples row {row['id']} has no published receipt: {error}")
            expected = f"example{row['values']['extension']} {row['values']['mimetype']}"
            if evidence.get("observed") != expected:
                fail(f"examples row {row['id']} observed line {evidence.get('observed')!r} does not match {expected!r}")
            if expected not in (evidence.get("result") or ""):
                fail(f"examples row {row['id']} result does not contain the observed line")
            receipt_text = receipt_path.read_text(encoding="utf-8")
            if expected not in receipt_text:
                fail(f"examples row {row['id']} receipt does not record {expected!r}")
            if wheel_sha not in receipt_text:
                fail(f"examples row {row['id']} receipt does not name the final wheel")
        elif evidence.get("kind") == "ci-run":
            for field in ("run", "attempt", "job", "cell"):
                if not evidence.get(field):
                    fail(f"examples row {row['id']} CI evidence has no {field}")
        else:
            fail(f"examples row {row['id']} has an unknown evidence kind")
    return len(rows)


def check_wheel_receipt(ledger: dict, ledger_root: Path) -> None:
    """The wheel receipt hashes, binds the wheel digest, and names the proof."""
    receipt = ledger.get("wheel_receipt") or {}
    target = _check_published_receipt("wheel", receipt, ledger_root, prefix=WHEEL_RECEIPT_PREFIX)
    wheel_sha = ledger["wheel"]["sha256"]
    if receipt.get("wheel_sha256") != wheel_sha:
        fail("wheel receipt does not bind the ledger wheel")
    text = target.read_text(encoding="utf-8")
    if _contains_private_path(text):
        fail(f"wheel receipt text names a private path: {receipt['path']}")
    if wheel_sha not in text:
        fail("wheel receipt text does not name the final wheel sha256")
    proof_sha = ledger["final_revision"]["sha"]
    if proof_sha not in text:
        fail("wheel receipt text does not name the proof revision")


def check_proof_run(ledger: dict, run_id: str, run: dict | None, jobs: list[dict]) -> None:
    """The named proof run is the successful attempt at the final revision."""
    entry = next(
        (
            candidate
            for candidate in ledger.get("proof_runs", [])
            if candidate.get("run") == run_id and candidate.get("role") == "proof run"
        ),
        None,
    )
    if entry is None:
        fail(f"ledger does not declare proof run {run_id}")
    proof_sha = ledger["final_revision"]["sha"]
    if entry.get("sha") != proof_sha:
        fail(f"proof run {run_id} does not point at final revision {proof_sha}")
    if entry.get("conclusion") != "success":
        fail(f"proof run {run_id} is not recorded as successful")
    if run is None:
        fail(f"proof run {run_id} does not exist")
    if str(run.get("id")) != str(run_id):
        fail(f"proof run id {run.get('id')} does not match {run_id}")
    if run.get("run_attempt") != entry.get("attempt"):
        fail(
            f"proof run {run_id} attempt {run.get('run_attempt')} does not match ledger attempt {entry.get('attempt')}"
        )
    if run.get("conclusion") != "success":
        fail(f"proof run {run_id} did not succeed: {run.get('conclusion')}")
    if run.get("head_sha") != proof_sha:
        fail(f"proof run {run_id} head_sha {run.get('head_sha')} does not match {proof_sha}")
    if not jobs:
        fail(f"proof run {run_id} has no jobs")


def check_ledger_binding(ledger: dict, reference_sha: str, proof_sha: str, ledger_ref: str) -> None:
    """The ledger names its ref, tag, evidence ref, and pins separately."""
    reference = ledger.get("reference") or {}
    if reference.get("sha") != reference_sha:
        fail(f"ledger reference sha {reference.get('sha')} does not match fetched reference {reference_sha}")
    final_revision = ledger.get("final_revision") or {}
    if final_revision.get("sha") != proof_sha:
        fail(f"ledger final_revision sha {final_revision.get('sha')} does not match fetched proof ref {proof_sha}")
    if final_revision.get("ref") != PROOF_REF:
        fail(f"ledger final_revision ref is not {PROOF_REF}")
    ledger_ref_record = ledger.get("ledger_ref") or {}
    if ledger_ref_record.get("ref") != ledger_ref:
        fail(f"ledger names ref {ledger_ref_record.get('ref')}, but was read from {ledger_ref}")
    if ledger_ref_record.get("repo") != ledger.get("reference", {}).get("repo"):
        fail("ledger ref and reference name different repositories")
    if not ledger_ref_record.get("tag"):
        fail("ledger does not cite an annotated tag")
    if ledger_ref_record.get("tag_kind") != "annotated":
        fail("ledger tag is not annotated")
    if {"digest", "sha256", "ledger_sha256", "self_digest"} & ledger.keys():
        fail("ledger records a digest of itself")
    if {"sha", "sha256", "digest"} & ledger_ref_record.keys():
        fail("ledger_ref records a digest of itself")


def check_status(ledger: dict) -> None:
    if ledger.get("parity_status") != "pending_audit":
        fail(f"ledger parity_status is {ledger.get('parity_status')!r}, expected 'pending_audit' before the audit")


# ---------------------------------------------------------------------------
# Public inputs: git refs, archives, GitHub API
# ---------------------------------------------------------------------------


def _run(command: list[str], *, binary: bool = False) -> subprocess.CompletedProcess:
    result = subprocess.run(  # noqa: S603 - every argument is constructed by the audit
        command, check=False, capture_output=True, text=not binary
    )
    if result.returncode != 0:
        stderr = result.stderr if isinstance(result.stderr, str) else result.stderr.decode()
        fail(f"command failed ({' '.join(command)}): {stderr.strip()}")
    return result


def _repo_url(repo: str) -> str:
    """Accept an owner/name slug, a URL, or a local path."""
    if "://" in repo or Path(repo).exists():
        return repo
    return f"https://github.com/{repo}"


def fetch_refs(
    workdir: Path,
    repo: str,
    reference_ref: str,
    ledger_ref: str,
    proof_ref: str = PROOF_REF,
    ledger_sha: str | None = None,
) -> tuple[Path, dict[str, str]]:
    """Fetch the three public refs into a throwaway bare repository.

    A concrete ``ledger_sha`` pins the audited ledger commit even when the
    branch has moved past it.
    """
    bare = workdir / "repo.git"
    if not bare.exists():
        _run(["git", "init", "--bare", str(bare)])
    url = _repo_url(repo)
    ledger_source = ledger_sha or f"refs/heads/{ledger_ref}"
    _run(
        [
            "git",
            "-C",
            str(bare),
            "fetch",
            "--force",
            "--no-tags",
            "--depth=1",
            url,
            f"+refs/heads/{reference_ref}:refs/audit/reference",
            f"+{ledger_source}:refs/audit/ledger",
            f"+refs/heads/{proof_ref}:refs/audit/proof",
        ]
    )
    shas = {
        "reference": _run(["git", "-C", str(bare), "rev-parse", "refs/audit/reference"]).stdout.strip(),
        "ledger": _run(["git", "-C", str(bare), "rev-parse", "refs/audit/ledger"]).stdout.strip(),
        "proof": _run(["git", "-C", str(bare), "rev-parse", "refs/audit/proof"]).stdout.strip(),
    }
    return bare, shas


def extract_tree(bare: Path, sha: str, destination: Path) -> None:
    """Extract a fetched commit with git archive, never from the worktree."""
    if destination.exists():
        for child in destination.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    destination.mkdir(parents=True, exist_ok=True)
    archive = _run(["git", "-C", str(bare), "archive", "--format=tar", sha], binary=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        for member in tar.getmembers():
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                fail(f"archive member escapes the tree: {member.name}")
        try:
            tar.extractall(destination, filter="data")
        except TypeError:  # Python < 3.12
            tar.extractall(destination)  # noqa: S202 - members validated above


def gh_api(repo: str, path: str, attempts: int = 4) -> Any:
    """Call the GitHub API through gh, retrying transient 5xx responses."""
    gh = shutil.which("gh")
    if gh is None:
        fail("gh executable is not on PATH")
    last_error = ""
    for attempt in range(1, attempts + 1):
        result = subprocess.run(  # noqa: S603 - gh is resolved and arguments are fixed
            [gh, "api", f"repos/{repo}/{path}"],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
        last_error = (result.stderr or result.stdout).strip()
        if "HTTP 404" in last_error or "Not Found" in last_error:
            return None
        if attempt < attempts:
            time.sleep(2)
    fail(f"gh api repos/{repo}/{path} failed: {last_error}")
    return None


def gh_api_pages(repo: str, path: str, key: str) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        separator = "&" if "?" in path else "?"
        data = gh_api(repo, f"{path}{separator}per_page=100&page={page}")
        batch = (data or {}).get(key, [])
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


class GitHubCache:
    def __init__(self, repo: str) -> None:
        self.repo = repo
        self._runs: dict[str, dict | None] = {}
        self._jobs: dict[str, list[dict]] = {}
        self._artifacts: dict[str, list[dict]] = {}

    def run(self, run_id: str) -> dict | None:
        if run_id not in self._runs:
            self._runs[run_id] = gh_api(self.repo, f"actions/runs/{run_id}")
        return self._runs[run_id]

    def jobs(self, run_id: str) -> list[dict]:
        if run_id not in self._jobs:
            self._jobs[run_id] = gh_api_pages(self.repo, f"actions/runs/{run_id}/jobs", "jobs")
        return self._jobs[run_id]

    def artifacts(self, run_id: str) -> list[dict]:
        if run_id not in self._artifacts:
            self._artifacts[run_id] = gh_api_pages(self.repo, f"actions/runs/{run_id}/artifacts", "artifacts")
        return self._artifacts[run_id]


# ---------------------------------------------------------------------------
# Report and command line
# ---------------------------------------------------------------------------


def render_report(report: dict) -> str:
    lines = [
        "# Public-artifact parity audit (#437)",
        "",
        f"Date: {report['date']}. Ticket: `elchupanebrej/pytest-bdd-ng#437`.",
        "",
        f"**Outcome: {report['outcome'].upper()}**",
        "",
    ]
    if report["outcome"] == "fail":
        lines.extend(
            [
                f"The audit failed at `{report['failed_check']['name']}`: {report['failed_check']['detail']}",
                "",
                "The ledger stays `pending_audit`; no tag is published.",
                "",
            ]
        )
    else:
        counts = report["counts"]
        lines.extend(
            [
                "Every check passed. The ledger is eligible to move from `pending_audit` "
                "to `confirmed_with_departures` and to be cited by "
                f"`{report.get('tag') or 'parity-ledger-v3'}`.",
                "",
                f"Declarations: {counts['total']} "
                f"({counts['exact analogue']} exact analogue, "
                f"{counts['semantic analogue']} semantic analogue, "
                f"{counts['agreed replacement/addition']} agreed replacement/addition, "
                f"{counts['agreed exclusion']} agreed exclusion, "
                f"{counts['unverified']} unverified).",
                "",
            ]
        )
    lines.extend(["## Inputs", "", "| Input | Value |", "| --- | --- |"])
    for key, value in report["inputs"].items():
        lines.append(f"| {key} | `{value}` |")
    lines.extend(
        [
            "",
            "## Checks",
            "",
            "| # | Check | Result | Detail |",
            "| ---: | --- | --- | --- |",
        ]
    )
    for index, check in enumerate(report["checks"], 1):
        lines.append(f"| {index} | {check['name']} | {check['status']} | {check['detail']} |")
    lines.extend(
        [
            "",
            "## Method",
            "",
            "The audit fetched `refactoring`, `parity/final-gaps-proof`, and the exact ledger "
            "commit named by `ledger_sha` from the public repository into a throwaway bare "
            "repository, extracted the reference and ledger trees with `git archive`, "
            "reproduced the declaration enumeration from the reference text, and resolved "
            "every evidence locator only inside the fetched ledger tree. CI rows were "
            "checked against live GitHub API jobs and artifacts.",
            "",
            "Reproduce:",
            "",
            "```console",
            "python scripts/parity_audit.py --repo elchupanebrej/pytest-bdd-ng \\",
            f"  --ledger-sha {report['inputs']['ledger_sha']} --reference-ref refactoring \\",
            f"  --proof-run {report['inputs']['proof_run']} --workdir <tmp>/pa-audit \\",
            "  --report <tmp>/audit-2026-11-29.md",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(report: dict, report_path: Path, json_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(report), encoding="utf-8")
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="elchupanebrej/pytest-bdd-ng")
    parser.add_argument("--ledger-ref", default="parity/ledger")
    parser.add_argument(
        "--ledger-sha",
        help="exact public ledger commit to audit; the branch may have moved past it",
    )
    parser.add_argument("--reference-ref", default="refactoring")
    parser.add_argument("--proof-ref", default=PROOF_REF)
    parser.add_argument("--proof-run", default="46046187337")
    parser.add_argument("--workdir", type=Path, default=Path(tempfile.gettempdir()) / "parity-audit")
    parser.add_argument("--report", type=Path, default=Path("docs/parity/audit-2026-11-29.md"))
    parser.add_argument("--date", default="2026-11-29")
    args = parser.parse_args(argv)

    args.workdir.mkdir(parents=True, exist_ok=True)
    report_path = args.report
    json_path = report_path.with_suffix(".json")
    checks: list[dict] = []
    inputs: dict[str, str] = {
        "repository": _repo_url(args.repo),
        "reference_ref": args.reference_ref,
        "ledger_ref": args.ledger_ref,
        "proof_ref": args.proof_ref,
        "proof_run": args.proof_run,
    }
    report: dict = {
        "ticket": "#437",
        "date": args.date,
        "kind": "public-artifact audit",
        "outcome": "fail",
        "tag": None,
        "inputs": inputs,
        "checks": checks,
        "counts": None,
        "failed_check": None,
    }
    current = "setup"

    def record(name: str, detail: str) -> None:
        checks.append({"name": name, "status": "passed", "detail": detail})

    try:
        current = "fetch public refs"
        bare, shas = fetch_refs(
            args.workdir,
            args.repo,
            args.reference_ref,
            args.ledger_ref,
            args.proof_ref,
            ledger_sha=args.ledger_sha,
        )
        inputs["reference_sha"] = shas["reference"]
        inputs["ledger_sha"] = shas["ledger"]
        inputs["proof_sha"] = shas["proof"]
        record(
            "fetch public refs",
            f"reference {shas['reference'][:8]}, ledger {shas['ledger'][:8]}, proof {shas['proof'][:8]}",
        )

        current = "extract public trees"
        reference_root = args.workdir / "reference"
        ledger_root = args.workdir / "ledger"
        extract_tree(bare, shas["reference"], reference_root)
        extract_tree(bare, shas["ledger"], ledger_root)
        record("extract public trees", "git archive of the fetched reference and ledger commits")

        current = "read ledger"
        ledger_path = ledger_root / "docs/parity/ledger.json"
        if not ledger_path.is_file():
            fail(f"ledger is missing from {args.ledger_ref}: docs/parity/ledger.json")
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        inputs["ledger_wheel_sha256"] = ledger.get("wheel", {}).get("sha256", "")
        report["tag"] = (ledger.get("ledger_ref") or {}).get("tag")
        record("read ledger", f"docs/parity/ledger.json at ledger {shas['ledger'][:8]}")

        current = "ledger binding"
        check_ledger_binding(ledger, shas["reference"], shas["proof"], args.ledger_ref)
        record(
            "ledger binding",
            f"reference {ledger['reference']['sha'][:8]}, proof {ledger['final_revision']['sha'][:8]}, "
            f"tag {ledger['ledger_ref']['tag']}",
        )

        current = "ledger status"
        check_status(ledger)
        record("ledger status", "parity_status is pending_audit before the audit")

        current = "reference enumeration"
        enumeration = enumerate_reference(reference_root)
        check_enumeration(ledger, enumeration)
        record(
            "reference enumeration",
            f"{enumeration['feature_files']} files, {enumeration['external_declarations']} "
            f"declarations {enumeration['kind_counts']}, nested excluded "
            f"{enumeration['nested_docstring_declarations']} DocString + "
            f"{enumeration['nested_fenced_declarations']} fenced",
        )

        current = "fidelity classes and counts"
        counts = check_category_counts(ledger)
        report["counts"] = {
            "total": len(ledger["rows"]),
            **{category: counts[category] for category in CATEGORIES},
        }
        record(
            "fidelity classes and counts",
            f"{report['counts']['total']} rows: "
            f"{report['counts']['exact analogue']} exact, "
            f"{report['counts']['semantic analogue']} semantic, "
            f"{report['counts']['agreed replacement/addition']} replacement/addition, "
            f"{report['counts']['agreed exclusion']} exclusion, "
            f"{report['counts']['unverified']} unverified",
        )

        current = "receipt evidence"
        receipt_rows, receipt_files = check_receipts(ledger, ledger_root)
        record(
            "receipt evidence",
            f"{receipt_rows} receipt rows across {receipt_files} published files exist and hash",
        )

        current = "row commands"
        commands = check_row_commands(ledger)
        record(
            "row commands",
            f"{commands} row commands are published without private paths",
        )

        current = "CI evidence"
        cache = GitHubCache(args.repo)
        ci_rows = [row for row in ledger["rows"] if (row.get("evidence") or {}).get("kind") == "ci-run"]
        if not ci_rows:
            fail("ledger has no CI evidence rows")
        for row in ci_rows:
            run_id = row["evidence"]["run"]
            check_ci_evidence(
                row,
                cache.run(run_id),
                cache.jobs(run_id),
                cache.artifacts(run_id),
            )
        ci_runs = sorted({row["evidence"]["run"] for row in ci_rows})
        record(
            "CI evidence",
            f"{len(ci_rows)} rows across {len(ci_runs)} live runs: attempt, success, job, artifact",
        )

        current = "examples evidence"
        check_examples(ledger, enumeration, ledger_root)
        for row in ledger["examples"]["rows"]:
            evidence = row["evidence"]
            if evidence.get("kind") == "ci-run":
                run_id = evidence["run"]
                check_ci_evidence(
                    row,
                    cache.run(run_id),
                    cache.jobs(run_id),
                    cache.artifacts(run_id),
                    require_artifact=False,
                )
        record(
            "examples evidence",
            f"{ledger['examples']['declaration_count']} declarations, "
            f"{ledger['examples']['execution_count']} executions at the proof revision",
        )

        current = "wheel receipt"
        check_wheel_receipt(ledger, ledger_root)
        record(
            "wheel receipt",
            f"{ledger['wheel_receipt']['path']} hashes and names wheel "
            f"{ledger['wheel']['sha256'][:12]} built from {ledger['final_revision']['sha'][:8]}",
        )

        current = "proof run"
        check_proof_run(
            ledger,
            args.proof_run,
            cache.run(args.proof_run),
            cache.jobs(args.proof_run),
        )
        proof = cache.run(args.proof_run)
        record(
            "proof run",
            f"{args.proof_run} attempt {proof['run_attempt']} success at "
            f"{proof['head_sha'][:8]} with {len(cache.jobs(args.proof_run))} jobs",
        )

        current = "agreed rows"
        agreed = check_agreed_rows(ledger)
        record("agreed rows", f"{agreed} agreed departures cite a covering decision and note")

        report["outcome"] = "pass"
        record(
            "outcome",
            f"eligible for confirmed_with_departures and {report['tag']}",
        )

    except AuditFailure as error:
        report["outcome"] = "fail"
        report["failed_check"] = {"name": current, "detail": str(error)}
        checks.append({"name": current, "status": "failed", "detail": str(error)})

    write_report(report, report_path, json_path)
    if report["outcome"] == "pass":
        print(f"PASS: {report_path} ({json_path})")
        for check in checks:
            print(f"  ok  {check['name']}: {check['detail']}")
        return 0
    print(f"FAIL: {report['failed_check']['name']}: {report['failed_check']['detail']}")
    print(f"report: {report_path}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
