from __future__ import annotations

import errno
import queue
import subprocess
import sys
from collections import UserDict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pytest_cuke import formatter_runtime
from pytest_cuke.formatter_api import FormatterAsset, FormatterRequest
from pytest_cuke.formatter_runtime import FormatterRuntimeError, FormatterSession
from pytest_cuke.model.message_types import (
    Envelope,
    ExternalAttachment,
    TestRunFinished,
    TestRunStarted,
    Timestamp,
    message_to_dict,
)

TestRunStarted.__test__ = False
TestRunFinished.__test__ = False


class _PluginManager:
    def __init__(self, plugins: dict[str, object] | None = None) -> None:
        self.plugins = plugins or {}

    def get_plugin(self, name: str) -> object | None:
        return self.plugins.get(name)


def _config(plugins: dict[str, object] | None = None) -> SimpleNamespace:
    return SimpleNamespace(pluginmanager=_PluginManager(plugins))


def _request(
    tmp_path: Path,
    code: str = "pass",
    *,
    name: str = "test-formatter",
    output: str | None = None,
    timeout: float = 1.0,
    assets: tuple[FormatterAsset, ...] = (),
) -> FormatterRequest:
    return FormatterRequest(
        name=name,
        command=(sys.executable, "-c", code),
        output_path=tmp_path / output if output is not None else None,
        working_directory=tmp_path,
        timeout_seconds=timeout,
        runtime_assets=assets,
    )


def _started_wire() -> dict[str, Any]:
    return message_to_dict(
        Envelope(test_run_started=TestRunStarted(id="run-1", timestamp=Timestamp(seconds=1, nanos=0)))
    )


def _finished_wire() -> dict[str, Any]:
    return message_to_dict(
        Envelope(
            test_run_finished=TestRunFinished(
                success=True,
                timestamp=Timestamp(seconds=2, nanos=0),
                test_run_started_id="run-1",
            )
        )
    )


def _process(tmp_path: Path, *, label: str = "live formatter", **kwargs: Any) -> formatter_runtime._FormatterProcess:
    return formatter_runtime._FormatterProcess(
        _request(tmp_path, **kwargs), config=_config(), label=label
    )


class _CloseRecorder:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        if self.error is not None:
            raise self.error


class _FakeStdin:
    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.writes: list[bytes] = []
        self.close_calls = 0

    def write(self, data: memoryview) -> int:
        self.writes.append(bytes(data))
        if self.error is not None:
            raise self.error
        return self.result

    def close(self) -> None:
        self.close_calls += 1


def test_terminal_relay_uses_terminal_reporter_writers_and_sys_stderr_fallback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    reporter = SimpleNamespace(
        lines=[],
        newline_calls=0,
        write=lambda text, flush=True: reporter.lines.append((text, flush)),
        write_err=lambda text, flush=True: reporter.lines.append(("err:" + text, flush)),
    )
    reporter.ensure_newline = lambda: setattr(reporter, "newline_calls", reporter.newline_calls + 1)
    relay = formatter_runtime._TerminalOutputRelay(_config({"terminalreporter": reporter}))

    relay.write("out\n", stderr=False)
    relay.write("err\n", stderr=True)
    relay.write("", stderr=False)

    assert reporter.lines == [("out\n", True), ("err:err\n", True)]
    assert reporter.newline_calls == 1

    fallback = SimpleNamespace(
        newline_calls=0,
        write=lambda text, flush=True: (_ for _ in ()).throw(AssertionError("stdout writer must not be used")),
    )
    fallback.ensure_newline = lambda: setattr(fallback, "newline_calls", fallback.newline_calls + 1)
    relay = formatter_runtime._TerminalOutputRelay(_config({"terminalreporter": fallback}))

    relay.write("stderr fallback\n", stderr=True)

    assert fallback.newline_calls == 1
    assert "stderr fallback\n" in capsys.readouterr().err


def test_terminal_relay_bypasses_capture_through_tee_streams(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    writes: list[str] = []
    flush_calls: list[str] = []

    class Tee:
        def write(self, text: str) -> None:
            writes.append(text)

        def flush(self) -> None:
            flush_calls.append("flush")

    capture_manager = SimpleNamespace(
        _global_capturing=SimpleNamespace(out=SimpleNamespace(_other=Tee())),
        is_capturing=lambda: "global",
    )
    reporter = SimpleNamespace(currentfspath=None, write=lambda *args, **kwargs: None)
    relay = formatter_runtime._TerminalOutputRelay(
        _config({"capturemanager": capture_manager, "terminalreporter": reporter}),
        bypass_capture=True,
    )

    relay.write("tee output", stderr=False)

    assert writes == ["tee output"]
    assert flush_calls == ["flush"]

    direct_writes: list[str] = []
    direct_capture = SimpleNamespace(
        _global_capturing=SimpleNamespace(
            err=SimpleNamespace(_other=SimpleNamespace(write=direct_writes.append, flush=None))
        ),
        is_capturing=lambda: "global",
    )
    relay = formatter_runtime._TerminalOutputRelay(_config({"capturemanager": direct_capture}), bypass_capture=True)

    relay.write("stderr tee", stderr=True)

    assert direct_writes == ["stderr tee"]
    assert capsys.readouterr().err == ""

    missing_writer_capture = SimpleNamespace(
        _global_capturing=SimpleNamespace(out=SimpleNamespace(_other=object())),
        is_capturing=lambda: "no",
    )
    relay = formatter_runtime._TerminalOutputRelay(
        _config({"capturemanager": missing_writer_capture}), bypass_capture=True
    )

    assert relay._original_capture_writer(stderr=False) is None
    relay.write("stdout fallback", stderr=False)

    assert "stdout fallback" in capsys.readouterr().out


def test_terminal_relay_handles_missing_config_and_capture_manager(
    capsys: pytest.CaptureFixture[str],
) -> None:
    relay = formatter_runtime._TerminalOutputRelay(None, bypass_capture=True)

    assert relay._original_capture_writer(stderr=False) is None
    assert relay._capture_is_active() is False
    relay.write("no config output", stderr=False)

    assert "no config output" in capsys.readouterr().out

    no_capture_manager = SimpleNamespace(pluginmanager=_PluginManager())
    relay = formatter_runtime._TerminalOutputRelay(no_capture_manager, bypass_capture=True)

    assert relay._original_capture_writer(stderr=True) is None
    assert relay._capture_is_active() is False
    relay.write("no capture manager", stderr=False)

    assert "no capture manager" in capsys.readouterr().out


def test_formatter_process_start_is_idempotent_and_cleans_partial_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _process(tmp_path, output="formatter-output.txt")
    existing = object()
    process._process = existing  # type: ignore[assignment]
    process.start()
    assert process._process is existing

    assets = (FormatterAsset("formatter.conf", "configured"),)
    process = _process(tmp_path, output="formatter-output.txt", assets=assets)

    def fail_start(*args: object, **kwargs: object) -> Any:
        del args, kwargs
        raise OSError("spawn failed")

    monkeypatch.setattr(formatter_runtime.subprocess, "Popen", fail_start)

    with pytest.raises(FormatterRuntimeError, match="Unable to start live formatter 'test-formatter': OSError: spawn failed"):
        process.start()

    assert process._process is None
    assert process._output_file is None
    assert process._temporary_output_path is None
    assert process._asset_directory is None
    assert not list(tmp_path.glob(".formatter-output.txt.*.pytest-cuke-tmp"))


def test_formatter_process_write_envelope_reports_not_started_and_backpressure(tmp_path: Path) -> None:
    process = _process(tmp_path)
    with pytest.raises(FormatterRuntimeError, match="has not started"):
        process.write_envelope({"testRunStarted": {}})

    class FullQueue:
        def put(self, item: bytes, timeout: float) -> None:
            del item, timeout
            raise queue.Full

    killed: list[str] = []
    process = _process(tmp_path, timeout=0.25)
    process._input = FullQueue()  # type: ignore[assignment]
    process._process = SimpleNamespace(
        poll=lambda: None,
        kill=lambda: killed.append("kill"),
        wait=lambda timeout: 0,
    )  # type: ignore[assignment]

    with pytest.raises(FormatterRuntimeError, match=r"stopped accepting Messages for 0\.25 seconds"):
        process.write_envelope({"testRunStarted": {"id": "run-1"}})

    assert killed == ["kill"]
    assert process.failure is not None
    assert "stopped accepting Messages for 0.25 seconds" in str(process.failure)


def test_formatter_process_check_running_paths(tmp_path: Path) -> None:
    process = _process(tmp_path)
    process.check_running()

    checked: list[str] = []
    process._process = SimpleNamespace(poll=lambda: (checked.append("poll"), None)[1])  # type: ignore[assignment]
    process.check_running()
    assert checked == ["poll"]

    process._process = SimpleNamespace(poll=lambda: 7)  # type: ignore[assignment]
    with pytest.raises(FormatterRuntimeError, match=r"exited before the Messages stream finished \(status 7\)"):
        process.check_running()
    assert process.failure is not None
    assert "status 7" in str(process.failure)

    prior = _process(tmp_path)
    prior._process = SimpleNamespace(poll=lambda: None)  # type: ignore[assignment]
    prior._record_failure(FormatterRuntimeError("prior failure"))
    with pytest.raises(FormatterRuntimeError, match="prior failure"):
        prior.check_running()


def test_formatter_process_close_is_idempotent_and_cleans_up(tmp_path: Path) -> None:
    process = _process(tmp_path)
    process.close()
    assert process._closed is True
    process.close()

    staged = tmp_path / "staged.bin"
    staged.write_bytes(b"staged")
    output_file = staged.open("wb")
    process = _process(tmp_path)
    process._output_file = output_file
    process._temporary_output_path = staged
    process.discard_output()
    assert output_file.closed
    assert not staged.exists()
    assert process._output_file is None
    assert process._temporary_output_path is None

    failed = _process(tmp_path)
    failed._record_failure(FormatterRuntimeError("already failed"))
    with pytest.raises(FormatterRuntimeError, match="already failed"):
        failed.close()
    assert failed._closed is True
    with pytest.raises(FormatterRuntimeError, match="already failed"):
        failed.close()


def test_formatter_process_close_reports_input_flush_timeout(tmp_path: Path) -> None:
    class FullQueue:
        def put(self, item: object, timeout: float) -> None:
            del item, timeout
            raise queue.Full

    killed: list[str] = []
    process = _process(tmp_path, timeout=0.5)
    process._input = FullQueue()  # type: ignore[assignment]
    process._process = SimpleNamespace(
        poll=lambda: None,
        kill=lambda: killed.append("kill"),
        wait=lambda timeout: 0,
        returncode=0,
        stdin=None,
        stdout=None,
        stderr=None,
    )  # type: ignore[assignment]

    with pytest.raises(FormatterRuntimeError, match="Timed out closing input for live formatter 'test-formatter'"):
        process.close()

    assert killed == ["kill"]
    assert process._closed is True


def test_formatter_process_close_reports_writer_flush_timeout(tmp_path: Path) -> None:
    joins: list[float | None] = []

    class AliveWriter:
        def join(self, timeout: float | None = None) -> None:
            joins.append(timeout)

        def is_alive(self) -> bool:
            return True

    killed: list[str] = []
    process = _process(tmp_path, timeout=0.5)
    process._writer_thread = AliveWriter()  # type: ignore[assignment]
    process._process = SimpleNamespace(
        poll=lambda: None,
        kill=lambda: killed.append("kill"),
        wait=lambda timeout: 0,
        returncode=0,
        stdin=None,
        stdout=None,
        stderr=None,
    )  # type: ignore[assignment]

    with pytest.raises(FormatterRuntimeError, match="Timed out flushing Messages to live formatter 'test-formatter'"):
        process.close()

    assert joins == [0.5, 0.5]
    assert killed == ["kill"]


def test_formatter_process_close_reports_unstoppable_child(tmp_path: Path) -> None:
    killed: list[str] = []
    waits: list[float] = []
    streams = [_CloseRecorder(), _CloseRecorder(), _CloseRecorder()]

    def wait(timeout: float) -> int:
        waits.append(timeout)
        raise subprocess.TimeoutExpired(["formatter"], timeout)

    process = _process(tmp_path, timeout=0.5)
    process._process = SimpleNamespace(
        poll=lambda: None,
        kill=lambda: killed.append("kill"),
        wait=wait,
        returncode=None,
        stdin=streams[0],
        stdout=streams[1],
        stderr=streams[2],
    )  # type: ignore[assignment]

    with pytest.raises(FormatterRuntimeError, match="Unable to stop live formatter 'test-formatter' after timeout"):
        process.close()

    assert killed == ["kill"]
    assert len(waits) == 3
    assert [stream.close_calls for stream in streams] == [1, 1, 1]


def test_formatter_process_close_reports_stuck_output_relay(tmp_path: Path) -> None:
    joins: list[float | None] = []

    class AliveRelay:
        def join(self, timeout: float | None = None) -> None:
            joins.append(timeout)

        def is_alive(self) -> bool:
            return True

    streams = [_CloseRecorder(), _CloseRecorder(), _CloseRecorder()]
    process = _process(tmp_path, timeout=0.5)
    process._stdout_thread = AliveRelay()  # type: ignore[assignment]
    process._process = SimpleNamespace(
        poll=lambda: 0,
        kill=lambda: None,
        wait=lambda timeout: 0,
        returncode=0,
        stdin=streams[0],
        stdout=streams[1],
        stderr=streams[2],
    )  # type: ignore[assignment]

    with pytest.raises(FormatterRuntimeError, match="Output relay for live formatter 'test-formatter' did not stop"):
        process.close()

    assert joins == [0.5, 0.5]
    assert [stream.close_calls for stream in streams] == [1, 1, 1]


def test_formatter_process_write_input_reports_missing_stdin_and_bad_chunks(tmp_path: Path) -> None:
    process = _process(tmp_path)
    process._write_input()
    assert "has no stdin pipe" in str(process.failure)

    process = _process(tmp_path)
    process._process = SimpleNamespace(stdin=None)  # type: ignore[assignment]
    process._write_input()
    assert "has no stdin pipe" in str(process.failure)

    stdin = _FakeStdin()
    process = _process(tmp_path)
    process._process = SimpleNamespace(stdin=stdin)  # type: ignore[assignment]
    process._input.put("not bytes")  # type: ignore[arg-type]
    process._write_input()
    assert "stopped reading Messages: ValueError: formatter input queue received a non-byte message" in str(
        process.failure
    )
    assert stdin.close_calls == 1

    stdin = _FakeStdin(result=0)
    process = _process(tmp_path)
    process._process = SimpleNamespace(stdin=stdin, poll=lambda: None)  # type: ignore[assignment]
    process._input.put(b"payload")
    process._write_input()
    assert "stopped reading Messages: BrokenPipeError: formatter stdin accepted no bytes" in str(process.failure)
    assert stdin.close_calls == 1


def test_formatter_process_write_input_reports_einval_with_unresponsive_child(tmp_path: Path) -> None:
    waits: list[float] = []
    stdin = _FakeStdin(error=OSError(errno.EINVAL, "Invalid argument"))

    def wait(timeout: float) -> int:
        waits.append(timeout)
        raise subprocess.TimeoutExpired(["formatter"], timeout)

    process = _process(tmp_path, timeout=0.5)
    process._process = SimpleNamespace(
        stdin=stdin,
        poll=lambda: None,
        wait=wait,
    )  # type: ignore[assignment]
    process._input.put(b"payload")

    process._write_input()

    assert waits == [0.1]
    assert "stopped reading Messages: OSError: [Errno 22] Invalid argument" in str(process.failure)
    assert stdin.close_calls == 1

    waits = []
    stdin = _FakeStdin(error=OSError(errno.EINVAL, "Invalid argument"))
    process = _process(tmp_path, timeout=0.5)
    process._process = SimpleNamespace(
        stdin=stdin,
        poll=lambda: 23,
        wait=waits.append,
    )  # type: ignore[assignment]
    process._input.put(b"payload")

    process._write_input()

    assert waits == []
    assert "exited before the Messages stream finished (status 23)" in str(process.failure)
    assert stdin.close_calls == 1


def test_formatter_process_reads_stdout_and_stderr_error_paths(tmp_path: Path) -> None:
    process = _process(tmp_path)
    process._read_stdout()
    process._read_stderr()
    process._process = SimpleNamespace(stdout=None, stderr=None)  # type: ignore[assignment]
    process._read_stdout()
    process._read_stderr()
    assert process.failure is None

    class FailingStdout:
        def read(self, size: int) -> bytes:
            del size
            raise OSError("stdout read failed")

    process = _process(tmp_path)
    process._process = SimpleNamespace(stdout=FailingStdout())  # type: ignore[assignment]
    process._read_stdout()
    assert "Could not relay stdout from live formatter 'test-formatter': OSError: stdout read failed" in str(
        process.failure
    )

    class FailingStderr:
        def read(self, size: int) -> bytes:
            del size
            raise ValueError("stderr read failed")

    process = _process(tmp_path)
    process._process = SimpleNamespace(stderr=FailingStderr())  # type: ignore[assignment]
    process._read_stderr()
    assert "Could not relay stderr from live formatter 'test-formatter': ValueError: stderr read failed" in str(
        process.failure
    )


def test_formatter_process_terminate_child_and_close_pipes_edge_cases(tmp_path: Path) -> None:
    process = _process(tmp_path)
    process._terminate_child()
    process._close_pipes()

    waits: list[float] = []
    process._process = SimpleNamespace(
        poll=lambda: None,
        kill=lambda: (_ for _ in ()).throw(OSError("kill denied")),
        wait=waits.append,
    )  # type: ignore[assignment]
    process._terminate_child()
    assert waits == []

    killed: list[str] = []
    process._process = SimpleNamespace(
        poll=lambda: None,
        kill=lambda: killed.append("kill"),
        wait=lambda timeout: (_ for _ in ()).throw(subprocess.TimeoutExpired(["formatter"], timeout)),
    )  # type: ignore[assignment]
    process._terminate_child()
    assert killed == ["kill"]

    stdin = _CloseRecorder(OSError("stdin close failed"))
    stdout = _CloseRecorder()
    process._process = SimpleNamespace(stdin=stdin, stdout=stdout, stderr=None)  # type: ignore[assignment]
    process._close_pipes()
    assert stdin.close_calls == 1
    assert stdout.close_calls == 1
    assert process.failure is None


def test_formatter_process_close_output_file_records_flush_and_close_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenFlush:
        def __init__(self) -> None:
            self.close_calls = 0

        def flush(self) -> None:
            raise OSError("flush denied")

        def fileno(self) -> int:
            return 3

        def close(self) -> None:
            self.close_calls += 1
            raise OSError("close denied")

    process = _process(tmp_path)
    output = BrokenFlush()
    process._output_file = output
    process._close_output_file()

    assert process._output_file is None
    assert output.close_calls == 1
    assert "Could not flush staged output for live formatter 'test-formatter': flush denied" in str(process.failure)

    class BrokenClose:
        def flush(self) -> None:
            pass

        def fileno(self) -> int:
            return 3

        def close(self) -> None:
            raise OSError("close denied")

    monkeypatch.setattr(formatter_runtime.os, "fsync", lambda descriptor: None)
    process = _process(tmp_path)
    process._output_file = BrokenClose()
    process._close_output_file()

    assert process._output_file is None
    assert "Could not close staged output for live formatter 'test-formatter': close denied" in str(process.failure)


def test_formatter_session_rejects_unknown_mode_and_closed_restart() -> None:
    with pytest.raises(ValueError, match="unsupported formatter session mode: 'bogus'"):
        FormatterSession(None, (), mode="bogus")

    session = FormatterSession(None, ())
    session.start()
    session.start()
    session.finish()
    session.finish()
    session.abort()

    unstarted = FormatterSession(None, ())
    unstarted.finish()
    with pytest.raises(FormatterRuntimeError, match="A closed live formatter session cannot be restarted"):
        unstarted.start()


def test_formatter_session_finish_reports_incomplete_stream(tmp_path: Path) -> None:
    request = _request(tmp_path)
    session = FormatterSession(None, (request,))
    session._started = True
    session._write_envelope(_started_wire())

    with pytest.raises(
        FormatterRuntimeError,
        match="received an incomplete Cucumber Messages stream: INCOMPLETE_LIFECYCLE",
    ):
        session.finish()

    assert session.failed
    assert session._stream_failure is not None
    with pytest.raises(FormatterRuntimeError, match="INCOMPLETE_LIFECYCLE"):
        session.finish()

    closed: list[bool] = []

    class FakeProcess:
        failure = None
        _temporary_output_path = None

        def __init__(self) -> None:
            self.request = request

        def write_envelope(self, envelope: dict[str, Any]) -> None:
            del envelope

        def close(self, *, abort: bool = False) -> None:
            closed.append(abort)

        def discard_output(self) -> None:
            pass

    partial = FormatterSession(None, (request,))
    partial._started = True
    partial._processes = [FakeProcess()]  # type: ignore[list-item]
    partial._write_envelope(_started_wire())

    with pytest.raises(FormatterRuntimeError, match="INCOMPLETE_LIFECYCLE"):
        partial.finish(publish_incomplete=True)

    assert closed == [False]
    assert partial._stream_failure is None
    assert partial.failed


def test_formatter_session_check_running_records_process_failure(tmp_path: Path) -> None:
    request = _request(tmp_path)
    session = FormatterSession(None, (request,))
    session._started = True

    checked: list[str] = []
    healthy = SimpleNamespace(failure=None, check_running=lambda: checked.append("ok"))
    session._processes = [healthy]  # type: ignore[list-item]
    session.check_running()
    assert checked == ["ok"]

    failing = SimpleNamespace(
        failure=None,
        check_running=lambda: (_ for _ in ()).throw(RuntimeError("child process died")),
    )
    session = FormatterSession(None, (request,))
    session._started = True
    session._processes = [failing]  # type: ignore[list-item]

    with pytest.raises(FormatterRuntimeError, match="child process died"):
        session.check_running()

    assert session.failed
    assert session._failure_reported is True


def test_formatter_session_write_message_filters_internal_media_types_and_wraps_adapter_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pytest_cuke.const import (
        IDE_DIAGNOSTIC_MEDIA_TYPE,
        IDE_STEP_BINDING_MEDIA_TYPE,
        PYTEST_STEP_OUTCOME_MEDIA_TYPE,
    )
    from pytest_cuke.model.message_types import Attachment, ContentEncoding

    request = _request(tmp_path)
    session = FormatterSession(None, (request,))
    adapted: list[dict[str, Any]] = []
    monkeypatch.setattr(
        session._message_adapter,
        "controller_envelope",
        adapted.append,
    )
    for media_type in (PYTEST_STEP_OUTCOME_MEDIA_TYPE, IDE_DIAGNOSTIC_MEDIA_TYPE, IDE_STEP_BINDING_MEDIA_TYPE):
        message = Envelope(
            attachment=Attachment(
                body="{}",
                content_encoding=ContentEncoding.identity,
                media_type=media_type,
            )
        )
        session.write_message(message)
    assert adapted == []

    controller_message = Envelope(
        test_run_started=TestRunStarted(id="run-1", timestamp=Timestamp(seconds=1, nanos=0))
    )
    monkeypatch.setattr(
        session._message_adapter,
        "controller_envelope",
        lambda envelope: (_ for _ in ()).throw(ValueError("bad controller envelope")),
    )
    with pytest.raises(FormatterRuntimeError, match="Could not adapt controller Cucumber Messages: bad controller envelope"):
        session.write_message(controller_message)

    written: list[dict[str, Any]] = []
    monkeypatch.setattr(session._message_adapter, "controller_envelope", lambda envelope: None)
    monkeypatch.setattr(session, "_write_envelope", written.append)
    session.write_message(controller_message)
    assert written == []


def test_formatter_session_worker_batch_validation_paths(tmp_path: Path) -> None:
    request = _request(tmp_path)
    session = FormatterSession(None, (request,))

    for batch, message in (
        ({"worker_id": "", "sequence": 0, "envelopes": []}, "without a valid ID/sequence"),
        ({"worker_id": "gw0", "sequence": -1, "envelopes": []}, "without a valid ID/sequence"),
        ({"worker_id": "gw0", "sequence": True, "envelopes": []}, "without a valid ID/sequence"),
        ({"worker_id": "gw0", "sequence": 0, "envelopes": "not-a-list"}, "malformed worker Messages batch"),
    ):
        with pytest.raises(FormatterRuntimeError, match=message):
            session._write_worker_batch(batch)

    with pytest.raises(FormatterRuntimeError, match="sequence is incomplete: expected 0, received 1"):
        session._write_worker_batch({"worker_id": "gw0", "sequence": 1, "envelopes": []})

    with pytest.raises(FormatterRuntimeError, match="non-object worker Messages envelope"):
        session._write_worker_batch({"worker_id": "gw0", "sequence": 0, "envelopes": [UserDict({"x": 1})]})


def test_formatter_session_worker_batch_adaptation_error_and_sequence_progression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request(tmp_path)
    session = FormatterSession(None, (request,))
    session._message_adapter.worker_envelope = lambda envelope, *, worker_id: (_ for _ in ()).throw(ValueError("bad worker"))  # type: ignore[method-assign]
    with pytest.raises(FormatterRuntimeError, match="Could not adapt worker 'gw0' Cucumber Messages: bad worker"):
        session._write_worker_batch(
            {"worker_id": "gw0", "sequence": 0, "envelopes": [{"attachment": {"mediaType": "text/plain"}}]}
        )

    session = FormatterSession(None, (request,))
    written: list[dict[str, Any]] = []
    session._write_envelope = written.append  # type: ignore[method-assign]
    hook = {"hook": {"id": "hook-1", "name": "before", "type": "BEFORE_TEST_RUN"}}
    readable = {"attachment": {"mediaType": "text/plain", "body": "hello", "contentEncoding": "IDENTITY"}}
    session._write_worker_batch({"worker_id": "gw0", "sequence": 0, "envelopes": [hook, readable]})
    assert written == [readable]

    monkeypatch.setattr(session._message_adapter, "worker_envelope", lambda envelope, *, worker_id: None)
    session._write_worker_batch({"worker_id": "gw0", "sequence": 1, "envelopes": [readable]})
    assert written == [readable]
    assert session._next_worker_sequence["gw0"] == 2
    with pytest.raises(FormatterRuntimeError, match="sequence is incomplete: expected 2, received 1"):
        session._write_worker_batch({"worker_id": "gw0", "sequence": 1, "envelopes": []})


def test_formatter_session_write_envelope_guards_external_attachment_and_process_errors(
    tmp_path: Path,
) -> None:
    request = _request(tmp_path)

    empty = FormatterSession(None, ())
    empty._write_envelope({"attachment": {"body": "ignored", "mediaType": "text/plain"}})
    assert empty.failed is False

    not_started = FormatterSession(None, (request,))
    with pytest.raises(FormatterRuntimeError, match="outside its active session"):
        not_started._write_envelope({})
    assert not_started.failed

    finished = FormatterSession(None, (request,))
    finished._started = True
    finished._finished = True
    with pytest.raises(FormatterRuntimeError, match="outside its active session"):
        finished._write_envelope({})

    stream_failed = FormatterSession(None, (request,))
    stream_failure = FormatterRuntimeError("stream already failed")
    stream_failed._stream_failure = stream_failure
    with pytest.raises(FormatterRuntimeError, match="stream already failed") as raised:
        stream_failed._write_envelope({})
    assert raised.value is stream_failure

    invalid = FormatterSession(None, (request,))
    invalid._started = True
    with pytest.raises(FormatterRuntimeError, match="received an invalid Cucumber Messages stream"):
        invalid._write_envelope(_finished_wire())
    assert invalid.failed
    assert invalid._stream_failure is not None
    assert invalid._failure_reported is True

    class Recorder:
        def __init__(self, name: str, *, failure: Exception | None = None, write_error: Exception | None = None) -> None:
            self.request = _request(tmp_path, name=name)
            self.failure = failure
            self.write_error = write_error
            self.written: list[dict[str, Any]] = []

        def write_envelope(self, envelope: dict[str, Any]) -> None:
            if self.write_error is not None:
                raise self.write_error
            self.written.append(envelope)

    failed_process = Recorder("failed", failure=FormatterRuntimeError("already dead"))
    good_process = Recorder("good")
    failing_process = Recorder("failing", write_error=RuntimeError("write boom"))
    session = FormatterSession(None, (request,))
    session._started = True
    session._processes = [failed_process, good_process, failing_process]  # type: ignore[list-item]
    external = message_to_dict(
        Envelope(
            external_attachment=ExternalAttachment(
                media_type="text/plain",
                url="https://example.invalid/report.txt",
            )
        )
    )

    session._write_envelope(external)

    assert failed_process.written == []
    assert failing_process.written == []
    assert len(good_process.written) == 1
    converted = good_process.written[0]
    assert "externalAttachment" not in converted
    assert converted["attachment"]["body"] == "https://example.invalid/report.txt"
    assert converted["attachment"]["fileName"] == "report.txt"
    assert converted["attachment"]["mediaType"] == "text/uri-list"
    assert session.failed
    assert "write boom" in str(session._failure)


def test_formatter_output_rollback_reports_unlink_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_output = tmp_path / "first.ndjson"
    second_output = tmp_path / "second.ndjson"
    first_staged = tmp_path / ".first.staged"
    second_staged = tmp_path / ".second.staged"
    first_staged.write_text("new first", encoding="utf-8")
    second_staged.write_text("new second", encoding="utf-8")
    first = _process(tmp_path, output=first_output.name)
    second = _process(tmp_path, output=second_output.name)
    first._temporary_output_path = first_staged
    second._temporary_output_path = second_staged
    session = FormatterSession(None, (first.request, second.request))
    session._processes = [first, second]
    replace = formatter_runtime.os.replace
    unlink = Path.unlink

    def fail_second_publication(source: str | bytes | Path, destination: str | bytes | Path) -> None:
        if Path(destination) == second_output:
            raise OSError("second publication failed")
        replace(source, destination)

    def fail_first_rollback_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == first_output:
            raise OSError("rollback unlink failed")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(formatter_runtime.os, "replace", fail_second_publication)
    monkeypatch.setattr(Path, "unlink", fail_first_rollback_unlink)

    with pytest.raises(FormatterRuntimeError, match="Could not publish live formatter outputs") as failure:
        session._publish_staged_outputs([first, second])

    assert "rollback also failed" in str(failure.value)
    assert "rollback unlink failed" in str(failure.value)
    assert first_output.read_text(encoding="utf-8") == "new first"
    assert not second_output.exists()
    assert not second_staged.exists()
