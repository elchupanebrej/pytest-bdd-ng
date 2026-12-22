"""Coverage gate: subprocess and installed-consumer coverage without weakening the floor.

Data shapes first (spec sections 4-6): PromisedChildrenManifest, ChildWitness,
ArtifactManifest (BuildManifest), CoverageReceipt, token ``<rev12>-<slug>-<nonce12>``.
"""

from __future__ import annotations

import argparse
import base64
import configparser
import contextlib
import csv
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

CAPABILITY_NAME = "coverage.gate"
CAPABILITY_VERSION = "1.0"
CONTRACT_SCHEMA = "1.1"
PRODUCT_NAME = "pytest-cuke"
PRODUCT_DISPLAY_NAME = "pytest-bdd-ng"
RECEIPT_SCHEMA_PATH = ".pdi/schemas/coverage-receipt.json"
DESCRIBE_SCHEMA_PATH = ".pdi/schemas/coverage-gate-describe.json"
COVERAGE_MIN = (7, 17)
COVERAGE_MAX_EXCLUSIVE = (8, 0)
WITNESS_ENV = "PYTEST_CUKE_COVERAGE_WITNESS_DIR"
TOKEN_ENV = "PYTEST_CUKE_COVERAGE_TOKEN"  # noqa: S105
ARTIFACT_MANIFEST_ENV = "PYTEST_CUKE_COVERAGE_ARTIFACT_MANIFEST"
INSTALLED_PROOF_ENV = "PYTEST_CUKE_INSTALLED_CONSUMER_PROOF"
PARENT_PID_ENV = "PYTEST_CUKE_COVERAGE_PARENT_PID_FILE"
PROOF_SLOT = "installed-wheel-consumer"
_ACTIVE_RUN: dict[str, Any] = {}

GATED_PROFILES: tuple[str, ...] = tuple(
    [f"py{py}-pytestlatest-coverage-{suffix}" for py in (311, 312, 313, 314, 315) for suffix in ("lin", "mac", "win")]
    + ["pypy312-pytestlatest-coverage-lin"]
)
PROOF_PROFILES: tuple[str, ...] = (
    "py315-pytestlatest-coverage-lin",
    "py315-pytestlatest-coverage-win",
)
OUTCOMES: tuple[str, ...] = (
    "passed",
    "test_failed",
    "run_incomplete",
    "foreign_or_stale_data",
    "measurement_missing",
    "under_floor",
)
EXIT_CODES: dict[str, int] = {
    "passed": 0,
    "test_failed": 1,
    "run_incomplete": 2,
    "foreign_or_stale_data": 2,
    "measurement_missing": 2,
    "under_floor": 2,
}
KINDS = ("inherited", "provisioned")


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify_profile(profile: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", profile.lower())


def mint_token(revision: str, profile: str, nonce: str | None = None) -> str:
    rev12 = re.sub(r"[^0-9a-fA-F]", "", revision)[:12].ljust(12, "0").lower()
    return f"{rev12}-{slugify_profile(profile)}-{nonce or secrets.token_hex(6)}"


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def parse_version_parts(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in re.split(r"[.!+-]", value):
        match = re.match(r"(\d+)", chunk)
        if match:
            parts.append(int(match.group(1)))
        elif parts:
            break
    return tuple(parts)


def coverage_version_ok(value: str | None) -> bool:
    if not value:
        return False
    parts = parse_version_parts(value) or (0,)
    padded = (*parts, 0, 0)[:3]
    return (padded[0], padded[1]) >= COVERAGE_MIN and (padded[0], padded[1]) < COVERAGE_MAX_EXCLUSIVE


def diagnostic(code: str, severity: str, message: str, subject: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "severity": severity, "message": message}
    if subject is not None:
        item["subject"] = subject
    return item


# --- Data shapes -----------------------------------------------------------


@dataclass(frozen=True)
class PromisedChild:
    id: str
    kind: str
    expected: int = 1


@dataclass(frozen=True)
class PromisedChildrenManifest:
    profile: str
    children: tuple[PromisedChild, ...]


@dataclass
class ChildWitness:
    filename: str
    slot: str | None = None
    instance: str | None = None
    pid: int | None = None
    kind: str | None = None
    command: list[str] = field(default_factory=list)
    interpreter: str | None = None
    started_at: str | None = None
    exit_code: int | None = None
    token: str | None = None
    valid: bool = False


@dataclass
class ArtifactSpec:
    slot: str
    kind: str
    filename: str
    sha256: str
    version: str


@dataclass
class ProbeResult:
    interpreter: str
    root: str | None = None
    file: str | None = None
    version: str | None = None
    error: str | None = None


# --- Config / preflight helpers -------------------------------------------


def read_coveragerc(path: Path) -> configparser.ConfigParser | None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str.lower  # type: ignore[assignment]
    try:
        read = parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return None
    return parser if read else None


def coveragerc_values(parser: configparser.ConfigParser) -> dict[str, str]:
    values: dict[str, str] = {}
    for section in ("run", "report"):
        if parser.has_section(section):
            for key, val in parser.items(section):
                values[f"{section}.{key}"] = val.strip()
    return values


def git_text(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def resolve_revision(repo: Path, expected_arg: str) -> tuple[str, str | None, str | None, bool]:
    observed = git_text(repo, "rev-parse", "HEAD")
    resolved = git_text(repo, "rev-parse", f"{expected_arg}^{{commit}}")
    expected = resolved or expected_arg
    match = bool(observed and resolved and observed == resolved)
    return expected, observed, resolved, match


def tracked_tree_clean(repo: Path) -> bool:
    status = git_text(repo, "status", "--porcelain", "--untracked-files=no")
    # git_text strips; empty output means clean, None means git failed.
    return status == ""


def load_promised_manifest(path: Path, profile: str) -> tuple[PromisedChildrenManifest | None, list[dict[str, Any]]]:
    diagnostics: list[dict[str, Any]] = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return None, [diagnostic("manifest_invalid", "error", f"promised-children manifest invalid: {error}")]
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        diagnostics.append(diagnostic("manifest_invalid", "error", "manifest schema_version must be 1"))
        return None, diagnostics
    manifest_profile = payload.get("profile")
    if manifest_profile != profile:
        diagnostics.append(
            diagnostic(
                "manifest_profile_mismatch",
                "error",
                f"manifest profile {manifest_profile!r} does not match --profile {profile!r}",
            )
        )
        return None, diagnostics
    raw_children = payload.get("children")
    if not isinstance(raw_children, list) or not raw_children:
        diagnostics.append(diagnostic("manifest_invalid", "error", "manifest children must be a non-empty list"))
        return None, diagnostics
    children: list[PromisedChild] = []
    seen: set[str] = set()
    for entry in raw_children:
        if not isinstance(entry, dict):
            diagnostics.append(diagnostic("manifest_invalid", "error", "manifest child must be an object"))
            continue
        child_id = entry.get("id")
        kind = entry.get("kind")
        expected = entry.get("expected", 1)
        if not isinstance(child_id, str) or not child_id:
            diagnostics.append(diagnostic("manifest_invalid", "error", "manifest child id must be a non-empty string"))
            continue
        if child_id in seen:
            diagnostics.append(diagnostic("manifest_invalid", "error", f"duplicate manifest child id {child_id!r}"))
            continue
        seen.add(child_id)
        if kind not in KINDS:
            diagnostics.append(
                diagnostic("manifest_invalid", "error", f"manifest child {child_id!r} has unknown kind {kind!r}")
            )
            continue
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
            diagnostics.append(
                diagnostic("manifest_invalid", "error", f"manifest child {child_id!r} expected must be positive")
            )
            continue
        children.append(PromisedChild(id=child_id, kind=str(kind), expected=expected))
    if diagnostics:
        return None, diagnostics
    return PromisedChildrenManifest(profile=profile, children=tuple(children)), []


def load_artifact_manifest(path: Path) -> tuple[dict[str, ArtifactSpec], list[dict[str, Any]], dict[str, Any] | None]:
    diagnostics: list[dict[str, Any]] = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return {}, [diagnostic("artifact_manifest_invalid", "error", f"artifact manifest invalid: {error}")], None
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        return (
            {},
            [diagnostic("artifact_manifest_invalid", "error", "artifact manifest schema_version must be 1")],
            payload if isinstance(payload, dict) else None,
        )
    artifacts_raw = payload.get("artifacts")
    if not isinstance(artifacts_raw, dict):
        return (
            {},
            [diagnostic("artifact_manifest_invalid", "error", "artifact manifest artifacts must be an object")],
            payload,
        )
    specs: dict[str, ArtifactSpec] = {}
    for slot, entry in artifacts_raw.items():
        if not isinstance(entry, dict):
            diagnostics.append(diagnostic("artifact_manifest_invalid", "error", f"artifact {slot!r} must be an object"))
            continue
        kind = entry.get("kind")
        filename = entry.get("filename")
        sha256 = entry.get("sha256")
        version = entry.get("version")
        if kind != "wheel":
            diagnostics.append(
                diagnostic("artifact_manifest_invalid", "error", f"artifact {slot!r} kind {kind!r} is not wheel")
            )
            continue
        if not isinstance(filename, str) or not filename:
            diagnostics.append(diagnostic("artifact_manifest_invalid", "error", f"artifact {slot!r} filename missing"))
            continue
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
            diagnostics.append(diagnostic("artifact_manifest_invalid", "error", f"artifact {slot!r} sha256 invalid"))
            continue
        if not isinstance(version, str) or not version:
            diagnostics.append(diagnostic("artifact_manifest_invalid", "error", f"artifact {slot!r} version missing"))
            continue
        specs[slot] = ArtifactSpec(slot=slot, kind=str(kind), filename=filename, sha256=sha256.lower(), version=version)
    if not isinstance(payload.get("revision"), str) or not payload.get("revision"):
        diagnostics.append(diagnostic("artifact_manifest_invalid", "error", "artifact manifest revision missing"))
    return ({} if diagnostics else specs), diagnostics, payload


# --- Fragment eligibility ---------------------------------------------------


def fragment_pid(name: str) -> int | None:
    match = re.search(r"\.pid(\d+)\.", name)
    return int(match.group(1)) if match else None


def classify_fragments(
    fragments_dir: Path, token: str, rev12: str, slug: str
) -> tuple[list[Path], list[dict[str, Any]]]:
    eligible: list[Path] = []
    excluded: list[dict[str, Any]] = []
    if not fragments_dir.is_dir():
        return eligible, excluded
    eligible_prefix = f".coverage.{token}."
    stale_prefix = f".coverage.{rev12}-{slug}-"
    for entry in sorted(fragments_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            excluded.append({"file": entry.name, "reason": "foreign_token"})
            continue
        if entry.name.startswith(eligible_prefix):
            eligible.append(entry)
        elif entry.name.startswith(stale_prefix):
            excluded.append({"file": entry.name, "reason": "stale"})
        else:
            excluded.append({"file": entry.name, "reason": "foreign_token"})
    return eligible, excluded


def unreadable_fragments(eligible: list[Path]) -> list[Path]:
    """Fragments coverage cannot read; combine would only warn and drop them."""
    try:
        from coverage import CoverageData  # noqa: PLC0415
    except ImportError:
        return list(eligible)
    bad: list[Path] = []
    for path in eligible:
        try:
            size = path.stat().st_size
            if size == 0:
                raise ValueError("empty fragment")
            data = CoverageData(basename=str(path), read_only=True)
            try:
                data.read()
                list(data.measured_files())
            finally:
                data.close()
        except Exception:  # any read failure means unreadable evidence
            bad.append(path)
    return bad


# --- Path normalization -----------------------------------------------------


def _is_windows_path(text: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", text)) or text.startswith("\\\\") or ("\\" in text and "/" not in text)


def normalize_for_compare(path_text: str, repo: Path | None = None) -> str:
    text = path_text.strip()
    if repo is not None and (os.name == "nt" or not _is_windows_path(text)):
        candidate = Path(text)
        if not candidate.is_absolute():
            candidate = repo / candidate
        with contextlib.suppress(OSError):
            text = str(candidate.resolve())
    if _is_windows_path(text):
        windows = PureWindowsPath(text.replace("/", "\\"))
        normalized = str(windows.as_posix())
        # Lexical normalization without resolving against the host filesystem.
        parts: list[str] = []
        for part in normalized.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        drive = windows.drive.casefold()
        rest = "/".join(parts[1:] if windows.drive else parts)
        prefix = f"{drive}/" if drive else ""
        return f"{prefix}{rest}".casefold()
    posix = PurePosixPath(text)
    parts_out: list[str] = []
    for part in posix.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if parts_out:
                parts_out.pop()
            continue
        parts_out.append(part)
    prefix = "/" if posix.is_absolute() else ""
    return prefix + "/".join(parts_out)


def is_under_canonical(path_text: str, canonical: str, repo: Path | None = None) -> bool:
    target = normalize_for_compare(path_text, repo)
    base = normalize_for_compare(canonical, repo)
    return target == base or target.startswith(base.rstrip("/") + "/")


def public_path(path_text: str | None, repo: Path, venv_root: Path | None = None) -> str | None:
    if not path_text:
        return None
    candidate = Path(path_text)
    prefixes: list[Path] = [repo]
    if venv_root is not None:
        prefixes.append(venv_root)
    for prefix in prefixes:
        candidates = [candidate]
        with contextlib.suppress(OSError):
            candidates.append(candidate.resolve())
        prefixes_to_try = [prefix]
        with contextlib.suppress(OSError):
            prefixes_to_try.append(prefix.resolve())
        for cand in candidates:
            for pref in prefixes_to_try:
                try:
                    rel = (
                        cand.absolute().relative_to(pref.absolute())
                        if cand == candidates[0]
                        else cand.relative_to(pref)
                    )
                except ValueError:
                    continue
                if prefix == repo:
                    return rel.as_posix()
                return f"{prefix.name}/{rel.as_posix()}"
    return f"{candidate.parent.name}/{candidate.name}" if candidate.parent.name else candidate.name


def build_paths_text(roots: list[str]) -> str:
    seen: list[str] = []
    for root in roots:
        if root and root not in seen:
            seen.append(root)
    lines = ["[paths]", "source ="]
    lines.extend(f"    {root}" for root in seen)
    return "\n".join(lines) + "\n"


def prepare_parent_pid_marker(token_dir: Path) -> tuple[Path, Path]:
    marker_dir = token_dir / "parent-marker"
    marker_dir.mkdir()
    marker_file = token_dir / "parent.pid"
    (marker_dir / "sitecustomize.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "marker = os.environ.pop('PYTEST_CUKE_COVERAGE_PARENT_PID_FILE', None)\n"
        "if marker:\n"
        "    try:\n"
        "        Path(marker).write_text(str(os.getpid()), encoding='utf-8')\n"
        "    except OSError:\n"
        "        pass\n",
        encoding="utf-8",
    )
    return marker_dir, marker_file


def stage_combine_inputs(token_dir: Path, fragments: list[Path]) -> Path:
    stage_dir = token_dir / "combine-input"
    stage_dir.mkdir()
    for path in fragments:
        target = stage_dir / path.name
        try:
            os.link(path, target)
        except OSError:
            shutil.copy2(path, target)
    return stage_dir


def write_per_run_coveragerc(path: Path, *, data_file: Path, roots: list[str], fail_under: int = 85) -> None:
    text = (
        "[run]\n"
        "branch = true\n"
        "source = pytest_cuke\n"
        "patch = subprocess\n"
        "parallel = true\n"
        f"data_file = {data_file}\n"
        "\n"
        f"{build_paths_text(roots)}"
        "\n"
        "[report]\n"
        f"fail_under = {fail_under}\n"
        "precision = 2\n"
    )
    path.write_text(text, encoding="utf-8")


def find_parent_root() -> str | None:
    try:
        spec = importlib.util.find_spec("pytest_cuke")
    except (ImportError, AttributeError, ValueError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    locations = list(spec.submodule_search_locations)
    if not locations:
        return None
    try:
        return str(Path(locations[0]).resolve())
    except OSError:
        return locations[0]


def venv_root_for_interpreter(interpreter: str) -> Path | None:
    path = Path(interpreter)
    # bin/python or Scripts/python.exe -> venv root is two levels up.
    if len(path.parents) >= 2:
        return path.parents[1]
    return None


PROBE_SCRIPT = (
    "import importlib.metadata as m, importlib.util as u, json, pathlib\n"
    "spec = u.find_spec('pytest_cuke')\n"
    "locs = list(spec.submodule_search_locations) if spec and spec.submodule_search_locations else []\n"
    "origin = str(spec.origin) if spec and spec.origin else None\n"
    "try:\n"
    "    version = m.version('pytest-cuke')\n"
    "except Exception:\n"
    "    version = None\n"
    "print(json.dumps({'roots': locs, 'file': origin, 'version': version}))\n"
)


def probe_interpreter(interpreter: str, repo: Path) -> ProbeResult:
    result = ProbeResult(interpreter=interpreter)
    try:
        completed = subprocess.run(  # noqa: S603
            [interpreter, "-c", PROBE_SCRIPT],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        result.error = f"probe failed: {error}"
        return result
    if completed.returncode != 0:
        result.error = f"probe exit {completed.returncode}: {completed.stderr.strip()[:300]}"
        return result
    try:
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        result.error = "probe output invalid"
        return result
    roots = payload.get("roots") if isinstance(payload, dict) else None
    if isinstance(roots, list) and roots:
        try:
            result.root = str(Path(str(roots[0])).resolve())
        except OSError:
            result.root = str(roots[0])
    file_value = payload.get("file") if isinstance(payload, dict) else None
    result.file = str(file_value) if file_value else None
    version_value = payload.get("version") if isinstance(payload, dict) else None
    result.version = str(version_value) if version_value else None
    return result


# --- Witness validation -----------------------------------------------------


def validate_witnesses(
    witnesses_dir: Path, token: str, manifest: PromisedChildrenManifest | None
) -> tuple[list[ChildWitness], list[ChildWitness], list[dict[str, Any]]]:
    valid: list[ChildWitness] = []
    invalid: list[ChildWitness] = []
    diagnostics: list[dict[str, Any]] = []
    declared = {child.id: child for child in manifest.children} if manifest else {}
    if not witnesses_dir.is_dir():
        return valid, invalid, diagnostics
    seen_slot_instance: set[tuple[str, str]] = set()
    seen_pids: dict[int, str] = {}
    for entry in sorted(witnesses_dir.glob("*.json"), key=lambda p: p.name):
        witness = ChildWitness(filename=entry.name)
        try:
            payload = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            diagnostics.append(
                diagnostic("witness_invalid", "error", f"witness {entry.name} invalid: {error}", entry.name)
            )
            invalid.append(witness)
            continue
        if not isinstance(payload, dict):
            diagnostics.append(
                diagnostic("witness_invalid", "error", f"witness {entry.name} must be an object", entry.name)
            )
            invalid.append(witness)
            continue
        slot = payload.get("slot")
        instance = payload.get("instance")
        pid = payload.get("pid")
        witness.slot = slot if isinstance(slot, str) else None
        witness.instance = (
            str(instance) if isinstance(instance, (str, int)) and not isinstance(instance, bool) else None
        )
        witness.pid = pid if isinstance(pid, int) and not isinstance(pid, bool) else None
        kind = payload.get("kind")
        witness.kind = kind if isinstance(kind, str) else None
        command = payload.get("command")
        witness.command = [str(part) for part in command] if isinstance(command, list) else []
        interpreter = payload.get("interpreter")
        witness.interpreter = interpreter if isinstance(interpreter, str) else None
        started = payload.get("started_at")
        witness.started_at = started if isinstance(started, str) else None
        exit_code = payload.get("exit_code")
        witness.exit_code = exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None
        wtoken = payload.get("token")
        witness.token = wtoken if isinstance(wtoken, str) else None
        subject = f"{witness.slot}:{witness.instance}" if witness.slot and witness.instance else entry.name
        problems: list[str] = []
        if payload.get("schema_version") != 1:
            problems.append("schema_version must be 1")
        if witness.slot is None:
            problems.append("slot missing")
        if witness.instance is None or not witness.instance:
            problems.append("instance missing")
        if witness.pid is None:
            problems.append("pid missing")
        if not isinstance(command, list) or not all(isinstance(part, str) for part in command):
            problems.append("command must be string list")
        if witness.interpreter is None:
            problems.append("interpreter missing")
        if witness.started_at is None:
            problems.append("started_at missing")
        if exit_code is not None and not (isinstance(exit_code, int) and not isinstance(exit_code, bool)):
            problems.append("exit_code must be int or null")
        if wtoken != token:
            diagnostics.append(
                diagnostic(
                    "witness_foreign_token", "error", f"witness {entry.name} token does not match run token", subject
                )
            )
            if witness.slot and witness.instance and witness.pid is not None:
                seen_slot_instance.add((witness.slot, witness.instance))
                seen_pids.setdefault(witness.pid, subject)
            invalid.append(witness)
            continue
        if witness.slot is not None and witness.slot not in declared:
            diagnostics.append(
                diagnostic(
                    "witness_undeclared_slot", "error", f"witness slot {witness.slot!r} is not declared", subject
                )
            )
            invalid.append(witness)
            continue
        if problems:
            diagnostics.append(
                diagnostic("witness_invalid", "error", f"witness {entry.name}: {'; '.join(problems)}", subject)
            )
            invalid.append(witness)
            continue
        assert witness.slot is not None and witness.instance is not None and witness.pid is not None
        key = (witness.slot, witness.instance)
        if key in seen_slot_instance:
            diagnostics.append(
                diagnostic("witness_duplicate_instance", "error", f"duplicate witness instance {subject}", subject)
            )
            invalid.append(witness)
            continue
        if witness.pid in seen_pids:
            diagnostics.append(
                diagnostic("witness_duplicate_pid", "error", f"duplicate witness pid {witness.pid}", subject)
            )
            invalid.append(witness)
            continue
        seen_slot_instance.add(key)
        seen_pids[witness.pid] = subject
        witness.valid = True
        valid.append(witness)
    return valid, invalid, diagnostics


def build_promised_children(
    manifest: PromisedChildrenManifest | None,
    valid: list[ChildWitness],
    invalid: list[ChildWitness],
    fragments_by_pid: dict[int, Path],
    repo: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, bool]]:
    diagnostics: list[dict[str, Any]] = []
    flags = {"missing_fragment": False, "not_launched": False, "invalid": False, "measured_any": False}
    if manifest is None:
        return [], diagnostics, flags
    roles: list[dict[str, Any]] = []
    for child in manifest.children:
        slot_valid = [w for w in valid if w.slot == child.id]
        slot_invalid = [w for w in invalid if w.slot == child.id]
        instances: list[dict[str, Any]] = []
        all_measured = True
        any_missing = False
        for witness in slot_valid:
            fragment = fragments_by_pid.get(witness.pid) if witness.pid is not None else None
            status = "measured" if fragment is not None else "missing_fragment"
            if fragment is None:
                any_missing = True
                all_measured = False
                diagnostics.append(
                    diagnostic(
                        "child_fragment_missing",
                        "error",
                        f"promised child {child.id} instance {witness.instance} launched but wrote no fragment",
                        f"{child.id}:{witness.instance}",
                    )
                )
            else:
                flags["measured_any"] = True
            instances.append(
                {
                    "instance": witness.instance,
                    "pid": witness.pid,
                    "witness": witness.filename,
                    "fragment": fragment.name if fragment else None,
                    "interpreter": public_path(
                        witness.interpreter, repo, venv_root_for_interpreter(witness.interpreter or "")
                    ),
                    "command": witness.command,
                    "exit_code": witness.exit_code,
                    "status": status,
                }
            )
        for witness in slot_invalid:
            fragment = fragments_by_pid.get(witness.pid) if witness.pid is not None else None
            instances.append(
                {
                    "instance": witness.instance or witness.filename,
                    "pid": witness.pid,
                    "witness": witness.filename,
                    "fragment": fragment.name if fragment else None,
                    "interpreter": public_path(
                        witness.interpreter, repo, venv_root_for_interpreter(witness.interpreter or "")
                    ),
                    "command": witness.command,
                    "exit_code": witness.exit_code,
                    "status": "invalid",
                }
            )
        instances.sort(key=lambda item: str(item.get("instance")))
        observed = len(slot_valid)
        if slot_invalid:
            role_status = "invalid"
            flags["invalid"] = True
        elif observed < child.expected:
            role_status = "not_launched"
            flags["not_launched"] = True
            diagnostics.append(
                diagnostic(
                    "child_not_launched",
                    "error",
                    f"promised child {child.id} observed {observed} of {child.expected} launches",
                )
            )
        elif any_missing:
            role_status = "missing_fragment"
        elif observed >= child.expected and all_measured:
            role_status = "measured"
        else:
            role_status = "missing_fragment"
        if any_missing:
            flags["missing_fragment"] = True
        roles.append(
            {
                "id": child.id,
                "kind": child.kind,
                "expected": child.expected,
                "observed": observed,
                "status": role_status,
                "instances": instances,
            }
        )
    return roles, diagnostics, flags


# --- Installed consumer identity -------------------------------------------


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_hash_matches(record_hash: str, data: bytes) -> bool:
    if not record_hash.startswith("sha256="):
        return False
    expected = record_hash.removeprefix("sha256=")
    while len(expected) % 4:
        expected += "="
    try:
        decoded = base64.urlsafe_b64decode(expected.encode()).hex()
    except Exception:
        return False
    return decoded == hashlib.sha256(data).hexdigest()


def verify_record(root: Path, version: str) -> tuple[bool, str | None]:
    error: str | None = None
    dist_infos = sorted(root.parent.glob("pytest_cuke-*.dist-info"))
    dist_info = dist_infos[0] if len(dist_infos) == 1 else None
    if dist_info is None:
        error = f"expected one pytest_cuke dist-info beside package root, found {len(dist_infos)}"
    elif version not in dist_info.name:
        error = f"dist-info {dist_info.name!r} does not contain version {version!r}"
    metadata = dist_info / "METADATA" if dist_info is not None else Path()
    record = dist_info / "RECORD" if dist_info is not None else Path()
    if error is None and (not metadata.is_file() or not record.is_file()):
        error = "dist-info METADATA or RECORD missing"
    entries: dict[str, str] = {}
    if error is None:
        metadata_text = metadata.read_text(encoding="utf-8", errors="replace")
        version_lines = [line for line in metadata_text.splitlines() if line.lower().startswith("version:")]
        if not version_lines or version_lines[0].split(":", 1)[1].strip() != version:
            error = "METADATA version does not match artifact version"
    if error is None:
        with record.open(encoding="utf-8", newline="") as handle:
            for row in csv.reader(handle):
                if len(row) >= 2:
                    entries[row[0]] = row[1]
        for installed in sorted(root.rglob("*")):
            # Runtime bytecode caches are generated on import, not installed files.
            if not installed.is_file() or "__pycache__" in installed.parts or installed.suffix in (".pyc", ".pyo"):
                continue
            rel = installed.relative_to(root.parent).as_posix()
            record_hash = entries.get(rel)
            if record_hash is None:
                error = f"installed file {rel} missing from RECORD"
                break
            # Blank hash is legitimate only for the .dist-info/RECORD entry itself.
            is_record_entry = PurePosixPath(rel).name == "RECORD" and PurePosixPath(rel).parent.name.endswith(
                ".dist-info"
            )
            if not record_hash:
                if not is_record_entry:
                    error = f"installed file {rel} has blank RECORD hash"
                    break
                continue
            if not _record_hash_matches(record_hash, installed.read_bytes()):
                error = f"installed file {rel} hash does not match RECORD"
                break
    return error is None, error


def check_installed_consumers(
    *,
    manifest: PromisedChildrenManifest | None,
    specs: dict[str, ArtifactSpec],
    artifact_payload: dict[str, Any] | None,
    valid_witnesses: list[ChildWitness],
    probes: dict[tuple[str, str], ProbeResult],
    expected_revision: str,
    observed_revision: str | None,
    repo: Path,
    artifact_manifest_path: Path | None,
    token_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    diagnostics: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    failed = False
    manifest_revision = artifact_payload.get("revision") if isinstance(artifact_payload, dict) else None
    for slot, spec in specs.items():
        entry: dict[str, Any] = {
            "slot": slot,
            "kind": spec.kind,
            "filename": spec.filename,
            "sha256": spec.sha256,
            "version": spec.version,
            "revision": observed_revision or expected_revision,
            "installed_path": None,
            "record_verified": False,
        }
        entries.append(entry)
        if manifest_revision != expected_revision or manifest_revision != observed_revision:
            diagnostics.append(
                diagnostic(
                    "artifact_revision_mismatch",
                    "error",
                    f"artifact manifest revision {manifest_revision!r} does not match run revision",
                )
            )
            failed = True
        candidates = [
            (artifact_manifest_path.parent / spec.filename) if artifact_manifest_path else Path(spec.filename),
            repo / spec.filename,
            repo / "dist" / spec.filename,
            token_dir / spec.filename,
        ]
        wheel_path = next((c for c in candidates if c.is_file()), None)
        if wheel_path is None:
            diagnostics.append(
                diagnostic("artifact_file_missing", "error", f"artifact file {spec.filename} not found", slot)
            )
            failed = True
        elif sha256_file(wheel_path) != spec.sha256:
            diagnostics.append(
                diagnostic("artifact_hash_mismatch", "error", f"artifact {spec.filename} sha256 mismatch", slot)
            )
            failed = True
        slot_witnesses = [w for w in valid_witnesses if w.slot == slot]
        for witness in slot_witnesses:
            if witness.interpreter is None or witness.instance is None:
                continue
            probe = probes.get((slot, witness.instance))
            subject = f"{slot}:{witness.instance}"
            if probe is None or probe.error or probe.root is None:
                diagnostics.append(
                    diagnostic(
                        "installed_probe_failed",
                        "error",
                        f"installed consumer probe failed for {subject}: {probe.error if probe else 'no probe'}",
                        subject,
                    )
                )
                failed = True
                continue
            root = Path(probe.root)
            entry["installed_path"] = public_path(str(root), repo, venv_root_for_interpreter(witness.interpreter))
            if probe.version != spec.version:
                diagnostics.append(
                    diagnostic(
                        "installed_version_mismatch",
                        "error",
                        f"installed version {probe.version!r} != artifact version {spec.version!r}",
                        subject,
                    )
                )
                failed = True
            venv_root = venv_root_for_interpreter(witness.interpreter)
            file_ok = False
            if probe.file and venv_root is not None:
                try:
                    Path(probe.file).resolve().relative_to(venv_root.resolve())
                    file_ok = True
                except (OSError, ValueError):
                    file_ok = False
            repo_src = (repo / "src" / "pytest_cuke").resolve()
            if file_ok and probe.file:
                try:
                    resolved_file = Path(probe.file).resolve()
                    # Provisioned install must not be the checkout copy.
                    # Only a mismatch when the venv root is outside the repo src tree;
                    # a venv inside the repo still resolves under its own root above.
                    if (
                        (resolved_file == repo_src or repo_src in resolved_file.parents)
                        and venv_root is not None
                        and not str(resolved_file).startswith(str(venv_root.resolve()))
                    ):
                        file_ok = False
                except OSError:
                    file_ok = False
            if not file_ok:
                diagnostics.append(
                    diagnostic(
                        "installed_path_mismatch",
                        "error",
                        f"pytest_cuke file {probe.file!r} is not inside provisioned environment",
                        subject,
                    )
                )
                failed = True
            record_ok, record_error = (
                verify_record(root, spec.version) if root.is_dir() else (False, "package root missing")
            )
            entry["record_verified"] = bool(record_ok)
            if not record_ok:
                diagnostics.append(
                    diagnostic("record_mismatch", "error", f"RECORD verification failed: {record_error}", subject)
                )
                failed = True
    if manifest is not None:
        declared = {child.id for child in manifest.children}
        for slot in specs:
            if slot not in declared:
                diagnostics.append(
                    diagnostic(
                        "artifact_manifest_invalid", "error", f"artifact slot {slot!r} is not a promised child", slot
                    )
                )
                failed = True
        for child in manifest.children:
            if child.kind == "provisioned" and child.id not in specs:
                diagnostics.append(
                    diagnostic(
                        "artifact_manifest_invalid",
                        "error",
                        f"artifact manifest missing spec for provisioned slot {child.id!r}",
                        child.id,
                    )
                )
                failed = True
    return entries, diagnostics, failed


# --- Receipt ----------------------------------------------------------------


def new_receipt(
    *,
    token: str,
    profile: str,
    expected_revision: str,
    observed_revision: str | None,
    revision_match: bool,
    started_at: str,
    command: list[str],
    floor: int = 85,
) -> dict[str, Any]:
    try:
        product_version = importlib.metadata.version(PRODUCT_NAME)
    except importlib.metadata.PackageNotFoundError:
        product_version = "0.0.0"
    return {
        "schema_version": 1,
        "generated_at": started_at,
        "capability": {"name": CAPABILITY_NAME, "version": CAPABILITY_VERSION},
        "product": {"name": PRODUCT_NAME, "display_name": PRODUCT_DISPLAY_NAME, "version": product_version},
        "run": {
            "token": token,
            "profile": profile,
            "revision": {"expected": expected_revision, "observed": observed_revision, "match": revision_match},
            "phase": "preflight",
            "started_at": started_at,
            "finished_at": started_at,
            "command": command,
            "environment": {
                "implementation": platform.python_implementation(),
                "version": platform.python_version(),
                "platform": sys.platform,
                "architecture": platform.machine(),
            },
            "test": {"exit_code": None, "outcome": "not_run"},
        },
        "fragments": {"directory": "", "expected": [{"role": "parent"}], "observed": [], "excluded": []},
        "combined": {
            "path": "",
            "data_file": None,
            "json": None,
            "xml": None,
            "floor": floor,
            "source_scope": ["src/pytest_cuke"],
            "statements": {"covered": 0, "total": 0, "percent": 0.0},
            "branches": {"covered": 0, "total": 0, "percent": 0.0},
        },
        "promised_children": [],
        "attribution": {"canonical_root": "src/pytest_cuke", "roots": [], "rules": []},
        "installed_consumers": [],
        "diagnostics": [],
        "outcome": "run_incomplete",
        "exit_code": 2,
    }


def write_receipt(path: Path, receipt: dict[str, Any]) -> bool:
    receipt["generated_at"] = now_iso()
    receipt["run"]["finished_at"] = receipt["generated_at"]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.tmp")
        temp.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temp.replace(path)
        return True
    except OSError as error:
        print(f"coverage-gate: cannot write receipt {path}: {error}", file=sys.stderr)
        return False


def check_source_scope(files: dict[str, Any], canonical: str, repo: Path) -> list[str]:
    violations: list[str] = []
    for name in sorted(files):
        if not is_under_canonical(name, canonical, repo):
            violations.append(name)
    return violations


def totals_from_coverage_json(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], float]:
    totals = payload.get("totals") if isinstance(payload.get("totals"), dict) else {}

    def _pct(key: str) -> float:
        value = totals.get(key)
        return float(value) if isinstance(value, (int, float)) else 0.0

    statements = {
        "covered": int(totals.get("covered_lines") or 0),
        "total": int(totals.get("num_statements") or 0),
        "percent": _pct("percent_statements_covered"),
    }
    branches = {
        "covered": int(totals.get("covered_branches") or 0),
        "total": int(totals.get("num_branches") or 0),
        "percent": _pct("percent_branches_covered"),
    }
    return statements, branches, _pct("percent_covered")


# --- Describe / prepare-artifact -------------------------------------------


def describe_payload() -> dict[str, Any]:
    return {
        "capability": {"name": CAPABILITY_NAME, "version": CAPABILITY_VERSION},
        "contract_schema": CONTRACT_SCHEMA,
        "receipt_schema": RECEIPT_SCHEMA_PATH,
        "describe_schema": DESCRIBE_SCHEMA_PATH,
        "product": {"name": PRODUCT_NAME, "display_name": PRODUCT_DISPLAY_NAME},
        "command_template": [
            "python3",
            "scripts/coverage_gate.py",
            "run",
            "--profile",
            "<tox-env>",
            "--revision",
            "HEAD",
            "--work-dir",
            ".coverage-runs",
            "--",
            "<test command...>",
        ],
        "outcomes": list(OUTCOMES),
        "exit_codes": dict(EXIT_CODES),
        "gated_profiles": list(GATED_PROFILES),
        "proof_profiles": list(PROOF_PROFILES),
        "utility": {"name": CAPABILITY_NAME, "command": ["python3", "scripts/coverage_gate.py", "describe"]},
    }


def prepare_artifact(args: argparse.Namespace) -> int:
    repo = repo_root()
    output = Path(args.output)
    if not output.is_absolute():
        output = repo / output
    output.parent.mkdir(parents=True, exist_ok=True)
    expected, observed, _resolved, _match = resolve_revision(repo, args.revision)
    revision = observed or expected
    env = os.environ.copy()
    env["PYTEST_CUKE_BUILD_GO"] = "off"
    uv = shutil.which("uv")
    if uv:
        command = [uv, "build", "--wheel", "--out-dir", str(output.parent), str(repo)]
    else:
        command = [sys.executable, "-m", "build", "--wheel", "--outdir", str(output.parent), str(repo)]
    result = subprocess.run(command, cwd=str(repo), env=env, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        print(f"coverage-gate: artifact build failed: {result.stderr.strip()[:500]}", file=sys.stderr)
        return 2
    wheels = sorted(output.parent.glob("pytest_cuke-*.whl"), key=lambda p: p.stat().st_mtime)
    if not wheels:
        print("coverage-gate: no wheel built", file=sys.stderr)
        return 2
    wheel = wheels[-1]
    match = re.match(r"pytest_cuke-(.+)-py3-none-any\.whl$", wheel.name) or re.match(
        r"pytest_cuke-(.+)-[^-]+-[^-]+-[^-]+\.whl$", wheel.name
    )
    version = match.group(1) if match else "0.0.0"
    payload = {
        "schema_version": 1,
        "revision": revision,
        "artifacts": {
            args.slot: {
                "kind": "wheel",
                "filename": wheel.name,
                "sha256": sha256_file(wheel),
                "version": version,
            }
        },
    }
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


# --- Run --------------------------------------------------------------------


def _run_coverage(
    repo: Path, cfg: Path, combined_base: Path, extra_args: list[str], *, cwd: Path
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["COVERAGE_FILE"] = str(combined_base)
    for name in ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG"):
        env.pop(name, None)
    command = [sys.executable, "-m", "coverage", *extra_args]
    return subprocess.run(command, cwd=str(cwd), env=env, capture_output=True, text=True, check=False, timeout=3600)  # noqa: S603


def _parent_probe_total(
    repo: Path, cfg: Path, combined_base: Path, parent_fragment: Path, token_dir: Path
) -> int | None:
    result: int | None = None
    probe_dir = token_dir / "parent-probe"
    try:
        probe_dir.mkdir(parents=True, exist_ok=True)
        copied = probe_dir / parent_fragment.name
        shutil.copy2(parent_fragment, copied)
        env = os.environ.copy()
        env["COVERAGE_FILE"] = str(probe_dir / ".coverage")
        combine = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "coverage", "combine", "--rcfile", str(cfg), str(copied)],
            cwd=str(probe_dir),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
        )
        output = probe_dir / "parent.json"
        report = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "coverage", "json", "--rcfile", str(cfg), "-o", str(output)],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
        )
        if combine.returncode == 0 and output.is_file() and report.returncode in (0, 2):
            payload = json.loads(output.read_text(encoding="utf-8"))
            totals = payload.get("totals") if isinstance(payload, dict) else {}
            result = int(totals.get("num_statements") or 0) if isinstance(totals, dict) else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        result = None
    return result


def _cmd_run_impl(args: argparse.Namespace) -> int:  # noqa: PLR0911
    repo = repo_root()
    started_at = now_iso()
    profile = args.profile or ""
    expected, observed, _resolved, revision_match = resolve_revision(repo, args.revision or "HEAD")
    rev_source = observed or expected
    rev12 = re.sub(r"[^0-9a-fA-F]", "", rev_source)[:12].lower() or "000000000000"
    slug = slugify_profile(profile) or "profile"
    token = mint_token(rev_source, profile or "profile")
    command = list(args.command or [])
    if command and command[0] == "--":
        command = command[1:]
    work_dir_arg = Path(args.work_dir or ".coverage-runs")
    work_dir = work_dir_arg if work_dir_arg.is_absolute() else repo / work_dir_arg
    token_dir = work_dir / token
    fragments_dir = token_dir / "fragments"
    combined_dir = token_dir / "combined"
    witnesses_dir = token_dir / "witnesses"
    receipt_path = token_dir / "receipt.json"
    token_existed = token_dir.exists()
    receipt = new_receipt(
        token=token,
        profile=profile,
        expected_revision=expected,
        observed_revision=observed,
        revision_match=revision_match,
        started_at=started_at,
        command=command,
    )
    # fragments directory is work-dir relative in the receipt.
    try:
        fragments_label = fragments_dir.relative_to(repo).as_posix()
    except ValueError:
        fragments_label = f"{work_dir.name}/{token}/fragments"
    receipt["fragments"]["directory"] = fragments_label
    receipt["combined"]["path"] = (
        combined_dir.relative_to(repo).as_posix()
        if _is_relative_to(combined_dir, repo)
        else f"{work_dir.name}/{token}/combined"
    )
    diagnostics: list[dict[str, Any]] = receipt["diagnostics"]
    _ACTIVE_RUN["receipt_path"] = receipt_path
    _ACTIVE_RUN["receipt"] = receipt

    try:
        for directory in (fragments_dir, combined_dir, witnesses_dir):
            directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"coverage-gate: cannot create token directory {token_dir}: {error}", file=sys.stderr)
        return 2

    has_preflight_error = False

    def preflight(message: str) -> None:
        nonlocal has_preflight_error
        has_preflight_error = True
        diagnostics.append(diagnostic("preflight_failed", "error", message))

    # 1. .coveragerc
    coveragerc_path = repo / ".coveragerc"
    parser = read_coveragerc(coveragerc_path)
    values: dict[str, str] = {}
    floor = 85
    if parser is None:
        preflight(".coveragerc is not readable")
    else:
        values = coveragerc_values(parser)
        checks = {
            "run.branch": values.get("run.branch", "").casefold() == "true",
            "run.source": values.get("run.source") == "pytest_cuke",
            "run.parallel": values.get("run.parallel", "").casefold() == "true",
            "run.patch": values.get("run.patch", "").casefold() == "subprocess",
        }
        for label, ok in checks.items():
            if not ok:
                preflight(f".coveragerc {label} check failed")
        try:
            floor_value = int(float(values.get("report.fail_under", "")))
        except ValueError:
            floor_value = -1
        if floor_value != 85:
            preflight(".coveragerc report.fail_under must be 85")
        else:
            floor = floor_value
            receipt["combined"]["floor"] = floor
        paths_text = ""
        if parser.has_section("paths"):
            paths_text = parser.get("paths", "source", fallback="").strip()
        if not paths_text:
            preflight("[paths] must be non-empty for the profile")

    # 2. coverage version
    coverage_version: str | None = None
    try:
        coverage_version = importlib.metadata.version("coverage")
    except importlib.metadata.PackageNotFoundError:
        coverage_version = None
    if importlib.util.find_spec("coverage") is None or not coverage_version_ok(coverage_version):
        preflight(f"coverage version {coverage_version!r} does not satisfy >=7.17,<8")

    # 3. revision + clean tree
    if not revision_match:
        preflight(f"--revision {args.revision or 'HEAD'!r} does not match git rev-parse HEAD {observed!r}")
    if not tracked_tree_clean(repo):
        preflight("tracked working tree is not clean")

    # 4. profile
    if not profile or profile not in GATED_PROFILES:
        preflight(f"profile {profile!r} is not a gated profile")

    # 5. promised children manifest
    manifest: PromisedChildrenManifest | None = None
    proof_profile = profile in PROOF_PROFILES
    if args.promised_children:
        manifest_path = Path(args.promised_children)
        if not manifest_path.is_absolute():
            manifest_path = repo / manifest_path
        if not manifest_path.is_file():
            has_preflight_error = True
            diagnostics.append(
                diagnostic(
                    "manifest_invalid", "error", f"promised-children manifest not found: {args.promised_children}"
                )
            )
        else:
            manifest, manifest_diags = load_promised_manifest(manifest_path, profile)
            diagnostics.extend(manifest_diags)
            if manifest_diags:
                has_preflight_error = True
    elif proof_profile:
        has_preflight_error = True
        diagnostics.append(
            diagnostic(
                "manifest_invalid", "error", f"profile {profile} promises children and requires --promised-children"
            )
        )

    if manifest is not None:
        receipt["fragments"]["expected"] = [{"role": "parent"}] + [
            {"role": "promised_child", "slot": child.id, "expected": child.expected} for child in manifest.children
        ]

    # 9. artifact manifest presence/shape when a provisioned slot is declared.
    artifact_specs: dict[str, ArtifactSpec] = {}
    artifact_payload: dict[str, Any] | None = None
    artifact_path: Path | None = None
    declares_provisioned = bool(manifest and any(child.kind == "provisioned" for child in manifest.children))
    if args.artifact_manifest:
        artifact_path = Path(args.artifact_manifest)
        if not artifact_path.is_absolute():
            artifact_path = repo / artifact_path
        if not artifact_path.is_file():
            has_preflight_error = True
            diagnostics.append(
                diagnostic(
                    "artifact_manifest_invalid", "error", f"artifact manifest not found: {args.artifact_manifest}"
                )
            )
        else:
            artifact_specs, artifact_diags, artifact_payload = load_artifact_manifest(artifact_path)
            diagnostics.extend(artifact_diags)
            if artifact_diags:
                has_preflight_error = True
    if (declares_provisioned or proof_profile) and not args.artifact_manifest:
        has_preflight_error = True
        diagnostics.append(
            diagnostic(
                "artifact_manifest_invalid",
                "error",
                "profile declares a provisioned slot and requires --artifact-manifest",
            )
        )
    if manifest is not None and args.artifact_manifest:
        for child in manifest.children:
            if child.kind == "provisioned" and child.id not in artifact_specs:
                has_preflight_error = True
                diagnostics.append(
                    diagnostic(
                        "artifact_manifest_invalid",
                        "error",
                        f"artifact manifest missing spec for provisioned slot {child.id!r}",
                        child.id,
                    )
                )

    # 6/7. token directory + command
    if token_existed:
        preflight("token directory already exists; gate never reuses a token directory")
    if not command:
        preflight("a test command is required after --")

    if has_preflight_error:
        receipt["outcome"] = "run_incomplete"
        receipt["exit_code"] = 2
        receipt["run"]["phase"] = "preflight"
        receipt["promised_children"] = [
            {
                "id": child.id,
                "kind": child.kind,
                "expected": child.expected,
                "observed": 0,
                "status": "not_launched",
                "instances": [],
            }
            for child in (manifest.children if manifest else ())
        ]
        if not write_receipt(receipt_path, receipt):
            return 2
        print(f"coverage-gate: outcome=run_incomplete phase=preflight token={token}")
        return 2

    receipt["run"]["phase"] = "run"
    canonical_root_abs = (repo / "src" / "pytest_cuke").resolve()
    cfg_path = token_dir / "coveragerc.ini"
    fragments_base = fragments_dir / f".coverage.{token}"
    combined_base = combined_dir / f".coverage.{token}"
    parent_root = find_parent_root()
    initial_roots = [str(canonical_root_abs)] + ([parent_root] if parent_root else [])
    write_per_run_coveragerc(cfg_path, data_file=fragments_base, roots=initial_roots, fail_under=floor)

    env = os.environ.copy()
    env["COVERAGE_FILE"] = str(fragments_base)
    env["COVERAGE_PROCESS_START"] = str(cfg_path)
    # patch=subprocess publishes serialized COVERAGE_PROCESS_CONFIG to children;
    # setting it to a path here would be misread as serialized config data.
    env.pop("COVERAGE_PROCESS_CONFIG", None)
    env[WITNESS_ENV] = str(witnesses_dir)
    env[TOKEN_ENV] = token
    if artifact_path is not None:
        env[ARTIFACT_MANIFEST_ENV] = str(artifact_path)
        env[INSTALLED_PROOF_ENV] = "1"
    parent_marker_dir: Path | None = None
    parent_marker_file: Path | None = None
    if os.name == "nt":
        parent_marker_dir, parent_marker_file = prepare_parent_pid_marker(token_dir)
        existing_pythonpath = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(parent_marker_dir) + (
            os.pathsep + existing_pythonpath if existing_pythonpath else ""
        )
        env[PARENT_PID_ENV] = str(parent_marker_file)

    receipt["run"]["phase"] = "run"
    try:
        process = subprocess.Popen(command, cwd=str(repo), env=env)  # noqa: S603
    except OSError as error:
        if parent_marker_dir is not None:
            shutil.rmtree(parent_marker_dir, ignore_errors=True)
        if parent_marker_file is not None:
            parent_marker_file.unlink(missing_ok=True)
        diagnostics.append(diagnostic("preflight_failed", "error", f"cannot launch test command: {error}"))
        receipt["outcome"] = "run_incomplete"
        receipt["exit_code"] = 2
        if not write_receipt(receipt_path, receipt):
            return 2
        return 2
    parent_pid = process.pid
    test_exit = process.wait()
    if parent_marker_file is not None:
        with contextlib.suppress(OSError, ValueError):
            parent_pid = int(parent_marker_file.read_text(encoding="utf-8").strip())
        parent_marker_file.unlink(missing_ok=True)
        if parent_marker_dir is not None:
            shutil.rmtree(parent_marker_dir, ignore_errors=True)
    receipt["run"]["test"] = {"exit_code": test_exit, "outcome": "passed" if test_exit == 0 else "failed"}

    eligible, excluded = classify_fragments(fragments_dir, token, rev12, slug)
    observed_names = sorted(path.name for path in eligible)
    receipt["fragments"]["observed"] = observed_names
    receipt["fragments"]["excluded"] = excluded
    fragments_by_pid: dict[int, Path] = {}
    for path in eligible:
        pid = fragment_pid(path.name)
        if pid is not None and pid not in fragments_by_pid:
            fragments_by_pid[pid] = path

    valid_witnesses, invalid_witnesses, witness_diags = validate_witnesses(witnesses_dir, token, manifest)
    diagnostics.extend(witness_diags)
    has_witness_error = bool(witness_diags)

    attributed_pids = {parent_pid} | {w.pid for w in valid_witnesses + invalid_witnesses if w.pid is not None}
    unreadable = unreadable_fragments(eligible)
    corrupt_fragments = [path for path in unreadable if fragment_pid(path.name) in attributed_pids]
    for path in unreadable:
        if path in corrupt_fragments:
            diagnostics.append(
                diagnostic("combine_failed", "error", f"coverage fragment unreadable: {path.name}", path.name)
            )
        pid = fragment_pid(path.name)
        if pid is not None and fragments_by_pid.get(pid) == path:
            del fragments_by_pid[pid]
    parent_fragment = fragments_by_pid.get(parent_pid)

    promised_roles, promised_diags, promised_flags = build_promised_children(
        manifest, valid_witnesses, invalid_witnesses, fragments_by_pid, repo
    )
    diagnostics.extend(promised_diags)
    receipt["promised_children"] = promised_roles

    # Probe provisioned/inherited roots before combine so [paths] can alias them.
    probes: dict[tuple[str, str], ProbeResult] = {}
    provisioned_roots: list[str] = []
    for witness in valid_witnesses:
        if witness.interpreter is None or witness.instance is None or witness.slot is None:
            continue
        probe = probe_interpreter(witness.interpreter, repo)
        probes[(witness.slot, witness.instance)] = probe
        if probe.root and probe.root not in provisioned_roots:
            provisioned_roots.append(probe.root)
    roots_list = [str(canonical_root_abs)] + ([parent_root] if parent_root else []) + provisioned_roots
    deduped_roots: list[str] = []
    for root in roots_list:
        if root not in deduped_roots:
            deduped_roots.append(root)
    write_per_run_coveragerc(cfg_path, data_file=fragments_base, roots=deduped_roots, fail_under=floor)
    attribution_roots: list[dict[str, Any]] = [
        {"role": "canonical", "path": "src/pytest_cuke", "slot": None, "instance": None}
    ]
    if parent_root:
        attribution_roots.append(
            {"role": "parent", "path": public_path(parent_root, repo) or parent_root, "slot": None, "instance": None}
        )
    for (slot, instance), probe in sorted(probes.items()):
        if probe.root:
            witness_interp = next(
                (w.interpreter for w in valid_witnesses if w.slot == slot and w.instance == instance), None
            )
            attribution_roots.append(
                {
                    "role": "provisioned",
                    "path": public_path(probe.root, repo, venv_root_for_interpreter(witness_interp or ""))
                    or probe.root,
                    "slot": slot,
                    "instance": instance,
                }
            )
    receipt["attribution"] = {
        "canonical_root": "src/pytest_cuke",
        "roots": attribution_roots,
        "rules": [
            "Path.resolve() strings",
            "coverage PathAliases separator-insensitive",
            "coverage PathAliases case-insensitive on Windows",
            "symlinked venv roots resolved on both sides",
        ],
    }

    has_run_incomplete = (
        has_witness_error or promised_flags["not_launched"] or promised_flags["invalid"] or bool(corrupt_fragments)
    )
    if not eligible:
        diagnostics.append(diagnostic("run_no_fragments", "error", "no token fragments were produced"))
        has_run_incomplete = True
    elif parent_fragment is None:
        diagnostics.append(
            diagnostic("parent_fragment_missing", "error", f"no token fragment carries parent pid {parent_pid}")
        )
        has_run_incomplete = True

    for path in eligible:
        pid = fragment_pid(path.name)
        if pid is not None and pid not in attributed_pids:
            diagnostics.append(
                diagnostic("unattributed_fragment", "info", f"token fragment {path.name} is not attributed", path.name)
            )

    coverage_json: dict[str, Any] | None = None
    overall_percent: float | None = None
    under_floor_flag = False

    readable_fragments = [p for p in eligible if p not in unreadable]
    if readable_fragments:
        receipt["run"]["phase"] = "combine"
        combine_targets = [str(p) for p in readable_fragments]
        staging_dir: Path | None = None
        if os.name == "nt" and sum(len(target) + 3 for target in combine_targets) > 8000:
            staging_dir = stage_combine_inputs(token_dir, readable_fragments)
            combine_targets = [str(staging_dir)]
        try:
            combined_result = _run_coverage(
                repo,
                cfg_path,
                combined_base,
                ["combine", "--rcfile", str(cfg_path), "--keep", *combine_targets],
                cwd=repo,
            )
        finally:
            if staging_dir is not None:
                shutil.rmtree(staging_dir, ignore_errors=True)
        combine_output = f"{combined_result.stdout or ''}\n{combined_result.stderr or ''}"
        warned_fragments = [p for p in readable_fragments if p.name in combine_output]
        if combined_result.returncode != 0 or warned_fragments:
            detail = combined_result.stderr.strip()[:400]
            for path in warned_fragments:
                diagnostics.append(
                    diagnostic(
                        "combine_failed", "error", f"coverage combine warned on fragment: {path.name}", path.name
                    )
                )
            if combined_result.returncode != 0:
                diagnostics.append(diagnostic("combine_failed", "error", f"coverage combine failed: {detail}"))
            has_run_incomplete = True
        else:
            receipt["combined"]["data_file"] = f"combined/.coverage.{token}"
            receipt["run"]["phase"] = "report"
            json_result = _run_coverage(
                repo,
                cfg_path,
                combined_base,
                ["json", "--rcfile", str(cfg_path), "-o", str(combined_dir / "coverage.json")],
                cwd=repo,
            )
            xml_result = _run_coverage(
                repo,
                cfg_path,
                combined_base,
                ["xml", "--rcfile", str(cfg_path), "-o", str(combined_dir / "coverage.xml")],
                cwd=repo,
            )
            # coverage json/xml exit 2 when under fail_under but still write output;
            # the floor decision below uses the parsed totals, not that exit code.
            json_ok = (combined_dir / "coverage.json").is_file() and json_result.returncode in (0, 2)
            xml_ok = (combined_dir / "coverage.xml").is_file() and xml_result.returncode in (0, 2)
            if not json_ok or not xml_ok:
                detail = (json_result.stderr or xml_result.stderr).strip()[:400]
                diagnostics.append(diagnostic("report_failed", "error", f"coverage report failed: {detail}"))
                has_run_incomplete = True
            else:
                receipt["combined"]["json"] = "combined/coverage.json"
                receipt["combined"]["xml"] = "combined/coverage.xml"
                try:
                    coverage_json = json.loads((combined_dir / "coverage.json").read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as error:
                    diagnostics.append(diagnostic("report_failed", "error", f"coverage json unreadable: {error}"))
                    has_run_incomplete = True
                if isinstance(coverage_json, dict):
                    statements, branches, overall_percent = totals_from_coverage_json(coverage_json)
                    receipt["combined"]["statements"] = statements
                    receipt["combined"]["branches"] = branches
                    files = coverage_json.get("files") if isinstance(coverage_json.get("files"), dict) else {}
                    violations = check_source_scope(files, str(canonical_root_abs), repo)
                    if violations:
                        has_run_incomplete = True
                        for name in violations:
                            diagnostics.append(
                                diagnostic(
                                    "source_out_of_scope", "error", f"measured path outside source scope: {name}", name
                                )
                            )
                    if statements["total"] == 0 and not promised_flags["measured_any"]:
                        diagnostics.append(
                            diagnostic("parent_only_no_data", "error", "no product statements and no child evidence")
                        )
                        has_run_incomplete = True
                    elif promised_flags["measured_any"] and parent_fragment is not None:
                        parent_total = _parent_probe_total(repo, cfg_path, combined_base, parent_fragment, token_dir)
                        if parent_total == 0:
                            diagnostics.append(
                                diagnostic(
                                    "parent_no_product_data",
                                    "info",
                                    "parent produced no product lines; child evidence present",
                                )
                            )
                    if artifact_path is not None and artifact_payload is not None:
                        entries, identity_diags, failed = check_installed_consumers(
                            manifest=manifest,
                            specs=artifact_specs,
                            artifact_payload=artifact_payload,
                            valid_witnesses=valid_witnesses,
                            probes=probes,
                            expected_revision=expected,
                            observed_revision=observed,
                            repo=repo,
                            artifact_manifest_path=artifact_path,
                            token_dir=token_dir,
                        )
                        receipt["installed_consumers"] = entries
                        diagnostics.extend(identity_diags)
                        if failed or identity_diags:
                            has_run_incomplete = True
                    if overall_percent is not None and overall_percent < floor:
                        under_floor_flag = True
                        diagnostics.append(
                            diagnostic(
                                "under_floor",
                                "error",
                                f"combined coverage {overall_percent:.2f}% is under floor {floor}%",
                            )
                        )
                    receipt["run"]["phase"] = "gate"

    evidence_complete = bool(
        parent_fragment is not None
        and eligible
        and not promised_flags["missing_fragment"]
        and not promised_flags["not_launched"]
        and not promised_flags["invalid"]
    )
    foreign_incomplete = bool(excluded) and not evidence_complete

    if has_run_incomplete:
        outcome = "run_incomplete"
    elif test_exit != 0:
        outcome = "test_failed"
    elif foreign_incomplete:
        outcome = "foreign_or_stale_data"
    elif promised_flags["missing_fragment"]:
        outcome = "measurement_missing"
    elif under_floor_flag:
        outcome = "under_floor"
    else:
        outcome = "passed"

    for item in diagnostics:
        if item["code"] in ("fragment_foreign", "fragment_stale"):
            item["severity"] = "error" if outcome == "foreign_or_stale_data" else "warning"
    for excl in excluded:
        code = "fragment_stale" if excl["reason"] == "stale" else "fragment_foreign"
        severity = "error" if outcome == "foreign_or_stale_data" else "warning"
        diagnostics.append(
            diagnostic(code, severity, f"excluded {excl['reason']} fragment {excl['file']}", excl["file"])
        )

    # Keep combine/report phase on those failures; otherwise the gate phase is final
    # once reporting happened, or the run phase when no reporting was possible.
    if receipt["run"]["phase"] not in ("combine", "report") and (
        coverage_json is not None or receipt["run"]["phase"] == "gate"
    ):
        receipt["run"]["phase"] = "gate"
    receipt["outcome"] = outcome
    receipt["exit_code"] = EXIT_CODES[outcome]
    if not write_receipt(receipt_path, receipt):
        return 2
    print(f"coverage-gate: outcome={outcome} token={token} receipt={receipt_path}")
    return EXIT_CODES[outcome]


def cmd_run(args: argparse.Namespace) -> int:
    _ACTIVE_RUN.clear()
    try:
        return _cmd_run_impl(args)
    except Exception as error:  # unexpected run-phase failure must still leave a receipt
        receipt_path = _ACTIVE_RUN.get("receipt_path")
        receipt = _ACTIVE_RUN.get("receipt")
        if receipt_path is None or receipt is None:
            print(f"coverage-gate: unexpected failure: {type(error).__name__}: {error}", file=sys.stderr)
            return 2
        receipt["diagnostics"].append(diagnostic("run_failed", "error", f"unexpected {type(error).__name__}: {error}"))
        receipt["outcome"] = "run_incomplete"
        receipt["exit_code"] = 2
        if not write_receipt(receipt_path, receipt):
            return 2
        print(f"coverage-gate: outcome=run_incomplete token={receipt['run']['token']} receipt={receipt_path}")
        return 2


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Coverage gate for pytest-cuke")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)
    run_parser = subparsers.add_parser("run", help="run a gated coverage invocation")
    run_parser.add_argument("--profile", required=True)
    run_parser.add_argument("--revision", default="HEAD")
    run_parser.add_argument("--work-dir", default=".coverage-runs")
    run_parser.add_argument("--promised-children")
    run_parser.add_argument("--artifact-manifest")
    run_parser.add_argument("command", nargs=argparse.REMAINDER)
    subparsers.add_parser("describe", help="emit the coverage.gate capability description")
    prepare_parser = subparsers.add_parser("prepare-artifact", help="build wheel and write artifact manifest")
    prepare_parser.add_argument("--output", required=True)
    prepare_parser.add_argument("--revision", default="HEAD")
    prepare_parser.add_argument("--slot", default=PROOF_SLOT)
    args = parser.parse_args(argv)
    if args.subcommand == "describe":
        print(json.dumps(describe_payload(), indent=2, sort_keys=True))
        return 0
    if args.subcommand == "prepare-artifact":
        return prepare_artifact(args)
    return cmd_run(args)


if __name__ == "__main__":
    raise SystemExit(main())
