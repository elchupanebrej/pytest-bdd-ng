from __future__ import annotations

import json
import os
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from typing import Any

import pytest

from pytest_cuke.const import (
    PYTEST_STEP_OUTCOME_MEDIA_TYPE,
)
from pytest_cuke.ide_bindings import IDE_BINDING_WORKER_OUTPUT_KEY, source_identity_key
from pytest_cuke.formatter_api import FormatterRequest
from pytest_cuke.message_plugin import (
    _WORKER_MESSAGE_BATCH_KEY,
    _WORKER_MESSAGE_OUTPUT_KEY,
    MessagePlugin,
    MessageSessionFinishHookAdapter,
    PendingTestStepFinish,
    _set_test_run_success,
    _step_match_arguments_lists,
    _worker_id_from_config,
    _write_message_stream,
    _xdist_controller_requested,
    message_session_finish_hook,
)
from pytest_cuke.model.feature import Feature
from pytest_cuke.model.message_types import (
    Attachment,
    Duration,
    ContentEncoding,
    Envelope,
    ExceptionMessage,
    Status,
    TestCase,
    TestCaseFinished,
    TestCaseStarted,
    TestRunFinished,
    TestRunStarted,
    TestStep,
    TestStepFinished,
    TestStepResult,
    TestStepStarted,
    Timestamp,
    message_to_dict,
)
from pytest_cuke.model.message_validation import MessageValidationDiagnostic
from pytest_cuke.model.message_worker_transport import MessageBatch, MessageBatcher, WorkerMessageReceiver
from pytest_cuke.model.scenario import Scenario
from pytest_cuke.model.scenario_run import ScenarioMessageState, StepRun
from pytest_cuke.model.session_run import RunContext
from pytest_cuke.model.step import Step
from pytest_cuke.steps import Matcher
from pytest_cuke.parsers.cucumber_expression import _CucumberExpression
from pytest_cuke.utils import IdGenerator

TestCase.__test__ = False
TestCaseFinished.__test__ = False
TestCaseStarted.__test__ = False
TestRunFinished.__test__ = False
TestRunStarted.__test__ = False
TestStep.__test__ = False
TestStepFinished.__test__ = False
TestStepResult.__test__ = False
TestStepStarted.__test__ = False


def _make_config(
    tmp_path: Path,
    *,
    context: RunContext | None = None,
    options: dict[str, Any] | None = None,
    hook: Any | None = None,
    pluginmanager: Any | None = None,
    workerinput: dict[str, Any] | None = None,
    workeroutput: dict[str, Any] | None = None,
) -> SimpleNamespace:
    resolved_options: dict[str, Any] = {
        "cuke_messages_ndjson": str(tmp_path / "messages.ndjson"),
        "cuke_html": None,
        "cuke_allure": None,
    }
    resolved_options.update(options or {})
    config = SimpleNamespace(
        stash={RunContext.STASH_KEY: context} if context is not None else {},
        rootpath=tmp_path,
        option=SimpleNamespace(**resolved_options),
        getini=lambda name: "",
        hook=hook if hook is not None else SimpleNamespace(),
        pluginmanager=(
            pluginmanager
            if pluginmanager is not None
            else SimpleNamespace(get_plugin=lambda name: None)
        ),
    )
    if workerinput is not None:
        config.workerinput = workerinput
    if workeroutput is not None:
        config.workeroutput = workeroutput
    return config


def _make_plugin(
    tmp_path: Path,
    *,
    message_queue: bool = False,
    **kwargs: Any,
) -> tuple[MessagePlugin, SimpleNamespace]:
    config = _make_config(tmp_path, **kwargs)
    plugin = MessagePlugin(config=config)
    if message_queue:
        plugin.process_messages_io_queue = Queue()
    return plugin, config


def _complete_wrapper(wrapper: Any, *, excinfo: Any = None) -> None:
    next(wrapper)
    try:
        wrapper.send(SimpleNamespace(excinfo=excinfo))
    except StopIteration:
        return
    raise AssertionError("pytest hook wrapper did not complete")


def _finish_session(
    plugin: MessagePlugin,
    session: Any,
    exitstatus: Any,
) -> None:
    generator = plugin._pytest_sessionfinish(session, exitstatus)
    next(generator)
    try:
        generator.send(SimpleNamespace(excinfo=None))
    except StopIteration:
        return
    raise AssertionError("session finish generator did not complete")


def _payload(messages: list[Envelope], field: str) -> list[Any]:
    return [getattr(message, field) for message in messages if getattr(message, field) is not None]


def _scenario(
    *,
    name: str = "Scenario",
    uri: str = "feature.feature",
    steps: tuple[Step, ...] = (),
) -> tuple[Feature, Scenario]:
    return Feature(name="Feature", uri=uri), Scenario(name=name, steps=steps)


def _started_wire(run_id: str = "run-1", seconds: int = 1) -> dict[str, Any]:
    return message_to_dict(
        Envelope(test_run_started=TestRunStarted(id=run_id, timestamp=Timestamp(seconds=seconds, nanos=0)))
    )


def _finished_wire(run_id: str = "run-1", seconds: int = 2, success: bool = True) -> dict[str, Any]:
    return message_to_dict(
        Envelope(
            test_run_finished=TestRunFinished(
                success=success,
                timestamp=Timestamp(seconds=seconds, nanos=0),
                test_run_started_id=run_id,
            )
        )
    )


class _FakeCucumberExpression(_CucumberExpression):
    @property
    def arguments(self) -> Any:
        return []


def test_step_match_arguments_lists_falls_back_and_swallows_errors() -> None:
    expression = _FakeCucumberExpression()
    expression.rebuild_expression_in_test_context = lambda request: SimpleNamespace(match=lambda name: [])  # type: ignore[method-assign]
    step = Step(name="the value is 5", keyword="Given ")
    definition = SimpleNamespace(anonymous_group_names=None, parser=expression)

    result = _step_match_arguments_lists(
        None,  # type: ignore[arg-type]
        definition,  # type: ignore[arg-type]
        step,
        {"value": 5, "missing": None},
    )

    assert len(result) == 1
    arguments = result[0].step_match_arguments
    assert [(item.group.value, item.group.start, item.parameter_type_name) for item in arguments] == [
        ("5", step.name.find("5"), "value"),
        (None, None, "missing"),
    ]

    empty_expression = _FakeCucumberExpression()
    empty_expression.rebuild_expression_in_test_context = lambda request: SimpleNamespace(match=lambda name: [])  # type: ignore[method-assign]
    assert _step_match_arguments_lists(None, SimpleNamespace(anonymous_group_names=None, parser=empty_expression), step, {}) == []  # type: ignore[arg-type]

    class ExplodingDefinition:
        anonymous_group_names = None
        parser = object()

        def __getattribute__(self, name: str) -> Any:
            raise RuntimeError("definition exploded")

    assert _step_match_arguments_lists(None, ExplodingDefinition(), step, {"value": 1}) == []  # type: ignore[arg-type]


def test_set_test_run_success_updates_last_terminal_envelope_only() -> None:
    envelopes: list[dict[str, Any]] = [
        {"testRunFinished": {"success": True}},
        {"attachment": {"body": "ignored"}},
        {"testRunFinished": {"success": True}},
    ]

    _set_test_run_success(envelopes, False)

    assert envelopes[0]["testRunFinished"]["success"] is True
    assert envelopes[2]["testRunFinished"]["success"] is False
    without_terminal = [{"meta": {"protocolVersion": "34.2.1"}}, {"attachment": {}}]
    _set_test_run_success(without_terminal, False)
    assert without_terminal == [{"meta": {"protocolVersion": "34.2.1"}}, {"attachment": {}}]


def test_write_message_stream_writes_exact_ndjson_and_cleans_up_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "nested" / "messages.ndjson"
    _write_message_stream(target, [{"a": 1}, {"b": "café"}])

    assert target.read_text(encoding="utf-8") == '{"a":1}\n{"b":"café"}\n'
    assert not list(target.parent.glob(f".{target.name}.*.tmp"))

    failed_target = tmp_path / "failed" / "messages.ndjson"
    monkeypatch.setattr(
        "pytest_cuke.message_plugin.os.replace",
        lambda source, destination: (_ for _ in ()).throw(OSError("replace failed")),
    )
    with pytest.raises(OSError, match="replace failed"):
        _write_message_stream(failed_target, [{"a": 1}])
    assert not list(failed_target.parent.glob(f".{failed_target.name}.*.tmp"))
    assert not failed_target.exists()


def test_worker_id_from_config_accepts_fallback_keys_and_rejects_empty() -> None:
    assert _worker_id_from_config(SimpleNamespace()) is None  # type: ignore[arg-type]
    assert _worker_id_from_config(SimpleNamespace(workerinput="not-a-dict")) is None  # type: ignore[arg-type]
    assert _worker_id_from_config(SimpleNamespace(workerinput={"workerid": "", "gateway": "gw-gateway"})) == "gw-gateway"  # type: ignore[arg-type]
    assert _worker_id_from_config(SimpleNamespace(workerinput={"gateway": 3, "gateway_id": "gw-id"})) == "gw-id"  # type: ignore[arg-type]
    assert _worker_id_from_config(SimpleNamespace(workerinput={})) is None  # type: ignore[arg-type]


def test_xdist_controller_requested_detects_int_string_and_tx_options() -> None:
    assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(numprocesses=2))) is True  # type: ignore[arg-type]
    assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(numprocesses=0))) is False  # type: ignore[arg-type]
    assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(numprocesses="auto"))) is True  # type: ignore[arg-type]
    for inactive in ("", "0", "none"):
        assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(numprocesses=inactive))) is False  # type: ignore[arg-type]
    assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(tx=["item"]))) is True  # type: ignore[arg-type]
    assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(tx=("item",)))) is True  # type: ignore[arg-type]
    assert _xdist_controller_requested(SimpleNamespace(option=SimpleNamespace(tx=[], numprocesses=None))) is False  # type: ignore[arg-type]
    assert _xdist_controller_requested(SimpleNamespace(option=None)) is False  # type: ignore[arg-type]


def test_plugin_disabled_and_missing_transport_and_html_guards(tmp_path: Path) -> None:
    disabled, config = _make_plugin(
        tmp_path,
        options={"cuke_messages_ndjson": None, "cuke_html": None, "cuke_allure": None},
    )
    assert disabled.is_disabled
    disabled.generate_html_report()
    disabled.pytest_cuke_message(
        config,
        Envelope(
            attachment=Attachment(
                body="x",
                content_encoding=ContentEncoding.identity,
                media_type="text/plain",
            )
        ),
    )
    disabled.pytest_cuke_attach(
        object(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        "body",
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )
    wrapper = disabled.pytest_fixture_setup(SimpleNamespace(func=lambda: None), SimpleNamespace())
    next(wrapper)
    with pytest.raises(StopIteration):
        wrapper.send(None)

    enabled, enabled_config = _make_plugin(tmp_path)
    assert enabled.is_disabled is False
    enabled.generate_html_report()
    enabled.message_transport = None
    enabled.pytest_cuke_message(enabled_config, Envelope(test_run_started=TestRunStarted(id="run-1", timestamp=Timestamp(seconds=1, nanos=0))))

    enabled_plugin, config2 = _make_plugin(tmp_path, options={"cuke_html": None})
    enabled_plugin.generate_html_report()
    assert config2.option.cuke_html is None


def test_plugin_registers_formatter_session_and_controller_receiver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registered: list[tuple[object, str | None]] = []
    request = FormatterRequest(name="probe", command=("python",))
    pluginmanager = SimpleNamespace(
        get_plugin=lambda name: None,
        register=lambda plugin, name=None: registered.append((plugin, name)),
    )
    with monkeypatch.context() as scoped:
        scoped.setattr("pytest_cuke.message_plugin.resolve_formatter_requests", lambda config: (request,))
        plugin, _config = _make_plugin(tmp_path, pluginmanager=pluginmanager)

    assert plugin.formatter_session is not None
    assert registered == [(plugin.formatter_session, "pytest_cuke_formatter_session")]

    controller, controller_config = _make_plugin(tmp_path, options={"numprocesses": 2})
    assert controller.is_xdist_controller is True
    assert controller.worker_message_receiver is not None
    assert controller.is_xdist_worker is False
    assert controller_config.option.numprocesses == 2


def test_scenario_state_properties_roundtrip_through_active_run(tmp_path: Path) -> None:
    feature, scenario = _scenario()
    context = RunContext()
    scenario_run = context.start_scenario(nodeid="feature.feature::Scenario", feature=feature, scenario=scenario)
    plugin, _ = _make_plugin(tmp_path, context=context)

    test_case = TestCase(id="tc-1", pickle_id="p-1", test_steps=[])
    test_step = TestStep(id="ts-1", pickle_step_id="ps-1")
    started = TestCaseStarted(
        attempt=0,
        id="tcs-1",
        test_case_id="tc-1",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    pending = PendingTestStepFinish(
        test_case_started=started,
        test_step=test_step,
        start_timestamp=Timestamp(seconds=1, nanos=0),
        finish_timestamp=Timestamp(seconds=2, nanos=0),
        status=Status.passed,
    )

    plugin.current_test_case = test_case
    plugin.current_test_case_step_id_to_step_mapping = {1: test_step}
    plugin.current_test_case_step_order = [test_step]
    plugin.current_finished_test_step_ids = {"ts-1"}
    plugin.current_test_step_start_timestamps = {"ts-1": Timestamp(seconds=1, nanos=0)}
    plugin.current_active_test_step_id = "ts-1"
    plugin.current_test_step_exception_traces = {"ts-1": "trace"}
    plugin.pending_test_step_finish = pending
    plugin.current_test_case_start = started

    assert scenario_run.message_state.test_case is test_case
    assert plugin.current_test_case_step_id_to_step_mapping == {1: test_step}
    assert plugin.current_test_case_step_order == [test_step]
    assert plugin.current_finished_test_step_ids == {"ts-1"}
    assert plugin.current_test_step_start_timestamps == {"ts-1": Timestamp(seconds=1, nanos=0)}
    assert plugin.current_active_test_step_id == "ts-1"
    assert plugin.current_test_step_exception_traces == {"ts-1": "trace"}
    assert plugin.pending_test_step_finish is pending
    assert plugin.current_test_case_start is started


def test_validated_message_delivery_extra_step_outcome_only_for_native_allure(tmp_path: Path) -> None:
    observed: list[Envelope] = []
    hook = SimpleNamespace(
        pytest_cuke_message_validated=lambda *, config, message: observed.append(message),
        pytest_cuke_formatter_requests=lambda *, config: (),
    )
    plugin, config = _make_plugin(tmp_path, hook=hook)
    body = json.dumps(
        {
            "testCaseStartedId": "tcs-1",
            "testStepId": "ts-1",
            "outcome": "tolerated-failure",
            "actualResult": {"status": "FAILED", "message": "tolerated"},
        }
    )
    message = Envelope(
        attachment=Attachment(
            body=body,
            content_encoding=ContentEncoding.identity,
            media_type=PYTEST_STEP_OUTCOME_MEDIA_TYPE,
            test_case_started_id="tcs-1",
        )
    )

    plugin._deliver_validated_message(message)
    assert observed == []

    config.option.cuke_allure = str(tmp_path / "allure-results")
    plugin._deliver_validated_message(message)
    assert observed == [message]


def test_worker_id_for_node_and_current_test_case_guards(tmp_path: Path) -> None:
    assert MessagePlugin._worker_id_for_node(SimpleNamespace(gateway=SimpleNamespace(id="gw-gateway"))) == "gw-gateway"
    assert MessagePlugin._worker_id_for_node(SimpleNamespace(gateway=SimpleNamespace(id=""), workerinput={"workerid": "gw-input"})) == "gw-input"
    assert MessagePlugin._worker_id_for_node(SimpleNamespace(workerinput="bad")) is None
    assert MessagePlugin._worker_id_for_node(SimpleNamespace(gateway=SimpleNamespace(id=3), workerinput={"workerid": "gw-fallback"})) == "gw-fallback"

    plugin, _ = _make_plugin(tmp_path)
    with pytest.raises(RuntimeError, match="There is no active pytest-cuke test case"):
        plugin._get_current_test_case()
    with pytest.raises(RuntimeError, match="There is no active pytest-cuke test case start event"):
        plugin._get_current_test_case_start()

    assert plugin._has_external_hook_implementation(SimpleNamespace()) is False
    assert plugin._has_external_hook_implementation(SimpleNamespace(get_hookimpls=lambda: [SimpleNamespace(plugin=plugin)])) is False
    assert plugin._has_external_hook_implementation(SimpleNamespace(get_hookimpls=lambda: [SimpleNamespace(plugin=object())])) is True


def test_cucumber_attempt_handles_non_integer_and_bool_counts() -> None:
    assert MessagePlugin._cucumber_attempt(SimpleNamespace(execution_count=3)) == 2
    assert MessagePlugin._cucumber_attempt(SimpleNamespace(execution_count=0)) == 0
    assert MessagePlugin._cucumber_attempt(SimpleNamespace(execution_count=-3)) == 0
    assert MessagePlugin._cucumber_attempt(SimpleNamespace(execution_count="3")) == 0
    assert MessagePlugin._cucumber_attempt(SimpleNamespace(execution_count=True)) == 0


def test_item_source_and_collection_modifyitems_guards(tmp_path: Path) -> None:
    assert MessagePlugin._item_source(SimpleNamespace(callspec=SimpleNamespace(params=[]))) is None
    assert MessagePlugin._item_source(SimpleNamespace(callspec=SimpleNamespace(params={"feature": None, "scenario": object()}))) is None

    plugin, config = _make_plugin(tmp_path)
    plugin.pytest_collection_modifyitems(config, [SimpleNamespace()])
    assert plugin.ide_bindings.source_identities_by_key == {}


def test_plugin_response_to_passing_queue_and_reports_closed_error(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path, message_queue=True)
    plugin._queue_validated_payload({"a": 1})
    assert json.loads(plugin.process_messages_io_queue.get_nowait()) == {"a": 1}

    plugin.process_messages_closed = True
    with pytest.raises(RuntimeError, match="Cucumber Messages writer has already stopped"):
        plugin._queue_validated_payload({"a": 1})

    plugin.process_messages_closed = False
    plugin.process_messages_error = ValueError("boom")
    with pytest.raises(RuntimeError, match="Cucumber Messages writer has failed: ValueError: boom"):
        plugin._queue_validated_payload({"a": 1})


def test_process_messages_safely_discards_queue_and_reports_error(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path, message_queue=True)
    plugin.process_messages_stop_event = SimpleNamespace(is_set=lambda: False)  # type: ignore[assignment]
    plugin.process_messages_io_queue.put(json.dumps({"a": 1}))
    plugin.process_messages = lambda queue, stop_event, path: (_ for _ in ()).throw(RuntimeError("writer exploded"))  # type: ignore[method-assign]

    plugin._process_messages_safely()

    assert isinstance(plugin.process_messages_error, RuntimeError)
    assert str(plugin.process_messages_error) == "writer exploded"
    assert plugin.process_messages_io_queue.empty()


def test_finish_and_flush_process_messages_threads_discard_queue_on_error(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path, message_queue=True)
    joined: list[str] = []
    plugin.process_messages_thread = SimpleNamespace(join=lambda: joined.append("joined"))  # type: ignore[assignment]
    plugin.process_messages_stop_event = SimpleNamespace(set=lambda: joined.append("stopped"))  # type: ignore[assignment]
    plugin.process_messages_error = RuntimeError("write failed")
    plugin.process_messages_io_queue.put(json.dumps({"a": 1}))

    plugin.flush_process_messages_thread()
    assert plugin.process_messages_io_queue.empty()

    plugin.process_messages_io_queue.put(json.dumps({"b": 2}))
    plugin.finish_process_messages_thread()

    assert plugin.process_messages_closed is True
    assert joined == ["stopped", "joined"]
    assert plugin.process_messages_io_queue.empty()
    assert plugin.process_messages_io_queue.unfinished_tasks == 0


def test_process_messages_empty_inner_get_and_validation_errors(tmp_path: Path) -> None:
    class FlakyQueue:
        def __init__(self) -> None:
            self.empty_calls = 0

        def empty(self) -> bool:
            self.empty_calls += 1
            return self.empty_calls >= 3

        def get(self, timeout: float = 0) -> str:
            raise __import__("queue").Empty

        def task_done(self) -> None:
            raise AssertionError("task_done must not be called after a timeout")

    target = tmp_path / "flaky.ndjson"
    stop_event = SimpleNamespace(is_set=lambda: True)
    flaky = FlakyQueue()
    MessagePlugin.process_messages(flaky, stop_event, target)  # type: ignore[arg-type]
    assert flaky.empty_calls == 3
    assert target.exists()

    queue = Queue()
    queue.put(
        json.dumps(
            {
                "testStepFinished": {
                    "testCaseStartedId": "tcs-1",
                    "testStepId": "ts-1",
                    "timestamp": {"seconds": 1, "nanos": 0},
                    "testStepResult": "not-an-object",
                }
            }
        )
    )
    shape_target = tmp_path / "shape.ndjson"
    MessagePlugin.process_messages(queue, stop_event, shape_target)  # type: ignore[arg-type]
    assert json.loads(shape_target.read_text(encoding="utf-8"))["testStepFinished"]["testStepResult"] == "not-an-object"

    queue = Queue()
    queue.put(
        json.dumps(
            {
                "testStepFinished": {
                    "testCaseStartedId": "tcs-1",
                    "testStepId": "ts-1",
                    "timestamp": {"seconds": 1, "nanos": 0},
                    "testStepResult": {
                        "duration": {"seconds": 0, "nanos": 0},
                        "status": "FAILED",
                        "exception": {"type": "AssertionError", "message": "boom", "stackTrace": 123},
                    },
                }
            }
        )
    )
    error_target = tmp_path / "error.ndjson"
    with pytest.raises(ValueError, match="exception stackTrace must be a string"):
        MessagePlugin.process_messages(queue, stop_event, error_target)  # type: ignore[arg-type]
    assert queue.unfinished_tasks == 0


def test_process_messages_preserves_stack_trace_in_written_payload(tmp_path: Path) -> None:
    queue = Queue()
    queue.put(
        json.dumps(
            {
                "testStepFinished": {
                    "testCaseStartedId": "tcs-1",
                    "testStepId": "ts-1",
                    "timestamp": {"seconds": 1, "nanos": 0},
                    "testStepResult": {
                        "duration": {"seconds": 0, "nanos": 0},
                        "status": "FAILED",
                        "exception": {"type": "AssertionError", "message": "boom", "stackTrace": "trace line"},
                    },
                }
            }
        )
    )
    target = tmp_path / "valid.ndjson"
    MessagePlugin.process_messages(queue, SimpleNamespace(is_set=lambda: True), target)  # type: ignore[arg-type]
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written["testStepFinished"]["testStepResult"]["exception"]["stackTrace"] == "trace line"


def test_sessionstart_starts_formatter_and_reports_check_running_failure(tmp_path: Path) -> None:
    sent: list[Envelope] = []
    hook = SimpleNamespace(
        pytest_cuke_message=lambda *, config, message: sent.append(message),
        pytest_cuke_formatter_requests=lambda *, config: (),
    )
    plugin, config = _make_plugin(tmp_path, hook=hook, message_queue=True)
    config.pytest_cuke_id_generator = IdGenerator()
    plugin.start_process_messages_thread = lambda: None
    started: list[str] = []

    class FakeFormatter:
        def __init__(self, error: Exception | None) -> None:
            self.error = error

        def start(self) -> None:
            started.append("started")

        def check_running(self) -> None:
            started.append("checked")
            if self.error is not None:
                raise self.error

    formatter = FakeFormatter(None)
    plugin.formatter_session = formatter  # type: ignore[assignment]
    session = SimpleNamespace(config=config, exitstatus=0)
    _complete_wrapper(plugin.pytest_sessionstart(session))
    assert started == ["started", "checked"]
    assert session.exitstatus == 0

    failing = FakeFormatter(RuntimeError("formatter crashed"))
    plugin2, config2 = _make_plugin(tmp_path, hook=hook, message_queue=True)
    config2.pytest_cuke_id_generator = IdGenerator()
    plugin2.start_process_messages_thread = lambda: None
    plugin2.formatter_session = failing  # type: ignore[assignment]
    session2 = SimpleNamespace(config=config2, exitstatus=0)
    _complete_wrapper(plugin2.pytest_sessionstart(session2))
    assert session2.exitstatus != 0
    assert any(
        diagnostic.code == "SINK_FAILURE" and "formatter crashed" in diagnostic.message
        for diagnostic in plugin2.message_diagnostics
    )


def test_plugin_registers_formatter_session_worker_cannot_register(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = FormatterRequest(name="probe", command=("python",))
    monkeypatch.setattr("pytest_cuke.message_plugin.resolve_formatter_requests", lambda config: (request,))
    plugin, _ = _make_plugin(tmp_path, workerinput={"workerid": "gw0"})
    assert plugin.is_xdist_worker is True
    assert plugin.formatter_session is None


def test_worker_message_batch_collection_limits(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path, workerinput={"workerid": "gw0"})
    assert plugin._take_worker_message_batch() is None

    plugin.start_process_messages_thread()
    assert not hasattr(plugin, "process_messages_thread")
    assert isinstance(plugin.process_messages_io_queue, Queue)
    assert plugin.process_messages_closed is False

    assert plugin._take_worker_message_batch() is None

    payload = {"attachment": {"body": "hello", "contentEncoding": "IDENTITY", "mediaType": "text/plain"}}
    plugin.process_messages_io_queue.put(json.dumps(payload))
    plugin.process_messages_io_queue.put("42")
    plugin.process_messages_io_queue.put(json.dumps(_started_wire()))
    batch = plugin._take_worker_message_batch()
    assert batch is not None
    assert batch["worker_id"] == "gw0"
    assert batch["sequence"] == 0
    assert batch["envelopes"] == [payload, _started_wire()]
    assert plugin.process_messages_io_queue.unfinished_tasks == 0

    plugin.process_messages_closed = True
    plugin.process_messages_io_queue.put(json.dumps(payload))
    assert plugin._take_worker_message_batch() is None

    non_worker, _ = _make_plugin(tmp_path, message_queue=True)
    assert non_worker._take_worker_message_batch() is None


def test_worker_message_receive_and_publish_paths(tmp_path: Path) -> None:
    sent: list[dict[str, Any]] = []
    hook = SimpleNamespace(pytest_cuke_message_batch=lambda *, config, batch: sent.append(batch))
    controller, _ = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    assert controller.is_xdist_controller is True

    controller._receive_worker_message_batch("not-a-dict")
    receiver = controller.worker_message_receiver
    assert receiver is not None
    controller.worker_message_receiver = None
    controller._receive_worker_message_batch({"worker_id": "gw0", "sequence": 0, "envelopes": []})
    controller.worker_message_receiver = receiver

    malformed, _ = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    malformed._receive_worker_message_batch({"worker_id": "gw0", "sequence": 0})
    result = malformed.worker_message_receiver.finalize()  # type: ignore[union-attr]
    assert any("Malformed worker message data" in diagnostic.message for diagnostic in result.diagnostics)

    envelope = {
        "attachment": {
            "body": "hello",
            "contentEncoding": "IDENTITY",
            "mediaType": "text/plain",
            "testCaseStartedId": "tcs-1",
        }
    }
    payload = MessageBatch("gw0", 0, (envelope,)).to_payload()
    controller._receive_worker_message_batch(payload)
    assert len(sent) == 1
    assert sent[0]["worker_id"] == "gw0"
    assert sent[0]["sequence"] == 0
    assert sent[0]["complete"] is False
    assert sent[0]["envelopes"][0]["attachment"]["testCaseStartedId"] == "gw0:tcs-1"

    controller._receive_worker_message_batch(payload)
    assert len(sent) == 1


def test_worker_message_batch_publish_hook_failure_records_diagnostic(tmp_path: Path) -> None:
    def failing_hook(*, config: Any, batch: dict[str, Any]) -> None:
        del config, batch
        raise RuntimeError("batch sink failed")

    hook = SimpleNamespace(pytest_cuke_message_batch=failing_hook)
    plugin, _ = _make_plugin(tmp_path, hook=hook)
    batch = MessageBatch("gw0", 0, ({"attachment": {"body": "x", "contentEncoding": "IDENTITY", "mediaType": "text/plain"}},))

    plugin._publish_worker_message_batch(batch)

    assert plugin.message_transport is not None
    assert plugin.message_transport.has_errors is True
    assert any(
        diagnostic.code == "SINK_FAILURE" and "batch sink failed" in diagnostic.message
        for diagnostic in plugin.message_diagnostics
    )

    plugin.message_transport = None
    plugin.message_diagnostics.clear()
    plugin._publish_worker_message_batch(batch)
    assert plugin.message_diagnostics == []


def test_report_serialization_hooks_transfer_worker_batches(tmp_path: Path) -> None:
    plugin, config = _make_plugin(tmp_path, workerinput={"workerid": "gw0"})
    plugin.start_process_messages_thread()
    payload = {"attachment": {"body": "hello", "contentEncoding": "IDENTITY", "mediaType": "text/plain"}}
    plugin.process_messages_io_queue.put(json.dumps(payload))

    report = SimpleNamespace()
    serialized: dict[str, Any] = {"existing": True}
    wrapper = plugin.pytest_report_to_serializable(config, report)
    next(wrapper)
    try:
        wrapper.send(SimpleNamespace(get_result=lambda: serialized))
    except StopIteration:
        pass
    else:
        raise AssertionError("to_serializable did not finish")
    batch = getattr(report, _WORKER_MESSAGE_BATCH_KEY)
    assert batch["worker_id"] == "gw0"
    assert serialized[_WORKER_MESSAGE_BATCH_KEY] == batch

    report2 = SimpleNamespace()
    serialized2: dict[str, Any] = {"existing": True}
    wrapper = plugin.pytest_report_to_serializable(config, report2)
    next(wrapper)
    try:
        wrapper.send(SimpleNamespace(get_result=lambda: serialized2))
    except StopIteration:
        pass
    else:
        raise AssertionError("to_serializable did not finish")
    assert not hasattr(report2, _WORKER_MESSAGE_BATCH_KEY)
    assert serialized2 == {"existing": True}

    plugin.process_messages_io_queue.put(json.dumps(payload))
    report3 = SimpleNamespace()
    wrapper = plugin.pytest_report_to_serializable(config, report3)
    next(wrapper)
    try:
        wrapper.send(SimpleNamespace(get_result=lambda: ["not", "a", "dict"]))
    except StopIteration:
        pass
    else:
        raise AssertionError("to_serializable did not finish")
    assert getattr(report3, _WORKER_MESSAGE_BATCH_KEY)["worker_id"] == "gw0"

    non_worker, non_worker_config = _make_plugin(tmp_path)
    report4 = SimpleNamespace()
    serialized4: dict[str, Any] = {"existing": True}
    wrapper = non_worker.pytest_report_to_serializable(non_worker_config, report4)
    next(wrapper)
    try:
        wrapper.send(SimpleNamespace(get_result=lambda: serialized4))
    except StopIteration:
        pass
    else:
        raise AssertionError("to_serializable did not finish")
    assert not hasattr(report4, _WORKER_MESSAGE_BATCH_KEY)
    assert serialized4 == {"existing": True}


def test_report_deserialization_hooks_receive_controller_batches(tmp_path: Path) -> None:
    sent: list[dict[str, Any]] = []
    hook = SimpleNamespace(pytest_cuke_message_batch=lambda *, config, batch: sent.append(batch))
    controller, config = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    payload = MessageBatch(
        "gw0",
        0,
        ({"attachment": {"body": "x", "contentEncoding": "IDENTITY", "mediaType": "text/plain"}},),
    ).to_payload()
    data: dict[str, Any] = {_WORKER_MESSAGE_BATCH_KEY: payload, "other": 1}
    wrapper = controller.pytest_report_from_serializable(config, data)
    next(wrapper)
    try:
        wrapper.send(None)
    except StopIteration:
        pass
    else:
        raise AssertionError("from_serializable did not finish")
    assert _WORKER_MESSAGE_BATCH_KEY not in data
    assert data["other"] == 1
    assert len(sent) == 1 and sent[0]["worker_id"] == "gw0"

    non_controller, non_config = _make_plugin(tmp_path)
    data2: dict[str, Any] = {_WORKER_MESSAGE_BATCH_KEY: payload, "other": 2}
    wrapper = non_controller.pytest_report_from_serializable(non_config, data2)
    next(wrapper)
    try:
        wrapper.send(None)
    except StopIteration:
        pass
    else:
        raise AssertionError("from_serializable did not finish")
    assert data2[_WORKER_MESSAGE_BATCH_KEY] == payload


def test_configure_node_registers_expected_worker_only_on_controller(tmp_path: Path) -> None:
    disabled, _ = _make_plugin(
        tmp_path,
        options={"cuke_messages_ndjson": None, "cuke_html": None, "cuke_allure": None},
    )
    disabled.pytest_configure_node(SimpleNamespace(gateway=SimpleNamespace(id="gw0")))

    worker, _ = _make_plugin(tmp_path, workerinput={"workerid": "gw0"})
    worker.pytest_configure_node(SimpleNamespace(gateway=SimpleNamespace(id="gw0")))

    controller, _ = _make_plugin(tmp_path, options={"numprocesses": 2})
    receiver = controller.worker_message_receiver
    assert isinstance(receiver, WorkerMessageReceiver)
    controller.worker_message_receiver = None
    controller.pytest_configure_node(SimpleNamespace(gateway=SimpleNamespace(id="gw0")))
    controller.worker_message_receiver = receiver
    controller.pytest_configure_node(SimpleNamespace())
    assert receiver.expected_workers == set()
    controller.pytest_configure_node(SimpleNamespace(gateway=SimpleNamespace(id="gw7")))
    assert receiver.expected_workers == {"gw7"}


def test_testnodedown_merges_bindings_and_worker_transport(tmp_path: Path) -> None:
    sent: list[dict[str, Any]] = []
    hook = SimpleNamespace(pytest_cuke_message_batch=lambda *, config, batch: sent.append(batch))
    controller, _ = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    identity = {"uri": "file:///features/a.feature", "line": 7}
    identity_key = source_identity_key(identity)
    envelope = {"attachment": {"body": "hello", "contentEncoding": "IDENTITY", "mediaType": "text/plain"}}
    batcher = MessageBatcher("gw0")
    batch = batcher.make_batch((envelope,))
    manifest = batcher.make_manifest(complete=True)
    worker_output = {
        IDE_BINDING_WORKER_OUTPUT_KEY: {
            "sourceIdentities": {identity_key: identity},
            "nodeidsBySource": {identity_key: ["tests/test_a.py::test_a"]},
            "testCaseIdsByNodeid": {"tests/test_a.py::test_a": ["case-1"]},
        },
        _WORKER_MESSAGE_OUTPUT_KEY: {
            "tail_batch": batch.to_payload(),
            "manifest": manifest.to_payload(),
        },
    }
    controller.pytest_testnodedown(
        SimpleNamespace(gateway=SimpleNamespace(id="gw0"), workeroutput=worker_output),
        error=None,
    )

    assert len(controller.ide_bindings.source_identities_by_key) == 1
    key = next(iter(controller.ide_bindings.source_identities_by_key))
    assert controller.ide_bindings.source_identities_by_key[key] == identity
    assert controller.ide_bindings.nodeids_by_source_key[key] == {"tests/test_a.py::test_a"}
    assert controller.ide_bindings.test_case_ids_by_nodeid["tests/test_a.py::test_a"] == {("gw0", "case-1")}
    assert len(sent) == 1 and sent[0]["worker_id"] == "gw0"
    result = controller.worker_message_receiver.finalize()  # type: ignore[union-attr]
    assert result.diagnostics == ()
    assert result.fragments[0].envelopes == (envelope,)


def test_testnodedown_handles_missing_and_malformed_worker_transport(tmp_path: Path) -> None:
    hook = SimpleNamespace(pytest_cuke_message_batch=lambda *, config, batch: None)
    controller, _ = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    controller.pytest_testnodedown(SimpleNamespace(), error=None)
    controller.pytest_testnodedown(
        SimpleNamespace(gateway=SimpleNamespace(id="gw1"), workeroutput={"other": 1}),
        error=None,
    )
    controller.pytest_testnodedown(
        SimpleNamespace(
            gateway=SimpleNamespace(id="gw2"),
            workeroutput={_WORKER_MESSAGE_OUTPUT_KEY: {"tail_batch": "bad", "manifest": None}},
        ),
        error=None,
    )
    controller.pytest_testnodedown(
        SimpleNamespace(gateway=SimpleNamespace(id="gw3"), workeroutput=None),
        error=RuntimeError("worker crashed"),
    )

    non_controller, _ = _make_plugin(tmp_path, hook=hook)
    identity = {"uri": "file:///features/b.feature", "line": 3}
    non_controller.pytest_testnodedown(
        SimpleNamespace(
            gateway=SimpleNamespace(id="gw4"),
            workeroutput={IDE_BINDING_WORKER_OUTPUT_KEY: {"sourceIdentities": {"b": identity}}},
        ),
        error=None,
    )
    assert list(non_controller.ide_bindings.source_identities_by_key.values()) == [identity]


def test_report_message_diagnostics_without_terminal_reporter(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path, pluginmanager=SimpleNamespace(get_plugin=lambda name: None))
    plugin.message_diagnostics_summary_emitted = True
    diagnostic = MessageValidationDiagnostic(
        code="partial_stream",
        severity="error",
        position=0,
        payload_kind=None,
        message="stream partial",
    )
    plugin._report_message_diagnostics(())
    plugin._report_message_diagnostics((diagnostic,))
    assert plugin.message_diagnostics == [diagnostic]
    assert plugin.message_diagnostics_reported_after_summary == 0


def test_report_process_messages_error_and_transport_none_sink_failure(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path)
    plugin.process_messages_error = RuntimeError("writer broke")
    session = SimpleNamespace(exitstatus=0)
    plugin._report_process_messages_error(session)
    assert plugin.process_messages_error_reported is True
    assert session.exitstatus != 0
    assert any("writer broke" in diagnostic.message for diagnostic in plugin.message_diagnostics)
    diagnostic_count = len(plugin.message_diagnostics)

    plugin._report_process_messages_error(session)
    assert len(plugin.message_diagnostics) == diagnostic_count

    plugin2, _ = _make_plugin(tmp_path)
    plugin2.message_transport = None
    session2 = SimpleNamespace(exitstatus=0)
    plugin2._record_final_sink_failure(session2, "sink", RuntimeError("oops"))
    assert session2.exitstatus != 0
    assert plugin2.message_diagnostics == []


def test_check_npm_and_cucumber_packages_exits_when_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin, _ = _make_plugin(tmp_path)
    monkeypatch.setattr("pytest_cuke.message_plugin.check_npm", lambda: "")
    with pytest.raises(pytest.exit.Exception, match="Npm wasn't found"):
        plugin.check_npm_and_cucumber_packages()

    monkeypatch.setattr("pytest_cuke.message_plugin.check_npm", lambda: "/usr/bin/npm")
    monkeypatch.setattr("pytest_cuke.message_plugin.check_npm_package", lambda *args, **kwargs: "")
    with pytest.raises(pytest.exit.Exception, match="Npm package '@cucumber/html-formatter' wasn't found"):
        plugin.check_npm_and_cucumber_packages()

    monkeypatch.setattr("pytest_cuke.message_plugin.check_npm_package", lambda *args, **kwargs: "/package")
    plugin.check_npm_and_cucumber_packages()


def test_session_finish_adapter_without_plugin_is_noop() -> None:
    adapter = message_session_finish_hook()
    assert isinstance(adapter, MessageSessionFinishHookAdapter)
    assert adapter.message_plugin is None
    wrapper = adapter.pytest_sessionfinish(SimpleNamespace(), 0)  # type: ignore[arg-type]
    next(wrapper)
    with pytest.raises(StopIteration):
        wrapper.send(None)


def test_finish_scenario_hook_test_step_maps_exception_statuses(tmp_path: Path) -> None:
    cases = (
        (None, Status.passed, False),
        (pytest.skip.Exception("skip reason"), Status.skipped, False),
        (KeyboardInterrupt("interrupt reason"), Status.unknown, True),
        (ValueError("boom"), Status.failed, True),
    )
    for exception, expected_status, has_exception in cases:
        sent: list[Envelope] = []
        config = _make_config(
            tmp_path,
            hook=SimpleNamespace(
                pytest_cuke_message=lambda *, config, message, sent=sent: sent.append(message)
            ),
        )
        plugin = MessagePlugin(config=config)
        started = TestCaseStarted(
            attempt=0,
            id="tcs-1",
            test_case_id="tc-1",
            worker_id="master",
            timestamp=Timestamp(seconds=1, nanos=0),
        )
        plugin._finish_scenario_hook_test_step(
            config=config,
            test_case_started=started,
            test_step=TestStep(id="ts-hook", pickle_step_id="ps-hook", step_definition_ids=[]),
            start_timestamp=Timestamp(seconds=1, nanos=0),
            exception=exception,
        )
        finished = _payload(sent, "test_step_finished")[0]
        result = finished.test_step_result
        assert result.status is expected_status
        if exception is None:
            assert result.message is None
            assert result.exception is None
        else:
            assert result.message == str(exception)
            if has_exception:
                assert result.exception is not None
                assert result.exception.type == type(exception).__name__
                assert result.exception.message == str(exception)
            else:
                assert result.exception is None


def test_before_scenario_starts_attempt_and_tracks_hook_step_exception_and_mismatch(tmp_path: Path) -> None:
    feature, scenario = _scenario(uri="hooks.feature")
    nodeid = "hooks.feature::Scenario"
    context = RunContext()
    scenario_run = context.start_scenario(nodeid=nodeid, feature=feature, scenario=scenario)
    scenario_run.message_state.test_case = TestCase(id="tc-1", pickle_id="p-1", test_steps=[])
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)
    plugin.test_case_hook_steps_by_nodeid[nodeid] = {
        "before": TestStep(id="ts-before", pickle_step_id="ps-before", step_definition_ids=[])
    }
    request = SimpleNamespace(config=config, node=SimpleNamespace(nodeid=nodeid))
    exc = KeyboardInterrupt("hook interrupted")

    _complete_wrapper(
        plugin.pytest_cuke_before_scenario(request, context),
        excinfo=(type(exc), exc, None),
    )

    started = _payload(sent, "test_case_started")
    assert len(started) == 1
    assert started[0].id == scenario_run.attempt_id
    assert started[0].attempt == 0
    finished = _payload(sent, "test_step_finished")
    assert len(finished) == 1
    assert finished[0].test_step_result.status is Status.unknown
    assert finished[0].test_step_result.exception is not None
    assert finished[0].test_step_result.exception.type == "KeyboardInterrupt"

    other_feature, other_scenario = _scenario(uri="other.feature")
    other_context = RunContext()
    other_run = other_context.start_scenario(
        nodeid="other.feature::Scenario", feature=other_feature, scenario=other_scenario
    )
    other_run.attempt_id = "existing-attempt"
    other_run.message_state.test_case = TestCase(id="tc-2", pickle_id="p-2", test_steps=[])
    other_sent: list[Envelope] = []
    other_config = _make_config(
        tmp_path,
        context=other_context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: other_sent.append(message)),
    )
    other_config.pytest_cuke_id_generator = IdGenerator()
    other_plugin = MessagePlugin(config=other_config)
    other_request = SimpleNamespace(config=other_config, node=SimpleNamespace(nodeid="request.feature::Scenario"))

    _complete_wrapper(other_plugin.pytest_cuke_before_scenario(other_request, other_context))

    assert other_run.attempt_id == "existing-attempt"
    assert len(_payload(other_sent, "test_case_started")) == 1
    assert _payload(other_sent, "test_step_finished") == []


def test_after_scenario_handles_missing_start_finalizes_and_retains_state(tmp_path: Path) -> None:
    feature, scenario = _scenario(uri="after.feature")
    context = RunContext()
    scenario_run = context.start_scenario(
        nodeid="after.feature::Scenario", feature=feature, scenario=scenario
    )
    scenario_run.message_state.test_case = TestCase(id="tc-1", pickle_id="p-1", test_steps=[])
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)
    request = SimpleNamespace(config=config, node=SimpleNamespace(nodeid="after.feature::Scenario"))

    _complete_wrapper(plugin.pytest_cuke_after_scenario(request, context))

    assert sent == []
    assert scenario_run.message_state.test_case is None

    feature2, scenario2 = _scenario(uri="finalize.feature")
    context2 = RunContext()
    run2 = context2.start_scenario(
        nodeid="finalize.feature::Other", feature=feature2, scenario=scenario2
    )
    started = TestCaseStarted(
        attempt=0,
        id="tcs-2",
        test_case_id="tc-2",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    hook_step = TestStep(id="ts-hook", pickle_step_id="ps-hook", step_definition_ids=[])
    done_step = TestStep(id="ts-done", pickle_step_id="ps-done", step_definition_ids=[])
    started_step = TestStep(id="ts-started", pickle_step_id="ps-started", step_definition_ids=[])
    unstarted_step = TestStep(id="ts-unstarted", pickle_step_id="ps-unstarted", step_definition_ids=[])
    run2.message_state.test_case = TestCase(id="tc-2", pickle_id="p-2", test_steps=[])
    run2.message_state.test_case_started = started
    run2.message_state.test_steps = [hook_step, done_step, started_step, unstarted_step]
    run2.message_state.finished_test_step_ids = {"ts-done"}
    run2.message_state.test_step_start_timestamps = {"ts-started": Timestamp(seconds=1, nanos=0)}
    run2.message_state.active_test_step_id = "ts-started"
    sent2: list[Envelope] = []
    config2 = _make_config(
        tmp_path,
        context=context2,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    config2.pytest_cuke_id_generator = IdGenerator()
    plugin2 = MessagePlugin(config=config2)
    plugin2.scenario_hook_step_ids.add("ts-hook")
    request2 = SimpleNamespace(config=config2, node=SimpleNamespace(nodeid="finalize.feature::Scenario"))

    _complete_wrapper(plugin2.pytest_cuke_after_scenario(request2, context2))

    finished = _payload(sent2, "test_step_finished")
    assert [(item.test_step_id, item.test_step_result.status) for item in finished] == [
        ("ts-started", Status.failed),
        ("ts-unstarted", Status.skipped),
    ]
    assert len(_payload(sent2, "test_case_finished")) == 1
    assert run2.message_state.test_case_started is None
    assert run2.message_state.test_steps == []

    feature3, scenario3 = _scenario(uri="retain.feature")
    nodeid3 = "retain.feature::Scenario"
    context3 = RunContext()
    run3 = context3.start_scenario(nodeid=nodeid3, feature=feature3, scenario=scenario3)
    started3 = TestCaseStarted(
        attempt=0,
        id="tcs-3",
        test_case_id="tc-3",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    step3 = TestStep(id="ts-3", pickle_step_id="ps-3", step_definition_ids=[])
    run3.message_state.test_case = TestCase(id="tc-3", pickle_id="p-3", test_steps=[])
    run3.message_state.test_case_started = started3
    run3.message_state.test_steps = [step3]
    run3.message_state.finished_test_step_ids = {"ts-3"}
    sent3: list[Envelope] = []
    config3 = _make_config(
        tmp_path,
        context=context3,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent3.append(message)),
    )
    config3.pytest_cuke_id_generator = IdGenerator()
    plugin3 = MessagePlugin(config=config3)
    request3 = SimpleNamespace(config=config3, node=SimpleNamespace(nodeid=nodeid3))

    _complete_wrapper(plugin3.pytest_cuke_after_scenario(request3, context3))

    assert sent3 == []
    assert run3.message_state.test_case_started is started3
    assert run3.message_state.test_steps == [step3]


def test_reset_current_test_case_without_active_run_is_noop(tmp_path: Path) -> None:
    plugin, _ = _make_plugin(tmp_path)
    plugin._reset_current_test_case()


def test_finish_scenario_test_case_applies_teardown_and_interruption_fallbacks(tmp_path: Path) -> None:
    feature, scenario = _scenario(uri="fallback.feature")
    context = RunContext()
    scenario_run = context.start_scenario(
        nodeid="fallback.feature::Scenario", feature=feature, scenario=scenario
    )
    started = TestCaseStarted(
        attempt=0,
        id="tcs-1",
        test_case_id="tc-1",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    test_step = TestStep(id="ts-last", pickle_step_id="ps-last", step_definition_ids=[])
    error = ValueError("teardown boom")
    terminal = StepRun(step=Step(name="last", keyword="Given "), status="failed", exception=error)
    terminal.test_step_id = "ts-last"
    scenario_run.add_step_run(terminal)
    scenario_run.status = "failed"
    scenario_run.exception = error
    scenario_run.message_state.test_case_started = started
    scenario_run.message_state.pending_test_step_finish = PendingTestStepFinish(
        test_case_started=started,
        test_step=test_step,
        start_timestamp=Timestamp(seconds=1, nanos=0),
        finish_timestamp=Timestamp(seconds=2, nanos=0),
        status=Status.passed,
    )
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)

    plugin._finish_scenario_test_case(scenario_run)

    finished = _payload(sent, "test_step_finished")
    assert len(finished) == 1
    result = finished[0].test_step_result
    assert result.status is Status.failed
    assert result.message == "teardown boom"
    assert result.exception is not None
    assert result.exception.type == "ValueError"
    assert result.duration.seconds == 1
    assert result.duration.nanos == 0
    assert len(_payload(sent, "test_case_finished")) == 1
    assert scenario_run.message_state.test_case_started is None
    assert scenario_run.message_state.pending_test_step_finish is None

    feature2, scenario2 = _scenario(uri="interrupted.feature")
    context2 = RunContext()
    interrupted = context2.start_scenario(
        nodeid="interrupted.feature::Scenario", feature=feature2, scenario=scenario2
    )
    passing_step = StepRun(status="passed")
    passing_step.test_step_id = "ts-interrupted"
    interrupted.add_step_run(passing_step)
    interrupted.status = "interrupted"
    interrupted.exception = None
    interrupted.message_state.test_case_started = started
    interrupted.message_state.pending_test_step_finish = PendingTestStepFinish(
        test_case_started=started,
        test_step=TestStep(id="ts-interrupted", pickle_step_id="ps-i", step_definition_ids=[]),
        start_timestamp=Timestamp(seconds=1, nanos=0),
        finish_timestamp=Timestamp(seconds=2, nanos=0),
        status=Status.passed,
    )
    sent2: list[Envelope] = []
    config2 = _make_config(
        tmp_path,
        context=context2,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    plugin2 = MessagePlugin(config=config2)

    plugin2._finish_scenario_test_case(interrupted)

    result2 = _payload(sent2, "test_step_finished")[0].test_step_result
    assert result2.status is Status.unknown
    assert result2.message == "Scenario interrupted during teardown."
    assert result2.exception is not None
    assert result2.exception.type == "KeyboardInterrupt"
    assert result2.exception.message == "Scenario interrupted during teardown."

    feature3, scenario3 = _scenario(uri="plain.feature")
    context3 = RunContext()
    plain = context3.start_scenario(nodeid="plain.feature::Scenario", feature=feature3, scenario=scenario3)
    plain.status = "passed"
    plain.message_state.test_case_started = started
    pending_exception = ExceptionMessage(type="AssertionError", message="original failure")
    plain.message_state.pending_test_step_finish = PendingTestStepFinish(
        test_case_started=started,
        test_step=TestStep(id="ts-plain", pickle_step_id="ps-p", step_definition_ids=[]),
        start_timestamp=Timestamp(seconds=1, nanos=0),
        finish_timestamp=Timestamp(seconds=2, nanos=0),
        status=Status.failed,
        message="original failure",
        exception=pending_exception,
    )
    sent3: list[Envelope] = []
    config3 = _make_config(
        tmp_path,
        context=context3,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent3.append(message)),
    )
    plugin3 = MessagePlugin(config=config3)

    plugin3._finish_scenario_test_case(plain)

    result3 = _payload(sent3, "test_step_finished")[0].test_step_result
    assert result3.status is Status.failed
    assert result3.message == "original failure"
    assert result3.exception is not None
    assert result3.exception.type == "AssertionError"


def test_prepare_setup_skipped_test_case_creates_reuses_and_skips_existing(tmp_path: Path) -> None:
    feature, scenario = _scenario(
        name="Setup skip",
        uri="skip.feature",
        steps=(Step(name="first", keyword="Given "), Step(name="second", keyword="Then ")),
    )
    nodeid = "skip.feature::Setup skip"
    context = RunContext()
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)
    item = SimpleNamespace(
        nodeid=nodeid,
        callspec=SimpleNamespace(id="case-1", params={"feature": feature, "scenario": scenario}),
        fixturenames=("feature", "scenario"),
    )
    try:
        pytest.skip("setup skipped")
    except pytest.skip.Exception as exc:
        skip_exc = exc

    _complete_wrapper(
        plugin.pytest_runtest_setup(item),
        excinfo=(type(skip_exc), skip_exc, None),
    )

    assert len(sent) == 1
    created = sent[0].test_case
    assert created is not None
    assert len(created.test_steps) == 2
    scenario_run = context.get_scenario_run(nodeid)
    assert scenario_run is not None
    assert scenario_run.message_state.test_case is created
    assert scenario_run.status == "skipped"
    assert context.active_scenario_run is None

    plugin._prepare_setup_skipped_test_case(item)
    assert len(sent) == 1
    assert scenario_run.message_state.test_case is created

    cached_nodeid = "skip.feature::Cached"
    cached = TestCase(
        id="tc-cached",
        pickle_id="p-cached",
        test_steps=[TestStep(id="ts-cached", pickle_step_id="ps-cached", step_definition_ids=[])],
    )
    plugin.test_cases_by_nodeid[cached_nodeid] = cached
    cached_item = SimpleNamespace(
        nodeid=cached_nodeid,
        callspec=SimpleNamespace(id="case-cached", params={"feature": feature, "scenario": scenario}),
        fixturenames=("feature", "scenario"),
    )

    plugin._prepare_setup_skipped_test_case(cached_item)

    assert len(sent) == 1
    cached_run = context.get_scenario_run(cached_nodeid)
    assert cached_run is not None
    assert cached_run.message_state.test_case is cached
    assert cached_run.status == "skipped"
    assert context.active_scenario_run is None


def test_finish_setup_skipped_test_case_guards_and_xfail_outcome(tmp_path: Path) -> None:
    feature, scenario = _scenario(uri="setup-skip.feature")
    context = RunContext()
    scenario_run = context.start_scenario(
        nodeid="setup-skip.feature::Scenario", feature=feature, scenario=scenario
    )
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)

    plugin._finish_setup_skipped_test_case(scenario_run, SimpleNamespace(longrepr=None))
    assert sent == []

    started = TestCaseStarted(
        attempt=0,
        id="tcs-existing",
        test_case_id="tc-existing",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    scenario_run.message_state.test_case = TestCase(id="tc-existing", pickle_id="p-existing", test_steps=[])
    scenario_run.message_state.test_case_started = started
    plugin._finish_setup_skipped_test_case(scenario_run, SimpleNamespace(longrepr=None))
    assert sent == []

    feature2, scenario2 = _scenario(uri="setup-xfail.feature")
    context2 = RunContext()
    xfail_run = context2.start_scenario(
        nodeid="setup-xfail.feature::Scenario", feature=feature2, scenario=scenario2
    )
    xfail_step = TestStep(id="ts-xfail", pickle_step_id="ps-xfail", step_definition_ids=[])
    xfail_run.message_state.test_case = TestCase(
        id="tc-xfail", pickle_id="p-xfail", test_steps=[xfail_step]
    )
    xfail_run.message_state.test_steps = [xfail_step]
    sent2: list[Envelope] = []
    config2 = _make_config(
        tmp_path,
        context=context2,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    config2.pytest_cuke_id_generator = IdGenerator()
    plugin2 = MessagePlugin(config=config2)

    plugin2._finish_setup_skipped_test_case(
        xfail_run,
        SimpleNamespace(longrepr=("file.py", 1, "skip line"), wasxfail="expected failure"),
    )

    attachments = _payload(sent2, "attachment")
    assert len(attachments) == 1
    payload = json.loads(attachments[0].body)
    assert payload == {
        "testCaseStartedId": sent2[0].test_case_started.id,
        "outcome": "xfail",
        "reason": "expected failure",
        "executed": False,
    }
    finished = _payload(sent2, "test_step_finished")
    assert len(finished) == 1
    assert finished[0].test_step_result.status is Status.skipped
    assert finished[0].test_step_result.message == "skip line"


def test_logreport_guards_and_rerun_teardown(tmp_path: Path) -> None:
    plugin, _config = _make_plugin(tmp_path)
    plugin.pytest_runtest_logreport(SimpleNamespace(nodeid="missing", when="call", outcome="passed"))

    feature, scenario = _scenario(uri="rerun.feature")
    context = RunContext()
    scenario_run = context.start_scenario(
        nodeid="rerun.feature::Scenario", feature=feature, scenario=scenario
    )
    started = TestCaseStarted(
        attempt=0,
        id="tcs-rerun",
        test_case_id="tc-rerun",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    scenario_run.message_state.test_case_started = started
    sent: list[Envelope] = []
    config2 = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin2 = MessagePlugin(config=config2)
    plugin2.pytest_runtest_logreport(
        SimpleNamespace(nodeid=scenario_run.nodeid, when="teardown", outcome="rerun")
    )
    finished = _payload(sent, "test_case_finished")
    assert len(finished) == 1
    assert finished[0].will_be_retried is True
    assert scenario_run.message_state.test_case_started is None

    feature2, scenario2 = _scenario(uri="xfail-log.feature")
    context2 = RunContext()
    no_start_run = context2.start_scenario(
        nodeid="xfail-log.feature::Scenario", feature=feature2, scenario=scenario2
    )
    sent2: list[Envelope] = []
    config3 = _make_config(
        tmp_path,
        context=context2,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    plugin3 = MessagePlugin(config=config3)
    plugin3.pytest_runtest_logreport(
        SimpleNamespace(
            nodeid=no_start_run.nodeid,
            when="call",
            outcome="skipped",
            wasxfail="reason",
            failed=False,
            skipped=True,
            longrepr="skip reason",
        )
    )
    plugin3.pytest_runtest_logreport(
        SimpleNamespace(
            nodeid=no_start_run.nodeid,
            when="call",
            outcome="skipped",
            wasxfail=None,
            failed=False,
            skipped=True,
            longrepr="skip reason",
        )
    )
    assert sent2 == []


def test_step_error_skip_and_interrupt_with_later_step_cleanup(tmp_path: Path) -> None:
    failed_step = Step(name="failing", keyword="When ")
    done_step = Step(name="done later", keyword="Then ")
    hook_step = Step(name="hook later", keyword="And ")
    open_step = Step(name="unfinished later", keyword="But ")
    scenario = Scenario(name="Tolerant", steps=(failed_step, done_step, hook_step, open_step))
    feature = Feature(name="Step errors", uri="step-errors.feature")
    context = RunContext()
    nodeid = "step-errors.feature::Tolerant"
    scenario_run = context.start_scenario(nodeid=nodeid, feature=feature, scenario=scenario)
    started = TestCaseStarted(
        attempt=0,
        id="attempt-1",
        test_case_id="tc-1",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    test_steps = [
        TestStep(id=f"ts-{index}", pickle_step_id=f"ps-{index}", step_definition_ids=[])
        for index in range(4)
    ]
    scenario_run.message_state.test_case_started = started
    scenario_run.message_state.test_steps = test_steps
    scenario_run.message_state.test_steps_by_identity = {
        id(step): test_step for step, test_step in zip((failed_step, done_step, hook_step, open_step), test_steps)
    }
    scenario_run.message_state.finished_test_step_ids = {"ts-1"}
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)
    plugin.scenario_hook_step_ids.add("ts-2")
    request = SimpleNamespace(config=config)
    context.start_step(failed_step)

    plugin.pytest_cuke_step_error(
        request=request,
        run=context,
        step_func=lambda: None,
        step_func_args={},
        exception=pytest.skip.Exception("skip reason"),
        step_definition=object(),
        tolerated=False,
    )

    finished = _payload(sent, "test_step_finished")
    assert [(item.test_step_id, item.test_step_result.status) for item in finished] == [
        ("ts-0", Status.skipped),
        ("ts-3", Status.skipped),
    ]
    assert [item.test_step_id for item in _payload(sent, "test_step_started")] == ["ts-0", "ts-3"]
    assert finished[0].test_step_result.message == "skip reason"

    feature2 = Feature(name="Interrupt", uri="interrupt.feature")
    step2 = Step(name="interrupted", keyword="Given ")
    scenario2 = Scenario(name="Interrupt", steps=(step2,))
    context2 = RunContext()
    run2 = context2.start_scenario(nodeid="interrupt.feature::Interrupt", feature=feature2, scenario=scenario2)
    run2.message_state.test_case_started = started
    test_step2 = TestStep(id="ts-interrupt", pickle_step_id="ps-interrupt", step_definition_ids=[])
    run2.message_state.test_steps = [test_step2]
    run2.message_state.test_steps_by_identity = {id(step2): test_step2}
    sent2: list[Envelope] = []
    config2 = _make_config(
        tmp_path,
        context=context2,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    plugin2 = MessagePlugin(config=config2)
    context2.start_step(step2)

    plugin2.pytest_cuke_step_error(
        request=SimpleNamespace(config=config2),
        run=context2,
        step_func=lambda: None,
        step_func_args={},
        exception=KeyboardInterrupt("interrupted"),
        step_definition=object(),
        tolerated=False,
    )

    result = _payload(sent2, "test_step_finished")[0].test_step_result
    assert result.status is Status.unknown
    assert result.message == "interrupted"
    assert result.exception is not None and result.exception.type == "KeyboardInterrupt"


def test_step_func_lookup_error_without_pickle_id_and_with_existing_start(tmp_path: Path) -> None:
    step = Step(name="missing definition", keyword="Given ")
    feature = Feature(name="Lookup", uri="lookup.feature")
    scenario = Scenario(name="Lookup", steps=(step,))
    context = RunContext()
    nodeid = "lookup.feature::Lookup"
    run = context.start_scenario(nodeid=nodeid, feature=feature, scenario=scenario)
    started = TestCaseStarted(
        attempt=0,
        id="attempt-lookup",
        test_case_id="tc-lookup",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    test_step = TestStep(id="ts-lookup", pickle_step_id=None, step_definition_ids=[])
    run.message_state.test_case_started = started
    run.message_state.test_steps = [test_step]
    run.message_state.test_steps_by_identity = {id(step): test_step}
    run.message_state.test_step_start_timestamps = {"ts-lookup": Timestamp(seconds=1, nanos=0)}
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)
    context.start_step(step)

    plugin.pytest_cuke_step_func_lookup_error(
        request=SimpleNamespace(config=config),
        run=context,
        exception=ValueError("undefined parameter type 'missing'"),
    )

    assert _payload(sent, "suggestion") == []
    assert _payload(sent, "undefined_parameter_type") == []
    assert _payload(sent, "test_step_started") == []
    finished = _payload(sent, "test_step_finished")
    assert len(finished) == 1
    assert finished[0].test_step_result.status is Status.undefined


def test_undefined_parameter_types_from_handles_cycles_invalid_and_chained_values() -> None:
    class InvalidDiagnostics(Exception):
        undefined_parameter_types = (
            "not-a-tuple",
            ("expr", ""),
            ("expr-valid", "valid-name"),
        )
        _pytest_cuke_undefined_parameter_type = ("chained-expr", "chained-name")

    error = InvalidDiagnostics("Undefined parameter type {missing} and Undefined parameter type 'quoted'")
    error.__cause__ = error

    assert MessagePlugin._undefined_parameter_types_from(error, fallback_expression="fallback") == (
        ("expr-valid", "valid-name"),
        ("chained-expr", "chained-name"),
    )

    no_attribute = RuntimeError("Undefined parameter type 'alpha'")
    assert MessagePlugin._undefined_parameter_types_from(no_attribute, fallback_expression="pattern") == (
        ("pattern", "alpha"),
    )
    assert MessagePlugin._undefined_parameter_types_from(RuntimeError("plain message"), fallback_expression="pattern") == ()
    assert MessagePlugin._undefined_parameter_types_from(RuntimeError("Undefined parameter type {beta}")) == ()


def test_finish_test_step_records_scenario_state_trace_and_clears_state(tmp_path: Path) -> None:
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)
    started = TestCaseStarted(
        attempt=0,
        id="tcs-1",
        test_case_id="tc-1",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    test_step = TestStep(id="ts-trace", pickle_step_id="ps-trace", step_definition_ids=[])
    state = ScenarioMessageState()
    state.active_test_step_id = "ts-trace"
    state.test_step_start_timestamps = {"ts-trace": Timestamp(seconds=1, nanos=0)}
    state.pending_test_step_finish = PendingTestStepFinish(
        test_case_started=started,
        test_step=test_step,
        start_timestamp=Timestamp(seconds=1, nanos=0),
        finish_timestamp=Timestamp(seconds=1, nanos=0),
        status=Status.passed,
    )

    plugin._finish_test_step(
        config=config,
        test_case_started=started,
        test_step=test_step,
        start_timestamp=Timestamp(seconds=1, nanos=0),
        status=Status.failed,
        message="failure",
        exception=ExceptionMessage(type="AssertionError", message="failure"),
        exception_stack_trace="trace text",
        scenario_message_state=state,
        defer_final_step=False,
        finish_timestamp=Timestamp(seconds=2, nanos=0),
    )

    finished = _payload(sent, "test_step_finished")
    assert len(finished) == 1
    assert finished[0].test_step_result.status is Status.failed
    assert state.pending_test_step_finish is None
    assert state.active_test_step_id is None
    assert state.finished_test_step_ids == {"ts-trace"}
    assert state.test_step_start_timestamps == {}
    assert state.test_step_exception_traces == {}


def test_attach_supports_bytearray_integer_and_disabled_paths(tmp_path: Path) -> None:
    disabled, _disabled_config = _make_plugin(
        tmp_path,
        options={"cuke_messages_ndjson": None, "cuke_html": None, "cuke_allure": None},
    )
    disabled.pytest_cuke_attach(
        object(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        "ignored",
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )

    feature, scenario = _scenario(uri="attach.feature")
    context = RunContext()
    scenario_run = context.start_scenario(nodeid="attach.feature::Scenario", feature=feature, scenario=scenario)
    started = TestCaseStarted(
        attempt=0,
        id="tcs-attach",
        test_case_id="tc-attach",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    scenario_run.message_state.test_case = TestCase(id="tc-attach", pickle_id="p-attach", test_steps=[])
    scenario_run.message_state.test_case_started = started
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)
    request = SimpleNamespace(config=config)

    plugin.pytest_cuke_attach(
        request,
        context,
        bytearray(b"hi"),
        None,
        "data.bin",
        None,
        None,
        None,
        None,
        None,
        None,
    )
    plugin.pytest_cuke_attach(
        request,
        context,
        123,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )

    attachments = _payload(sent, "attachment")
    assert len(attachments) == 2
    binary = attachments[0]
    assert binary.body == "aGk="
    assert binary.content_encoding is ContentEncoding.base64
    assert binary.media_type == "application/octet-stream"
    assert binary.file_name == "data.bin"
    textual = attachments[1]
    assert textual.body == "123"
    assert textual.content_encoding is ContentEncoding.identity
    assert textual.media_type == "text/plain;charset=UTF-8"


def test_sessionfinish_reports_validation_failure_and_process_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[Envelope] = []
    plugin, config = _make_plugin(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin.test_run_started_id = "run-1"
    plugin.after_test_run_hook_id = "after-hook"
    plugin.finish_process_messages_thread = lambda: None
    session = SimpleNamespace(config=config, exitstatus=0)

    _finish_session(plugin, session, 0)

    terminal = [message.test_run_finished for message in sent if message.test_run_finished is not None]
    assert len(terminal) == 1
    assert terminal[0].success is False
    assert terminal[0].message == "pytest session exit status: 0; Messages validation failed"
    assert terminal[0].exception is not None
    assert terminal[0].exception.type == "MessageValidationError"

    sent2: list[Envelope] = []
    plugin2, config2 = _make_plugin(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    config2.pytest_cuke_id_generator = IdGenerator()
    plugin2.test_run_started_id = "run-2"
    plugin2.after_test_run_hook_id = "after-hook-2"

    def fail_finish() -> None:
        raise RuntimeError("join exploded")

    plugin2.finish_process_messages_thread = fail_finish
    session2 = SimpleNamespace(config=config2, exitstatus=0)

    _finish_session(plugin2, session2, 0)

    assert session2.exitstatus != 0
    assert any(
        "join exploded" in diagnostic.message for diagnostic in plugin2.message_diagnostics
    )

    sent3: list[Envelope] = []
    plugin3, config3 = _make_plugin(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent3.append(message)),
    )
    config3.pytest_cuke_id_generator = IdGenerator()
    plugin3.test_run_started_id = "run-3"
    plugin3.after_test_run_hook_id = "after-hook-3"
    plugin3.finish_process_messages_thread = lambda: None
    config3.option.cuke_html = str(tmp_path / "report.html")
    plugin3.generate_html_report = lambda: (_ for _ in ()).throw(RuntimeError("html exploded"))  # type: ignore[method-assign]
    cleanup_target = tmp_path / "temp-messages.ndjson"
    cleanup_target.write_text("", encoding="utf-8")
    plugin3.is_messages_file_temp = True
    plugin3.messages_file_path = cleanup_target
    unlink = os.unlink

    def fail_cleanup(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == cleanup_target:
            raise OSError("cleanup exploded")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr("pytest_cuke.message_plugin.os.unlink", fail_cleanup)
    session3 = SimpleNamespace(config=config3, exitstatus=0)

    _finish_session(plugin3, session3, 0)

    messages = [diagnostic.message for diagnostic in plugin3.message_diagnostics]
    assert any("html exploded" in message for message in messages)
    assert any("cleanup exploded" in message for message in messages)
    assert session3.exitstatus != 0


def test_sessionfinish_formatter_success_failure_and_abort_paths(tmp_path: Path) -> None:
    class FinishFormatter:
        def __init__(self) -> None:
            self.finish_calls = 0
            self.abort_calls = 0
            self.failed = False

        def finish(self) -> None:
            self.finish_calls += 1
            self.failed = True
            raise RuntimeError("formatter finish exploded")

        def abort(self) -> None:
            self.abort_calls += 1

    sent: list[Envelope] = []
    plugin, config = _make_plugin(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin.test_run_started_id = "run-f"
    plugin.after_test_run_hook_id = "after-f"
    plugin.finish_process_messages_thread = lambda: None
    formatter = FinishFormatter()
    plugin.formatter_session = formatter  # type: ignore[assignment]
    session = SimpleNamespace(config=config, exitstatus=0)

    _finish_session(plugin, session, 0)

    assert formatter.finish_calls == 1
    assert formatter.abort_calls == 0
    assert session.exitstatus != 0
    assert any("formatter finish exploded" in diagnostic.message for diagnostic in plugin.message_diagnostics)

    class AbortFormatter:
        def __init__(self) -> None:
            self.finish_calls = 0
            self.abort_calls = 0
            self.failed = False

        def finish(self) -> None:
            self.finish_calls += 1

        def abort(self) -> None:
            self.abort_calls += 1

    sent2: list[Envelope] = []
    plugin2, config2 = _make_plugin(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent2.append(message)),
    )
    config2.pytest_cuke_id_generator = IdGenerator()
    plugin2.test_run_started_id = "run-a"
    plugin2.after_test_run_hook_id = "after-a"
    plugin2.finish_process_messages_thread = lambda: None
    plugin2.is_xdist_controller = True
    plugin2._finalize_xdist_message_stream = lambda session: False  # type: ignore[method-assign]
    abort_formatter = AbortFormatter()
    plugin2.formatter_session = abort_formatter  # type: ignore[assignment]
    session2 = SimpleNamespace(config=config2, exitstatus=0)

    _finish_session(plugin2, session2, 0)

    assert abort_formatter.finish_calls == 0
    assert abort_formatter.abort_calls == 1
    assert session2.exitstatus != 0


def test_worker_sessionfinish_publishes_manifest_tail_and_cleanup_error(tmp_path: Path) -> None:
    sent: list[Envelope] = []
    hook = SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message))
    worker, config = _make_plugin(
        tmp_path,
        workerinput={"workerid": "gw0"},
        workeroutput={},
        hook=hook,
    )
    config.pytest_cuke_id_generator = IdGenerator()
    worker.test_run_started_id = "run-w"
    worker.after_test_run_hook_id = "after-w"
    worker.start_process_messages_thread()
    queued_payload = {"attachment": {"body": "queued", "contentEncoding": "IDENTITY", "mediaType": "text/plain"}}
    worker.process_messages_io_queue.put(json.dumps(queued_payload))
    session = SimpleNamespace(config=config, exitstatus=0)

    _finish_session(worker, session, 0)

    output = config.workeroutput[_WORKER_MESSAGE_OUTPUT_KEY]
    assert output["tail_batch"]["worker_id"] == "gw0"
    assert output["tail_batch"]["sequence"] == 0
    assert output["tail_batch"]["envelopes"] == [queued_payload]
    manifest = output["manifest"]
    assert manifest == {
        "worker_id": "gw0",
        "batch_count": 1,
        "envelope_count": 1,
        "complete": True,
        "last_sequence": 0,
        "interruption_reason": None,
    }

    error_worker, error_config = _make_plugin(tmp_path, workerinput={"workerid": "gw1"})
    session2 = SimpleNamespace(config=error_config, exitstatus=0)
    error_worker._publish_worker_message_manifest(session2)
    assert session2.exitstatus != 0
    assert any(
        "workeroutput" in diagnostic.message for diagnostic in error_worker.message_diagnostics
    )

    no_batcher, no_batcher_config = _make_plugin(
        tmp_path, workerinput={"workerid": "gw2"}, workeroutput={}
    )
    no_batcher.worker_message_batcher = None
    session3 = SimpleNamespace(config=no_batcher_config, exitstatus=0)
    no_batcher._publish_worker_message_manifest(session3)
    assert session3.exitstatus != 0

    incomplete, incomplete_config = _make_plugin(
        tmp_path, workerinput={"workerid": "gw3"}, workeroutput={}
    )
    incomplete.message_transport = None
    session4 = SimpleNamespace(config=incomplete_config, exitstatus=0)
    incomplete._publish_worker_message_manifest(session4)
    manifest4 = incomplete_config.workeroutput[_WORKER_MESSAGE_OUTPUT_KEY]["manifest"]
    assert manifest4["complete"] is False
    assert manifest4["interruption_reason"] == "worker message validation or a transport sink failed"

    cleanup_worker, cleanup_config = _make_plugin(
        tmp_path, workerinput={"workerid": "gw4"}, workeroutput={}, hook=hook
    )
    cleanup_config.pytest_cuke_id_generator = IdGenerator()
    cleanup_worker.test_run_started_id = "run-c"
    cleanup_worker.after_test_run_hook_id = "after-c"
    cleanup_file = tmp_path / "worker-temp.ndjson"
    cleanup_file.write_text("", encoding="utf-8")
    cleanup_worker.is_messages_file_temp = True
    cleanup_worker.messages_file_path = cleanup_file
    cleanup_session = SimpleNamespace(config=cleanup_config, exitstatus=0)
    original_unlink = os.unlink

    def deny_cleanup(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == cleanup_file:
            raise OSError("worker cleanup failed")
        original_unlink(path, *args, **kwargs)

    with pytest.MonkeyPatch.context() as scoped:
        scoped.setattr("pytest_cuke.message_plugin.os.unlink", deny_cleanup)
        _finish_session(cleanup_worker, cleanup_session, 0)

    assert cleanup_session.exitstatus != 0
    assert any(
        "worker cleanup failed" in diagnostic.message
        for diagnostic in cleanup_worker.message_diagnostics
    )


def test_finalize_xdist_message_stream_missing_receiver_and_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hook = SimpleNamespace(pytest_cuke_message=lambda *, config, message: None)
    plugin, config = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    plugin.worker_message_receiver = None
    session = SimpleNamespace(config=config, exitstatus=0)

    assert plugin._finalize_xdist_message_stream(session) is False
    assert session.exitstatus != 0
    assert any(
        "no worker Messages receiver" in diagnostic.message for diagnostic in plugin.message_diagnostics
    )

    plugin, config = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    plugin.accepted_message_payloads = [
        _started_wire(run_id="run-1"),
        _finished_wire(run_id="run-1"),
    ]
    receiver = plugin.worker_message_receiver
    assert receiver is not None
    receiver.register_expected_worker("gw0")
    batcher = MessageBatcher("gw0")
    receiver.record_manifest(batcher.make_manifest(complete=True).to_payload(), expected_worker_id="gw0")
    session2 = SimpleNamespace(config=config, exitstatus=0)

    assert plugin._finalize_xdist_message_stream(session2) is True
    assert session2.exitstatus == 0
    written = [json.loads(line) for line in (tmp_path / "messages.ndjson").read_text(encoding="utf-8").splitlines()]
    assert written[0]["testRunStarted"]["id"] == "master:run-1"
    assert written[-1]["testRunFinished"]["success"] is True
    assert written[-1]["testRunFinished"]["testRunStartedId"] == "master:run-1"
    assert plugin.message_diagnostics == []

    plugin2, config2 = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    plugin2.accepted_message_payloads = [
        _started_wire(run_id="run-2"),
        _finished_wire(run_id="run-2"),
    ]
    receiver2 = plugin2.worker_message_receiver
    assert receiver2 is not None
    receiver2.register_expected_worker("gw-missing")
    batcher2 = MessageBatcher("gw0")
    orphan = {"attachment": {"body": "x", "contentEncoding": "IDENTITY", "mediaType": "text/plain", "testCaseStartedId": "missing"}}
    malformed_envelope = {"attachment": "not-an-object"}
    receiver2.receive_batch(batcher2.make_batch((orphan,)).to_payload())
    receiver2.record_manifest(batcher2.make_manifest(complete=True).to_payload(), expected_worker_id="gw0")
    batcher3 = MessageBatcher("gw1")
    receiver2.receive_batch(batcher3.make_batch((malformed_envelope,)).to_payload())
    receiver2.record_manifest(batcher3.make_manifest(complete=True).to_payload(), expected_worker_id="gw1")
    session3 = SimpleNamespace(config=config2, exitstatus=0)

    assert plugin2._finalize_xdist_message_stream(session3) is False
    assert session3.exitstatus != 0
    codes = {diagnostic.code for diagnostic in plugin2.message_diagnostics}
    assert {"missing_worker_manifest", "interrupted_worker_transfer", "partial_stream", "ORPHAN_REFERENCE"} <= codes
    output_path = tmp_path / "messages.ndjson"
    written2 = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()]
    assert written2[-1]["testRunFinished"]["success"] is False

    plugin3, config3 = _make_plugin(tmp_path, options={"numprocesses": 2}, hook=hook)
    plugin3.accepted_message_payloads = [
        _started_wire(run_id="run-3"),
        _finished_wire(run_id="run-3"),
    ]
    receiver3 = plugin3.worker_message_receiver
    assert receiver3 is not None
    receiver3.register_expected_worker("gw0")
    receiver3.record_manifest(MessageBatcher("gw0").make_manifest(complete=True).to_payload(), expected_worker_id="gw0")
    monkeypatch.setattr(
        "pytest_cuke.message_plugin._write_message_stream",
        lambda path, envelopes: (_ for _ in ()).throw(OSError("disk full")),
    )
    session4 = SimpleNamespace(config=config3, exitstatus=0)

    assert plugin3._finalize_xdist_message_stream(session4) is False
    assert session4.exitstatus != 0
    assert any("disk full" in diagnostic.message for diagnostic in plugin3.message_diagnostics)


def test_generate_tests_emits_gherkin_and_pickle_without_source_content(tmp_path: Path) -> None:
    scenario = Scenario(name="Scenario", steps=(Step(name="a step", keyword="Given "),))
    feature = Feature(name="No source", uri="nosource.feature", scenarios=(scenario,))
    call = SimpleNamespace(params={"feature": feature, "scenario": scenario}, id="call-1")
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)
    metafunc = SimpleNamespace(fixturenames=("feature", "scenario"), _calls=[call], config=config)

    generator = plugin.pytest_generate_tests(metafunc)
    next(generator)
    try:
        generator.send(None)
    except StopIteration:
        pass
    else:
        raise AssertionError("pytest_generate_tests did not finish")

    assert [message.gherkin_document is not None for message in sent] == [True, False]
    assert [message.pickle is not None for message in sent] == [False, True]
    assert all(message.source is None for message in sent)
    assert all(message.attachment is None for message in sent)


def test_with_exception_stack_trace_searches_run_context_scenarios(tmp_path: Path) -> None:
    message = Envelope(
        test_step_finished=TestStepFinished(
            test_case_started_id="tcs-1",
            test_step_id="ts-1",
            timestamp=Timestamp(seconds=2, nanos=0),
            test_step_result=TestStepResult(
                duration=Duration(seconds=0, nanos=0),
                status=Status.failed,
                exception=ExceptionMessage(type="AssertionError", message="boom"),
            ),
        )
    )
    plugin, _config = _make_plugin(tmp_path)
    assert plugin._with_exception_stack_trace(message) is message

    context = RunContext()
    config2 = _make_config(tmp_path, context=context)
    plugin2 = MessagePlugin(config=config2)
    assert plugin2._with_exception_stack_trace(message) is message

    feature_a, scenario_a = _scenario(uri="a.feature")
    feature_b, scenario_b = _scenario(uri="b.feature")
    run_a = context.start_scenario(nodeid="a.feature::Scenario", feature=feature_a, scenario=scenario_a)
    run_b = context.start_scenario(nodeid="b.feature::Scenario", feature=feature_b, scenario=scenario_b)
    run_a.message_state.test_case_started = TestCaseStarted(
        attempt=0,
        id="other-attempt",
        test_case_id="tc-a",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    run_b.message_state.test_case_started = TestCaseStarted(
        attempt=0,
        id="tcs-1",
        test_case_id="tc-b",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )
    run_b.message_state.test_step_exception_traces = {"ts-1": "found trace"}
    context.active_scenario_run = run_a

    wrapped = plugin2._with_exception_stack_trace(message)

    assert wrapped is not message
    payload = message_to_dict(wrapped) if hasattr(wrapped, "attachment") else wrapped.model_dump()
    assert payload["testStepFinished"]["testStepResult"]["exception"]["stackTrace"] == "found trace"


def test_fixture_setup_skips_hook_already_registered(tmp_path: Path) -> None:
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)

    def hook_func() -> None:
        pass

    plugin.hook_registry.add(id(hook_func))
    wrapper = plugin.pytest_fixture_setup(SimpleNamespace(func=hook_func), SimpleNamespace())
    next(wrapper)
    with pytest.raises(StopIteration):
        wrapper.send(None)
    assert sent == []


def test_finish_test_step_defers_last_step_without_clearing_unrelated_active_step(tmp_path: Path) -> None:
    feature, scenario = _scenario(uri="defer.feature")
    context = RunContext()
    run = context.start_scenario(nodeid="defer.feature::Scenario", feature=feature, scenario=scenario)
    test_step = TestStep(id="ts-last", pickle_step_id="ps-last", step_definition_ids=[])
    run.message_state.test_steps = [test_step]
    run.message_state.defer_test_case_finish = True
    run.message_state.active_test_step_id = "other-step"
    sent: list[Envelope] = []
    config = _make_config(
        tmp_path,
        context=context,
        hook=SimpleNamespace(pytest_cuke_message=lambda *, config, message: sent.append(message)),
    )
    plugin = MessagePlugin(config=config)
    started = TestCaseStarted(
        attempt=0,
        id="tcs-defer",
        test_case_id="tc-defer",
        worker_id="master",
        timestamp=Timestamp(seconds=1, nanos=0),
    )

    plugin._finish_test_step(
        config=config,
        test_case_started=started,
        test_step=test_step,
        start_timestamp=Timestamp(seconds=1, nanos=0),
        status=Status.passed,
        defer_final_step=True,
    )

    assert sent == []
    assert run.message_state.pending_test_step_finish is not None
    assert run.message_state.pending_test_step_finish.status is Status.passed
    assert run.message_state.active_test_step_id == "other-step"
    assert run.message_state.finished_test_step_ids == {"ts-last"}


class _Registry:
    def __init__(self, steps: list[Any], parent: Any = None) -> None:
        self.steps = steps
        self.parent = parent

    def __iter__(self) -> Any:
        return iter(self.steps)


class _FakeDefinition:
    def __init__(self) -> None:
        self.parser = SimpleNamespace(_get_parameter_type_registry=None)
        self.anonymous_group_names = None

    def as_message(self, config: Any) -> Any:
        del config
        return SimpleNamespace(
            id="sd-1",
            source_reference=SimpleNamespace(
                uri="file:///steps.py",
                location=SimpleNamespace(line=2),
            ),
        )


def test_pytest_runtest_setup_rebuilds_stale_case_and_reuses_matching_case(tmp_path: Path) -> None:
    scenario = Scenario(name="Setup", steps=(Step(name="step one", keyword="Given "),))
    feature = Feature(name="Setup feature", uri="setup.feature", scenarios=(scenario,))
    nodeid = "setup.feature::Setup"
    definition = _FakeDefinition()
    registry = _Registry([definition, definition])
    sent: list[Envelope] = []

    def match_step(*, request: Any, run: Any) -> Any:
        del request, run
        raise Matcher.MatchNotFoundError("no match")

    hook = SimpleNamespace(
        pytest_cuke_message=lambda *, config, message: sent.append(message),
        pytest_cuke_match_step_definition_to_step=match_step,
        pytest_cuke_before_scenario=lambda: None,
        pytest_cuke_after_scenario=lambda: None,
    )
    context = RunContext()
    config = _make_config(tmp_path, context=context, hook=hook)
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)
    plugin.test_cases_by_nodeid[nodeid] = TestCase(id="stale", pickle_id="stale", test_steps=[])

    def getfixturevalue(name: str) -> Any:
        if name == "feature":
            return feature
        if name == "scenario":
            return scenario
        if name == "step_registry":
            return registry
        if name == "step_matcher":
            raise RuntimeError("step matcher unavailable")
        raise AssertionError(name)

    request = SimpleNamespace(
        config=config,
        node=SimpleNamespace(nodeid=nodeid),
        getfixturevalue=getfixturevalue,
    )
    item = SimpleNamespace(
        nodeid=nodeid,
        fixturenames=("feature", "scenario"),
        _request=request,
        session=SimpleNamespace(config=config),
    )

    _complete_wrapper(plugin.pytest_runtest_setup(item))

    created = plugin.test_cases_by_nodeid[nodeid]
    assert created.id != "stale"
    assert len(created.test_steps) == 1
    test_cases = [message.test_case for message in sent if getattr(message, "test_case", None) is not None]
    assert len(test_cases) == 1
    assert test_cases[0].id == created.id
    missing = [message.attachment for message in sent if getattr(message, "attachment", None) is not None]
    assert any(json.loads(attachment.body).get("kind") == "missing-step" for attachment in missing)

    sent.clear()
    _complete_wrapper(plugin.pytest_runtest_setup(item))

    assert plugin.test_cases_by_nodeid[nodeid] is created
    assert not any(getattr(message, "test_case", None) is not None for message in sent)


def test_generate_html_report_handles_missing_messages_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin, config = _make_plugin(tmp_path)
    config.option.cuke_html = str(tmp_path / "report.html")
    plugin.messages_file_path = tmp_path / "missing.ndjson"
    rendered: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "pytest_cuke.message_plugin.render_cucumber_html",
        lambda messages, package: rendered.append((messages, package)) or "<html>empty</html>",
    )

    plugin.generate_html_report()

    assert rendered == [("", plugin.npm_formatter_package)]
    assert (tmp_path / "report.html").read_text(encoding="utf-8") == "<html>empty</html>"


def test_pytest_runtest_setup_without_run_context_and_without_steps_still_binds_launch(
    tmp_path: Path,
) -> None:
    scenario = Scenario(name="Empty", steps=())
    feature = Feature(name="Empty feature", uri="empty.feature", scenarios=(scenario,))
    nodeid = "empty.feature::Empty"
    sent: list[Envelope] = []
    hook = SimpleNamespace(
        pytest_cuke_message=lambda *, config, message: sent.append(message),
        pytest_cuke_before_scenario=lambda: None,
        pytest_cuke_after_scenario=lambda: None,
    )
    config = _make_config(tmp_path, hook=hook)
    config.pytest_cuke_id_generator = IdGenerator()
    plugin = MessagePlugin(config=config)

    def getfixturevalue(name: str) -> Any:
        if name == "feature":
            return feature
        if name == "scenario":
            return scenario
        if name == "step_registry":
            return None
        raise AssertionError(name)

    request = SimpleNamespace(
        config=config,
        node=SimpleNamespace(nodeid=nodeid),
        getfixturevalue=getfixturevalue,
    )
    item = SimpleNamespace(
        nodeid=nodeid,
        fixturenames=("feature", "scenario"),
        _request=request,
        session=SimpleNamespace(config=config),
    )

    _complete_wrapper(plugin.pytest_runtest_setup(item))

    test_cases = [message.test_case for message in sent if getattr(message, "test_case", None) is not None]
    assert len(test_cases) == 1
    assert test_cases[0].test_steps == []
    assert len(plugin.ide_bindings.source_identities_by_key) == 1
    assert list(plugin.ide_bindings.test_case_ids_by_nodeid[nodeid]) == [(None, test_cases[0].id)]
    launch = [message.attachment for message in sent if getattr(message, "attachment", None) is not None]
    assert len(launch) == 1
    assert json.loads(launch[0].body)["testCaseId"] == test_cases[0].id
