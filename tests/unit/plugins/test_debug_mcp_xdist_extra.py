from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("pydantic")

from pytest_cuke.debug_mcp import xdist

pytestmark = pytest.mark.unit


def _index(tmp_path: Path, session_id: str = "root-session") -> xdist.XdistDiscoveryIndex:
    directory = tmp_path / "cuke" / "debug-mcp"
    return xdist.XdistDiscoveryIndex(
        path=directory / "workers.json",
        workers_dir=directory / "workers",
        session_id=session_id,
    )


def _worker_record(
    worker_id: str,
    *,
    status: str = "waiting",
    root_session_id: str = "root-session",
    session_id: str | None = None,
) -> dict[str, object]:
    return {
        "root_session_id": root_session_id,
        "worker_id": worker_id,
        "session_id": f"session-{worker_id}" if session_id is None else session_id,
        "status": status,
        "debugger_endpoint": f"http://127.0.0.1/{worker_id}/debugger" if status != "closed" else None,
        "inspection_endpoint": f"http://127.0.0.1/{worker_id}/inspection" if status != "closed" else None,
        "active_failure": None,
        "last_release": None,
    }


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_publish_worker_rejects_record_from_another_root_session(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.initialize()
    index.register_worker("gw0")

    with pytest.raises(xdist.XdistDiscoveryError, match="belongs to a different pytest session"):
        index.publish_worker(_worker_record("gw0", root_session_id="other-session"))

    assert _read(index.path)["workers"][0]["status"] == "starting"


def test_mark_worker_down_rejects_stale_index_and_stale_cached_record(tmp_path: Path) -> None:
    current = _index(tmp_path, "root-session")
    current.initialize()
    stale = _index(tmp_path, "stale-session")
    with pytest.raises(xdist.XdistDiscoveryError, match="root discovery index belongs to a different pytest session"):
        stale.mark_worker_down("gw0", "worker died")

    current.path.write_text(
        json.dumps(
            {
                "session_id": "root-session",
                "status": "waiting",
                "workers": [{"worker_id": "gw0", "root_session_id": "other-session"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(xdist.XdistDiscoveryError, match="stale root discovery record"):
        current.mark_worker_down("gw0", "worker died")


def test_mark_worker_down_reports_unlink_errors_for_invalid_worker_records(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_unlink = Path.unlink
    target: Path | None = None

    def failing_unlink(path: Path, *, missing_ok: bool = False) -> None:
        if target is not None and path == target:
            raise PermissionError("cannot remove invalid worker record")
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", failing_unlink)

    malformed = _index(tmp_path / "malformed")
    malformed.initialize()
    malformed.register_worker("gw0")
    malformed.worker_path("gw0").write_text("{broken", encoding="utf-8")
    target = malformed.worker_path("gw0")
    with pytest.raises(xdist.XdistDiscoveryError, match="could not replace invalid worker discovery file"):
        malformed.mark_worker_down("gw0", "worker died")

    mismatched = _index(tmp_path / "mismatched")
    mismatched.initialize()
    mismatched.register_worker("gw0")
    mismatched.publish_worker(_worker_record("gw0"))
    mismatched.worker_path("gw0").write_text(json.dumps(_worker_record("gw1")), encoding="utf-8")
    target = mismatched.worker_path("gw0")
    with pytest.raises(xdist.XdistDiscoveryError, match="could not replace invalid worker discovery file"):
        mismatched.mark_worker_down("gw0", "worker died")

    stale_session = _index(tmp_path / "stale-session")
    stale_session.initialize()
    stale_session.register_worker("gw0")
    stale_session.publish_worker(_worker_record("gw0"))
    changed = _worker_record("gw0", status="closed", session_id="different-session")
    stale_session.worker_path("gw0").write_text(json.dumps(changed), encoding="utf-8")
    target = stale_session.worker_path("gw0")
    with pytest.raises(xdist.XdistDiscoveryError, match="could not replace invalid worker discovery file"):
        stale_session.mark_worker_down("gw0", "worker died")


def test_mark_worker_down_detects_identity_collision_and_uncached_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(xdist, "safe_worker_id", lambda worker_id: "same-filename")
    collided = _index(tmp_path / "collided")
    collided.initialize()
    collided.register_worker("gw0")
    collided.worker_path("gw0").write_text(json.dumps(_worker_record("gw1")), encoding="utf-8")

    with pytest.raises(xdist.XdistDiscoveryError, match="identity collision"):
        collided.mark_worker_down("gw0", "worker died")

    monkeypatch.undo()
    uncached = _index(tmp_path / "uncached")
    uncached.initialize()
    uncached.worker_path("gw0").write_text(json.dumps(_worker_record("gw1")), encoding="utf-8")
    with pytest.raises(xdist.XdistDiscoveryError, match="identity mismatch"):
        uncached.mark_worker_down("gw0", "worker died")


def test_mark_worker_down_uses_cached_or_synthetic_record_when_worker_file_is_missing(tmp_path: Path) -> None:
    cached = _index(tmp_path / "cached")
    cached.initialize()
    cached.register_worker("gw0")
    cached.worker_path("gw0").unlink()
    cached.mark_worker_down("gw0", "worker exited")

    cached_root = _read(cached.path)
    cached_record = cached_root["workers"][0]
    assert cached_record["status"] == "worker_crashed"
    assert cached_record["worker_error"] == "worker exited"
    assert cached_record["session_id"] is None
    assert cached.worker_path("gw0").exists()

    synthetic = _index(tmp_path / "synthetic")
    synthetic.initialize()
    synthetic.mark_worker_down("gw0", "worker never started")
    record = _read(synthetic.path)["workers"][0]
    assert record == {
        "root_session_id": "root-session",
        "worker_id": "gw0",
        "session_id": None,
        "active_failure": None,
        "last_release": None,
        "status": "worker_crashed",
        "debugger_endpoint": None,
        "inspection_endpoint": None,
        "worker_error": "worker never started",
    }


def test_remove_deletes_own_index_and_workers_but_keeps_foreign_records(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.initialize()
    index.register_worker("gw0")
    foreign = index.workers_dir / "foreign.json"
    foreign.write_text(json.dumps({"root_session_id": "other-session", "worker_id": "gw9"}), encoding="utf-8")

    index.remove()

    assert not index.path.exists()
    assert not index.worker_path("gw0").exists()
    assert foreign.exists()

    stale = _index(tmp_path, "stale-session")
    index.initialize()
    with pytest.raises(xdist.XdistDiscoveryError, match="refusing to remove another pytest session"):
        stale.remove()
    assert index.path.exists()

    untouched = _index(tmp_path / "untouched")
    untouched.path.parent.mkdir(parents=True)
    untouched.remove()
    assert not untouched.path.exists()
    assert not untouched.workers_dir.exists()


def test_workers_directory_missing_and_malformed_records_raise_discovery_errors(tmp_path: Path) -> None:
    missing_dir = _index(tmp_path / "missing-dir")
    missing_dir.initialize()
    shutil.rmtree(missing_dir.workers_dir)
    missing_dir.remove_worker("gw0")
    assert _read(missing_dir.path)["workers"] == []

    no_id = _index(tmp_path / "no-id")
    no_id.initialize()
    (no_id.workers_dir / "bad.json").write_text(json.dumps({"worker_id": ""}), encoding="utf-8")
    with pytest.raises(xdist.XdistDiscoveryError, match="has no worker ID"):
        no_id.register_worker("gw0")

    wrong_name = _index(tmp_path / "wrong-name")
    wrong_name.initialize()
    (wrong_name.workers_dir / "mismatch.json").write_text(
        json.dumps(_worker_record("gw0")),
        encoding="utf-8",
    )
    with pytest.raises(xdist.XdistDiscoveryError, match="filename does not match its identity"):
        wrong_name.close()

    missing_index = _index(tmp_path / "missing-index")
    missing_index.path.parent.mkdir(parents=True)
    with pytest.raises(xdist.XdistDiscoveryError, match="root worker discovery index is missing"):
        missing_index.register_worker("gw0")

    non_object = _index(tmp_path / "non-object")
    non_object.initialize()
    non_object.path.write_text("[]", encoding="utf-8")
    with pytest.raises(xdist.XdistDiscoveryError, match="must contain a JSON object"):
        non_object.register_worker("gw0")


def test_discovery_write_and_lock_release_failures_are_wrapped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = _index(tmp_path / "write-failure")

    def fail_write(path: Path, payload: dict[str, Any]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(xdist, "write_json_atomically", fail_write)
    with pytest.raises(xdist.XdistDiscoveryError, match="could not publish worker discovery file"):
        index.initialize()
    monkeypatch.undo()

    release_index = _index(tmp_path / "release-failure")

    class ReleaseErrorLock:
        def __init__(self, path: str, timeout: float) -> None:
            self.path = path
            self.timeout = timeout

        def acquire(self, timeout: float) -> None:
            return None

        def release(self) -> None:
            raise OSError("release denied")

    monkeypatch.setattr(xdist, "FileLock", ReleaseErrorLock)
    with pytest.raises(xdist.XdistDiscoveryError, match="could not release worker discovery lock"):
        release_index.initialize()


def test_worker_id_validation_helpers_reject_invalid_inputs(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.initialize()
    with pytest.raises(xdist.XdistDiscoveryError, match="must include a non-empty worker ID"):
        index.publish_worker({"root_session_id": "root-session"})
    with pytest.raises(xdist.XdistDiscoveryError, match="worker ID cannot be empty"):
        index.register_worker("   ")

    safe = xdist.safe_worker_id("///")
    assert safe == f"worker-{hashlib.sha256(b'///').hexdigest()[:16]}"
    assert xdist.safe_worker_id("gw0") == "gw0"


def test_xdist_identity_helpers_cover_missing_and_invalid_inputs() -> None:
    assert xdist.xdist_worker_id(SimpleNamespace(workerinput=None)) is None
    assert xdist.xdist_worker_id(SimpleNamespace(workerinput={"gateway_id": "gw7"})) == "gw7"
    with pytest.raises(xdist.XdistDiscoveryError, match="has no worker or gateway identity"):
        xdist.xdist_worker_id(SimpleNamespace(workerinput={"workerid": "  "}))

    assert xdist.xdist_root_session_id(SimpleNamespace(workerinput=None)) is None
    with pytest.raises(xdist.XdistDiscoveryError, match="did not receive the Debug MCP root session ID"):
        xdist.xdist_root_session_id(SimpleNamespace(workerinput={}))

    assert xdist.xdist_registry_url(SimpleNamespace(workerinput=None)) is None
    with pytest.raises(xdist.XdistDiscoveryError, match="invalid Debug MCP registry URL"):
        xdist.xdist_registry_url(SimpleNamespace(workerinput={"cuke_debug_mcp_registry_url": 123}))


def test_xdist_controller_detection_handles_numprocesses_strings_and_transactions() -> None:
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses="2", tx=()))) is True
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses=2, tx=()))) is True
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses="0", tx=()))) is False
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses="none", tx=()))) is False
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses="", tx=()))) is False
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses=None, tx=()))) is False
    assert xdist.is_xdist_controller(SimpleNamespace(option=SimpleNamespace(numprocesses=0, tx=["gw0"]))) is True


def test_local_xdist_spec_recognizes_quoted_popen_gateways() -> None:
    class QuotedSpec:
        def __init__(self, text: str) -> None:
            self.text = text

        def __str__(self) -> str:
            return self.text

    assert xdist.is_local_xdist_spec("popen") is True
    assert xdist.is_local_xdist_spec("remote") is False
    assert xdist.is_local_xdist_spec(QuotedSpec("Gateway('popen0')")) is True
    assert xdist.is_local_xdist_spec(QuotedSpec("Gateway('ssh:host')")) is False
    assert xdist.is_local_xdist_spec(SimpleNamespace()) is False


def test_worker_is_closed_covers_missing_invalid_stale_and_closed_records(tmp_path: Path) -> None:
    index = _index(tmp_path, "root-session")
    index.initialize()
    stale = _index(tmp_path, "stale-session")
    with pytest.raises(xdist.XdistDiscoveryError, match="belongs to a different pytest session"):
        stale.worker_is_closed("gw0")

    assert index.worker_is_closed("gw0") is False

    index.worker_path("gw0").write_text(
        json.dumps(_worker_record("gw0", status="closed")),
        encoding="utf-8",
    )
    assert index.worker_is_closed("gw0") is False

    index.worker_path("gw0").write_text(json.dumps(_worker_record("gw1")), encoding="utf-8")
    with pytest.raises(xdist.XdistDiscoveryError, match="invalid discovery identity"):
        index.worker_is_closed("gw0")

    closed = _index(tmp_path / "closed")
    closed.initialize()
    closed.register_worker("gw0")
    closed.publish_worker(_worker_record("gw0", status="closed"))
    assert closed.worker_is_closed("gw0") is True
    closed.worker_path("gw0").unlink()
    assert closed.worker_is_closed("gw0") is True

    starting = _index(tmp_path / "starting")
    starting.initialize()
    starting.register_worker("gw0")
    assert starting.worker_is_closed("gw0") is False

    waiting = _index(tmp_path / "waiting")
    waiting.initialize()
    waiting.register_worker("gw0")
    waiting.publish_worker(_worker_record("gw0", status="waiting"))
    assert waiting.worker_is_closed("gw0") is False

    stale_cached = _index(tmp_path / "stale-cached")
    stale_cached.initialize()
    stale_cached.worker_path("gw0").write_text(
        json.dumps(_worker_record("gw0", status="closed")),
        encoding="utf-8",
    )
    stale_cached.path.write_text(
        json.dumps(
            {
                "session_id": "root-session",
                "status": "waiting",
                "workers": [
                    {
                        "worker_id": "gw0",
                        "root_session_id": "other-session",
                        "session_id": "session-gw0",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(xdist.XdistDiscoveryError, match="stale root discovery record"):
        stale_cached.worker_is_closed("gw0")
