"""Contract checks for the #409 parity evidence ledger."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LEDGER = REPO_ROOT / "docs" / "parity" / "ledger.json"
LEDGER_MD = LEDGER.with_suffix(".md")
EVIDENCE_PREFIX = "docs/parity/evidence/"
RECEIPTS_PREFIX = "docs/parity/receipts/"
PRIVATE_PATH = re.compile(
    r"(/mnt/[a-z]|(?<![A-Za-z])[A-Za-z]:[\\/]|/home/|/tmp/|"
    r"pytest-bdd-ng-harness|\.\./pytest-bdd-ng)"
)
FEATURE_LINE_ANCHOR = re.compile(r"features/[^\s`\"'|\[\]:]+:\d+")
RUN_JOBS = Path(__file__).resolve().parent / "ci-run-jobs.json"
CATEGORIES = {
    "exact analogue",
    "semantic analogue",
    "agreed replacement/addition",
    "agreed exclusion",
    "unverified",
}
ANALOGUE_CATEGORIES = {"exact analogue", "semantic analogue"}
# Receipts whose published text still records that the row was not executed on
# the audited revision.  The row must name the CI proof that supersedes them.
NON_EXECUTION_SUPERSEDED = {
    122: "remote-reporting-evidence.md",
    123: "remote-reporting-evidence.md",
    124: "remote-reporting-evidence.md",
    132: "native-go-parity-evidence.md",
}

# The external Outline declarations in the reference revision and their table sizes.
REFERENCE_EXAMPLES = {
    ("11 Mimetype/02 Edge cases.feature.md", 4): 4,
    ("17 Debug MCP/01 Agentic debugging.feature.md", 10): 3,
}


def _ledger() -> dict:
    return json.loads(LEDGER.read_text(encoding="utf-8"))


def _runs() -> dict:
    return json.loads(RUN_JOBS.read_text(encoding="utf-8"))["runs"]


def check_receipt_evidence(row: dict, repo_root: Path) -> None:
    """A receipt locator resolves inside docs/parity/evidence and hashes to the row.

    scripts/parity_audit.py is the authoritative public check for an external
    auditor; keep these invariants aligned with it.
    """
    evidence = row["evidence"]
    assert evidence.get("kind") == "receipt", row["id"]
    locator = evidence.get("path") or ""
    assert locator.startswith(EVIDENCE_PREFIX), f"row {row['id']} receipt is not published: {locator!r}"
    assert ".." not in PurePosixPath(locator).parts, f"row {row['id']} locator escapes: {locator}"
    assert not PRIVATE_PATH.search(locator), f"row {row['id']} receipt locator names a private path: {locator}"
    target = repo_root / locator
    assert target.is_file(), f"row {row['id']} receipt missing: {locator}"
    assert evidence.get("sha256") == hashlib.sha256(target.read_bytes()).hexdigest(), (
        f"row {row['id']} receipt hash mismatch: {locator}"
    )


def check_ci_evidence(row: dict, runs: dict) -> None:
    """A CI locator names an existing, successful job from the successful attempt."""
    evidence = row["evidence"]
    assert evidence.get("kind") == "ci-run", row["id"]
    run = runs.get(evidence.get("run"))
    assert run is not None, f"row {row['id']} cites an unknown run {evidence.get('run')}"
    assert run.get("conclusion") == "success", f"run {evidence['run']} did not succeed"
    assert evidence.get("attempt") == run.get("attempt"), (
        f"row {row['id']} attempt {evidence.get('attempt')} does not match successful attempt {run.get('attempt')}"
    )
    assert evidence.get("cell"), f"row {row['id']} CI evidence has no cell"
    assert evidence.get("artifact"), f"row {row['id']} CI evidence has no artifact"
    assert evidence.get("outcome") == "passed", f"row {row['id']} outcome did not pass"
    conclusion = run.get("jobs", {}).get(evidence.get("job"))
    assert conclusion is not None, f"row {row['id']} job absent from run {evidence['run']}: {evidence.get('job')}"
    assert conclusion == "success", f"row {row['id']} job did not succeed: {evidence.get('job')} -> {conclusion}"


def check_agreed_row(row: dict, decisions: dict) -> None:
    """An agreed row is covered by its decision text and by the decision's row list."""
    decision = decisions.get(row.get("decision"))
    assert decision is not None, f"row {row['id']} cites unknown decision {row.get('decision')}"
    assert (decision.get("text") or "").strip(), f"decision {decision['id']} has no text"
    assert row["id"] in decision.get("covers", []), f"decision {decision['id']} does not cover row {row['id']}"
    note = (row.get("decision_note") or "").strip()
    assert note, f"row {row['id']} has no decision_note"
    assert "\n" not in note, f"row {row['id']} decision_note is not one line"
    quote = (row.get("decision_quote") or "").strip()
    assert quote, f"row {row['id']} has no decision_quote"
    assert "\n" not in quote, f"row {row['id']} decision_quote is not one line"
    assert quote in decision.get("text", ""), (
        f"row {row['id']} decision_quote is not a substring of decision {decision['id']} text"
    )
    for extra in row.get("also", []):
        other = decisions.get(extra)
        assert other is not None, f"row {row['id']} cites unknown decision {extra}"
        assert row["id"] in other.get("covers", []), f"decision {extra} does not cover row {row['id']}"


def check_superseded_row(row: dict, runs: dict) -> None:
    """A superseded receipt names the successful CI proof that replaces it."""
    superseded = row["superseded_by"]
    assert superseded.get("run") == row["evidence"]["run"], row["id"]
    assert superseded.get("attempt") == row["evidence"]["attempt"], row["id"]
    assert superseded.get("job") == row["evidence"]["job"], row["id"]
    assert (superseded.get("reason") or "").strip(), f"row {row['id']} has no supersede reason"
    run = runs.get(superseded["run"])
    assert run is not None, f"row {row['id']} cites an unknown superseding run"
    assert run["jobs"].get(superseded["job"]) == "success", f"row {row['id']} superseding job did not succeed"


def check_feature_line_anchor(locator: str, repo_root: Path = REPO_ROOT) -> None:
    """A published features/...:line anchor lands on a Scenario declaration."""
    path_text, _, line_text = locator.rpartition(":")
    line_no = int(line_text)
    target = repo_root / path_text
    assert target.is_file(), f"stale feature anchor {locator}: file missing"
    lines = target.read_text(encoding="utf-8").splitlines()
    assert 1 <= line_no <= len(lines), f"stale feature anchor {locator}: line out of range"
    resolved = lines[line_no - 1].lstrip()
    assert resolved.startswith(("Scenario:", "Scenario Outline:")), (
        f"stale feature anchor {locator}: line is {resolved!r}"
    )


def _published_feature_line_anchors(*texts: str) -> set[str]:
    anchors: set[str] = set()
    for text in texts:
        anchors.update(FEATURE_LINE_ANCHOR.findall(text))
    return anchors


def _validate_examples(ledger: dict, repo_root: Path = REPO_ROOT) -> None:
    examples = ledger["examples"]
    rows = examples["rows"]
    assert examples["declaration_count"] == len(REFERENCE_EXAMPLES)
    assert examples["execution_count"] == sum(REFERENCE_EXAMPLES.values())
    assert len(rows) == examples["execution_count"]
    assert len({row["id"] for row in rows}) == len(rows)

    per_declaration = Counter()
    declarations = {}
    for row in rows:
        declaration = row["declaration"]
        key = (declaration["path"], declaration["line"])
        declarations[key] = declaration["title"]
        per_declaration[key] += 1
        assert row["values"], row["id"]
        assert row["examples_line"] > declaration["line"], row["id"]
    assert len(declarations) == examples["declaration_count"]
    assert per_declaration == Counter(REFERENCE_EXAMPLES)

    ledger_rows = {(row["path"], row["line"]): row for row in ledger["rows"]}
    for key, title in declarations.items():
        assert key in ledger_rows, key
        assert ledger_rows[key]["kind"] == "Scenario Outline", key
        assert ledger_rows[key]["title"] == title, key

    final_sha = ledger["final_revision"]["sha"]
    for row in rows:
        evidence = row["evidence"]
        assert evidence, row["id"]
        assert evidence.get("sha") == final_sha, row["id"]
        assert evidence.get("outcome") == "passed", row["id"]
        ci_run = all(evidence.get(key) for key in ("run", "job", "cell", "sha", "outcome"))
        receipt = evidence.get("receipt") or {}
        locator = receipt.get("path") or ""
        published = (
            evidence.get("kind") == "probe-receipt"
            and locator.startswith(EVIDENCE_PREFIX)
            and ".." not in PurePosixPath(locator).parts
            and not PRIVATE_PATH.search(locator)
            and (repo_root / locator).is_file()
            and receipt.get("sha256") == hashlib.sha256((repo_root / locator).read_bytes()).hexdigest()
        )
        assert ci_run or published, f"examples row {row['id']} has no CI run or published receipt"
        if published:
            assert evidence.get("probe"), row["id"]
            assert evidence.get("command"), row["id"]
            assert evidence.get("result"), row["id"]
            assert evidence.get("observed"), row["id"]


def test_examples_probe_rows_publish_a_receipt() -> None:
    ledger = _ledger()
    rows = [row for row in ledger["examples"]["rows"] if row["evidence"].get("kind") == "probe-receipt"]
    assert len(rows) == 4
    for row in rows:
        values = row["values"]
        expected = f"example{values['extension']} {values['mimetype']}"
        assert row["evidence"]["observed"] == expected, row["id"]
        assert expected in row["evidence"]["result"], row["id"]
        assert row["evidence"]["wheel_sha256"] == ledger["wheel"]["sha256"], row["id"]


def test_validate_examples_rejects_a_probe_row_without_a_receipt() -> None:
    broken = json.loads(json.dumps(_ledger()))
    row = next(row for row in broken["examples"]["rows"] if row["evidence"].get("kind") == "probe-receipt")
    row["evidence"].pop("receipt")
    with pytest.raises(AssertionError, match="no CI run or published receipt"):
        _validate_examples(broken)


def test_published_feature_line_anchors_resolve_to_scenarios() -> None:
    anchors = _published_feature_line_anchors(
        LEDGER.read_text(encoding="utf-8"),
        LEDGER_MD.read_text(encoding="utf-8"),
    )
    assert anchors == {
        "features/debug-mcp-failure-inspection.feature:48",
        "features/debug-mcp-failure-inspection.feature:59",
    }
    for anchor in sorted(anchors):
        check_feature_line_anchor(anchor)


def test_feature_line_anchor_accepts_a_scenario_line(tmp_path: Path) -> None:
    target = tmp_path / "features" / "example.feature"
    target.parent.mkdir()
    target.write_text("Feature: x\n  Scenario: one\n\tScenario Outline: two\n", encoding="utf-8")
    check_feature_line_anchor("features/example.feature:2", tmp_path)
    check_feature_line_anchor("features/example.feature:3", tmp_path)


def test_feature_line_anchor_rejects_a_stale_line(tmp_path: Path) -> None:
    target = tmp_path / "features" / "example.feature"
    target.parent.mkdir()
    target.write_text("Feature: x\n  Given a step\n", encoding="utf-8")
    with pytest.raises(AssertionError, match=re.escape("features/example.feature:2")):
        check_feature_line_anchor("features/example.feature:2", tmp_path)


def test_feature_line_anchor_rejects_a_line_past_eof(tmp_path: Path) -> None:
    target = tmp_path / "features" / "example.feature"
    target.parent.mkdir()
    target.write_text("Scenario: only\n", encoding="utf-8")
    with pytest.raises(AssertionError, match=re.escape("features/example.feature:9")):
        check_feature_line_anchor("features/example.feature:9", tmp_path)


def test_feature_line_anchor_collection_ignores_non_anchor_locators() -> None:
    text = (
        "features/example.feature tests/unit/test_example.py:12 "
        "features/example.feature::test_scenarios[file:example.feature-One[table_rows:[line: 3]]] "
        "features/example.feature:4"
    )
    assert _published_feature_line_anchors(text) == {"features/example.feature:4"}


def test_row_identities_and_category_counts_match() -> None:
    ledger = _ledger()
    rows = ledger["rows"]
    assert len(rows) == 219
    assert len({(row["path"], row["line"]) for row in rows}) == 219
    assert [row["id"] for row in rows] == list(range(1, 220))
    assert {row["category"] for row in rows} <= CATEGORIES
    counts = Counter(row["category"] for row in rows)
    assert ledger["counts"] == {"total": 219, **{category: counts[category] for category in CATEGORIES}}
    assert ledger["counts"] == {
        "total": 219,
        "exact analogue": 155,
        "semantic analogue": 50,
        "agreed replacement/addition": 11,
        "agreed exclusion": 3,
        "unverified": 0,
    }


def test_every_row_records_fidelity_reason_and_analogue() -> None:
    ledger = _ledger()
    for row in ledger["rows"]:
        reason = (row.get("fidelity_reason") or "").strip()
        assert reason, f"row {row['id']} has no fidelity_reason"
        assert "\n" not in reason, f"row {row['id']} fidelity_reason is not one line"
        assert (row.get("analogue") or "").strip(), f"row {row['id']} has no analogue"
        assert row["category"] != "unverified", f"row {row['id']} is unverified"


def test_agreed_rows_cite_a_resolvable_numbered_decision() -> None:
    ledger = _ledger()
    decisions = {decision["id"]: decision for decision in ledger["decisions"]}
    agreed = [row for row in ledger["rows"] if row["category"].startswith("agreed")]
    assert agreed
    for row in agreed:
        check_agreed_row(row, decisions)


def test_unproven_rows_carry_a_reason_and_no_borrowed_evidence() -> None:
    ledger = _ledger()
    unproven = [row for row in ledger["rows"] if row["category"] == "unverified"]
    for row in unproven:
        assert row["reason"] and row["reason"].strip(), row["path"]
        assert row["evidence"] is None
        assert row["probe"] is None


def test_analogue_rows_have_probe_and_observation() -> None:
    ledger = _ledger()
    for row in ledger["rows"]:
        if row["category"] not in ANALOGUE_CATEGORIES:
            continue
        assert row["probe"], row["path"]
        assert row["command"], row["path"]
        assert row["exit"] is not None, row["path"]
        assert row["result"], row["path"]


def test_parity_status_is_confirmed_with_departures_after_the_public_audit() -> None:
    ledger = _ledger()
    assert ledger["parity_status"] == "confirmed_with_departures"
    assert "full_parity_claimed" not in ledger
    statement = ledger["parity_statement"]
    assert "\n" not in statement
    assert "confirmed with departures" in statement
    phrases = {
        "exact analogue": "exact analogues",
        "semantic analogue": "semantic analogues",
        "agreed replacement/addition": "agreed replacements/additions",
        "agreed exclusion": "agreed exclusions",
        "unverified": "unverified",
    }
    for category, count in ledger["counts"].items():
        if category == "total":
            continue
        assert phrases[category] in statement, category
        assert str(count) in statement, (category, count)
    for ticket in ("#397", "#403", "#404", "#406", "#408"):
        assert ticket in statement, ticket

    audit = ledger["audit"]
    assert audit["date"] == "2026-11-29"
    assert audit["kind"] == "public-artifact audit"
    assert audit["report"] == "docs/parity/audit-2026-11-29.md"
    assert audit["reference_sha"] == ledger["reference"]["sha"]
    assert audit["proof_run"] == {
        "run": "46046187337",
        "attempt": 2,
        "sha": ledger["final_revision"]["sha"],
    }
    assert audit["ledger_ref"] == ledger["ledger_ref"]["ref"]
    assert audit["tag"] == ledger["ledger_ref"]["tag"] == "parity-ledger-v3"
    assert audit["result"] == "pass"
    assert audit["status_after_audit"] == "confirmed_with_departures"
    assert "outcome" not in audit
    assert re.fullmatch(r"[0-9a-f]{40}", audit["ledger_sha"]), audit["ledger_sha"]

    report = REPO_ROOT / audit["report"]
    assert report.is_file(), f"audit report is missing: {report}"
    text = report.read_text(encoding="utf-8")
    assert "**Outcome: PASS**" in text
    assert "78 files, 219 declarations" in text
    assert "155 exact analogue" in text
    assert "50 semantic analogue" in text
    assert "11 agreed replacement/addition" in text
    assert "3 agreed exclusion" in text
    assert "0 unverified" in text
    assert ledger["wheel"]["sha256"] in text
    assert ledger["final_revision"]["sha"] in text
    assert "46046187337 attempt 2" in text

    machine = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
    assert machine["outcome"] == "pass"
    assert machine["counts"] == ledger["counts"]
    assert machine["inputs"]["reference_sha"] == ledger["reference"]["sha"]
    assert machine["inputs"]["proof_sha"] == ledger["final_revision"]["sha"]
    assert machine["inputs"]["ledger_sha"] == audit["ledger_sha"]
    assert machine["inputs"]["ledger_wheel_sha256"] == ledger["wheel"]["sha256"]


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


def test_examples_rows_are_enumerated_with_execution_evidence() -> None:
    ledger = _ledger()
    _validate_examples(ledger)
    assert ledger["counts"]["total"] == 219
    assert ledger["examples"]["declaration_count"] == 2
    assert ledger["examples"]["execution_count"] == 7


def test_validator_rejects_an_examples_row_without_evidence() -> None:
    broken = json.loads(json.dumps(_ledger()))
    broken["examples"]["rows"][0]["evidence"] = {}
    with pytest.raises(AssertionError):
        _validate_examples(broken)


def test_ledger_names_its_own_ref_and_tag_separately_from_the_evidence() -> None:
    ledger = _ledger()
    assert ledger["ledger_ref"] == {
        "repo": "elchupanebrej/pytest-bdd-ng",
        "ref": "parity/ledger",
        "tag": "parity-ledger-v3",
        "tag_kind": "annotated",
    }
    assert ledger["ledger_ref"]["ref"] != ledger["final_revision"]["ref"]
    assert ledger["ledger_ref"]["repo"] == ledger["final_revision"]["repo"]
    markdown = LEDGER_MD.read_text(encoding="utf-8")
    assert f"`{ledger['ledger_ref']['ref']}`" in markdown
    assert f"`{ledger['ledger_ref']['tag']}`" in markdown
    assert f"`{ledger['final_revision']['ref']}`" in markdown


def test_ledger_does_not_digest_itself() -> None:
    ledger = _ledger()
    assert not {"digest", "sha256", "ledger_sha256", "self_digest"} & ledger.keys()
    assert not {"sha", "sha256", "digest"} & ledger["ledger_ref"].keys()


def test_row_179_records_the_native_allure_proof() -> None:
    ledger = _ledger()
    row = next(row for row in ledger["rows"] if row["id"] == 179)
    assert row["category"] == "exact analogue"
    evidence = row["evidence"]
    assert evidence["run"] == "46046187337"
    assert evidence["attempt"] == 2
    assert evidence["job"] == "Browser report acceptance (browser-report)"
    assert "--cuke-allure" in row["command"]
    assert "--cuke-allure" in evidence["command"]
    assert evidence["sha"] == ledger["final_revision"]["sha"]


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
    assert f"## Unproven gaps ({counts['unverified']})" in markdown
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
        evidence = row.get("evidence") or {}
        if evidence.get("kind") == "receipt":
            assert f"receipt: `{evidence['path']}`" in line, row["id"]
        elif evidence.get("kind") == "ci-run":
            assert evidence["run"] in line, row["id"]
            assert evidence["cell"] in line, row["id"]

    examples = ledger["examples"]
    assert f"## Examples rows ({examples['execution_count']})" in markdown
    assert (
        f"Declarations: {examples['declaration_count']}; examples executions: {examples['execution_count']}" in markdown
    )
    examples_section = markdown.split("## Examples rows", 1)[1]
    for row in examples["rows"]:
        assert f"| {row['id']} |" in examples_section, row["id"]
        assert f"{row['declaration']['path']}:{row['declaration']['line']}" in examples_section, row["id"]


def test_evidence_is_declared_in_proof_runs() -> None:
    ledger = _ledger()
    proof_runs = ledger["proof_runs"]
    declared_shas = {run["sha"] for run in proof_runs}
    declared_runs = {run["run"] for run in proof_runs}
    for row in ledger["rows"]:
        evidence = row.get("evidence")
        if not evidence or evidence.get("kind") != "ci-run":
            continue
        assert evidence["sha"] in declared_shas, (row["id"], evidence["sha"])
        if evidence.get("run") is not None:
            assert evidence["run"] in declared_runs, (row["id"], evidence["run"])
    final_sha = ledger["final_revision"]["sha"]
    assert any(
        run.get("role") == "proof run" and run.get("conclusion") == "success" and run.get("sha") == final_sha
        for run in proof_runs
    ), f"no successful proof run for final_revision {final_sha}"


def test_published_receipts_have_no_private_paths() -> None:
    references = {row["evidence_file"] for row in _ledger()["rows"] if row.get("evidence_file")}
    assert len(references) == 69
    forbidden = re.compile(
        r"(/mnt/[a-z]|(?<![A-Za-z])[A-Za-z]:[\\/]|/home/|/tmp/|"
        r"pytest-bdd-ng-harness|\.\./pytest-bdd-ng)"
    )
    for name in references:
        text = (REPO_ROOT / EVIDENCE_PREFIX / name).read_text(encoding="utf-8")
        assert not forbidden.search(text), name


def test_ledger_is_confirmed_after_the_public_audit() -> None:
    ledger = _ledger()
    assert ledger["parity_status"] == "confirmed_with_departures"
    assert ledger["audit"]["status_after_audit"] == ledger["parity_status"]
    assert (REPO_ROOT / ledger["audit"]["report"]).is_file()


def test_consumer_acceptance_points_at_the_retained_wheel_receipt() -> None:
    ledger = _ledger()
    acceptance = ledger["consumer_acceptance"]
    assert set(acceptance) == {"receipt", "wheel_sha256", "summary"}
    assert acceptance["receipt"] == ledger["wheel_receipt"]["path"]
    assert acceptance["wheel_sha256"] == ledger["wheel"]["sha256"]
    assert "7 features passed" in acceptance["summary"]
    assert "7 example projects passed" in acceptance["summary"]
    receipt = REPO_ROOT / acceptance["receipt"]
    assert receipt.is_file(), acceptance["receipt"]
    assert hashlib.sha256(receipt.read_bytes()).hexdigest() == ledger["wheel_receipt"]["sha256"]


def test_row_commands_and_published_receipts_have_no_private_paths() -> None:
    ledger = _ledger()
    for row in ledger["rows"]:
        command = row.get("command") or ""
        assert not PRIVATE_PATH.search(command), f"row {row['id']} command names a private path"
    for row in ledger["examples"]["rows"]:
        command = row["evidence"].get("command") or ""
        assert not PRIVATE_PATH.search(command), f"examples row {row['id']} command"
    for name in sorted((REPO_ROOT / EVIDENCE_PREFIX).iterdir()):
        if name.is_file():
            assert not PRIVATE_PATH.search(name.read_text(encoding="utf-8")), name.name
    for name in sorted((REPO_ROOT / RECEIPTS_PREFIX).iterdir()):
        if name.is_file():
            assert not PRIVATE_PATH.search(name.read_text(encoding="utf-8")), name.name


def test_every_proven_row_has_machine_verifiable_evidence() -> None:
    ledger = _ledger()
    runs = _runs()
    proven = [row for row in ledger["rows"] if row["category"] in ANALOGUE_CATEGORIES]
    assert len(proven) == 205
    for row in proven:
        evidence = row.get("evidence")
        assert evidence, f"row {row['id']} has no evidence"
        if evidence.get("kind") == "ci-run":
            check_ci_evidence(row, runs)
        else:
            check_receipt_evidence(row, REPO_ROOT)


def test_published_receipts_hash_to_their_rows() -> None:
    ledger = _ledger()
    references = {row["evidence_file"] for row in ledger["rows"] if row.get("evidence_file")}
    assert len(references) == 69
    references |= {
        row["evidence"]["receipt"]["path"].removeprefix(EVIDENCE_PREFIX)
        for row in ledger["examples"]["rows"]
        if row["evidence"].get("kind") == "probe-receipt"
    }
    evidence_dir = REPO_ROOT / EVIDENCE_PREFIX
    assert {path.name for path in evidence_dir.iterdir() if path.is_file()} == references
    manifest = json.loads((REPO_ROOT / "docs/parity/evidence-manifest.json").read_text("utf-8"))
    assert set(manifest["receipts"]) == references
    for name in references:
        data = (evidence_dir / name).read_bytes()
        entry = manifest["receipts"][name]
        assert entry["path"] == f"{EVIDENCE_PREFIX}{name}"
        assert entry["sha256"] == hashlib.sha256(data).hexdigest(), name
    for row in ledger["rows"]:
        if (row.get("evidence") or {}).get("kind") == "receipt":
            check_receipt_evidence(row, REPO_ROOT)


def test_ci_evidence_names_a_successful_attempt_and_job() -> None:
    ledger = _ledger()
    runs = _runs()
    cited = [row for row in ledger["rows"] if (row.get("evidence") or {}).get("kind") == "ci-run"]
    assert len(cited) == 21
    for row in cited:
        check_ci_evidence(row, runs)


def test_receipts_that_admit_non_execution_are_superseded() -> None:
    ledger = _ledger()
    runs = _runs()
    rows = {row["id"]: row for row in ledger["rows"]}
    for row_id, receipt in NON_EXECUTION_SUPERSEDED.items():
        row = rows[row_id]
        assert row["evidence_file"] == receipt, row_id
        assert row.get("superseded_by"), f"row {row_id} leaves a not-executed receipt unreplaced"
        check_superseded_row(row, runs)
    superseded = {row["id"] for row in ledger["rows"] if row.get("superseded_by")}
    assert superseded == set(NON_EXECUTION_SUPERSEDED)


def test_receipt_validation_rejects_a_missing_locator(tmp_path: Path) -> None:
    row = {
        "id": 1,
        "evidence": {
            "kind": "receipt",
            "path": f"{EVIDENCE_PREFIX}absent.md",
            "sha256": "0" * 64,
        },
    }
    with pytest.raises(AssertionError, match="receipt missing"):
        check_receipt_evidence(row, tmp_path)


def test_receipt_validation_rejects_a_mismatched_hash(tmp_path: Path) -> None:
    target = tmp_path / EVIDENCE_PREFIX / "receipt.md"
    target.parent.mkdir(parents=True)
    target.write_text("evidence\n", encoding="utf-8")
    row = {
        "id": 1,
        "evidence": {"kind": "receipt", "path": f"{EVIDENCE_PREFIX}receipt.md", "sha256": "0" * 64},
    }
    with pytest.raises(AssertionError, match="hash mismatch"):
        check_receipt_evidence(row, tmp_path)


def test_receipt_validation_rejects_a_private_locator(tmp_path: Path) -> None:
    row = {
        "id": 1,
        "evidence": {"kind": "receipt", "path": "/mnt/c/private/receipt.md", "sha256": "0" * 64},
    }
    with pytest.raises(AssertionError, match="not published"):
        check_receipt_evidence(row, tmp_path)


def test_receipt_validation_rejects_a_published_locator_with_a_private_marker(tmp_path: Path) -> None:
    row = {
        "id": 1,
        "evidence": {
            "kind": "receipt",
            "path": f"{EVIDENCE_PREFIX}/home/receipt.md",
            "sha256": "0" * 64,
        },
    }
    with pytest.raises(AssertionError, match="private path"):
        check_receipt_evidence(row, tmp_path)


def test_receipt_validation_rejects_a_locator_that_escapes(tmp_path: Path) -> None:
    row = {
        "id": 1,
        "evidence": {
            "kind": "receipt",
            "path": f"{EVIDENCE_PREFIX}../../ledger.json",
            "sha256": "0" * 64,
        },
    }
    with pytest.raises(AssertionError, match="escapes"):
        check_receipt_evidence(row, tmp_path)


RUNS_FIXTURE = {"100": {"attempt": 2, "conclusion": "success", "jobs": {"cell": "success", "skipped": "skipped"}}}


def _ci_row(**overrides) -> dict:
    row = {
        "id": 1,
        "evidence": {
            "kind": "ci-run",
            "run": "100",
            "attempt": 2,
            "job": "cell",
            "cell": "cell",
            "artifact": "artifact",
            "outcome": "passed",
        },
    }
    row["evidence"].update(overrides)
    return row


def test_ci_validation_rejects_a_job_absent_from_the_run() -> None:
    with pytest.raises(AssertionError, match="job absent"):
        check_ci_evidence(_ci_row(job="other"), RUNS_FIXTURE)


def test_ci_validation_rejects_a_job_that_did_not_succeed() -> None:
    with pytest.raises(AssertionError, match="did not succeed"):
        check_ci_evidence(_ci_row(job="skipped"), RUNS_FIXTURE)


def test_ci_validation_rejects_a_mismatched_attempt() -> None:
    with pytest.raises(AssertionError, match="does not match successful attempt"):
        check_ci_evidence(_ci_row(attempt=1), RUNS_FIXTURE)


def test_ci_validation_rejects_an_unknown_run() -> None:
    with pytest.raises(AssertionError, match="unknown run"):
        check_ci_evidence(_ci_row(run="999"), RUNS_FIXTURE)


def test_ci_validation_rejects_a_missing_cell() -> None:
    with pytest.raises(AssertionError, match="no cell"):
        check_ci_evidence(_ci_row(cell=None), RUNS_FIXTURE)


DECISIONS_FIXTURE = {"D1": {"id": "D1", "text": "A covering decision.", "covers": [1]}}


def test_agreed_validation_accepts_a_substring_quote() -> None:
    row = {
        "id": 1,
        "decision": "D1",
        "decision_note": "note",
        "decision_quote": "covering decision",
    }
    check_agreed_row(row, DECISIONS_FIXTURE)


def test_agreed_validation_rejects_a_missing_decision_quote() -> None:
    row = {"id": 1, "decision": "D1", "decision_note": "note"}
    with pytest.raises(AssertionError, match="no decision_quote"):
        check_agreed_row(row, DECISIONS_FIXTURE)


def test_agreed_validation_rejects_a_quote_absent_from_the_decision_text() -> None:
    row = {
        "id": 1,
        "decision": "D1",
        "decision_note": "note",
        "decision_quote": "not in the decision",
    }
    with pytest.raises(AssertionError, match="not a substring"):
        check_agreed_row(row, DECISIONS_FIXTURE)


def test_agreed_validation_rejects_a_multiline_decision_quote() -> None:
    row = {
        "id": 1,
        "decision": "D1",
        "decision_note": "note",
        "decision_quote": "covering\ndecision",
    }
    with pytest.raises(AssertionError, match="decision_quote is not one line"):
        check_agreed_row(row, DECISIONS_FIXTURE)


def test_agreed_validation_rejects_an_unknown_decision() -> None:
    row = {"id": 1, "decision": "D9", "decision_note": "note"}
    with pytest.raises(AssertionError, match="unknown decision"):
        check_agreed_row(row, DECISIONS_FIXTURE)


def test_agreed_validation_rejects_an_empty_decision_text() -> None:
    decisions = {"D1": {"id": "D1", "text": "  ", "covers": [1]}}
    row = {"id": 1, "decision": "D1", "decision_note": "note"}
    with pytest.raises(AssertionError, match="has no text"):
        check_agreed_row(row, decisions)


def test_agreed_validation_rejects_a_decision_that_does_not_cover_the_row() -> None:
    decisions = {"D1": {"id": "D1", "text": "A covering decision.", "covers": [2]}}
    row = {"id": 1, "decision": "D1", "decision_note": "note"}
    with pytest.raises(AssertionError, match="does not cover row 1"):
        check_agreed_row(row, decisions)


def test_agreed_validation_rejects_a_missing_decision_note() -> None:
    row = {"id": 1, "decision": "D1"}
    with pytest.raises(AssertionError, match="no decision_note"):
        check_agreed_row(row, DECISIONS_FIXTURE)


def test_agreed_validation_rejects_a_multiline_decision_note() -> None:
    row = {"id": 1, "decision": "D1", "decision_note": "line one\nline two"}
    with pytest.raises(AssertionError, match="not one line"):
        check_agreed_row(row, DECISIONS_FIXTURE)


def test_superseded_validation_rejects_an_unproven_override() -> None:
    row = {
        "id": 1,
        "evidence": {
            "kind": "ci-run",
            "run": "100",
            "attempt": 2,
            "job": "skipped",
        },
        "superseded_by": {"run": "100", "attempt": 2, "job": "skipped", "reason": "historical"},
    }
    with pytest.raises(AssertionError, match="superseding job did not succeed"):
        check_superseded_row(row, RUNS_FIXTURE)
