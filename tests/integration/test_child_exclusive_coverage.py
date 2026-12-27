"""Child-exclusive coverage proof: parent launches a real child pytest process.

The child executes a product line the parent never imports. That line must appear
in the child fragment and the combined evidence, and must not appear in the
parent fragment.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

pytest.importorskip("coverage", reason="child-exclusive proof requires coverage installed")

PARENT_TEST = """\
import os
import re
import subprocess
import sys
from pathlib import Path

CONSUMER = Path(__file__).resolve().parents[1]
CHILD = CONSUMER / "child"


def test_parent_launches_passing_child() -> None:
    print(f"OUTER_PID={os.getpid()}")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", str(CHILD / "test_pass.py")],
        cwd=str(CHILD),
        env=os.environ.copy(),
        capture_output=True,
        text=True,
    )
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    match = re.search(r"^CHILD_PID=(\\d+)$", result.stdout, re.MULTILINE)
    assert match is not None, result.stdout
    (CONSUMER / "test_pass.py.pid").write_text(match.group(1), encoding="utf-8")
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
"""

CHILD_TEST = """\
import os

from pytest_cuke.parsers import parse_parser


def test_child_exclusive_product_line() -> None:
    print(f"CHILD_PID={os.getpid()}")
    parser = parse_parser.parse("the number is {number:d}")
    result = parser.parse_arguments(None, "the number is 7")
    assert result == {"number": 7}
"""


def _fragment_pid(name: str) -> int | None:
    match = re.search(r"\.pid(\d+)\.", name)
    return int(match.group(1)) if match else None


def _run(command: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=str(cwd), env=env, capture_output=True, text=True, check=False, timeout=600)


def _json_for_fragment(python: str, config: Path, fragment: Path, work: Path, label: str) -> dict:
    probe = work / "probes" / label
    probe.mkdir(parents=True)
    copied = probe / fragment.name
    shutil.copy2(fragment, copied)
    env = os.environ.copy()
    env["COVERAGE_FILE"] = str(probe / ".coverage")
    env.pop("COVERAGE_PROCESS_START", None)
    env.pop("COVERAGE_PROCESS_CONFIG", None)
    combine = _run([python, "-m", "coverage", "combine", "--rcfile", str(config), str(copied)], cwd=probe, env=env)
    assert combine.returncode == 0, combine.stderr
    output = probe / "data.json"
    report = _run([python, "-m", "coverage", "json", "--rcfile", str(config), "-o", str(output)], cwd=probe, env=env)
    assert report.returncode in (0, 2) and output.is_file(), report.stderr
    return json.loads(output.read_text(encoding="utf-8"))


def _product_entry(data: dict, suffix: str) -> tuple[str, dict] | None:
    files = data.get("files") or {}
    for path, entry in files.items():
        if path.replace("\\", "/").endswith(suffix):
            return path, entry
    return None


def test_child_exclusive_lines_in_child_and_combined_not_parent(tmp_path: Path) -> None:
    consumer = tmp_path / "consumer"
    parent_dir = consumer / "parent"
    child_dir = consumer / "child"
    parent_dir.mkdir(parents=True)
    child_dir.mkdir(parents=True)
    (consumer / "pyproject.toml").write_text("[tool.pytest.ini_options]\ntestpaths = ['parent']\n", encoding="utf-8")
    (parent_dir / "test_parent.py").write_text(PARENT_TEST, encoding="utf-8")
    (child_dir / "test_pass.py").write_text(CHILD_TEST, encoding="utf-8")

    token = "childproof-token"
    base = consumer / f".coverage.{token}"
    config = consumer / "cov.ini"
    config.write_text(
        "[run]\n"
        "patch = subprocess\n"
        "parallel = true\n"
        "branch = true\n"
        "source = pytest_cuke\n"
        f"data_file = {base}\n"
        "\n"
        "[report]\n"
        "fail_under = 0\n"
        "precision = 2\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["COVERAGE_FILE"] = str(base)
    env.pop("COVERAGE_PROCESS_START", None)
    env.pop("COVERAGE_PROCESS_CONFIG", None)
    python = sys.executable
    outer = _run(
        [
            python,
            "-m",
            "coverage",
            "run",
            "--rcfile",
            str(config),
            "-m",
            "pytest",
            "-q",
            "-s",
            "-p",
            "no:cacheprovider",
            str(parent_dir),
        ],
        cwd=consumer,
        env=env,
    )
    assert outer.returncode == 0, outer.stdout + outer.stderr

    raw_fragments = sorted(consumer.glob(f"{base.name}.*"))
    assert raw_fragments, "no coverage fragments produced"
    safe_dir = tmp_path / "fragments"
    safe_dir.mkdir()
    fragments = [Path(shutil.copy2(fragment, safe_dir / fragment.name)) for fragment in raw_fragments]
    child_pid = int((consumer / "test_pass.py.pid").read_text(encoding="utf-8"))
    outer_match = re.search(r"OUTER_PID=(\d+)", outer.stdout)
    assert outer_match is not None, outer.stdout
    parent_pid = int(outer_match.group(1))
    by_pid = {_fragment_pid(fragment.name): fragment for fragment in fragments}
    assert parent_pid in by_pid, fragments
    assert child_pid in by_pid, fragments

    spec = importlib.util.find_spec("pytest_cuke.parsers.parse_parser")
    assert spec is not None and spec.origin is not None
    source_lines = Path(spec.origin).read_text(encoding="utf-8").splitlines()
    target_line = 1 + next(index for index, line in enumerate(source_lines) if "res = dict(match.named)" in line)

    combine_env = env.copy()
    combine = _run(
        [python, "-m", "coverage", "combine", "--rcfile", str(config), "--keep"] + [str(f) for f in raw_fragments],
        cwd=consumer,
        env=combine_env,
    )
    assert combine.returncode == 0, combine.stderr
    combined_json = consumer / "combined.json"
    report = _run(
        [python, "-m", "coverage", "json", "--rcfile", str(config), "-o", str(combined_json)],
        cwd=consumer,
        env=combine_env,
    )
    assert report.returncode in (0, 2) and combined_json.is_file(), report.stderr
    combined = json.loads(combined_json.read_text(encoding="utf-8"))
    combined_entry = _product_entry(combined, "pytest_cuke/parsers/parse_parser.py")
    assert combined_entry is not None
    assert target_line in set(combined_entry[1]["executed_lines"])

    parent_data = _json_for_fragment(python, config, by_pid[parent_pid], tmp_path, "parent")
    child_data = _json_for_fragment(python, config, by_pid[child_pid], tmp_path, "child")
    parent_entry = _product_entry(parent_data, "pytest_cuke/parsers/parse_parser.py")
    child_entry = _product_entry(child_data, "pytest_cuke/parsers/parse_parser.py")
    parent_has = parent_entry is not None and target_line in set(parent_entry[1]["executed_lines"])
    child_has = child_entry is not None and target_line in set(child_entry[1]["executed_lines"])
    assert not parent_has
    assert child_has
