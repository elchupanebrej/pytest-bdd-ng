from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from native_allure_fakes import FakeWorkerConfig, block_allure_imports, install_fake_allure
from pytest_cuke.model.message_consolidation import namespace_envelope_ids
from pytest_cuke.model.message_types import (
    Attachment,
    ContentEncoding,
    Duration,
    Envelope,
    Pickle,
    PickleStep,
    Status,
    TestCase as Case,
    TestCaseFinished as CaseFinished,
    TestCaseStarted as CaseStarted,
    TestRunFinished as RunFinished,
    TestRunStarted as RunStarted,
    TestStep as StepMessage,
    TestStepFinished as StepFinished,
    TestStepResult as StepResult,
    TestStepStarted as StepStarted,
    Timestamp,
    message_to_dict,
)

from pytest_cuke.native_allure import NativeAllureReporter
from pytest_cuke.native_allure_worker import (
    ALLURE_API_ATTACHMENT_MEDIA_TYPE,
    ALLURE_API_STEP_MEDIA_TYPE,
    NativeAllureWorkerBridge,
    NativeAllureWorkerDependencyError,
)


def _time(seconds: int = 1) -> Timestamp:
    return Timestamp(seconds=seconds, nanos=0)


def _start_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, FakeWorkerConfig, NativeAllureWorkerBridge, Any]:
    runtime = install_fake_allure(monkeypatch)
    config = FakeWorkerConfig()
    bridge = NativeAllureWorkerBridge(config)
    bridge.start()
    plugin = runtime.registered_plugin()
    return runtime, config, bridge, plugin


def _case_started(attempt_id: str = "tcs1", case_id: str = "tc1") -> Envelope:
    return Envelope(
        test_case_started=CaseStarted(
            attempt=0,
            id=attempt_id,
            test_case_id=case_id,
            timestamp=_time(),
        )
    )


def _step_started(attempt_id: str = "tcs1", step_id: str = "ts1") -> Envelope:
    return Envelope(
        test_step_started=StepStarted(
            test_case_started_id=attempt_id,
            test_step_id=step_id,
            timestamp=_time(),
        )
    )


def _step_finished(attempt_id: str = "tcs1", step_id: str = "ts1") -> Envelope:
    return Envelope(
        test_step_finished=StepFinished(
            test_case_started_id=attempt_id,
            test_step_id=step_id,
            test_step_result=StepResult(
                duration=Duration(seconds=0, nanos=1),
                status=Status.passed,
            ),
            timestamp=_time(),
        )
    )


def _case_finished(attempt_id: str = "tcs1") -> Envelope:
    return Envelope(
        test_case_finished=CaseFinished(
            test_case_started_id=attempt_id,
            timestamp=_time(),
            will_be_retried=False,
        )
    )


def _payload(message: Envelope) -> dict[str, Any]:
    attachment = message.attachment
    assert attachment is not None
    assert attachment.content_encoding == ContentEncoding.identity
    return json.loads(attachment.body)


def _track(bridge: NativeAllureWorkerBridge, config: FakeWorkerConfig, message: Envelope) -> None:
    bridge.pytest_cuke_message(config=config, message=message)


def test_worker_bridge_requires_optional_allure_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    block_allure_imports(monkeypatch)
    config = FakeWorkerConfig()

    with pytest.raises(NativeAllureWorkerDependencyError, match=r"install pytest-cuke\[allure\]"):
        NativeAllureWorkerBridge(config)


def test_worker_bridge_start_stop_registers_hooks_and_clears_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = install_fake_allure(monkeypatch)
    config = FakeWorkerConfig()
    bridge = NativeAllureWorkerBridge(config)

    bridge.stop()
    assert runtime.plugin_manager.unregister_calls == []

    bridge.start()
    plugin = runtime.registered_plugin()
    bridge.start()
    assert runtime.plugin_manager.register_calls == [plugin]

    _track(bridge, config, _case_started())
    plugin.start_step(uuid="step", title="Step", params=None)
    bridge.stop()

    assert runtime.plugin_manager.unregister_calls == [plugin]
    plugin.stop_step(uuid="step", exc_type=None, exc_val=None, exc_tb=None)
    assert config.messages == []

    bridge.stop()
    assert runtime.plugin_manager.unregister_calls == [plugin]


def test_worker_tracks_case_step_and_attachment_references(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)

    bridge.pytest_cuke_message(config=object(), message=_case_started())
    _track(bridge, config, _step_started())
    _track(bridge, config, _step_finished())
    _track(bridge, config, _case_finished())
    assert config.messages == []

    _track(bridge, config, _case_started("tcs1"))
    _track(bridge, config, _step_started("tcs1", "ts1"))
    _track(
        bridge,
        config,
        Envelope(
            attachment=Attachment(
                body="{}",
                content_encoding=ContentEncoding.identity,
                media_type=ALLURE_API_STEP_MEDIA_TYPE,
                test_case_started_id="tcs1",
                test_step_id="ts1",
            )
        ),
    )
    plugin.attach_data(body="one", name="one.txt", attachment_type="text/plain", extension=None)
    assert config.messages[-1].attachment.test_step_id == "ts1"
    assert _payload(config.messages[-1])["kind"] == "attachment"

    _track(bridge, config, _step_finished("tcs1", "ts1"))
    plugin.attach_data(body="two", name="two.txt", attachment_type="text/plain", extension=None)
    assert config.messages[-1].attachment.test_step_id is None

    _track(bridge, config, _step_started("other", "ts-other"))
    plugin.attach_data(body="three", name="three.txt", attachment_type="text/plain", extension=None)
    assert config.messages[-1].attachment.test_step_id is None

    _track(bridge, config, _step_started("tcs1", "ts2"))
    _track(bridge, config, _step_finished("tcs1", "wrong-step"))
    plugin.attach_data(body="four", name="four.txt", attachment_type="text/plain", extension=None)
    assert config.messages[-1].attachment.test_step_id == "ts2"

    _track(bridge, config, _case_finished("other"))
    plugin.attach_data(body="five", name="five.txt", attachment_type="text/plain", extension=None)
    assert config.messages[-1].attachment.test_step_id == "ts2"

    _track(bridge, config, _case_finished("tcs1"))
    plugin.attach_data(body="ignored", name="ignored.txt", attachment_type="text/plain", extension=None)
    assert len(config.messages) == 5

    _track(
        bridge,
        config,
        Envelope(
            pickle=Pickle(
                ast_node_ids=[],
                id="p",
                language="en",
                name="P",
                steps=[],
                tags=[],
                uri="a.feature",
            )
        ),
    )
    _track(bridge, config, Envelope(test_case=Case(id="tc", pickle_id="p", test_steps=[])))

    _track(bridge, config, _case_started("tcs2"))
    plugin.start_step(uuid="discarded", title="Discarded", params=None)
    _track(bridge, config, _case_started("tcs3"))
    plugin.stop_step(uuid="discarded", exc_type=None, exc_val=None, exc_tb=None)
    assert len(config.messages) == 5
    _track(bridge, config, _case_finished("tcs3"))


def test_worker_api_step_emits_nested_tree_with_attachments(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    _track(bridge, config, _case_started())
    _track(bridge, config, _step_started())

    plugin.start_step(uuid="root", title="Root step", params={"a": 1, "b": "x"})
    plugin.start_step(uuid="child", title="Child step", params=None)
    plugin.attach_data(
        body="café body",
        name="café.txt",
        attachment_type="text/plain",
        extension=None,
    )
    source_file = tmp_path / "evidence.bin"
    source_file.write_bytes(b"\x00\x7f\xffevidence")
    plugin.attach_file(
        source=str(source_file),
        name=None,
        attachment_type=SimpleNamespace(mime_type="application/octet-stream", extension=None),
        extension=None,
    )
    plugin.stop_step(uuid="child", exc_type=None, exc_val=None, exc_tb=None)
    assert config.messages == []

    plugin.stop_step(uuid="root", exc_type=None, exc_val=None, exc_tb=None)
    assert len(config.messages) == 1
    emitted = config.messages[0]
    attachment = emitted.attachment
    assert attachment is not None
    assert attachment.media_type == ALLURE_API_STEP_MEDIA_TYPE
    assert attachment.content_encoding == ContentEncoding.identity
    assert attachment.test_case_started_id == "tcs1"
    assert attachment.test_step_id == "ts1"
    assert "café" in attachment.body
    assert '", "' not in attachment.body
    payload = _payload(emitted)
    assert payload["kind"] == "step"
    assert payload["name"] == "Root step"
    assert payload["status"] == "passed"
    assert payload["statusDetails"] is None
    assert payload["parameters"] == [{"name": "a", "value": "1"}, {"name": "b", "value": "x"}]
    assert isinstance(payload["start"], int)
    assert isinstance(payload["stop"], int)
    assert payload["stop"] >= payload["start"]
    assert payload["steps"][0]["name"] == "Child step"
    assert payload["steps"][0]["status"] == "passed"
    child_attachments = payload["steps"][0]["attachments"]
    assert child_attachments[0]["name"] == "café.txt"
    assert child_attachments[0]["mediaType"] == "text/plain"
    assert child_attachments[0]["extension"] == "txt"
    assert base64.b64decode(child_attachments[0]["body"]) == "café body".encode()
    assert child_attachments[0]["size"] == len("café body".encode())
    assert child_attachments[1]["name"] == "attachment"
    assert child_attachments[1]["mediaType"] == "application/octet-stream"
    assert child_attachments[1]["extension"] == "bin"
    assert base64.b64decode(child_attachments[1]["body"]) == b"\x00\x7f\xffevidence"
    assert child_attachments[1]["size"] == len(b"\x00\x7f\xffevidence")
    assert config.calls[-1]["config"] is config

    plugin.start_step(uuid="no-params", title="No params", params=None)
    plugin.stop_step(uuid="no-params", exc_type=None, exc_val=None, exc_tb=None)
    no_params = _payload(config.messages[-1])
    assert no_params["parameters"] == []
    assert no_params["steps"] == []


def test_worker_attachments_emit_immediately_outside_steps_and_use_root_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    _track(bridge, config, _case_started())
    _track(bridge, config, _step_started("tcs1", "ts1"))

    plugin.attach_data(body=b"\x00\xff", name=None, attachment_type="text/plain", extension=None)
    first = config.messages[-1].attachment
    assert first.media_type == ALLURE_API_ATTACHMENT_MEDIA_TYPE
    assert first.test_case_started_id == "tcs1"
    assert first.test_step_id == "ts1"
    first_payload = _payload(config.messages[-1])
    assert first_payload["kind"] == "attachment"
    assert first_payload["name"] == "attachment"
    assert first_payload["mediaType"] == "text/plain"
    assert first_payload["extension"] == "txt"
    assert base64.b64decode(first_payload["body"]) == b"\x00\xff"
    assert first_payload["size"] == 2

    source_file = tmp_path / "file.json"
    source_file.write_text('{"ok": true}', encoding="utf-8")
    plugin.attach_file(
        source=str(source_file),
        name="file.json",
        attachment_type="application/json",
        extension=None,
    )
    second_payload = _payload(config.messages[-1])
    assert second_payload["name"] == "file.json"
    assert second_payload["mediaType"] == "application/json"
    assert second_payload["extension"] == "json"
    assert base64.b64decode(second_payload["body"]) == b'{"ok": true}'
    assert second_payload["size"] == len(b'{"ok": true}')

    plugin.start_step(uuid="root", title="Root", params=None)
    plugin.attach_data(body="inside root", name="root.txt", attachment_type="text/plain", extension=None)
    plugin.stop_step(uuid="root", exc_type=None, exc_val=None, exc_tb=None)
    root_payload = _payload(config.messages[-1])
    assert root_payload["kind"] == "step"
    assert root_payload["attachments"][0]["name"] == "root.txt"
    assert config.messages[-1].attachment.test_step_id == "ts1"


def test_worker_attachment_type_and_extension_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    _track(bridge, config, _case_started())
    cases = [
        ("text/plain", None, "text/plain", "txt"),
        (None, None, "application/octet-stream", "bin"),
        (SimpleNamespace(mime_type="application/json", extension="json"), None, "application/json", "json"),
        ("text/plain", ".custom", "text/plain", "custom"),
        (SimpleNamespace(mime_type=123, extension=None), None, "application/octet-stream", "bin"),
        (SimpleNamespace(mime_type="text/plain", extension=""), None, "text/plain", "txt"),
        (SimpleNamespace(mime_type="application/x-unknown", extension=None), None, "application/x-unknown", "attach"),
        ("image/png", "weird.ext", "image/png", "weird.ext"),
        (SimpleNamespace(mime_type="text/csv", extension=None), None, "text/csv", "csv"),
    ]
    for index, (attachment_type, extension, expected_media_type, expected_extension) in enumerate(cases):
        plugin.attach_data(
            body=f"body-{index}",
            name=f"file-{index}",
            attachment_type=attachment_type,
            extension=extension,
        )
        payload = _payload(config.messages[-1])
        assert payload["name"] == f"file-{index}"
        assert payload["mediaType"] == expected_media_type
        assert payload["extension"] == expected_extension
        assert base64.b64decode(payload["body"]) == f"body-{index}".encode()
        assert payload["size"] == len(f"body-{index}".encode())


def test_worker_api_step_exception_statuses_and_details(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    _track(bridge, config, _case_started())

    try:
        raise AssertionError("assertion boom")
    except AssertionError as error:
        assertion_error = error
    scenarios = [
        (
            "assertion",
            AssertionError,
            assertion_error,
            assertion_error.__traceback__,
            "failed",
            "assertion boom",
            "AssertionError: assertion boom",
        ),
        (
            "skip",
            pytest.skip.Exception,
            pytest.skip.Exception("skip reason"),
            None,
            "skipped",
            "skip reason",
            None,
        ),
        (
            "runtime-value-only",
            None,
            RuntimeError("runtime boom"),
            None,
            "broken",
            "runtime boom",
            None,
        ),
        (
            "type-only",
            ValueError,
            None,
            None,
            "broken",
            "ValueError",
            None,
        ),
    ]
    for (
        label,
        exc_type,
        exc_val,
        exc_tb,
        expected_status,
        expected_message,
        expected_trace,
    ) in scenarios:
        plugin.start_step(uuid=f"step-{label}", title=f"Step {label}", params=None)
        plugin.stop_step(uuid=f"step-{label}", exc_type=exc_type, exc_val=exc_val, exc_tb=exc_tb)
        payload = _payload(config.messages[-1])
        assert payload["status"] == expected_status
        assert payload["statusDetails"]["message"] == expected_message
        if expected_trace is None:
            assert "trace" not in payload["statusDetails"]
        else:
            assert expected_trace in payload["statusDetails"]["trace"]
        assert config.messages[-1].attachment.test_case_started_id == "tcs1"
        assert config.messages[-1].attachment.test_step_id is None

    message_count = len(config.messages)
    plugin.stop_step(uuid="missing", exc_type=None, exc_val=None, exc_tb=None)
    assert len(config.messages) == message_count

    plugin.start_step(uuid="nested-root", title="Nested root", params=None)
    plugin.start_step(uuid="nested-child", title="Nested child", params=None)
    plugin.stop_step(uuid="nested-child", exc_type=AssertionError, exc_val=AssertionError("child fail"), exc_tb=None)
    assert len(config.messages) == message_count
    plugin.stop_step(uuid="nested-root", exc_type=None, exc_val=None, exc_tb=None)
    nested = _payload(config.messages[-1])
    assert nested["status"] == "passed"
    assert nested["steps"][0]["status"] == "failed"
    assert nested["steps"][0]["statusDetails"]["message"] == "child fail"
    plugin.stop_step(uuid="nested-root", exc_type=None, exc_val=None, exc_tb=None)
    assert len(config.messages) == message_count + 1


def test_worker_ignores_events_without_active_case_or_after_case_finishes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    plugin.start_step(uuid="early", title="Early", params=None)
    plugin.stop_step(uuid="early", exc_type=None, exc_val=None, exc_tb=None)
    plugin.attach_data(body="ignored", name="ignored", attachment_type="text/plain", extension=None)
    plugin.attach_file(
        source=str(tmp_path / "missing-file"),
        name="missing",
        attachment_type="text/plain",
        extension=None,
    )
    assert config.messages == []

    _track(bridge, config, _case_started())
    plugin.start_step(uuid="root", title="Root", params=None)
    _track(bridge, config, _case_finished())
    plugin.stop_step(uuid="root", exc_type=None, exc_val=None, exc_tb=None)
    assert config.messages == []


def test_worker_attach_file_reads_existing_file_and_missing_file_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    _track(bridge, config, _case_started())
    source = tmp_path / "data.bin"
    source.write_bytes(b"raw bytes")
    plugin.attach_file(source=str(source), name="data.bin", attachment_type="application/octet-stream", extension=None)
    payload = _payload(config.messages[-1])
    assert base64.b64decode(payload["body"]) == b"raw bytes"

    with pytest.raises(FileNotFoundError):
        plugin.attach_file(
            source=str(tmp_path / "missing.bin"),
            name="missing",
            attachment_type="application/octet-stream",
            extension=None,
        )


def test_worker_messages_are_consumed_by_reporter_in_a_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = install_fake_allure(monkeypatch)
    output_dir = tmp_path / "allure-results"
    reporter = NativeAllureReporter(output_dir)
    reporter.start()
    reporter.pytest_cuke_message_validated(
        config=None,
        message=Envelope(test_run_started=RunStarted(id="run", timestamp=_time())),
    )

    config = FakeWorkerConfig()
    bridge = NativeAllureWorkerBridge(config)
    bridge.start()
    plugin = runtime.registered_plugin()

    worker_run = Envelope(test_run_started=RunStarted(id="wrun", timestamp=_time()))
    worker_pickle = Envelope(
        pickle=Pickle(
            ast_node_ids=[],
            id="p1",
            language="en",
            name="Worker scenario",
            steps=[PickleStep(ast_node_ids=[], id="ps1", text="worker step")],
            tags=[],
            uri="features/worker.feature",
        )
    )
    worker_case = Envelope(
        test_case=Case(id="tc1", pickle_id="p1", test_steps=[StepMessage(id="ts1", pickle_step_id="ps1")])
    )
    worker_messages = [
        worker_run,
        worker_pickle,
        worker_case,
        _case_started("tcs1", "tc1"),
        _step_started("tcs1", "ts1"),
    ]
    for message in worker_messages[3:]:
        _track(bridge, config, message)

    plugin.start_step(uuid="api", title="Worker API step", params={"k": "v"})
    plugin.attach_data(body="worker evidence", name="worker.txt", attachment_type="text/plain", extension=None)
    plugin.stop_step(uuid="api", exc_type=None, exc_val=None, exc_tb=None)
    api_message = config.messages[-1]
    worker_messages.append(api_message)
    worker_messages.extend(
        [
            _step_finished("tcs1", "ts1"),
            _case_finished("tcs1"),
        ]
    )
    for message in worker_messages[5:]:
        _track(bridge, config, message)

    namespaced = [
        namespace_envelope_ids(message_to_dict(message), worker_id="gw0") for message in worker_messages
    ]
    reporter.pytest_cuke_message_batch(
        config=None,
        batch={"worker_id": "gw0", "envelopes": namespaced},
    )
    reporter.pytest_cuke_message_validated(
        config=None,
        message=Envelope(
            test_run_finished=RunFinished(
                success=True,
                timestamp=_time(5),
                test_run_started_id="run",
            )
        ),
    )

    result_files = sorted(output_dir.glob("*-result.json"))
    assert len(result_files) == 1
    result = json.loads(result_files[0].read_text(encoding="utf-8"))
    assert result["name"] == "Worker scenario"
    assert result["status"] == "passed"
    assert result["steps"][0]["name"] == "worker step"
    api_step = result["steps"][0]["steps"][0]
    assert api_step["name"] == "Worker API step"
    assert api_step["parameters"] == [{"name": "k", "value": "v"}]
    attachment = api_step["attachments"][0]
    assert attachment["name"] == "worker.txt"
    assert (output_dir / attachment["source"]).read_bytes() == b"worker evidence"
    reporter.stop()
    assert runtime.plugin_manager.unregister_calls


def test_worker_out_of_order_root_stop_emits_attachment_directly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, config, bridge, plugin = _start_bridge(tmp_path, monkeypatch)
    _track(bridge, config, _case_started())
    _track(bridge, config, _step_started())
    plugin.start_step(uuid="root", title="Root", params=None)
    plugin.start_step(uuid="child", title="Child", params=None)
    plugin.stop_step(uuid="root", exc_type=None, exc_val=None, exc_tb=None)
    assert len(config.messages) == 1
    assert config.messages[-1].attachment.media_type == ALLURE_API_STEP_MEDIA_TYPE

    plugin.attach_data(body="after root stop", name="late.txt", attachment_type="text/plain", extension=None)
    assert len(config.messages) == 2
    late = config.messages[-1].attachment
    assert late.media_type == ALLURE_API_ATTACHMENT_MEDIA_TYPE
    assert late.test_case_started_id == "tcs1"
    assert late.test_step_id == "ts1"
    assert _payload(config.messages[-1])["name"] == "late.txt"

    plugin.stop_step(uuid="child", exc_type=None, exc_val=None, exc_tb=None)
    assert len(config.messages) == 2
