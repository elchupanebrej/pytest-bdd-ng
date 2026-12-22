from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from pytest_cuke.debug_mcp.state import FailureHoldError, FailureQueue

pytestmark = pytest.mark.unit


def _wait_for_active(queue: FailureQueue, timeout: float = 2.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        active = queue.inspect_failure().get("active_failure")
        if isinstance(active, dict):
            return active
        time.sleep(0.005)
    pytest.fail("the expected MCP failure hold did not become active")


def _wait_until(predicate: Any, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    pytest.fail("timed out waiting for the Debug MCP state transition")


def _start_hold(
    queue: FailureQueue,
    *,
    environment: dict[str, str] | None = None,
    fixtures: dict[str, Any] | None = None,
    traceback: str | None = None,
    bdd_context: dict[str, Any] | None = None,
) -> tuple[threading.Thread, list[dict[str, Any]], list[BaseException]]:
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def hold() -> None:
        try:
            results.append(
                queue.hold_failure(
                    nodeid="tests/test_failure.py::test_failure",
                    phase="call",
                    error_type="RuntimeError",
                    error_message="failure sentinel",
                    bdd_context=bdd_context,
                    environment=environment,
                    fixtures=fixtures,
                    traceback=traceback,
                )
            )
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=hold)
    thread.start()
    return thread, results, errors


def test_hold_failure_rejects_closed_queue_and_overlapping_hold() -> None:
    closed = FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0)
    closed.close()
    with pytest.raises(FailureHoldError, match="session is closed"):
        closed.hold_failure(
            nodeid="test_closed",
            phase="call",
            error_type="RuntimeError",
            error_message="closed",
            bdd_context=None,
        )

    queue = FailureQueue(session_id="session-1", timeout_seconds=2.0, lease_seconds=1.0)
    hold, results, errors = _start_hold(queue)
    active = _wait_for_active(queue)
    try:
        with pytest.raises(FailureHoldError, match="another Debug MCP failure is already active"):
            queue.hold_failure(
                nodeid="test_overlap",
                phase="call",
                error_type="RuntimeError",
                error_message="overlap",
                bdd_context=None,
            )
    finally:
        queue.release_failure(session_id="session-1", sequence=active["sequence"])
        hold.join(timeout=2.0)
    assert not hold.is_alive()
    assert errors == []
    assert results[0]["reason"] == "explicit"


def test_hold_failure_stores_environment_and_close_twice_releases_as_shutdown() -> None:
    queue = FailureQueue(session_id="session-1", timeout_seconds=5.0, lease_seconds=5.0)
    hold, results, errors = _start_hold(
        queue,
        environment={"CI": "1"},
        fixtures={"count": 1},
        traceback="traceback text",
        bdd_context={"scenario_name": "failure"},
    )
    active = _wait_for_active(queue)
    assert active["environment"] == {"CI": "1"}
    assert active["fixtures"] == {"count": 1}
    assert active["traceback"] == "traceback text"
    assert active["bdd_context"] == {"scenario_name": "failure"}

    queue.close()
    hold.join(timeout=2.0)
    assert not hold.is_alive()
    assert errors == []
    assert results[0]["reason"] == "shutdown"
    assert results[0]["artifact_status"] == "missing"
    assert queue.last_release["reason"] == "shutdown"
    assert queue.inspect_failure() == {
        "session_id": "session-1",
        "status": "closed",
        "active_failure": None,
    }

    queue.close()
    assert queue.inspect_failure()["status"] == "closed"

    without_environment = FailureQueue(session_id="session-2", timeout_seconds=5.0, lease_seconds=5.0)
    hold2, _, errors2 = _start_hold(without_environment)
    active2 = _wait_for_active(without_environment)
    try:
        assert "environment" not in active2
    finally:
        without_environment.release_failure(session_id="session-2", sequence=active2["sequence"])
        hold2.join(timeout=2.0)
    assert not hold2.is_alive()
    assert errors2 == []


@pytest.mark.parametrize("reason", ["timeout", "lease_expired", "shutdown", "bogus"])
def test_release_rejects_unsupported_release_reasons(reason: str) -> None:
    queue = FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0)

    with pytest.raises(FailureHoldError, match="unsupported Debug MCP release reason"):
        queue.release_failure(session_id="session-1", sequence=1, reason=reason)  # type: ignore[arg-type]


def test_mark_artifact_written_updates_release_and_last_release_is_isolated_copy() -> None:
    queue = FailureQueue(session_id="session-1", timeout_seconds=5.0, lease_seconds=5.0)
    assert queue.last_release is None
    hold, results, errors = _start_hold(queue)
    active = _wait_for_active(queue)
    sequence = active["sequence"]

    with pytest.raises(FailureHoldError, match="no active failure matching"):
        queue.mark_artifact_written(session_id="other-session", sequence=sequence)
    with pytest.raises(FailureHoldError, match="no active failure matching"):
        queue.mark_artifact_written(session_id="session-1", sequence=sequence + 1)

    queue.mark_artifact_written(session_id="session-1", sequence=sequence)
    release = queue.release_failure(session_id="session-1", sequence=sequence)
    hold.join(timeout=2.0)

    assert not hold.is_alive()
    assert errors == []
    assert release["artifact_status"] == "written"
    assert results[0]["artifact_status"] == "written"
    last_release = queue.last_release
    assert last_release == {
        "session_id": "session-1",
        "sequence": sequence,
        "reason": "explicit",
        "artifact_status": "written",
    }
    last_release["reason"] = "mutated"
    assert queue.last_release["reason"] == "explicit"

    with pytest.raises(FailureHoldError, match="no active failure matching"):
        queue.mark_artifact_written(session_id="session-1", sequence=sequence)


def test_write_artifact_rejects_duplicate_submission_for_same_failure() -> None:
    queue = FailureQueue(session_id="session-1", timeout_seconds=5.0, lease_seconds=5.0)
    hold, results, errors = _start_hold(queue)
    active = _wait_for_active(queue)
    sequence = active["sequence"]

    first = queue.write_artifact(
        session_id="session-1",
        sequence=sequence,
        writer=lambda failure: f"written:{failure['nodeid']}",
    )
    assert first == "written:tests/test_failure.py::test_failure"
    calls: list[dict[str, Any]] = []
    with pytest.raises(FailureHoldError, match="already written"):
        queue.write_artifact(
            session_id="session-1",
            sequence=sequence,
            writer=lambda failure: calls.append(failure) or "second",
        )
    assert calls == []

    release = queue.release_failure(session_id="session-1", sequence=sequence)
    hold.join(timeout=2.0)
    assert not hold.is_alive()
    assert errors == []
    assert release["artifact_status"] == "written"
    assert results[0]["artifact_status"] == "written"


def test_set_change_callback_none_then_callback_publishes_and_stops_on_close() -> None:
    states: list[dict[str, Any]] = []
    queue = FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0)
    queue.set_change_callback(None)
    assert queue._on_change is None
    assert queue._publisher is None

    queue.set_change_callback(states.append)
    publisher = queue._publisher
    assert publisher is not None
    queue.close()
    publisher.join(timeout=2.0)
    assert not publisher.is_alive()
    assert [state["status"] for state in states] == ["closed"]
    assert states[0]["active_failure"] is None


def test_publish_loop_suppresses_callback_errors_and_keeps_publishing() -> None:
    seen: list[str] = []

    def flaky_callback(state: dict[str, Any]) -> None:
        seen.append(state["status"])
        if state["status"] == "holding_failure":
            raise RuntimeError("transport down")

    queue = FailureQueue(
        session_id="session-1",
        timeout_seconds=5.0,
        lease_seconds=5.0,
        on_change=flaky_callback,
    )
    hold, results, errors = _start_hold(queue)
    active = _wait_for_active(queue)
    _wait_until(lambda: "holding_failure" in seen)
    assert queue._publisher is not None and queue._publisher.is_alive()

    queue.release_failure(session_id="session-1", sequence=active["sequence"])
    hold.join(timeout=2.0)
    _wait_until(lambda: "waiting" in seen)
    assert queue._publisher is not None and queue._publisher.is_alive()

    queue.close()
    publisher = queue._publisher
    assert publisher is not None
    publisher.join(timeout=2.0)
    assert not publisher.is_alive()
    assert seen == ["holding_failure", "waiting", "closed"]
    assert not hold.is_alive()
    assert errors == []
    assert results[0]["reason"] == "explicit"
