"""Installed-wheel consumer proof, run only inside a gated proof-lane invocation.

The gate sets the witness/token/artifact-manifest environment for the test
command. This test installs the built wheel into a fresh consumer venv, launches
real child pytest there, and writes the token-bound Child Witness for the
``installed-wheel-consumer`` promised slot.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SLOT = "installed-wheel-consumer"
CHILD_TEST = """\
import os

from pytest_cuke.parsers import parse_parser


def test_installed_consumer_child() -> None:
    print(f"CHILD_PID={os.getpid()}")
    parser = parse_parser.parse("the number is {number:d}")
    assert parser.parse_arguments(None, "the number is 7") == {"number": 7}
"""


def _gate_mode() -> bool:
    return bool(
        os.environ.get("PYTEST_CUKE_COVERAGE_WITNESS_DIR")
        and os.environ.get("PYTEST_CUKE_COVERAGE_TOKEN")
        and os.environ.get("PYTEST_CUKE_COVERAGE_ARTIFACT_MANIFEST")
    )


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _gate_mode(), reason="requires gated proof-lane environment"),
]


def _run(command: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=str(cwd), env=env, capture_output=True, text=True, check=False, timeout=1800)
    assert result.returncode == 0, f"{command} failed:\n{result.stdout}\n{result.stderr}"
    return result


def test_installed_wheel_consumer_launches_measured_child(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is required for the installed-consumer proof")
    manifest_path = Path(os.environ["PYTEST_CUKE_COVERAGE_ARTIFACT_MANIFEST"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    spec = manifest["artifacts"][SLOT]
    wheel = manifest_path.parent / spec["filename"]
    if not wheel.is_file():
        env = os.environ.copy()
        env["PYTEST_CUKE_BUILD_GO"] = "off"
        _run([uv, "build", "--wheel", "--out-dir", str(manifest_path.parent), str(REPO)], cwd=REPO, env=env)
        wheels = list(manifest_path.parent.glob("pytest_cuke-*.whl"))
        assert len(wheels) >= 1
        wheel = manifest_path.parent / spec["filename"]
        assert wheel.is_file(), wheels
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert digest == spec["sha256"], "wheel hash does not match artifact manifest"

    venv = tmp_path / "consumer-venv"
    _run([uv, "venv", "--python", sys.executable, str(venv)], cwd=tmp_path, env=os.environ.copy())
    consumer_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    _run(
        [uv, "pip", "install", "--python", str(consumer_python), str(wheel), "pytest", "coverage>=7.17,<8"],
        cwd=tmp_path,
        env=os.environ.copy(),
    )

    child_dir = tmp_path / "consumer"
    child_dir.mkdir()
    (child_dir / "pyproject.toml").write_text("[tool.pytest.ini_options]\ntestpaths = ['.']\n", encoding="utf-8")
    (child_dir / "test_child.py").write_text(CHILD_TEST, encoding="utf-8")
    child_env = os.environ.copy()
    child_env.pop("PYTHONPATH", None)
    child_command = [
        str(consumer_python),
        "-m",
        "pytest",
        "-q",
        "-s",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:cuke",
        str(child_dir / "test_child.py"),
    ]
    process = subprocess.Popen(
        child_command,
        cwd=str(child_dir),
        env=child_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    output, _ = process.communicate(timeout=600)
    match = re.search(r"^CHILD_PID=(\d+)$", output, re.MULTILINE)
    child_pid = int(match.group(1)) if match else process.pid

    witness_dir = Path(os.environ["PYTEST_CUKE_COVERAGE_WITNESS_DIR"])
    witness_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "token": os.environ["PYTEST_CUKE_COVERAGE_TOKEN"],
        "slot": SLOT,
        "instance": str(child_pid),
        "pid": child_pid,
        "kind": "provisioned",
        "command": child_command,
        "interpreter": str(consumer_python),
        "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exit_code": process.returncode,
    }
    target = witness_dir / f"{SLOT}.{child_pid}.json"
    temp = witness_dir / f".{target.name}.tmp"
    temp.write_text(json.dumps(payload), encoding="utf-8")
    temp.replace(target)

    assert process.returncode == 0, output

    fragments_dir = Path(os.environ["COVERAGE_FILE"]).parent
    token = os.environ["PYTEST_CUKE_COVERAGE_TOKEN"]
    child_fragments = sorted(fragments_dir.glob(f".coverage.{token}.*pid{child_pid}.*"))
    assert child_fragments, f"no fragment for installed child pid {child_pid} in {fragments_dir}"
