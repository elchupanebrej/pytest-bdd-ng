"""Gate integration tests in a throwaway repo with a fake pytest_cuke package."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PROFILE = "py314-pytestlatest-coverage-lin"

FAKE_MOD = """\
def f(x):
    if x:
        return 1
    return 2


def g(x):
    if x:
        return 3
    return 4
"""

CHILD_SCRIPT = """\
import os
import sys

print("CHILD_PID=" + str(os.getpid()))
from pytest_cuke.mod import g

mode = os.environ.get("GATE_CHILD_MODE", "pass")
assert g(False) == 4 and g(True) == 3
if mode == "fail":
    raise AssertionError("child failure")
print("child ok")
"""

PARENT_TEST = """\
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHILD = REPO / "child.py"


def launch_child(python, slot=None, write_witness=True):
    env = os.environ.copy()
    proc = subprocess.Popen(
        [python, str(CHILD)], cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    out, _ = proc.communicate()
    match = re.search(r"^CHILD_PID=(\\d+)$", out, re.MULTILINE)
    child_pid = int(match.group(1)) if match else proc.pid
    if write_witness and slot:
        witness_dir = Path(os.environ["PYTEST_CUKE_COVERAGE_WITNESS_DIR"])
        payload = {
            "schema_version": 1,
            "token": os.environ["PYTEST_CUKE_COVERAGE_TOKEN"],
            "slot": slot,
            "instance": str(child_pid),
            "pid": child_pid,
            "kind": os.environ.get("GATE_SLOT_KIND", "inherited"),
            "command": [python, str(CHILD)],
            "interpreter": python,
            "started_at": "2026-01-01T00:00:00Z",
            "exit_code": proc.returncode,
        }
        target = witness_dir / f"{slot}.{child_pid}.json"
        target.write_text(json.dumps(payload), encoding="utf-8")
    return proc.returncode, out


def write_stale_and_foreign():
    token = os.environ["PYTEST_CUKE_COVERAGE_TOKEN"]
    parts = token.split("-")
    rev12, slug = parts[0], "-".join(parts[1:-1])
    fragdir = Path(os.environ["COVERAGE_FILE"]).parent
    (fragdir / f".coverage.{rev12}-{slug}-ffffffffffff.host.pid999999.x").write_text("stale", encoding="utf-8")
    (fragdir / ".coverage.foreign.host.pid999998.x").write_text("foreign", encoding="utf-8")


def test_parent_case():
    mode = os.environ.get("GATE_CASE", "pass_child")
    if mode == "source_violation":
        other = str(REPO / "other")
        if other in sys.path:
            sys.path.remove(other)
        sys.path.insert(0, other)
        for name in [n for n in list(sys.modules) if n.startswith("pytest_cuke")]:
            del sys.modules[name]
        from pytest_cuke.mod import f, g

        assert f(True) == 1 and f(False) == 2 and g(True) == 3 and g(False) == 4
        return

    from pytest_cuke.mod import f, g

    slot = os.environ.get("GATE_SLOT") or None

    if mode == "under_floor":
        assert f(True) == 1
        return

    if mode == "foreign_complete":
        assert f(True) == 1 and f(False) == 2 and g(True) == 3 and g(False) == 4
        write_stale_and_foreign()
        return

    assert f(True) == 1 and f(False) == 2

    if mode == "no_child":
        return

    if mode in ("pass_child", "identity_child"):
        rc, out = launch_child(sys.executable, slot=slot)
        assert rc == 0, out
        return

    if mode == "corrupt_child":
        rc, out = launch_child(sys.executable, slot=slot)
        assert rc == 0, out
        fragdir = Path(os.environ["COVERAGE_FILE"]).parent
        token = os.environ["PYTEST_CUKE_COVERAGE_TOKEN"]
        for frag in fragdir.glob(f".coverage.{token}.*"):
            if f".pid{os.getpid()}." not in frag.name:
                frag.write_text("garbage not a coverage database", encoding="utf-8")
        return

    if mode == "corrupt_unattributed":
        assert g(True) == 3 and g(False) == 4
        fragdir = Path(os.environ["COVERAGE_FILE"]).parent
        token = os.environ["PYTEST_CUKE_COVERAGE_TOKEN"]
        (fragdir / f".coverage.{token}.someone.pid999997.empty").write_bytes(b"")
        (fragdir / f".coverage.{token}.someone.pid999996.garbage").write_text("garbage", encoding="utf-8")
        return

    if mode == "missing_child":
        rc, out = launch_child(os.environ["GATE_UNINSTRUMENTED_PYTHON"], slot=slot)
        assert rc == 0, out
        return

    if mode == "foreign_incomplete":
        rc, out = launch_child(os.environ["GATE_UNINSTRUMENTED_PYTHON"], slot=slot)
        assert rc == 0, out
        write_stale_and_foreign()
        return

    if mode == "fail_child":
        os.environ["GATE_CHILD_MODE"] = "fail"
        rc, out = launch_child(sys.executable, slot=slot)
        assert rc == 0, out
        return

    if mode == "missing_and_fail":
        rc, out = launch_child(os.environ["GATE_UNINSTRUMENTED_PYTHON"], slot=slot)
        assert rc == 0, out
        raise AssertionError("parent failure after missing child fragment")

    raise AssertionError(f"unknown GATE_CASE {mode}")
"""


def _git(repo: Path, *args: str) -> None:
    env = os.environ.copy()
    env.update(
        {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.t"}
    )
    subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True, text=True)


@pytest.fixture(scope="module")
def fake_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("covgate-repo") / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(PROJECT_ROOT / "scripts" / "coverage_gate.py", repo / "scripts" / "coverage_gate.py")
    shutil.copy2(PROJECT_ROOT / ".coveragerc", repo / ".coveragerc")
    package = repo / "src" / "pytest_cuke"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "mod.py").write_text(FAKE_MOD, encoding="utf-8")
    other = repo / "other" / "pytest_cuke"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text("", encoding="utf-8")
    (other / "mod.py").write_text(FAKE_MOD, encoding="utf-8")
    (repo / "child.py").write_text(CHILD_SCRIPT, encoding="utf-8")
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_parent.py").write_text(PARENT_TEST, encoding="utf-8")
    (repo / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = []\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "fake")
    return repo


@pytest.fixture(scope="module")
def uninstrumented_python(tmp_path_factory: pytest.TempPathFactory) -> str:
    venv = tmp_path_factory.mktemp("covgate-uninst") / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(python)


def _manifest(repo: Path, *, slot: str, kind: str, profile: str = PROFILE, name: str = "manifest.json") -> str:
    cfg = repo / "config" / "coverage" / "promised-children"
    cfg.mkdir(parents=True, exist_ok=True)
    path = cfg / name
    path.write_text(
        json.dumps({"schema_version": 1, "profile": profile, "children": [{"id": slot, "kind": kind, "expected": 1}]}),
        encoding="utf-8",
    )
    return str(path.relative_to(repo))


def run_gate(
    repo: Path,
    *,
    profile: str = PROFILE,
    manifest: str | None = None,
    artifact: str | None = None,
    case: str = "pass_child",
    extra_env: dict[str, str] | None = None,
    command: list[str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo / "src")
    env["GATE_CASE"] = case
    if extra_env:
        env.update(extra_env)
    argv = [
        sys.executable,
        str(repo / "scripts" / "coverage_gate.py"),
        "run",
        "--profile",
        profile,
        "--revision",
        "HEAD",
        "--work-dir",
        ".coverage-runs",
    ]
    if manifest:
        argv += ["--promised-children", manifest]
    if artifact:
        argv += ["--artifact-manifest", artifact]
    argv.append("--")
    argv += command or [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:cuke",
        str(repo / "tests" / "test_parent.py"),
    ]
    before = {p.name for p in (repo / ".coverage-runs").glob("*")} if (repo / ".coverage-runs").is_dir() else set()
    result = subprocess.run(argv, cwd=str(repo), env=env, capture_output=True, text=True, timeout=600, check=False)
    after = sorted((repo / ".coverage-runs").glob("*"), key=lambda p: p.stat().st_mtime)
    new_dirs = [p for p in after if p.name not in before]
    assert new_dirs, result.stdout + result.stderr
    return result, new_dirs[-1]


def read_receipt(token_dir: Path) -> dict:
    return json.loads((token_dir / "receipt.json").read_text(encoding="utf-8"))


def codes(receipt: dict) -> list[str]:
    return [d["code"] for d in receipt["diagnostics"]]


def test_gate_passed_with_measured_child(fake_repo: Path) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="pass.json")
    result, token_dir = run_gate(
        fake_repo, manifest=manifest, case="pass_child", extra_env={"GATE_SLOT": "subprocess-component"}
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 0, result.stdout + result.stderr
    assert receipt["outcome"] == "passed"
    assert receipt["exit_code"] == 0
    assert receipt["promised_children"][0]["status"] == "measured"
    assert receipt["promised_children"][0]["instances"][0]["fragment"]
    assert receipt["combined"]["statements"]["percent"] >= 85
    assert (token_dir / "combined" / "coverage.json").is_file()
    assert (token_dir / "combined" / "coverage.xml").is_file()


def test_gate_measurement_missing_uninstrumented(fake_repo: Path, uninstrumented_python: str) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="missing.json")
    result, token_dir = run_gate(
        fake_repo,
        manifest=manifest,
        case="missing_child",
        extra_env={"GATE_SLOT": "subprocess-component", "GATE_UNINSTRUMENTED_PYTHON": uninstrumented_python},
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "measurement_missing"
    assert "child_fragment_missing" in codes(receipt)
    instance = receipt["promised_children"][0]["instances"][0]
    assert instance["status"] == "missing_fragment"
    assert instance["fragment"] is None
    assert receipt["promised_children"][0]["status"] == "missing_fragment"


def test_gate_corrupt_child_fragment_not_measured(fake_repo: Path) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="corrupt.json")
    result, token_dir = run_gate(
        fake_repo,
        manifest=manifest,
        case="corrupt_child",
        extra_env={"GATE_SLOT": "subprocess-component"},
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    combine_diags = [d for d in receipt["diagnostics"] if d["code"] == "combine_failed"]
    assert combine_diags
    assert any(".coverage." in (d.get("subject") or d["message"]) for d in combine_diags)
    assert receipt["promised_children"][0]["status"] != "measured"
    assert receipt["promised_children"][0]["instances"][0]["status"] != "measured"


def test_gate_unattributed_corrupt_fragments_are_info(fake_repo: Path) -> None:
    result, token_dir = run_gate(fake_repo, case="corrupt_unattributed")
    receipt = read_receipt(token_dir)
    assert result.returncode == 0, result.stdout + result.stderr
    assert receipt["outcome"] == "passed"
    assert not [d for d in receipt["diagnostics"] if d["code"] == "combine_failed"]
    unattributed = [d for d in receipt["diagnostics"] if d["code"] == "unattributed_fragment"]
    assert len(unattributed) == 2
    assert {d["severity"] for d in unattributed} == {"info"}
    assert receipt["combined"]["statements"]["percent"] >= 85


def test_gate_child_not_launched(fake_repo: Path) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="notlaunched.json")
    result, token_dir = run_gate(fake_repo, manifest=manifest, case="no_child")
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    assert "child_not_launched" in codes(receipt)


def test_gate_test_failed_failing_child(fake_repo: Path) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="failchild.json")
    result, token_dir = run_gate(
        fake_repo, manifest=manifest, case="fail_child", extra_env={"GATE_SLOT": "subprocess-component"}
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 1
    assert receipt["outcome"] == "test_failed"
    assert receipt["run"]["test"]["outcome"] == "failed"


def test_gate_test_failed_dominates_measurement_missing(fake_repo: Path, uninstrumented_python: str) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="failmissing.json")
    result, token_dir = run_gate(
        fake_repo,
        manifest=manifest,
        case="missing_and_fail",
        extra_env={"GATE_SLOT": "subprocess-component", "GATE_UNINSTRUMENTED_PYTHON": uninstrumented_python},
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 1
    assert receipt["outcome"] == "test_failed"
    assert "child_fragment_missing" in codes(receipt)


def test_gate_under_floor(fake_repo: Path) -> None:
    result, token_dir = run_gate(fake_repo, case="under_floor")
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "under_floor"
    assert receipt["combined"]["floor"] == 85
    assert "under_floor" in codes(receipt)


def test_gate_foreign_stale_complete_is_warning(fake_repo: Path) -> None:
    result, token_dir = run_gate(fake_repo, case="foreign_complete")
    receipt = read_receipt(token_dir)
    assert result.returncode == 0, result.stdout + result.stderr
    assert receipt["outcome"] == "passed"
    reasons = {item["reason"] for item in receipt["fragments"]["excluded"]}
    assert reasons == {"stale", "foreign_token"}
    fragment_diags = [d for d in receipt["diagnostics"] if d["code"] in ("fragment_stale", "fragment_foreign")]
    assert len(fragment_diags) == 2
    assert {d["severity"] for d in fragment_diags} == {"warning"}


def test_gate_foreign_incomplete_is_foreign_or_stale(fake_repo: Path, uninstrumented_python: str) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="foreigninc.json")
    result, token_dir = run_gate(
        fake_repo,
        manifest=manifest,
        case="foreign_incomplete",
        extra_env={"GATE_SLOT": "subprocess-component", "GATE_UNINSTRUMENTED_PYTHON": uninstrumented_python},
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "foreign_or_stale_data"
    assert "child_fragment_missing" in codes(receipt)
    stale_diags = [d for d in receipt["diagnostics"] if d["code"] == "fragment_stale"]
    assert stale_diags and stale_diags[0]["severity"] == "error"


def test_gate_preflight_receipt(fake_repo: Path) -> None:
    result, token_dir = run_gate(fake_repo, profile="bogus-profile", case="pass_child")
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    assert receipt["run"]["phase"] == "preflight"
    assert receipt["run"]["test"]["outcome"] == "not_run"


def test_gate_no_fragments(fake_repo: Path, uninstrumented_python: str) -> None:
    result, token_dir = run_gate(
        fake_repo,
        case="pass_child",
        command=[uninstrumented_python, "-c", "from pytest_cuke.mod import f; assert f(True)==1"],
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    assert "run_no_fragments" in codes(receipt)


def test_gate_source_scope_violation(fake_repo: Path) -> None:
    result, token_dir = run_gate(fake_repo, case="source_violation")
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    assert "source_out_of_scope" in codes(receipt)


def test_gate_artifact_hash_mismatch(fake_repo: Path, tmp_path: Path) -> None:
    manifest = _manifest(fake_repo, slot="installed-wheel-consumer", kind="provisioned", name="identity.json")
    wheel = fake_repo / "dist" / "pytest_cuke-2.3.1-py3-none-any.whl"
    wheel.parent.mkdir(parents=True, exist_ok=True)
    wheel.write_bytes(b"not the hashed wheel")
    revision = subprocess.run(
        ["git", "-C", str(fake_repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    artifact = fake_repo / "artifact-manifest.json"
    artifact.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "revision": revision,
                "artifacts": {
                    "installed-wheel-consumer": {
                        "kind": "wheel",
                        "filename": wheel.name,
                        "sha256": hashlib.sha256(b"different wheel bytes").hexdigest(),
                        "version": "2.3.1",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    result, token_dir = run_gate(
        fake_repo,
        manifest=manifest,
        artifact="artifact-manifest.json",
        case="identity_child",
        extra_env={"GATE_SLOT": "installed-wheel-consumer", "GATE_SLOT_KIND": "provisioned"},
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    assert "artifact_hash_mismatch" in codes(receipt)
    assert receipt["installed_consumers"]
    assert receipt["installed_consumers"][0]["slot"] == "installed-wheel-consumer"


def test_gate_empty_artifact_manifest_missing_provisioned_spec(fake_repo: Path) -> None:
    manifest = _manifest(fake_repo, slot="installed-wheel-consumer", kind="provisioned", name="emptyart.json")
    revision = subprocess.run(
        ["git", "-C", str(fake_repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    artifact = fake_repo / "artifact-empty.json"
    artifact.write_text(
        json.dumps({"schema_version": 1, "revision": revision, "artifacts": {}}),
        encoding="utf-8",
    )
    result, token_dir = run_gate(
        fake_repo,
        manifest=manifest,
        artifact="artifact-empty.json",
        case="identity_child",
        extra_env={"GATE_SLOT": "installed-wheel-consumer", "GATE_SLOT_KIND": "provisioned"},
    )
    receipt = read_receipt(token_dir)
    assert result.returncode == 2
    assert receipt["outcome"] == "run_incomplete"
    assert receipt["run"]["phase"] == "preflight"
    assert "artifact_manifest_invalid" in codes(receipt)


def test_gate_repeat_fresh_token_deterministic(fake_repo: Path) -> None:
    manifest = _manifest(fake_repo, slot="subprocess-component", kind="inherited", name="repeat.json")
    totals: list[dict] = []
    tokens: list[str] = []
    for _ in range(2):
        result, token_dir = run_gate(
            fake_repo, manifest=manifest, case="pass_child", extra_env={"GATE_SLOT": "subprocess-component"}
        )
        receipt = read_receipt(token_dir)
        assert result.returncode == 0, result.stdout + result.stderr
        tokens.append(receipt["run"]["token"])
        totals.append(receipt["combined"]["statements"])
    assert tokens[0] != tokens[1]
    assert totals[0] == totals[1]
