from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("pydantic")

from pytest_cuke.debug_mcp import server
from pytest_cuke.debug_mcp.artifacts import ArtifactSink
from pytest_cuke.debug_mcp.schemas import BddMetadata
from pytest_cuke.debug_mcp.server import (
    DebuggerMcpProcess,
    DebugMcpDependencyError,
    InspectionMcpServer,
    _bdd_metadata,
    allocate_port,
    endpoint_url,
    ensure_optional_dependencies,
    probe_mcp_endpoint,
)
from pytest_cuke.debug_mcp.state import FailureHoldError, FailureQueue

pytestmark = pytest.mark.unit


def _wait_for_active(queue: FailureQueue, timeout: float = 2.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        active = queue.inspect_failure().get("active_failure")
        if isinstance(active, dict):
            return active
        time.sleep(0.005)
    pytest.fail("the expected Debug MCP failure hold did not become active")


def _start_hold(
    queue: FailureQueue,
    *,
    nodeid: str = "tests/test_debug.py::test_failure",
    phase: str = "call",
    bdd_context: dict[str, Any] | None = None,
) -> tuple[threading.Thread, list[dict[str, Any]], list[BaseException]]:
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def hold() -> None:
        try:
            results.append(
                queue.hold_failure(
                    nodeid=nodeid,
                    phase=phase,
                    error_type="RuntimeError",
                    error_message="failure sentinel",
                    bdd_context=bdd_context,
                )
            )
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=hold)
    thread.start()
    return thread, results, errors


def _install_mcp_client(monkeypatch: pytest.MonkeyPatch, client_session: Any, streamable_http_client: Any) -> None:
    mcp = ModuleType("mcp")
    mcp.ClientSession = client_session
    client_package = ModuleType("mcp.client")
    streamable = ModuleType("mcp.client.streamable_http")
    streamable.streamable_http_client = streamable_http_client
    client_package.streamable_http = streamable
    mcp.client = client_package
    monkeypatch.setitem(sys.modules, "mcp", mcp)
    monkeypatch.setitem(sys.modules, "mcp.client", client_package)
    monkeypatch.setitem(sys.modules, "mcp.client.streamable_http", streamable)


def test_allocate_port_uses_ipv4_and_ipv6_interfaces_and_skips_excluded_ports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[Any] = []
    ports = iter([41001, 41002, 41003])

    class FakeSocket:
        def __init__(self, family: int, kind: int) -> None:
            self.family = family
            self.kind = kind
            self.bound: tuple[str, int] | None = None
            self.closed = False
            created.append(self)

        def __enter__(self) -> FakeSocket:
            return self

        def __exit__(self, *args: object) -> None:
            self.closed = True

        def bind(self, address: tuple[str, int]) -> None:
            self.bound = address

        def getsockname(self) -> tuple[str, int]:
            assert self.bound is not None
            return self.bound[0], next(ports)

    monkeypatch.setattr(server.socket, "socket", FakeSocket)

    assert allocate_port("127.0.0.1", excluding={41001}) == 41002
    assert [fake.family for fake in created] == [socket.AF_INET, socket.AF_INET]
    assert [fake.bound for fake in created] == [("127.0.0.1", 0), ("127.0.0.1", 0)]
    assert all(fake.closed for fake in created)

    assert allocate_port("[::1]") == 41003
    assert created[-1].family == socket.AF_INET6
    assert created[-1].bound == ("::1", 0)


def test_allocate_port_fails_after_repeated_exclusions(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0

    class FakeSocket:
        def __enter__(self) -> FakeSocket:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def bind(self, address: tuple[str, int]) -> None:
            return None

        def getsockname(self) -> tuple[str, int]:
            nonlocal attempts
            attempts += 1
            return "127.0.0.1", 41001

    monkeypatch.setattr(server.socket, "socket", lambda family, kind: FakeSocket())

    with pytest.raises(DebugMcpDependencyError, match="could not allocate a free Debug MCP port"):
        allocate_port("127.0.0.1", excluding={41001})
    assert attempts == 20


def test_endpoint_url_brackets_ipv6_hosts_once() -> None:
    assert endpoint_url("127.0.0.1", 41001) == "http://127.0.0.1:41001/mcp"
    assert endpoint_url("::1", 41001) == "http://[::1]:41001/mcp"
    assert endpoint_url("[::1]", 41001) == "http://[::1]:41001/mcp"


def test_ensure_optional_dependencies_reports_missing_and_accepts_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    checked: list[str] = []

    def missing(name: str) -> None:
        checked.append(name)

    monkeypatch.setattr(server, "find_spec", missing)
    with pytest.raises(DebugMcpDependencyError, match=r"mcp, mcp_pdb, uvicorn"):
        ensure_optional_dependencies()
    assert checked == ["mcp", "mcp_pdb", "uvicorn"]

    monkeypatch.setattr(server, "find_spec", lambda name: object())
    ensure_optional_dependencies()


def test_probe_mcp_endpoint_performs_initialize_and_wraps_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions: list[Any] = []
    streamed: list[str] = []

    class AsyncContext:
        def __init__(self, value: Any) -> None:
            self.value = value

        async def __aenter__(self) -> Any:
            return self.value

        async def __aexit__(self, *args: object) -> bool:
            return False

    class FakeSession:
        def __init__(self, read: Any, write: Any) -> None:
            self.read = read
            self.write = write
            self.initialized = False
            sessions.append(self)

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        async def initialize(self) -> None:
            self.initialized = True

    def streamable(endpoint: str) -> AsyncContext:
        streamed.append(endpoint)
        return AsyncContext((object(), object(), None))

    _install_mcp_client(monkeypatch, FakeSession, streamable)
    probe_mcp_endpoint("http://127.0.0.1:41002/mcp", timeout=1.0)
    assert streamed == ["http://127.0.0.1:41002/mcp"]
    assert [session.initialized for session in sessions] == [True]

    async def failing_initialize(self: Any) -> None:
        raise RuntimeError("handshake failed")

    monkeypatch.setattr(FakeSession, "initialize", failing_initialize)
    with pytest.raises(DebugMcpDependencyError, match="MCP endpoint did not complete initialization") as error:
        probe_mcp_endpoint("http://127.0.0.1:41002/mcp", timeout=1.0)
    assert "RuntimeError" in str(error.value)
    assert "handshake failed" in str(error.value)


def test_debugger_process_construction_defaults_and_override() -> None:
    default = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")
    assert default.host == "127.0.0.1"
    assert default.port == 41001
    assert default.inspection_endpoint == "http://127.0.0.1:41002/mcp"
    assert default.advertise_host == "127.0.0.1"
    assert default.endpoint == "http://127.0.0.1:41001/mcp"
    assert default.process is None
    assert default._stderr_thread is None

    advertised = DebuggerMcpProcess(
        host="0.0.0.0",
        port=41003,
        inspection_endpoint="http://127.0.0.1:41002/mcp",
        advertise_host="worker1",
    )
    assert advertised.advertise_host == "worker1"
    assert advertised.endpoint == "http://worker1:41003/mcp"


def test_debugger_process_start_spawns_backend_and_drains_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    spawned: list[dict[str, Any]] = []
    probes: list[tuple[str, float]] = []

    class FakeStderr:
        def __init__(self, lines: list[str]) -> None:
            self.lines = lines
            self.closed = False

        def __iter__(self) -> Any:
            return iter(self.lines)

        def close(self) -> None:
            self.closed = True

    class FakeProcess:
        def __init__(self) -> None:
            self.pid = 4321
            self.stderr = FakeStderr(["first line\n", "second line\n"])
            self.terminated = False
            self.killed = False
            self.returncode: int | None = None

        def poll(self) -> int | None:
            return self.returncode

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            self.returncode = 0
            return 0

    process = FakeProcess()

    def popen(command: list[str], **kwargs: Any) -> FakeProcess:
        spawned.append({"command": command, "kwargs": kwargs})
        return process

    def probe(endpoint: str, *, timeout: float = 2.0) -> None:
        probes.append((endpoint, timeout))

    monkeypatch.setattr(server.subprocess, "Popen", popen)
    monkeypatch.setattr(server, "probe_mcp_endpoint", probe)
    debugger = DebuggerMcpProcess(
        host="127.0.0.1",
        port=41001,
        inspection_endpoint="http://127.0.0.1:41002/mcp",
        advertise_host="worker1",
    )

    debugger.start(timeout=1.0)
    assert debugger.process is process
    assert debugger._stderr_thread is not None
    debugger._stderr_thread.join(timeout=1.0)
    assert debugger._stderr_tail == ["first line", "second line"]
    assert probes == [("http://worker1:41001/mcp", pytest.approx(1.0, abs=1.0))]
    assert spawned[0]["command"] == [
        sys.executable,
        "-m",
        "pytest_cuke.debug_mcp.backend",
        "--host",
        "127.0.0.1",
        "--port",
        "41001",
        "--advertise-host",
        "worker1",
        "--inspection-url",
        "http://127.0.0.1:41002/mcp",
    ]
    assert spawned[0]["kwargs"]["stderr"] is subprocess.PIPE
    assert spawned[0]["kwargs"]["text"] is True


def test_debugger_process_start_reports_spawn_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_popen(*args: Any, **kwargs: Any) -> Any:
        raise OSError("permission denied")

    monkeypatch.setattr(server.subprocess, "Popen", fail_popen)
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")

    with pytest.raises(DebugMcpDependencyError, match="could not start mcp-pdb debugger server: permission denied"):
        debugger.start()


def test_debugger_process_start_reports_early_exit_with_stderr_tail(monkeypatch: pytest.MonkeyPatch) -> None:
    class ImmediateThread:
        def __init__(self, target: Any, **kwargs: Any) -> None:
            self.target = target
            self.daemon = False

        def start(self) -> None:
            self.target()

        def join(self, timeout: float | None = None) -> None:
            return None

    class FakeProcess:
        pid = 4321

        def __init__(self) -> None:
            self.stderr = ["traceback line\n", "ImportError: missing optional module\n"]
            self.closed = False

        def poll(self) -> int:
            return 1

        def wait(self, timeout: float | None = None) -> int:
            return 1

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

    class StderrStream:
        def __init__(self) -> None:
            self.closed = False

        def __iter__(self) -> Any:
            return iter(["traceback line\n", "ImportError: missing optional module\n"])

        def close(self) -> None:
            self.closed = True

    process = FakeProcess()
    process.stderr = StderrStream()  # type: ignore[assignment]
    monkeypatch.setattr(server.subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(server.threading, "Thread", ImmediateThread)
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")

    with pytest.raises(DebugMcpDependencyError, match="mcp-pdb debugger server exited during startup") as error:
        debugger.start(timeout=1.0)
    assert "ImportError: missing optional module" in str(error.value)


def test_debugger_process_start_times_out_with_last_probe_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeClock:
        def __init__(self) -> None:
            self.now = 0.0

        def monotonic(self) -> float:
            return self.now

        def sleep(self, seconds: float) -> None:
            self.now += seconds

    class ImmediateThread:
        def __init__(self, target: Any, **kwargs: Any) -> None:
            self.target = target
            self.daemon = False

        def start(self) -> None:
            self.target()

        def join(self, timeout: float | None = None) -> None:
            return None

    class StderrStream:
        def __iter__(self) -> Any:
            return iter(())

        def close(self) -> None:
            return None

    class FakeProcess:
        pid = 4321

        def __init__(self) -> None:
            self.stderr = StderrStream()

        def poll(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

    clock = FakeClock()
    monkeypatch.setattr(server, "time", clock)
    monkeypatch.setattr(server.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    monkeypatch.setattr(server.threading, "Thread", ImmediateThread)

    def failing_probe(endpoint: str, *, timeout: float = 2.0) -> None:
        raise RuntimeError("connection refused")

    monkeypatch.setattr(server, "probe_mcp_endpoint", failing_probe)
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")

    with pytest.raises(DebugMcpDependencyError, match="mcp-pdb debugger server did not become ready") as error:
        debugger.start(timeout=0.25)
    message = str(error.value)
    assert "RuntimeError" in message
    assert "connection refused" in message


def test_debugger_process_start_with_zero_timeout_has_no_probe_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    class ImmediateThread:
        def __init__(self, target: Any, **kwargs: Any) -> None:
            self.target = target

        def start(self) -> None:
            self.target()

        def join(self, timeout: float | None = None) -> None:
            return None

    class StderrStream:
        def __iter__(self) -> Any:
            return iter(())

        def close(self) -> None:
            return None

    class FakeProcess:
        pid = 1

        def __init__(self) -> None:
            self.stderr = StderrStream()

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> int:
            return 0

    monkeypatch.setattr(server.subprocess, "Popen", lambda *args, **kwargs: FakeProcess())
    monkeypatch.setattr(server.threading, "Thread", ImmediateThread)
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")

    with pytest.raises(DebugMcpDependencyError, match=r"mcp-pdb debugger server did not become ready$"):
        debugger.start(timeout=0.0)


def test_debugger_drain_stderr_handles_missing_stream_errors_and_tail_limit() -> None:
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")
    debugger._drain_stderr()
    debugger.process = SimpleNamespace(stderr=None)  # type: ignore[assignment]
    debugger._drain_stderr()
    assert debugger._startup_error("message") == "message"

    class FailingStream:
        def __iter__(self) -> Any:
            yield "kept line\n"
            raise OSError("pipe closed")

    debugger.process = SimpleNamespace(stderr=FailingStream())  # type: ignore[assignment]
    debugger._drain_stderr()
    assert debugger._stderr_tail == ["kept line"]

    debugger._stderr_tail = []
    debugger.process = SimpleNamespace(stderr=iter([f"line-{index}\n" for index in range(35)]))  # type: ignore[assignment]
    debugger._drain_stderr()
    assert len(debugger._stderr_tail) == 30
    assert debugger._stderr_tail[0] == "line-5"
    assert debugger._stderr_tail[-1] == "line-34"
    assert debugger._startup_error("failed") == "failed: " + "\n".join(debugger._stderr_tail)


def test_debugger_process_close_terminates_waits_and_cleans_up() -> None:
    class StderrStream:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    class FakeProcess:
        pid = 123

        def __init__(self) -> None:
            self.stderr = StderrStream()
            self.alive = True
            self.terminated = 0
            self.killed = 0
            self.wait_calls: list[float] = []
            self.returncode: int | None = None

        def poll(self) -> int | None:
            return None if self.alive else self.returncode

        def terminate(self) -> None:
            self.terminated += 1
            self.alive = False
            self.returncode = -15

        def kill(self) -> None:
            self.killed += 1
            self.alive = False
            self.returncode = -9

        def wait(self, timeout: float | None = None) -> int:
            self.wait_calls.append(timeout)
            assert self.returncode is not None
            return self.returncode

    class FakeThread:
        def __init__(self) -> None:
            self.joins: list[float] = []

        def join(self, timeout: float | None = None) -> None:
            self.joins.append(timeout)

    process = FakeProcess()
    thread = FakeThread()
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")
    debugger.process = process  # type: ignore[assignment]
    debugger._stderr_thread = thread  # type: ignore[assignment]

    debugger.close(timeout=0.5)

    assert process.terminated == 1
    assert process.killed == 0
    assert process.wait_calls == [0.5]
    assert process.stderr.closed is True
    assert thread.joins == [0.5]
    assert debugger.process is None


def test_debugger_process_close_is_idempotent_for_missing_or_exited_process() -> None:
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")
    debugger.close()

    class ExitedProcess:
        stderr = None

        def __init__(self) -> None:
            self.wait_calls: list[float] = []

        def poll(self) -> int:
            return 0

        def terminate(self) -> None:
            raise AssertionError("terminate should not be called for an exited process")

        def wait(self, timeout: float | None = None) -> int:
            self.wait_calls.append(timeout)
            return 0

    process = ExitedProcess()
    debugger.process = process  # type: ignore[assignment]
    debugger.close(timeout=0.25)
    assert process.wait_calls == []
    assert debugger.process is None


def test_debugger_process_close_kills_after_timeout_and_reports_stubborn_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class StubbornProcess:
        stderr = None

        def __init__(self) -> None:
            self.terminated = 0
            self.killed = 0
            self.wait_calls: list[float | None] = []

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            self.terminated += 1

        def kill(self) -> None:
            self.killed += 1

        def wait(self, timeout: float | None = None) -> None:
            self.wait_calls.append(timeout)
            if self.killed == 0:
                raise subprocess.TimeoutExpired("cmd", timeout or 0.0)

    process = StubbornProcess()
    debugger = DebuggerMcpProcess(host="127.0.0.1", port=41001, inspection_endpoint="http://127.0.0.1:41002/mcp")
    debugger.process = process  # type: ignore[assignment]

    with pytest.raises(DebugMcpDependencyError, match="did not stop after terminate and kill"):
        debugger.close(timeout=0.25)

    assert process.terminated == 1
    assert process.killed == 1
    assert process.wait_calls == [0.25, 0.25]
    assert debugger.process is None


class _FakeSettings:
    rebuild_calls = 0

    @classmethod
    def model_rebuild(cls) -> bool:
        cls.rebuild_calls += 1
        return True


def _install_fake_server_stack(
    monkeypatch: pytest.MonkeyPatch,
    *,
    run_behaviour: str = "wait",
) -> tuple[list[Any], list[Any], list[Any], type[_FakeSettings]]:
    fastmcp_instances: list[Any] = []
    uvicorn_instances: list[Any] = []
    configs: list[Any] = []

    class FakeSettings(_FakeSettings):
        rebuild_calls = 0

    class FakeFastMCP:
        def __init__(self, name: str, host: str, port: int) -> None:
            self.name = name
            self.host = host
            self.port = port
            self.tools: dict[str, Any] = {}
            self.app = object()
            fastmcp_instances.append(self)

        def tool(self) -> Any:
            def decorator(function: Any) -> Any:
                self.tools[function.__name__] = function
                return function

            return decorator

        def streamable_http_app(self) -> Any:
            return self.app

    class FakeUvicornServer:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.started = run_behaviour == "already_started"
            self.force_exit = False
            self._should_exit = False
            self._exit_event = threading.Event()
            uvicorn_instances.append(self)

        @property
        def should_exit(self) -> bool:
            return self._should_exit

        @should_exit.setter
        def should_exit(self, value: bool) -> None:
            self._should_exit = value
            if value:
                self._exit_event.set()

        def install_signal_handlers(self) -> None:
            raise AssertionError("the threaded server must disable signal handler installation")

        def run(self) -> None:
            if run_behaviour == "die_immediately":
                return
            if run_behaviour in {"already_started", "wait"}:
                self.started = True
                self._exit_event.wait(timeout=2.0)

    class FakeConfig:
        def __init__(self, app: Any, *, host: str, port: int, log_level: str, access_log: bool) -> None:
            self.app = app
            self.host = host
            self.port = port
            self.log_level = log_level
            self.access_log = access_log
            configs.append(self)

    uvicorn = ModuleType("uvicorn")
    uvicorn.Server = FakeUvicornServer
    uvicorn.Config = FakeConfig
    monkeypatch.setitem(sys.modules, "uvicorn", uvicorn)

    mcp = ModuleType("mcp")
    server_package = ModuleType("mcp.server")
    fastmcp_module = ModuleType("mcp.server.fastmcp")
    fastmcp_server_module = ModuleType("mcp.server.fastmcp.server")
    fastmcp_server_module.Settings = FakeSettings  # type: ignore[attr-defined]
    fastmcp_module.FastMCP = FakeFastMCP  # type: ignore[attr-defined]
    fastmcp_module.server = fastmcp_server_module
    server_package.fastmcp = fastmcp_module
    mcp.server = server_package
    monkeypatch.setitem(sys.modules, "mcp", mcp)
    monkeypatch.setitem(sys.modules, "mcp.server", server_package)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fastmcp_module)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp.server", fastmcp_server_module)
    return fastmcp_instances, uvicorn_instances, configs, FakeSettings


def _valid_artifact_payload(**changes: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "artifact_id": "artifact-1",
        "links": ["https://example.invalid/run"],
        "nodeid": "tests/test_debug.py::test_failure",
        "pytest_phase": "call",
        "status": "investigated",
        "summary": "found the cause",
        "inspected_commands": ["pytest -q tests/test_debug.py"],
        "evidence": ["captured state"],
        "suspected_cause": "bad state",
        "next_action": "fix state",
    }
    payload.update(changes)
    return payload


def test_inspection_server_start_rejects_missing_optional_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    inspection = InspectionMcpServer(
        queue=FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0),
        host="127.0.0.1",
        port=41002,
    )

    with pytest.raises(DebugMcpDependencyError, match=r"pytest-cuke\[debug-mcp\]"):
        inspection.start()


def test_inspection_server_start_hosts_tools_and_submits_bound_artifact(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fastmcp_instances, uvicorn_instances, configs, settings = _install_fake_server_stack(monkeypatch)
    probes: list[tuple[str, float]] = []
    monkeypatch.setattr(
        server,
        "probe_mcp_endpoint",
        lambda endpoint, *, timeout=2.0: probes.append((endpoint, timeout)),
    )

    hook_calls: list[dict[str, Any]] = []
    pluginmanager = SimpleNamespace(
        hook=SimpleNamespace(
            pytest_cuke_debug_mcp_artifact_created=lambda **kwargs: hook_calls.append(kwargs),
        )
    )
    bdd_context = {
        "feature_path": "features/debug.feature",
        "feature_name": "Debug feature",
        "scenario_name": "inspect failure",
        "step_keyword": "When",
        "step_text": "I inspect the failure",
        "tags": ["@debug", 7, "@smoke"],
        "outline_row": {"name": "alice", "count": 3},
    }
    queue = FailureQueue(session_id="session-1", timeout_seconds=5.0, lease_seconds=5.0)
    sink = ArtifactSink(tmp_path / "artifacts")
    inspection = InspectionMcpServer(
        queue=queue,
        host="127.0.0.1",
        port=41002,
        artifact_sink=sink,
        pluginmanager=pluginmanager,
        advertise_host="worker1",
    )
    try:
        inspection.start(timeout=2.0)
        assert settings.rebuild_calls == 1
        assert fastmcp_instances[0].name == "pytest-cuke-debug-inspection"
        assert fastmcp_instances[0].host == "127.0.0.1"
        assert fastmcp_instances[0].port == 41002
        assert configs[0].host == "127.0.0.1"
        assert configs[0].port == 41002
        assert configs[0].log_level == "error"
        assert configs[0].access_log is False
        assert probes and probes[0][0] == "http://worker1:41002/mcp"
        assert uvicorn_instances[0].started is True
        assert uvicorn_instances[0].install_signal_handlers() is None
        tools = fastmcp_instances[0].tools
        assert set(tools) == {"inspect_failure", "heartbeat", "release_failure", "submit_artifact"}

        hold, results, errors = _start_hold(queue, bdd_context=bdd_context)
        active = _wait_for_active(queue)
        sequence = active["sequence"]
        assert tools["inspect_failure"]()["active_failure"]["nodeid"] == active["nodeid"]
        assert tools["heartbeat"](session_id="session-1", sequence=sequence)["lease_seconds"] == 5.0
        with pytest.raises(FailureHoldError):
            tools["heartbeat"](session_id="session-1", sequence=sequence + 1)

        invalid = tools["submit_artifact"](
            session_id="session-1",
            sequence=sequence,
            artifact={"artifact_id": "missing-fields"},
        )
        assert invalid["ok"] is False
        assert invalid["error"] == "validation_error"

        wrong_nodeid = tools["submit_artifact"](
            session_id="session-1",
            sequence=sequence,
            artifact=_valid_artifact_payload(nodeid="tests/test_debug.py::other"),
        )
        assert wrong_nodeid == {
            "ok": False,
            "error": "failure_mismatch",
            "details": ["artifact nodeid does not match the active held failure"],
        }

        wrong_phase = tools["submit_artifact"](
            session_id="session-1",
            sequence=sequence,
            artifact=_valid_artifact_payload(pytest_phase="setup"),
        )
        assert wrong_phase == {
            "ok": False,
            "error": "failure_mismatch",
            "details": ["artifact pytest_phase does not match the active held failure"],
        }

        submitted = tools["submit_artifact"](
            session_id="session-1",
            sequence=sequence,
            artifact=_valid_artifact_payload(
                bdd_metadata={"feature_name": "client supplied metadata must be replaced"}
            ),
        )
        assert submitted["ok"] is True
        assert submitted["artifact_id"] == "artifact-1"
        json_path = Path(submitted["json_path"])
        markdown_path = Path(submitted["markdown_path"])
        assert json_path.exists() and markdown_path.exists()
        stored = json.loads(json_path.read_text(encoding="utf-8"))
        assert stored["bdd_metadata"] == {
            "feature_path": "features/debug.feature",
            "feature_name": "Debug feature",
            "scenario_name": "inspect failure",
            "step_keyword": "When",
            "step_text": "I inspect the failure",
            "tags": ["@debug", "@smoke"],
            "example_row": {"name": "alice"},
        }
        assert "Debug feature" in markdown_path.read_text(encoding="utf-8")
        assert hook_calls == [
            {
                "nodeid": "tests/test_debug.py::test_failure",
                "pytest_phase": "call",
                "bdd_metadata": stored["bdd_metadata"],
                "json_path": json_path,
                "markdown_path": markdown_path,
                "status": "investigated",
                "summary": "found the cause",
            }
        ]

        duplicate = tools["submit_artifact"](
            session_id="session-1",
            sequence=sequence,
            artifact=_valid_artifact_payload(),
        )
        assert duplicate["ok"] is False
        assert duplicate["error"] == "failure_unavailable"
        assert "already written" in duplicate["details"][0]

        released = tools["release_failure"](session_id="session-1", sequence=sequence)
        assert released["released"] is True
        assert released["artifact_status"] == "written"
        assert released["reason"] == "explicit"
        hold.join(timeout=2.0)
        assert not hold.is_alive()
        assert errors == []
        assert results[0]["artifact_status"] == "written"
        assert tools["inspect_failure"]()["active_failure"] is None
        assert tools["inspect_failure"]()["status"] == "waiting"
    finally:
        inspection.close(timeout=1.0)
    assert inspection._server is None
    assert inspection._thread is None
    assert uvicorn_instances[0].should_exit is True


def test_inspection_server_omits_artifact_tool_without_sink(monkeypatch: pytest.MonkeyPatch) -> None:
    fastmcp_instances, uvicorn_instances, _, _ = _install_fake_server_stack(monkeypatch)
    monkeypatch.setattr(server, "probe_mcp_endpoint", lambda endpoint, *, timeout=2.0: None)
    inspection = InspectionMcpServer(
        queue=FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0),
        host="127.0.0.1",
        port=41002,
    )

    inspection.start(timeout=2.0)
    try:
        assert set(fastmcp_instances[0].tools) == {"inspect_failure", "heartbeat", "release_failure"}
        no_active = fastmcp_instances[0].tools["inspect_failure"]()
        assert no_active["active_failure"] is None
    finally:
        inspection.close(timeout=1.0)
    assert uvicorn_instances[0].should_exit is True


def test_inspection_server_artifact_filesystem_failure_keeps_failure_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fastmcp_instances, _, _, _ = _install_fake_server_stack(monkeypatch)
    monkeypatch.setattr(server, "probe_mcp_endpoint", lambda endpoint, *, timeout=2.0: None)

    class FailingSink:
        def write(self, *, sequence: int, nodeid: str, payload: object) -> None:
            raise OSError("disk full")

    queue = FailureQueue(session_id="session-1", timeout_seconds=5.0, lease_seconds=5.0)
    inspection = InspectionMcpServer(
        queue=queue,
        host="127.0.0.1",
        port=41002,
        artifact_sink=FailingSink(),  # type: ignore[arg-type]
    )
    try:
        inspection.start(timeout=2.0)
        tools = fastmcp_instances[0].tools
        hold, results, errors = _start_hold(queue)
        active = _wait_for_active(queue)
        result = tools["submit_artifact"](
            session_id="session-1",
            sequence=active["sequence"],
            artifact=_valid_artifact_payload(),
        )
        assert result == {"ok": False, "error": "filesystem_error", "details": ["disk full"]}
        assert queue.inspect_failure()["active_failure"] is not None
        queue.release_failure(session_id="session-1", sequence=active["sequence"])
        hold.join(timeout=2.0)
        assert not hold.is_alive()
        assert errors == []
        assert results[0]["artifact_status"] == "missing"
    finally:
        inspection.close(timeout=1.0)


def test_inspection_server_start_failure_when_probe_rejects_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    _, uvicorn_instances, _, _ = _install_fake_server_stack(monkeypatch, run_behaviour="already_started")

    def failing_probe(endpoint: str, *, timeout: float = 2.0) -> None:
        raise RuntimeError("probe failed")

    monkeypatch.setattr(server, "probe_mcp_endpoint", failing_probe)
    inspection = InspectionMcpServer(
        queue=FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0),
        host="127.0.0.1",
        port=41002,
    )

    with pytest.raises(DebugMcpDependencyError, match="inspection MCP server failed to initialize") as error:
        inspection.start(timeout=0.03)
    assert "probe failed" in str(error.value)
    assert inspection._server is None
    assert inspection._thread is None
    assert uvicorn_instances[0].should_exit is True


def test_inspection_server_start_failure_when_thread_exits_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, _, _ = _install_fake_server_stack(monkeypatch, run_behaviour="die_immediately")
    inspection = InspectionMcpServer(
        queue=FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0),
        host="127.0.0.1",
        port=41002,
    )

    with pytest.raises(DebugMcpDependencyError, match="inspection MCP server failed to initialize") as error:
        inspection.start(timeout=1.0)
    assert "RuntimeError" not in str(error.value)
    assert inspection._server is None


def test_inspection_server_start_with_zero_timeout_closes_threaded_server(monkeypatch: pytest.MonkeyPatch) -> None:
    _, uvicorn_instances, _, _ = _install_fake_server_stack(monkeypatch, run_behaviour="already_started")
    inspection = InspectionMcpServer(
        queue=FailureQueue(session_id="session-1", timeout_seconds=1.0, lease_seconds=1.0),
        host="127.0.0.1",
        port=41002,
    )

    with pytest.raises(DebugMcpDependencyError, match="inspection MCP server failed to initialize"):
        inspection.start(timeout=0.0)
    assert uvicorn_instances[0].should_exit is True
    assert inspection._server is None


def test_inspection_server_close_is_noop_before_start_and_can_force_exit() -> None:
    inspection = InspectionMcpServer(queue=SimpleNamespace(), host="127.0.0.1", port=41002)
    inspection.close()

    server_state = SimpleNamespace(should_exit=False, force_exit=False)

    class ForcedThread:
        def __init__(self) -> None:
            self.joins: list[float] = []

        def join(self, timeout: float) -> None:
            self.joins.append(timeout)

        def is_alive(self) -> bool:
            return not server_state.force_exit

    thread = ForcedThread()
    inspection._server = server_state
    inspection._thread = thread  # type: ignore[assignment]
    inspection.close(timeout=0.5)
    assert server_state.should_exit is True
    assert server_state.force_exit is True
    assert thread.joins == [0.5, 0.5]
    assert inspection._server is None
    assert inspection._thread is None


def test_bdd_metadata_filters_untrusted_context_fields() -> None:
    assert _bdd_metadata(None) == BddMetadata()
    assert _bdd_metadata("not-a-dict") == BddMetadata()
    assert _bdd_metadata(
        {
            "feature_path": 123,
            "feature_name": None,
            "scenario_name": ["bad"],
            "step_keyword": "When",
            "step_text": 9,
            "tags": "not-a-list",
            "outline_row": ["not", "a", "dict"],
        }
    ) == BddMetadata(step_keyword="When")
    assert _bdd_metadata(
        {
            "feature_path": "features/a.feature",
            "feature_name": "Feature A",
            "scenario_name": "Scenario A",
            "step_keyword": "Then",
            "step_text": "it works",
            "tags": ["@a", 1, None, "@b"],
            "outline_row": {"name": "alice", "count": 2, "ok": True, "tag": "@row"},
        }
    ) == BddMetadata(
        feature_path="features/a.feature",
        feature_name="Feature A",
        scenario_name="Scenario A",
        step_keyword="Then",
        step_text="it works",
        tags=["@a", "@b"],
        example_row={"name": "alice", "tag": "@row"},
    )
