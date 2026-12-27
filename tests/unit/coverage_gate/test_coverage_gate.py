"""Unit tests for the coverage gate seams: config, token, fragments, witnesses."""

from __future__ import annotations

import base64
import csv
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _gate_module():
    spec = importlib.util.spec_from_file_location(
        "coverage_gate_under_test", PROJECT_ROOT / "scripts" / "coverage_gate.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate = _gate_module()


def test_token_shape_and_slug() -> None:
    token = gate.mint_token("ABCDEF1234567890dead", "Py315_PytestLatest.Coverage--Lin", nonce="0123456789ab")
    assert token == "abcdef123456-py315-pytestlatest-coverage-lin-0123456789ab"


def test_coverage_version_bounds() -> None:
    assert gate.coverage_version_ok("7.17.0")
    assert gate.coverage_version_ok("7.99.1")
    assert not gate.coverage_version_ok("7.16.9")
    assert not gate.coverage_version_ok("8.0.0")
    assert not gate.coverage_version_ok(None)
    assert not gate.coverage_version_ok("")


def test_checked_in_coveragerc_has_gate_settings() -> None:
    parser = gate.read_coveragerc(PROJECT_ROOT / ".coveragerc")
    assert parser is not None
    values = gate.coveragerc_values(parser)
    assert values["run.branch"] == "true"
    assert values["run.source"] == "pytest_cuke"
    assert values["run.patch"] == "subprocess"
    assert values["run.parallel"] == "true"
    assert values["report.fail_under"] == "85"
    assert parser.get("paths", "source").strip()


def _write_manifest(tmp_path: Path, payload: object, name: str = "manifest.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_manifest_valid(tmp_path: Path) -> None:
    path = _write_manifest(
        tmp_path,
        {
            "schema_version": 1,
            "profile": "py315-pytestlatest-coverage-lin",
            "children": [
                {"id": "installed-wheel-consumer", "kind": "provisioned", "expected": 1},
                {"id": "subprocess-component", "kind": "inherited"},
            ],
        },
    )
    manifest, diagnostics = gate.load_promised_manifest(path, "py315-pytestlatest-coverage-lin")
    assert diagnostics == []
    assert manifest is not None
    assert [(c.id, c.kind, c.expected) for c in manifest.children] == [
        ("installed-wheel-consumer", "provisioned", 1),
        ("subprocess-component", "inherited", 1),
    ]


@pytest.mark.parametrize(
    ("payload", "expected_code"),
    [
        ({"schema_version": 2, "profile": "p", "children": [{"id": "a", "kind": "inherited"}]}, "manifest_invalid"),
        (
            {"schema_version": 1, "profile": "other", "children": [{"id": "a", "kind": "inherited"}]},
            "manifest_profile_mismatch",
        ),
        ({"schema_version": 1, "profile": "p", "children": []}, "manifest_invalid"),
        (
            {
                "schema_version": 1,
                "profile": "p",
                "children": [{"id": "a", "kind": "inherited"}, {"id": "a", "kind": "provisioned"}],
            },
            "manifest_invalid",
        ),
        ({"schema_version": 1, "profile": "p", "children": [{"id": "a", "kind": "bogus"}]}, "manifest_invalid"),
        (
            {"schema_version": 1, "profile": "p", "children": [{"id": "a", "kind": "inherited", "expected": 0}]},
            "manifest_invalid",
        ),
        (
            {"schema_version": 1, "profile": "p", "children": [{"id": "a", "kind": "inherited", "expected": -2}]},
            "manifest_invalid",
        ),
    ],
)
def test_manifest_invalid_cases(tmp_path: Path, payload: object, expected_code: str) -> None:
    path = _write_manifest(tmp_path, payload)
    manifest, diagnostics = gate.load_promised_manifest(path, "p")
    assert manifest is None
    assert [d["code"] for d in diagnostics] == [expected_code]


def test_manifest_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{nope", encoding="utf-8")
    manifest, diagnostics = gate.load_promised_manifest(path, "p")
    assert manifest is None
    assert diagnostics[0]["code"] == "manifest_invalid"


def test_fragment_classification(tmp_path: Path) -> None:
    token = "abcdef123456-py315-pytestlatest-coverage-lin-0123456789ab"
    eligible_name = f".coverage.{token}.host.pid111.abc"
    stale_name = ".coverage.abcdef123456-py315-pytestlatest-coverage-lin-ffffffffffff.host.pid222.xyz"
    foreign_name = ".coverage.someoneelse.host.pid333.xyz"
    for name in (eligible_name, stale_name, foreign_name, "random.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    (tmp_path / "subdir").mkdir()
    eligible, excluded = gate.classify_fragments(tmp_path, token, "abcdef123456", "py315-pytestlatest-coverage-lin")
    assert [p.name for p in eligible] == [eligible_name]
    reasons = {item["file"]: item["reason"] for item in excluded}
    assert reasons[stale_name] == "stale"
    assert reasons[foreign_name] == "foreign_token"
    assert reasons["random.txt"] == "foreign_token"


def test_unreadable_fragments(tmp_path: Path) -> None:
    garbage = tmp_path / ".coverage.tok.host.pid1.x"
    garbage.write_text("garbage", encoding="utf-8")
    empty = tmp_path / ".coverage.tok.host.pid2.x"
    empty.write_bytes(b"")
    assert gate.unreadable_fragments([garbage, empty]) == [garbage, empty]


def test_fragment_pid() -> None:
    assert gate.fragment_pid(".coverage.tok.host.pid1234.rand") == 1234
    assert gate.fragment_pid(".coverage.tok") is None


def test_parent_pid_marker_records_the_running_interpreter_pid(tmp_path: Path) -> None:
    marker_dir, marker_file = gate.prepare_parent_pid_marker(tmp_path)
    env = os.environ.copy()
    env.pop(gate.PARENT_PID_ENV, None)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(marker_dir) + (os.pathsep + existing if existing else "")
    env[gate.PARENT_PID_ENV] = str(marker_file)
    completed = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"], env=env, capture_output=True, text=True, check=True
    )
    assert int(marker_file.read_text(encoding="utf-8")) == int(completed.stdout.strip())


def test_stage_combine_inputs_preserves_fragment_names(tmp_path: Path) -> None:
    fragments_dir = tmp_path / "fragments"
    fragments_dir.mkdir()
    token_dir = tmp_path / "token"
    token_dir.mkdir()
    fragments = []
    for index in range(2):
        fragment = fragments_dir / f".coverage.tok.host.pid{index}.x"
        fragment.write_bytes(f"fragment-{index}".encode())
        fragments.append(fragment)
    stage_dir = gate.stage_combine_inputs(token_dir, fragments)
    assert sorted(path.name for path in stage_dir.iterdir()) == sorted(path.name for path in fragments)
    for fragment in fragments:
        assert (stage_dir / fragment.name).read_bytes() == fragment.read_bytes()


def test_windows_path_attribution_fabricated() -> None:
    canonical = r"C:\repo\src\pytest_cuke"
    assert gate.is_under_canonical(r"c:\repo\src\pytest_cuke\parsers\mod.py", canonical)
    assert gate.is_under_canonical("C:/Repo/Src/Pytest_Cuke/mod.py", canonical)
    assert gate.is_under_canonical(r"C:\repo\src\pytest_cuke\..\pytest_cuke\mod.py", canonical)
    assert not gate.is_under_canonical(r"C:\repo\tests\test_x.py", canonical)
    assert not gate.is_under_canonical(r"D:\repo\src\pytest_cuke\mod.py", canonical)


def test_posix_relative_source_scope(tmp_path: Path) -> None:
    canonical = str((tmp_path / "src" / "pytest_cuke").resolve())
    assert gate.is_under_canonical("src/pytest_cuke/mod.py", "src/pytest_cuke", tmp_path)
    assert not gate.is_under_canonical("tests/test_x.py", "src/pytest_cuke", tmp_path)
    assert gate.check_source_scope({"src/pytest_cuke/mod.py": {}, "tests/test_x.py": {}}, canonical, tmp_path) == [
        "tests/test_x.py"
    ]


def test_symlinked_root_attribution(tmp_path: Path) -> None:
    real_root = tmp_path / "real"
    canonical = real_root / "src" / "pytest_cuke"
    canonical.mkdir(parents=True)
    link_root = tmp_path / "link"
    link_root.symlink_to(real_root, target_is_directory=True)
    measured = link_root / "src" / "pytest_cuke" / "mod.py"
    assert gate.is_under_canonical(str(measured), str(canonical), tmp_path)


def test_build_paths_text_dedupes() -> None:
    text = gate.build_paths_text(["/repo/src/pytest_cuke", "/repo/src/pytest_cuke", "/venv/site-packages/pytest_cuke"])
    assert text.count("/repo/src/pytest_cuke") == 1


def _witness_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "token": "tok123",
        "slot": "installed-wheel-consumer",
        "instance": "4242",
        "pid": 4242,
        "kind": "provisioned",
        "command": ["python", "-m", "pytest", "child"],
        "interpreter": "/venv/bin/python",
        "started_at": "2026-11-06T00:00:00Z",
        "exit_code": 0,
    }
    payload.update(overrides)
    return payload


def _manifest():
    return gate.PromisedChildrenManifest(
        profile="py315-pytestlatest-coverage-lin",
        children=(gate.PromisedChild(id="installed-wheel-consumer", kind="provisioned", expected=1),),
    )


def _write_witness(tmp_path: Path, name: str, payload: object) -> None:
    (tmp_path / name).write_text(json.dumps(payload), encoding="utf-8")


def test_witness_valid_and_null_exit_code(tmp_path: Path) -> None:
    _write_witness(tmp_path, "installed-wheel-consumer.4242.json", _witness_payload(exit_code=None))
    valid, invalid, diagnostics = gate.validate_witnesses(tmp_path, "tok123", _manifest())
    assert diagnostics == []
    assert len(valid) == 1
    assert valid[0].exit_code is None
    assert invalid == []


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (_witness_payload(token="other"), "witness_foreign_token"),
        (_witness_payload(slot="undeclared"), "witness_undeclared_slot"),
        (_witness_payload(pid="4242"), "witness_invalid"),  # type: ignore[arg-type]
        (_witness_payload(command="python -m pytest"), "witness_invalid"),
        (_witness_payload(interpreter=None), "witness_invalid"),
    ],
)
def test_witness_rejections(tmp_path: Path, payload: dict[str, object], code: str) -> None:
    _write_witness(tmp_path, "installed-wheel-consumer.4242.json", payload)
    valid, invalid, diagnostics = gate.validate_witnesses(tmp_path, "tok123", _manifest())
    assert valid == []
    assert len(invalid) == 1
    assert [d["code"] for d in diagnostics] == [code]


def test_witness_duplicate_instance_and_pid(tmp_path: Path) -> None:
    _write_witness(tmp_path, "installed-wheel-consumer.4242.json", _witness_payload())
    _write_witness(tmp_path, "installed-wheel-consumer.4242b.json", _witness_payload(instance="4242"))
    _valid, _invalid, diagnostics = gate.validate_witnesses(tmp_path, "tok123", _manifest())
    assert "witness_duplicate_instance" in [d["code"] for d in diagnostics]

    for path in tmp_path.glob("*.json"):
        path.unlink()
    _write_witness(tmp_path, "a.json", _witness_payload(instance="1", pid=999))
    _write_witness(tmp_path, "b.json", _witness_payload(instance="2", pid=999))
    _valid, _invalid, diagnostics = gate.validate_witnesses(tmp_path, "tok123", _manifest())
    assert "witness_duplicate_pid" in [d["code"] for d in diagnostics]


def test_promised_children_statuses(tmp_path: Path) -> None:
    fragment = tmp_path / ".coverage.tok.host.pid4242.rand"
    fragment.write_text("x", encoding="utf-8")
    witness = gate.ChildWitness(
        filename="installed-wheel-consumer.4242.json",
        slot="installed-wheel-consumer",
        instance="4242",
        pid=4242,
        kind="provisioned",
        command=["python"],
        interpreter="/venv/bin/python",
        started_at="t",
        exit_code=0,
        token="tok123",
        valid=True,
    )
    roles, diagnostics, flags = gate.build_promised_children(_manifest(), [witness], [], {4242: fragment}, PROJECT_ROOT)
    assert diagnostics == []
    assert roles[0]["status"] == "measured"
    assert roles[0]["instances"][0]["status"] == "measured"
    assert flags["measured_any"] is True

    roles, diagnostics, flags = gate.build_promised_children(_manifest(), [witness], [], {}, PROJECT_ROOT)
    assert roles[0]["status"] == "missing_fragment"
    assert roles[0]["instances"][0]["fragment"] is None
    assert [d["code"] for d in diagnostics] == ["child_fragment_missing"]
    assert flags["missing_fragment"] is True

    roles, diagnostics, flags = gate.build_promised_children(_manifest(), [], [], {}, PROJECT_ROOT)
    assert roles[0]["status"] == "not_launched"
    assert [d["code"] for d in diagnostics] == ["child_not_launched"]
    assert flags["not_launched"] is True


def test_totals_from_coverage_json() -> None:
    payload = {
        "totals": {
            "covered_lines": 80,
            "num_statements": 100,
            "percent_statements_covered": 80.0,
            "covered_branches": 9,
            "num_branches": 10,
            "percent_branches_covered": 90.0,
            "percent_covered": 80.9,
        }
    }
    statements, branches, overall = gate.totals_from_coverage_json(payload)
    assert statements == {"covered": 80, "total": 100, "percent": 80.0}
    assert branches == {"covered": 9, "total": 10, "percent": 90.0}
    assert overall == pytest.approx(80.9)


def _make_installed(tmp_path: Path) -> Path:
    site = tmp_path / "site-packages"
    root = site / "pytest_cuke"
    root.mkdir(parents=True)
    (root / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "mod.py").write_text("X = 2\n", encoding="utf-8")
    dist_info = site / "pytest_cuke-2.3.1.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text("Name: pytest-cuke\nVersion: 2.3.1\n", encoding="utf-8")
    rows: list[list[str]] = []
    for installed in sorted(root.rglob("*")):
        if installed.is_file():
            digest = base64.urlsafe_b64encode(hashlib.sha256(installed.read_bytes()).digest()).decode().rstrip("=")
            rel = installed.relative_to(site).as_posix()
            rows.append([rel, f"sha256={digest}", str(installed.stat().st_size)])
    rows.append(["pytest_cuke-2.3.1.dist-info/METADATA", "", ""])
    rows.append(["pytest_cuke-2.3.1.dist-info/RECORD", "", ""])
    with (dist_info / "RECORD").open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return root


def test_verify_record_ok_and_tampered(tmp_path: Path) -> None:
    root = _make_installed(tmp_path)
    ok, error = gate.verify_record(root, "2.3.1")
    assert ok, error
    (root / "mod.py").write_text("X = 999\n", encoding="utf-8")
    ok, error = gate.verify_record(root, "2.3.1")
    assert not ok
    assert error is not None and "mod.py" in error


def test_verify_record_blank_hash_fails_for_package_file(tmp_path: Path) -> None:
    root = _make_installed(tmp_path)
    record = root.parent / "pytest_cuke-2.3.1.dist-info" / "RECORD"
    with record.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    for row in rows:
        if row and row[0] == "pytest_cuke/mod.py":
            row[1] = ""
    with record.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)
    (root / "mod.py").write_text("X = 999\n", encoding="utf-8")
    ok, error = gate.verify_record(root, "2.3.1")
    assert not ok
    assert error is not None and "mod.py" in error


def test_tox_gated_commands_use_envpython() -> None:
    # Bare `python` relies on PATH/executable search, which does not reach the
    # gate's nested child on Windows; gated lanes must pin {envpython} for both
    # the gate launch and the gated test command.
    lines = (PROJECT_ROOT / "tox.ini").read_text(encoding="utf-8").splitlines()
    gated = [
        line for line in lines if "coverage_gate.py run" in line or "coverage_gate.py prepare-artifact" in line
    ]
    assert len(gated) == 6
    for line in gated:
        command = line.split(": ", 1)[-1]
        assert command.startswith("{envpython} scripts/coverage_gate.py"), line
        assert "python" not in command.replace("{envpython}", "").split(), line
        if " run " in command:
            assert "-- {envpython} -m pytest" in command, line


def test_tox_proof_lanes_collect_primary_suite() -> None:
    # Explicit path args replace testpaths, so proof lanes must rely on the
    # primary selector collecting tests/ (proof test is under testpaths and
    # self-skips outside gate mode).
    lines = (PROJECT_ROOT / "tox.ini").read_text(encoding="utf-8").splitlines()
    proof_lines = [line for line in lines if "coverage_gate.py run" in line and "--artifact-manifest" in line]
    assert len(proof_lines) == 2
    for line in proof_lines:
        assert "tests/integration/test_installed_consumer_coverage.py" not in line
        assert "not e2e and not external and not typecheck and not doc_gen" in line


def _cmd_run_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copy2(PROJECT_ROOT / ".coveragerc", repo / ".coveragerc")
    sha = "a" * 40
    monkeypatch.setattr(gate, "repo_root", lambda: repo)
    monkeypatch.setattr(gate, "resolve_revision", lambda repo_, expected: (sha, sha, sha, True))
    monkeypatch.setattr(gate, "tracked_tree_clean", lambda repo_: True)
    return repo, SimpleNamespace(
        profile="py314-pytestlatest-coverage-lin",
        revision="HEAD",
        work_dir=".coverage-runs",
        promised_children=None,
        artifact_manifest=None,
        command=[sys.executable, "-c", "pass"],
    )


def test_cmd_run_unexpected_run_exception_writes_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, args = _cmd_run_args(tmp_path, monkeypatch)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("boom config write")

    monkeypatch.setattr(gate, "write_per_run_coveragerc", boom)
    assert gate.cmd_run(args) == 2
    receipts = list((repo / ".coverage-runs").glob("*/receipt.json"))
    assert len(receipts) == 1
    receipt = json.loads(receipts[0].read_text(encoding="utf-8"))
    assert receipt["outcome"] == "run_incomplete"
    assert receipt["exit_code"] == 2
    assert receipt["run"]["phase"] == "run"
    diags = [d for d in receipt["diagnostics"] if d["code"] == "run_failed"]
    assert diags and "boom config write" in diags[0]["message"]


def test_cmd_run_unexpected_exception_unwritable_receipt_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _repo, args = _cmd_run_args(tmp_path, monkeypatch)

    def boom(cfg_path: Path, **_kwargs: object) -> None:
        (cfg_path.parent / "receipt.json").mkdir()
        raise RuntimeError("boom config write")

    monkeypatch.setattr(gate, "write_per_run_coveragerc", boom)
    assert gate.cmd_run(args) == 2
    assert "cannot write receipt" in capsys.readouterr().err


def test_describe_payload_shape() -> None:
    payload = gate.describe_payload()
    assert payload["capability"] == {"name": "coverage.gate", "version": "1.0"}
    assert payload["contract_schema"] == "1.1"
    assert payload["product"]["name"] == "pytest-cuke"
    assert payload["receipt_schema"] == ".pdi/schemas/coverage-receipt.json"
    assert len(payload["gated_profiles"]) == 16
    assert "py315-pytestlatest-coverage-lin" in payload["gated_profiles"]
    assert "pypy312-pytestlatest-coverage-lin" in payload["gated_profiles"]
    assert payload["outcomes"] == [
        "passed",
        "test_failed",
        "run_incomplete",
        "foreign_or_stale_data",
        "measurement_missing",
        "under_floor",
    ]
