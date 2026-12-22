from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from pytest_cuke.debug_mcp import backend

pytestmark = pytest.mark.unit


def _install_mcp_modules(monkeypatch: pytest.MonkeyPatch, session: Any) -> list[tuple[str, dict[str, Any]]]:
    stream_calls: list[tuple[str, dict[str, Any]]] = []

    class AsyncContext:
        def __init__(self, value: Any) -> None:
            self.value = value

        async def __aenter__(self) -> Any:
            return self.value

        async def __aexit__(self, *args: object) -> bool:
            return False

    def streamable_http_client(endpoint: str, **kwargs: Any) -> AsyncContext:
        stream_calls.append((endpoint, kwargs))
        return AsyncContext((object(), object(), "session-id"))

    class ClientSession:
        def __init__(self, read_stream: Any, write_stream: Any) -> None:
            self.read_stream = read_stream
            self.write_stream = write_stream

        async def __aenter__(self) -> Any:
            return session

        async def __aexit__(self, *args: object) -> bool:
            return False

    mcp = ModuleType("mcp")
    mcp.ClientSession = ClientSession
    client_package = ModuleType("mcp.client")
    streamable = ModuleType("mcp.client.streamable_http")
    streamable.streamable_http_client = streamable_http_client
    client_package.streamable_http = streamable
    mcp.client = client_package
    monkeypatch.setitem(sys.modules, "mcp", mcp)
    monkeypatch.setitem(sys.modules, "mcp.client", client_package)
    monkeypatch.setitem(sys.modules, "mcp.client.streamable_http", streamable)
    return stream_calls


class _Session:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.initialized = False

    async def initialize(self) -> None:
        self.initialized = True

    async def call_tool(self, name: str, arguments: dict[str, object]) -> Any:
        self.calls.append((name, arguments))
        return self.result


def test_main_reports_missing_mcp_pdb_optional_dependency(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setitem(sys.modules, "mcp_pdb", None)
    with pytest.raises(SystemExit) as exc:
        backend.main(
            [
                "--host",
                "127.0.0.1",
                "--port",
                "41001",
                "--inspection-url",
                "http://127.0.0.1:41002/mcp",
            ]
        )
    assert exc.value.code == 2
    assert "requires pytest-cuke[debug-mcp]" in capsys.readouterr().err


def test_continue_command_logs_inspection_failure_and_still_runs_command(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Server:
        def __init__(self) -> None:
            self.tools = {"send_pdb_command": self.original}
            self.added: dict[str, Any] = {}

        def original(self, command: str) -> str:
            """Send a command to the debugger."""
            return f"sent: {command}"

        def remove_tool(self, name: str) -> None:
            del self.tools[name]

        def add_tool(self, function: Any, **kwargs: Any) -> None:
            self.tools[str(kwargs["name"])] = function
            self.added = kwargs

    server = Server()

    def fail_inspection(url: str) -> None:
        raise RuntimeError("inspection unavailable")

    monkeypatch.setattr(backend, "_active_failure", fail_inspection)
    backend.install_debugger_continuation(server, server.original, "http://127.0.0.1:41002/mcp")
    tool = server.tools["send_pdb_command"]

    assert tool(" Continue ") == "sent:  Continue "
    error = capsys.readouterr().err
    assert "could not inspect the active failure before debugger continuation" in error
    assert "inspection unavailable" in error
    assert server.added["name"] == "send_pdb_command"


def test_continue_command_with_non_string_debugger_response_does_not_schedule_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = object()
    timers: list[Any] = []

    class Timer:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            timers.append(self)

        def start(self) -> None:
            return None

    class Server:
        def __init__(self) -> None:
            self.tools = {"send_pdb_command": self.original}
            self.added: dict[str, Any] = {}

        def original(self, command: str) -> object:
            return response

        def remove_tool(self, name: str) -> None:
            del self.tools[name]

        def add_tool(self, function: Any, **kwargs: Any) -> None:
            self.tools[str(kwargs["name"])] = function
            self.added = kwargs

    server = Server()
    monkeypatch.setattr(backend, "_active_failure", lambda url: ("session-1", 3))
    monkeypatch.setattr(backend.threading, "Timer", Timer)
    backend.install_debugger_continuation(server, server.original, "http://127.0.0.1:41002/mcp")
    tool = server.tools["send_pdb_command"]

    assert tool("c") is response
    assert timers == []


def test_release_after_continuation_logs_invalid_and_failed_releases(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []

    def invalid_release(endpoint: str, name: str, arguments: dict[str, object]) -> dict[str, object]:
        calls.append((endpoint, name, arguments))
        return {"released": False, "reason": "explicit"}

    monkeypatch.setattr(backend, "_call_inspection_tool", invalid_release)
    backend._release_after_continuation("http://127.0.0.1:41002/mcp", "session-1", 4)
    error = capsys.readouterr().err
    assert "could not release the active failure after debugger continuation" in error
    assert "invalid release result" in error
    assert calls == [
        (
            "http://127.0.0.1:41002/mcp",
            "release_failure",
            {"session_id": "session-1", "sequence": 4, "reason": "debugger_continuation"},
        )
    ]

    def failing_release(endpoint: str, name: str, arguments: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("network down")

    monkeypatch.setattr(backend, "_call_inspection_tool", failing_release)
    backend._release_after_continuation("http://127.0.0.1:41002/mcp", "session-1", 4)
    error = capsys.readouterr().err
    assert "could not release the active failure after debugger continuation" in error
    assert "network down" in error


def test_call_inspection_tool_uses_structured_content(monkeypatch: pytest.MonkeyPatch) -> None:
    result = SimpleNamespace(isError=False, structuredContent={"released": True}, content=[])
    session = _Session(result)
    stream_calls = _install_mcp_modules(monkeypatch, session)

    payload = backend._call_inspection_tool(
        "http://127.0.0.1:41002/mcp",
        "release_failure",
        {"session_id": "session-1", "sequence": 2, "reason": "debugger_continuation"},
    )

    assert payload == {"released": True}
    assert session.initialized is True
    assert session.calls == [
        (
            "release_failure",
            {"session_id": "session-1", "sequence": 2, "reason": "debugger_continuation"},
        )
    ]
    assert stream_calls == [
        ("http://127.0.0.1:41002/mcp", {"terminate_on_close": False}),
    ]


def test_call_inspection_tool_parses_json_text_content_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    result = SimpleNamespace(
        isError=False,
        structuredContent=None,
        content=[
            SimpleNamespace(text=None),
            SimpleNamespace(text="not json"),
            SimpleNamespace(text='["a", "list"]'),
            SimpleNamespace(text='{"ok": true}'),
        ],
    )
    session = _Session(result)
    _install_mcp_modules(monkeypatch, session)

    assert backend._call_inspection_tool("http://127.0.0.1:41002/mcp", "inspect_failure", {}) == {"ok": True}


def test_call_inspection_tool_reports_tool_errors_and_missing_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    error_result = SimpleNamespace(isError=True, structuredContent=None, content=[])
    _install_mcp_modules(monkeypatch, _Session(error_result))
    with pytest.raises(RuntimeError, match="inspection tool 'inspect_failure' failed"):
        backend._call_inspection_tool("http://127.0.0.1:41002/mcp", "inspect_failure", {})

    empty_result = SimpleNamespace(isError=False, structuredContent="not a dict", content=[])
    _install_mcp_modules(monkeypatch, _Session(empty_result))
    with pytest.raises(RuntimeError, match="returned no structured JSON"):
        backend._call_inspection_tool("http://127.0.0.1:41002/mcp", "inspect_failure", {})


def test_configure_transport_security_handles_ipv6_and_missing_settings() -> None:
    missing = SimpleNamespace(transport_security=None)
    backend._configure_transport_security(missing, host="::1", port=41001)
    assert missing.transport_security is None

    for host in ("::1", "[::1]"):
        security = SimpleNamespace(allowed_hosts=[], allowed_origins=[])
        settings = SimpleNamespace(transport_security=security)
        backend._configure_transport_security(settings, host=host, port=41001)
        assert security.allowed_hosts == ["[::1]:41001"]
        assert security.allowed_origins == ["http://[::1]:41001"]


def test_backend_module_entrypoint_runs_main(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Server:
        def __init__(self) -> None:
            self.settings = SimpleNamespace(host=None, port=None)
            self.tools = {"send_pdb_command": self.original}
            self.added: dict[str, Any] = {}
            self.run_transports: list[str] = []

        def original(self, command: str) -> str:
            """Send a command."""
            return command

        def remove_tool(self, name: str) -> None:
            del self.tools[name]

        def add_tool(self, function: Any, **kwargs: Any) -> None:
            self.tools[str(kwargs["name"])] = function
            self.added = kwargs

        def run(self, *, transport: str) -> None:
            self.run_transports.append(transport)

    server = Server()
    package = ModuleType("mcp_pdb")
    package.main = lambda: None  # type: ignore[attr-defined]
    debugger = ModuleType("mcp_pdb.main")
    debugger.mcp = server  # type: ignore[attr-defined]
    debugger.send_pdb_command = server.original  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp_pdb", package)
    monkeypatch.setitem(sys.modules, "mcp_pdb.main", debugger)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "pytest-cuke-debugger-mcp",
            "--host",
            "127.0.0.1",
            "--port",
            "41001",
            "--inspection-url",
            "http://127.0.0.1:41002/mcp",
        ],
    )

    source_path = Path(backend.__file__)
    compiled = compile(source_path.read_text(encoding="utf-8"), str(source_path), "exec")
    with pytest.raises(SystemExit) as exc:
        exec(compiled, {"__name__": "__main__"})

    assert exc.value.code == 0
    assert server.settings.host == "127.0.0.1"
    assert server.settings.port == 41001
    assert server.run_transports == ["streamable-http"]
    assert server.added["name"] == "send_pdb_command"
