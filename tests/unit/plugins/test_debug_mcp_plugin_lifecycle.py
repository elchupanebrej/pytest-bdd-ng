from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("pydantic")

from pytest_cuke.debug_mcp import plugin as debug_mcp_plugin
from pytest_cuke.debug_mcp.options import DebugMcpOptions
from pytest_cuke.debug_mcp.plugin import (
    DebugMcpPlugin,
    _artifact_root,
    _hold_slots_dir,
    _xdist_index_path,
    _xdist_workers_dir,
)
from pytest_cuke.debug_mcp.server import DebugMcpDependencyError
from pytest_cuke.debug_mcp.state import FailureQueue
from pytest_cuke.debug_mcp.xdist import XdistDiscoveryError, XdistDiscoveryIndex
from pytest_cuke.model.session_run import RunContext

pytestmark = pytest.mark.unit


class _Reporter:
    def __init__(self) -> None:
        self.lines: list[tuple[str, dict[str, Any]]] = []

    def write_line(self, line: str, **markup: Any) -> None:
        self.lines.append((line, markup))

    @property
    def text(self) -> list[str]:
        return [line for line, _ in self.lines]


def _config(
    tmp_path: Path,
    *,
    reporter: _Reporter | None = None,
    numprocesses: int | str = 0,
    cache_dir: Path | None = None,
    workerinput: dict[str, object] | None = None,
) -> SimpleNamespace:
    def get_plugin(name: str) -> Any:
        return reporter if name == "terminalreporter" else None

    config = SimpleNamespace(
        rootpath=tmp_path,
        rootdir=tmp_path,
        option=SimpleNamespace(cache_dir=cache_dir, numprocesses=numprocesses, tx=()),
        getini=lambda name: ".pytest_cache",
        pluginmanager=SimpleNamespace(get_plugin=get_plugin),
    )
    if workerinput is not None:
        config.workerinput = workerinput
    return config


def _index(config: SimpleNamespace, session_id: str) -> XdistDiscoveryIndex:
    return XdistDiscoveryIndex(
        path=_xdist_index_path(config),
        workers_dir=_xdist_workers_dir(config),
        session_id=session_id,
    )


def _generate_report(plugin: DebugMcpPlugin, item: Any, call: Any, report: Any) -> None:
    hook = plugin.pytest_runtest_makereport(item, call)
    next(hook)
    with pytest.raises(StopIteration):
        hook.send(SimpleNamespace(get_result=lambda: report))


def _join_publisher(queue: FailureQueue) -> None:
    publisher = queue._publisher
    if publisher is not None:
        publisher.join(timeout=1.0)
    assert publisher is None or not publisher.is_alive()


def test_sessionstart_ignores_other_sessions_and_closed_plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    starts: list[str] = []
    plugin._start = lambda: starts.append("start")  # type: ignore[method-assign]

    plugin.pytest_sessionstart(SimpleNamespace(config=object()))
    assert starts == []
    assert plugin.worker_id is None

    plugin._closed = True
    plugin.pytest_sessionstart(SimpleNamespace(config=config))
    assert starts == []


def test_sessionstart_marks_failed_worker_down_and_wraps_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(tmp_path, workerinput={"workerid": "gw0"})
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    marks: list[tuple[str, str]] = []

    class Index:
        def mark_worker_down(self, worker_id: str, error: str) -> None:
            marks.append((worker_id, error))

    plugin.xdist_index = Index()  # type: ignore[assignment]
    dependency_error = debug_mcp_plugin.DebugMcpDependencyError("backend missing")

    def fail_dependency() -> None:
        raise dependency_error

    plugin._start = fail_dependency  # type: ignore[method-assign]
    with pytest.raises(pytest.UsageError, match="backend missing") as error:
        plugin.pytest_sessionstart(SimpleNamespace(config=config))

    assert error.value.__cause__ is dependency_error
    assert marks == [("gw0", "backend missing")]
    assert plugin._closed is True

    suppressed_marks: list[tuple[str, str]] = []

    class FailingIndex:
        def mark_worker_down(self, worker_id: str, error: str) -> None:
            suppressed_marks.append((worker_id, error))
            raise RuntimeError("could not publish crash")

    plugin2 = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    plugin2.xdist_index = FailingIndex()  # type: ignore[assignment]
    plugin2._start = fail_dependency  # type: ignore[method-assign]
    with pytest.raises(pytest.UsageError, match="backend missing"):
        plugin2.pytest_sessionstart(SimpleNamespace(config=config))
    assert suppressed_marks == [("gw0", "backend missing")]


def test_sessionstart_preserves_usage_error_and_wraps_unexpected_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(tmp_path)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    cleanup: list[bool] = []
    plugin._cleanup = lambda *, remove_discovery: cleanup.append(remove_discovery)  # type: ignore[method-assign]
    usage_error = pytest.UsageError("already actionable")
    plugin._start = lambda: (_ for _ in ()).throw(usage_error)  # type: ignore[method-assign]

    with pytest.raises(pytest.UsageError) as raised:
        plugin.pytest_sessionstart(SimpleNamespace(config=config))
    assert raised.value is usage_error
    assert cleanup == [True]

    runtime_error = ValueError("unexpected startup failure")
    plugin2 = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    plugin2._cleanup = lambda *, remove_discovery: cleanup.append(remove_discovery)  # type: ignore[method-assign]
    plugin2._start = lambda: (_ for _ in ()).throw(runtime_error)  # type: ignore[method-assign]
    with pytest.raises(
        pytest.UsageError,
        match="could not start Debug MCP failure inspection: unexpected startup failure",
    ) as wrapped:
        plugin2.pytest_sessionstart(SimpleNamespace(config=config))
    assert wrapped.value.__cause__ is runtime_error
    assert cleanup == [True, True]


def test_failure_hold_respects_max_holds_and_skips_non_failure_reports() -> None:
    plugin = DebugMcpPlugin(
        config=SimpleNamespace(),
        options=DebugMcpOptions(enabled=True, max_holds=1),
    )
    failures: list[dict[str, Any]] = []
    plugin.queue = SimpleNamespace(hold_failure=lambda **kwargs: failures.append(kwargs))  # type: ignore[assignment]
    plugin._holds = 1
    item = SimpleNamespace(nodeid="tests/test_debug.py::test_failure", callspec=None, config=SimpleNamespace())
    call = SimpleNamespace(excinfo=SimpleNamespace(value=RuntimeError("boom")))
    report = SimpleNamespace(failed=True, when="call", longreprtext="boom")

    _generate_report(plugin, item, call, report)
    assert failures == []
    assert plugin._holds == 1

    plugin2 = DebugMcpPlugin(config=SimpleNamespace(), options=DebugMcpOptions(enabled=True))
    plugin2.queue = SimpleNamespace(hold_failure=lambda **kwargs: failures.append(kwargs))  # type: ignore[assignment]
    _generate_report(plugin2, item, call, SimpleNamespace(failed=True, when="collect", longreprtext="boom"))
    assert failures == []


def test_failure_hold_keyboard_interrupt_cleans_up_without_removing_discovery() -> None:
    plugin = DebugMcpPlugin(config=SimpleNamespace(), options=DebugMcpOptions(enabled=True))
    cleanup: list[bool] = []

    class InterruptingQueue:
        def hold_failure(self, **kwargs: Any) -> None:
            raise KeyboardInterrupt

    plugin.queue = InterruptingQueue()  # type: ignore[assignment]
    plugin._cleanup = lambda *, remove_discovery: cleanup.append(remove_discovery)  # type: ignore[method-assign]
    item = SimpleNamespace(nodeid="tests/test_debug.py::test_failure", callspec=None, config=SimpleNamespace())
    call = SimpleNamespace(excinfo=SimpleNamespace(value=RuntimeError("boom")))
    report = SimpleNamespace(failed=True, when="call", longreprtext="boom")
    hook = plugin.pytest_runtest_makereport(item, call)
    next(hook)

    with pytest.raises(KeyboardInterrupt):
        hook.send(SimpleNamespace(get_result=lambda: report))
    assert cleanup == [False]


def test_sessionfinish_and_unconfigure_cleanup_only_for_matching_config() -> None:
    config = SimpleNamespace()
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    cleanup: list[bool] = []
    plugin._cleanup = lambda *, remove_discovery: cleanup.append(remove_discovery)  # type: ignore[method-assign]

    plugin.pytest_sessionfinish(SimpleNamespace(config=object()), exitstatus=1)
    plugin.pytest_unconfigure(object())
    assert cleanup == []

    plugin.pytest_sessionfinish(SimpleNamespace(config=config), exitstatus=1)
    plugin.pytest_unconfigure(config)
    assert cleanup == [False, False]


def test_xdist_setupnodes_is_inert_when_disabled() -> None:
    plugin = DebugMcpPlugin(config=SimpleNamespace(), options=DebugMcpOptions(enabled=False))
    plugin.pytest_xdist_setupnodes([SimpleNamespace(popen=False)])


def test_configure_node_requires_controller_index_and_worker_input(tmp_path: Path) -> None:
    config = _config(tmp_path, numprocesses=2)
    disabled = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=False))
    disabled.pytest_configure_node(SimpleNamespace(workerinput={"workerid": "gw0"}))

    non_controller = DebugMcpPlugin(
        config=_config(tmp_path, numprocesses=0),
        options=DebugMcpOptions(enabled=True),
    )
    non_controller.pytest_configure_node(SimpleNamespace(workerinput={"workerid": "gw0"}))

    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    with pytest.raises(pytest.UsageError, match="worker discovery index was not initialized"):
        plugin.pytest_configure_node(SimpleNamespace(workerinput={"workerid": "gw0"}))

    plugin.xdist_index = SimpleNamespace()  # type: ignore[assignment]
    with pytest.raises(pytest.UsageError, match="has no worker input record"):
        plugin.pytest_configure_node(SimpleNamespace(workerinput=None, gateway=SimpleNamespace(id="gw0")))


def test_configure_node_publishes_worker_and_creates_hold_slots_without_registry(tmp_path: Path) -> None:
    config = _config(tmp_path, numprocesses=2)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True, max_holds=2))
    index = _index(config, plugin.root_session_id)
    index.initialize()
    plugin.xdist_index = index
    node = SimpleNamespace(workerinput={"workerid": "gw0"})

    plugin.pytest_configure_node(node)

    assert node.workerinput["cuke_debug_mcp_root_session_id"] == plugin.root_session_id
    assert "cuke_debug_mcp_registry_url" not in node.workerinput
    assert _hold_slots_dir(config, plugin.root_session_id).is_dir()
    root = json.loads(index.path.read_text(encoding="utf-8"))
    assert [worker["worker_id"] for worker in root["workers"]] == ["gw0"]
    assert root["workers"][0]["status"] == "starting"


def test_configure_node_wraps_worker_registration_failure(tmp_path: Path) -> None:
    config = _config(tmp_path, numprocesses=2)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))

    class FailingIndex:
        def register_worker(self, worker_id: str) -> None:
            raise XdistDiscoveryError(f"cannot register {worker_id}")

    plugin.xdist_index = FailingIndex()  # type: ignore[assignment]
    with pytest.raises(pytest.UsageError, match="cannot register gw0") as error:
        plugin.pytest_configure_node(SimpleNamespace(workerinput={"workerid": "gw0"}))
    assert isinstance(error.value.__cause__, XdistDiscoveryError)


def test_testnodedown_ignores_disabled_or_unmanaged_runs_and_closed_workers(tmp_path: Path) -> None:
    config = _config(tmp_path, numprocesses=2)
    disabled = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=False))
    disabled.pytest_testnodedown(SimpleNamespace(workerinput={"workerid": "gw0"}), error="crash")

    unmanaged = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    unmanaged.pytest_testnodedown(SimpleNamespace(workerinput={"workerid": "gw0"}), error="crash")

    calls: list[tuple[str, str]] = []

    class ClosedIndex:
        def worker_is_closed(self, worker_id: str) -> bool:
            calls.append(("closed", worker_id))
            return True

        def mark_worker_down(self, worker_id: str, error: str) -> None:
            calls.append(("down", worker_id))

    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    plugin.xdist_index = ClosedIndex()  # type: ignore[assignment]
    plugin.pytest_testnodedown(SimpleNamespace(workerinput={"workerid": "gw0"}), error=None)
    assert calls == [("closed", "gw0")]


def test_testnodedown_reports_publish_errors_and_respects_explicit_errors(tmp_path: Path) -> None:
    reporter = _Reporter()
    calls: list[tuple[str, str]] = []

    class FailingIndex:
        def worker_is_closed(self, worker_id: str) -> bool:
            calls.append(("closed", worker_id))
            return False

        def mark_worker_down(self, worker_id: str, error: str) -> None:
            calls.append(("down", error))
            raise XdistDiscoveryError("cannot publish crash")

    config = _config(tmp_path, numprocesses=2, reporter=reporter)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    plugin.xdist_index = FailingIndex()  # type: ignore[assignment]

    plugin.pytest_testnodedown(SimpleNamespace(workerinput={"workerid": "gw0"}), error=None)
    assert calls == [
        ("closed", "gw0"),
        ("down", "worker exited without publishing a closed discovery record"),
    ]
    assert reporter.lines == [
        ("Debug MCP worker discovery error for gw0: cannot publish crash", {"yellow": True})
    ]

    calls.clear()
    plugin.pytest_testnodedown(SimpleNamespace(workerinput={"workerid": "gw1"}), error="process died")
    assert calls == [("down", "process died")]

    calls.clear()
    quiet_config = _config(tmp_path, numprocesses=2, reporter=None)
    quiet = DebugMcpPlugin(config=quiet_config, options=DebugMcpOptions(enabled=True))
    quiet.xdist_index = FailingIndex()  # type: ignore[assignment]
    quiet.pytest_testnodedown(SimpleNamespace(workerinput={"workerid": "gw2"}), error="process died")
    assert calls == [("down", "process died")]


def test_acquire_hold_enforces_local_limit_and_worker_slot_files(tmp_path: Path) -> None:
    local = DebugMcpPlugin(config=SimpleNamespace(), options=DebugMcpOptions(enabled=True, max_holds=2))
    assert local._acquire_hold() is True
    local._holds = 2
    assert local._acquire_hold() is False

    config = _config(tmp_path)
    worker = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True, max_holds=2))
    worker.worker_id = "gw0"
    worker.root_session_id = "root-session"
    assert worker._acquire_hold() is True
    assert worker._acquire_hold() is True
    assert worker._acquire_hold() is False
    slots = _hold_slots_dir(config, "root-session")
    assert sorted(path.name for path in slots.iterdir()) == ["0", "1"]


def test_acquire_hold_falls_back_to_local_count_when_slots_are_unwritable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("file", encoding="utf-8")
    config = _config(tmp_path)
    monkeypatch.setattr(
        debug_mcp_plugin,
        "_hold_slots_dir",
        lambda config, root_session_id: blocker / "nested" / root_session_id,
    )
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True, max_holds=1))
    plugin.worker_id = "gw0"
    plugin.root_session_id = "root-session"

    assert plugin._acquire_hold() is True
    plugin._holds = 1
    assert plugin._acquire_hold() is False


def test_start_dispatches_controller_and_worker_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = DebugMcpPlugin(config=SimpleNamespace(), options=DebugMcpOptions(enabled=True))
    calls: list[str] = []
    plugin._start_xdist_controller = lambda: calls.append("controller")  # type: ignore[method-assign]
    plugin._start_xdist_worker = lambda: calls.append("worker")  # type: ignore[method-assign]
    plugin._xdist_controller = True
    plugin._start()
    assert calls == ["controller"]

    plugin2 = DebugMcpPlugin(config=SimpleNamespace(), options=DebugMcpOptions(enabled=True))
    plugin2._start_xdist_controller = lambda: calls.append("controller2")  # type: ignore[method-assign]
    plugin2._start_xdist_worker = lambda: calls.append("worker2")  # type: ignore[method-assign]
    plugin2.worker_id = "gw0"
    plugin2._start()
    assert calls == ["controller", "worker2"]


def test_xdist_controller_start_publishes_index_and_starts_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reporter = _Reporter()
    config = _config(tmp_path, numprocesses=2, reporter=reporter)
    plugin = DebugMcpPlugin(
        config=config,
        options=DebugMcpOptions(enabled=True, registry=("controller", 8890), redact_patterns=("token",)),
    )
    checks: list[str] = []
    registry_kwargs: dict[str, Any] = {}

    def fake_registry(**kwargs: Any) -> SimpleNamespace:
        registry_kwargs.update(kwargs)
        return SimpleNamespace(url="http://controller:8890")

    monkeypatch.setattr(debug_mcp_plugin, "ensure_optional_dependencies", lambda: checks.append("deps"))
    monkeypatch.setattr(debug_mcp_plugin, "start_registry", fake_registry)

    plugin._start_xdist_controller()

    assert checks == ["deps"]
    assert plugin.xdist_index is not None
    assert _xdist_index_path(config).exists()
    assert registry_kwargs == {
        "host": "controller",
        "port": 8890,
        "index": plugin.xdist_index,
        "session_id": plugin.root_session_id,
        "redact_patterns": ("token",),
    }
    assert plugin.registry is not None
    assert plugin.registry.url == "http://controller:8890"
    assert any("Debug MCP worker discovery index:" in line for line in reporter.text)
    assert "Debug MCP discovery registry: http://controller:8890" in reporter.text


def test_xdist_controller_start_covers_optional_reporting_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(debug_mcp_plugin, "ensure_optional_dependencies", lambda: None)
    monkeypatch.setattr(
        debug_mcp_plugin,
        "start_registry",
        lambda **kwargs: SimpleNamespace(url="http://controller:8890"),
    )

    quiet_config = _config(tmp_path / "quiet", numprocesses=2, reporter=None)
    quiet = DebugMcpPlugin(config=quiet_config, options=DebugMcpOptions(enabled=True, registry=("controller", 8890)))
    quiet._start_xdist_controller()
    assert quiet.registry is not None

    reporter = _Reporter()
    local_config = _config(tmp_path / "local", numprocesses=2, reporter=reporter)
    local = DebugMcpPlugin(config=local_config, options=DebugMcpOptions(enabled=True))
    local._start_xdist_controller()
    assert local.registry is None
    assert any("Debug MCP worker discovery index:" in line for line in reporter.text)
    assert not any("discovery registry" in line for line in reporter.text)


def test_xdist_controller_start_wraps_index_and_registry_bind_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(debug_mcp_plugin, "ensure_optional_dependencies", lambda: None)
    blocked_config = _config(tmp_path / "blocked", numprocesses=2)
    blocked_workers = _xdist_workers_dir(blocked_config)
    blocked_workers.parent.mkdir(parents=True)
    blocked_workers.write_text("not a directory", encoding="utf-8")
    blocked = DebugMcpPlugin(config=blocked_config, options=DebugMcpOptions(enabled=True))
    with pytest.raises(DebugMcpDependencyError, match="could not create worker discovery workers directory"):
        blocked._start_xdist_controller()

    config = _config(tmp_path / "registry", numprocesses=2)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True, registry=("controller", 8890)))

    def fail_bind(**kwargs: Any) -> None:
        raise OSError("address already in use")

    monkeypatch.setattr(debug_mcp_plugin, "start_registry", fail_bind)
    with pytest.raises(DebugMcpDependencyError, match="cannot bind port 8890") as error:
        plugin._start_xdist_controller()
    assert "Choose a free port" in str(error.value)
    assert isinstance(error.value.__cause__, OSError)


def test_xdist_worker_requires_identity_and_supports_local_filesystem(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = DebugMcpPlugin(config=_config(tmp_path), options=DebugMcpOptions(enabled=True))
    missing.worker_id = None
    with pytest.raises(DebugMcpDependencyError, match="identity is missing"):
        missing._start_xdist_worker()

    config = _config(tmp_path, workerinput={"cuke_debug_mcp_root_session_id": "root-session"})
    local_index = _index(config, "root-session")
    local_index.initialize()
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    plugin.worker_id = "gw0"
    started: list[dict[str, Any]] = []
    plugin._start_services = lambda **kwargs: started.append(kwargs)  # type: ignore[method-assign]

    plugin._start_xdist_worker()

    assert plugin.discovery_relay is None
    assert plugin.xdist_index is not None
    assert plugin.xdist_index.session_id == "root-session"
    assert len(started) == 1
    keyword_args = started[0]
    assert keyword_args["discovery_path"] == plugin.xdist_index.worker_path("gw0")
    assert keyword_args["worker_id"] == "gw0"
    assert keyword_args["root_session_id"] == "root-session"
    record = {
        "root_session_id": "root-session",
        "worker_id": "gw0",
        "session_id": "worker-session",
        "status": "waiting",
        "debugger_endpoint": "http://127.0.0.1:41001/mcp",
        "inspection_endpoint": "http://127.0.0.1:41002/mcp",
        "active_failure": None,
        "last_release": None,
    }
    keyword_args["on_publish"](record)
    root = json.loads(local_index.path.read_text(encoding="utf-8"))
    assert [worker["worker_id"] for worker in root["workers"]] == ["gw0"]
    keyword_args["on_remove"]("gw0")
    assert json.loads(local_index.path.read_text(encoding="utf-8"))["workers"] == []


def test_start_services_wires_auto_ports_artifacts_queue_and_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reporter = _Reporter()
    config = _config(tmp_path, reporter=reporter)
    plugin = DebugMcpPlugin(
        config=config,
        options=DebugMcpOptions(enabled=True, timeout_seconds=3.0, lease_seconds=2.0, redact_patterns=("secret",)),
    )
    monkeypatch.setattr(debug_mcp_plugin, "ensure_optional_dependencies", lambda: None)
    allocations: list[tuple[str, set[int] | None]] = []
    ports = iter([41001, 41002])

    def allocate(host: str, *, excluding: set[int] | None = None) -> int:
        allocations.append((host, excluding))
        return next(ports)

    monkeypatch.setattr(debug_mcp_plugin, "allocate_port", allocate)
    inspections: list[Any] = []
    debuggers: list[Any] = []

    class FakeInspection:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.endpoint = f"http://{kwargs['host']}:{kwargs['port']}/mcp"
            self.started = False
            inspections.append(self)

        def start(self) -> None:
            self.started = True

        def close(self) -> None:
            self.started = False

    class FakeDebugger:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.endpoint = f"http://{kwargs['host']}:{kwargs['port']}/mcp"
            self.process = SimpleNamespace(pid=4321)
            self.started = False
            debuggers.append(self)

        def start(self) -> None:
            self.started = True

        def close(self) -> None:
            self.started = False

    monkeypatch.setattr(debug_mcp_plugin, "InspectionMcpServer", FakeInspection)
    monkeypatch.setattr(debug_mcp_plugin, "DebuggerMcpProcess", FakeDebugger)
    discovery_path = tmp_path / "discovery" / "session.json"

    plugin._start_services(discovery_path=discovery_path)

    assert allocations == [("127.0.0.1", None), ("127.0.0.1", {41001})]
    assert plugin.artifact_sink is not None
    assert plugin.queue is not None
    assert plugin.inspection is inspections[0]
    assert plugin.debugger is debuggers[0]
    session_id = plugin.queue.session_id
    assert plugin.artifact_sink.root == _artifact_root(config, None, session_id)
    assert plugin.queue.timeout_seconds == 3.0
    assert plugin.queue.lease_seconds == 2.0
    assert inspections[0].kwargs == {
        "queue": plugin.queue,
        "host": "127.0.0.1",
        "port": 41002,
        "artifact_sink": plugin.artifact_sink,
        "pluginmanager": config.pluginmanager,
        "advertise_host": "127.0.0.1",
    }
    assert inspections[0].started is True
    assert debuggers[0].kwargs == {
        "host": "127.0.0.1",
        "port": 41001,
        "inspection_endpoint": inspections[0].endpoint,
        "advertise_host": "127.0.0.1",
    }
    assert debuggers[0].started is True
    record = json.loads(discovery_path.read_text(encoding="utf-8"))
    assert record["session_id"] == session_id
    assert record["debugger_endpoint"] == debuggers[0].endpoint
    assert record["inspection_endpoint"] == inspections[0].endpoint
    assert record["debugger_pid"] == 4321
    assert record["status"] == "waiting"
    assert f"Debug MCP session: {session_id} (waiting)" in reporter.text
    assert f"Debug MCP debugger: {debuggers[0].endpoint}" in reporter.text
    assert f"Debug MCP inspection: {inspections[0].endpoint}" in reporter.text
    assert f"Debug MCP discovery: {discovery_path}" in reporter.text

    plugin._cleanup(remove_discovery=False)
    _join_publisher(plugin.queue)
    assert plugin.queue._closed is True


def test_start_services_uses_fixed_debugger_port_and_worker_callbacks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(tmp_path, reporter=None)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True, port=42001))
    monkeypatch.setattr(debug_mcp_plugin, "ensure_optional_dependencies", lambda: None)
    allocations: list[tuple[str, set[int] | None]] = []

    def allocate(host: str, *, excluding: set[int] | None = None) -> int:
        allocations.append((host, excluding))
        return 42002

    monkeypatch.setattr(debug_mcp_plugin, "allocate_port", allocate)
    debuggers: list[Any] = []

    class FakeInspection:
        def __init__(self, **kwargs: Any) -> None:
            self.endpoint = f"http://{kwargs['host']}:{kwargs['port']}/mcp"
            self.started = False

        def start(self) -> None:
            self.started = True

        def close(self) -> None:
            self.started = False

    class FakeDebugger:
        def __init__(self, **kwargs: Any) -> None:
            self.endpoint = f"http://{kwargs['host']}:{kwargs['port']}/mcp"
            self.process = None
            self.started = False
            debuggers.append(self)

        def start(self) -> None:
            self.started = True

        def close(self) -> None:
            self.started = False

    monkeypatch.setattr(debug_mcp_plugin, "InspectionMcpServer", FakeInspection)
    monkeypatch.setattr(debug_mcp_plugin, "DebuggerMcpProcess", FakeDebugger)
    published: list[dict[str, Any]] = []
    removed: list[str] = []

    plugin._start_services(
        discovery_path=None,
        worker_id="gw0",
        root_session_id="root-1",
        on_publish=published.append,
        on_remove=removed.append,
    )

    assert allocations == [("127.0.0.1", {42001})]
    assert plugin.debugger is debuggers[0]
    assert debuggers[0].endpoint == "http://127.0.0.1:42001/mcp"
    assert plugin.inspection is not None
    assert plugin.inspection.endpoint == "http://127.0.0.1:42002/mcp"
    assert plugin.queue is not None
    assert plugin.artifact_sink is not None
    assert plugin.artifact_sink.root == _artifact_root(config, None, plugin.queue.session_id, worker_id="gw0")
    assert len(published) == 1
    record = published[0]
    assert record["worker_id"] == "gw0"
    assert record["root_session_id"] == "root-1"
    assert record["debugger_pid"] == 0
    assert record["debugger_endpoint"] == debuggers[0].endpoint
    assert record["inspection_endpoint"] == plugin.inspection.endpoint
    assert plugin.discovery is not None and plugin.discovery.path is None

    plugin._cleanup(remove_discovery=False)
    _join_publisher(plugin.queue)


def test_session_id_uses_run_context_unless_worker_gets_unique_identity() -> None:
    config = SimpleNamespace()
    context = RunContext.from_config(config)
    context.run_id = "run-context-42"
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    assert plugin._session_id() == "run-context-42"

    plugin.worker_id = "gw0"
    worker_session = plugin._session_id()
    assert worker_session != "run-context-42"
    assert re.fullmatch(r"[0-9a-f]{32}", worker_session)

    standalone_config = SimpleNamespace()
    standalone = DebugMcpPlugin(config=standalone_config, options=DebugMcpOptions(enabled=True))
    standalone_session = standalone._session_id()
    assert re.fullmatch(r"[0-9a-f]{32}", standalone_session)


def test_announce_handles_missing_reporter_relay_and_minimal_plugin_state() -> None:
    class Reporter:
        def __init__(self) -> None:
            self.lines: list[str] = []

        def write_line(self, line: str, **markup: object) -> None:
            self.lines.append(line)

    quiet = DebugMcpPlugin(
        config=SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: None)),
        options=DebugMcpOptions(enabled=True),
    )
    quiet.queue = SimpleNamespace(session_id="session-1")  # type: ignore[assignment]
    quiet._announce()

    lines: list[str] = []
    config = SimpleNamespace(
        pluginmanager=SimpleNamespace(
            get_plugin=lambda name: SimpleNamespace(write_line=lambda line, **kwargs: lines.append(line))
        )
    )
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    plugin.queue = SimpleNamespace(session_id="session-2")  # type: ignore[assignment]
    plugin.debugger = SimpleNamespace(endpoint="http://127.0.0.1:41001/mcp")  # type: ignore[assignment]
    plugin.inspection = SimpleNamespace(endpoint="http://127.0.0.1:41002/mcp")  # type: ignore[assignment]
    plugin.discovery = SimpleNamespace(path=None)  # type: ignore[assignment]
    plugin.discovery_relay = SimpleNamespace(label="controller:8890")  # type: ignore[assignment]

    plugin._announce()
    assert "Debug MCP session: session-2 (waiting)" in lines
    assert "Debug MCP debugger: http://127.0.0.1:41001/mcp" in lines
    assert "Debug MCP inspection: http://127.0.0.1:41002/mcp" in lines
    assert "Debug MCP discovery relay: controller:8890" in lines
    assert not any(line.startswith("Debug MCP discovery:") for line in lines)

    lines.clear()
    plugin.discovery_relay = None
    plugin._announce()
    assert not any("discovery" in line for line in lines)

    lines.clear()
    plugin.debugger = None
    plugin.inspection = None
    plugin.discovery = None
    plugin._announce()
    assert lines == ["Debug MCP session: session-2 (waiting)"]


def test_publish_state_handles_missing_discovery_and_reporter() -> None:
    plugin = DebugMcpPlugin(
        config=SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: None)),
        options=DebugMcpOptions(enabled=True),
    )
    plugin._publish_state({"status": "holding_failure", "active_failure": {"sequence": 1}})

    class Discovery:
        def __init__(self) -> None:
            self.states: list[dict[str, Any]] = []

        def publish_queue_state(self, state: dict[str, Any]) -> None:
            self.states.append(state)

    reporter = _Reporter()
    plugin2 = DebugMcpPlugin(
        config=SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: reporter)),
        options=DebugMcpOptions(enabled=True),
    )
    discovery = Discovery()
    plugin2.discovery = discovery  # type: ignore[assignment]
    plugin2._publish_state({"status": "waiting", "active_failure": None})
    assert discovery.states[0]["status"] == "waiting"
    assert reporter.lines == []

    plugin._warn_publish_failure(RuntimeError("publish failed"))
    assert plugin._publish_error_reported is True


def test_cleanup_removes_discovery_collects_errors_and_stops_registry(tmp_path: Path) -> None:
    reporter = _Reporter()
    config = _config(tmp_path, reporter=reporter)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    events: list[str] = []

    class FailingDebugger:
        def close(self) -> None:
            events.append("debugger.close")
            raise RuntimeError("debugger stuck")

    class Inspection:
        def close(self) -> None:
            events.append("inspection.close")

    class FailingQueue:
        def close(self) -> None:
            events.append("queue.close")
            raise RuntimeError("queue close failed")

        @property
        def last_release(self) -> None:
            return {"reason": "explicit"}

    class FailingDiscovery:
        def remove(self) -> None:
            events.append("discovery.remove")
            raise RuntimeError("discovery remove failed")

        def close(self, last_release: object) -> None:
            events.append("discovery.close")

    class FailingIndex:
        def remove(self) -> None:
            events.append("index.remove")
            raise RuntimeError("index remove failed")

        def close(self) -> None:
            events.append("index.close")

    class FailingRegistry:
        def stop(self) -> None:
            events.append("registry.stop")
            raise RuntimeError("registry stop failed")

    slots = _hold_slots_dir(config, plugin.root_session_id)
    slots.mkdir(parents=True)
    (slots / "0").write_text("", encoding="utf-8")
    plugin.debugger = FailingDebugger()  # type: ignore[assignment]
    plugin.inspection = Inspection()  # type: ignore[assignment]
    plugin.queue = FailingQueue()  # type: ignore[assignment]
    plugin.discovery = FailingDiscovery()  # type: ignore[assignment]
    plugin._xdist_controller = True
    plugin.xdist_index = FailingIndex()  # type: ignore[assignment]
    plugin.registry = FailingRegistry()  # type: ignore[assignment]

    plugin._cleanup(remove_discovery=True)

    assert plugin._closed is True
    assert events == [
        "debugger.close",
        "inspection.close",
        "queue.close",
        "discovery.remove",
        "index.remove",
        "registry.stop",
    ]
    assert plugin.registry is None
    assert not slots.exists()
    assert reporter.lines == [
        ("Debug MCP shutdown warning: debugger stuck", {"yellow": True}),
    ]

    plugin._cleanup(remove_discovery=True)
    assert events == [
        "debugger.close",
        "inspection.close",
        "queue.close",
        "discovery.remove",
        "index.remove",
        "registry.stop",
    ]


def test_cleanup_close_path_passes_last_release_and_handles_empty_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reporter = _Reporter()
    config = _config(tmp_path, reporter=reporter)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    events: list[Any] = []

    class Queue:
        @property
        def last_release(self) -> dict[str, Any]:
            return {"sequence": 7, "reason": "explicit"}

        def close(self) -> None:
            events.append("queue.close")

    class Discovery:
        def remove(self) -> None:
            events.append("discovery.remove")

        def close(self, last_release: Any) -> None:
            events.append(("discovery.close", last_release))

    class Index:
        def remove(self) -> None:
            events.append("index.remove")

        def close(self) -> None:
            events.append("index.close")

    class Registry:
        def stop(self) -> None:
            events.append("registry.stop")

    plugin.queue = Queue()  # type: ignore[assignment]
    plugin.discovery = Discovery()  # type: ignore[assignment]
    plugin._xdist_controller = True
    plugin.xdist_index = Index()  # type: ignore[assignment]
    plugin.registry = Registry()  # type: ignore[assignment]

    plugin._cleanup(remove_discovery=False)

    assert events == [
        "queue.close",
        ("discovery.close", {"sequence": 7, "reason": "explicit"}),
        "index.close",
        "registry.stop",
    ]
    assert plugin.registry is None
    assert reporter.lines == []

    empty_config = _config(tmp_path / "empty", reporter=None)
    empty = DebugMcpPlugin(config=empty_config, options=DebugMcpOptions(enabled=True))
    empty._xdist_controller = True
    empty._cleanup(remove_discovery=False)
    assert empty._closed is True


def test_cleanup_reports_xdist_close_errors_and_handles_missing_reporter(tmp_path: Path) -> None:
    reporter = _Reporter()
    config = _config(tmp_path, reporter=reporter)
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))

    class FailingIndex:
        def close(self) -> None:
            raise RuntimeError("index close failed")

    plugin._xdist_controller = True
    plugin.xdist_index = FailingIndex()  # type: ignore[assignment]
    plugin._cleanup(remove_discovery=False)
    assert reporter.lines == [("Debug MCP shutdown warning: index close failed", {"yellow": True})]

    quiet = DebugMcpPlugin(
        config=SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: None)),
        options=DebugMcpOptions(enabled=True),
    )

    class FailingDebugger:
        def close(self) -> None:
            raise RuntimeError("debugger close failed")

    quiet.debugger = FailingDebugger()  # type: ignore[assignment]
    quiet._cleanup(remove_discovery=False)
    assert quiet._closed is True
