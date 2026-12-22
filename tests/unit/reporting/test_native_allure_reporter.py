from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from native_allure_fakes import FakeStatus, block_allure_imports, install_fake_allure
from pytest_cuke.allure_conversion import AllureConversionError
from pytest_cuke.const import PYTEST_STEP_OUTCOME_MEDIA_TYPE
from pytest_cuke.model.message_types import (
    Attachment,
    ContentEncoding,
    Duration,
    Envelope,
    Examples,
    ExceptionMessage,
    ExternalAttachment,
    Feature,
    FeatureChild,
    GherkinDocument,
    Group,
    Hook,
    HookType,
    Location,
    Pickle,
    PickleDocString,
    PickleStep,
    PickleStepArgument,
    PickleTable,
    PickleTableCell,
    PickleTableRow,
    PickleTag,
    Rule,
    RuleChild,
    Scenario,
    SourceReference,
    Status,
    Step,
    StepMatchArgument,
    StepMatchArgumentsList,
    TableCell,
    TableRow,
    Tag,
    TestCase as Case,
    TestCaseFinished as CaseFinished,
    TestCaseStarted as CaseStarted,
    TestRunFinished as RunFinished,
    TestRunHookFinished as RunHookFinished,
    TestRunHookStarted as RunHookStarted,
    TestRunStarted as RunStarted,
    TestStep as StepMessage,
    TestStepFinished as StepFinished,
    TestStepResult as StepResult,
    TestStepStarted as StepStarted,
    Timestamp,
)

from pytest_cuke.native_allure import (
    _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
    _NATIVE_API_STEP_MEDIA_TYPE,
    NativeAllureDependencyError,
    NativeAllureReporter,
)


def _time(seconds: int = 1) -> Timestamp:
    return Timestamp(seconds=seconds, nanos=0)


def _run_started(run_id: str = "run") -> Envelope:
    return Envelope(test_run_started=RunStarted(timestamp=_time(), id=run_id))


def _run_finished(
    *,
    success: bool = True,
    message: str | None = None,
    exception: ExceptionMessage | None = None,
    timestamp_seconds: int = 10,
) -> Envelope:
    return Envelope(
        test_run_finished=RunFinished(
            success=success,
            timestamp=_time(timestamp_seconds),
            message=message,
            exception=exception,
            test_run_started_id="run",
        )
    )


def _pickle(
    *,
    pickle_id: str = "p1",
    name: str = "Scenario",
    steps: list[PickleStep] | None = None,
    tags: list[PickleTag] | None = None,
    ast_node_ids: list[str] | None = None,
    uri: str = "features/foo.feature",
) -> Pickle:
    return Pickle(
        ast_node_ids=ast_node_ids or [],
        id=pickle_id,
        language="en",
        name=name,
        steps=steps or [],
        tags=tags or [],
        uri=uri,
    )


def _case(
    *,
    case_id: str = "tc1",
    pickle_id: str = "p1",
    test_steps: list[StepMessage] | None = None,
) -> Case:
    return Case(id=case_id, pickle_id=pickle_id, test_steps=test_steps or [])


def _case_started(
    *,
    attempt_id: str = "tcs1",
    case_id: str = "tc1",
    attempt: int = 0,
    seconds: int = 1,
) -> Envelope:
    return Envelope(
        test_case_started=CaseStarted(
            attempt=attempt,
            id=attempt_id,
            test_case_id=case_id,
            timestamp=_time(seconds),
        )
    )


def _case_finished(*, attempt_id: str = "tcs1", seconds: int = 5) -> Envelope:
    return Envelope(
        test_case_finished=CaseFinished(
            test_case_started_id=attempt_id,
            timestamp=_time(seconds),
            will_be_retried=False,
        )
    )


def _step_result(
    status: Status = Status.passed,
    *,
    message: str | None = None,
    exception: ExceptionMessage | None = None,
) -> StepResult:
    return StepResult(
        duration=Duration(seconds=0, nanos=1),
        status=status,
        message=message,
        exception=exception,
    )


def _step_started(*, attempt_id: str = "tcs1", step_id: str = "ts1", seconds: int = 1) -> Envelope:
    return Envelope(
        test_step_started=StepStarted(
            test_case_started_id=attempt_id,
            test_step_id=step_id,
            timestamp=_time(seconds),
        )
    )


def _step_finished(
    *,
    attempt_id: str = "tcs1",
    step_id: str = "ts1",
    result: StepResult | None = None,
    seconds: int = 2,
) -> Envelope:
    return Envelope(
        test_step_finished=StepFinished(
            test_case_started_id=attempt_id,
            test_step_id=step_id,
            test_step_result=result or _step_result(),
            timestamp=_time(seconds),
        )
    )


def _start_reporter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    report_presentation: Any = None,
) -> tuple[Any, NativeAllureReporter, Path]:
    runtime = install_fake_allure(monkeypatch)
    output_dir = tmp_path / "allure-results"
    reporter = NativeAllureReporter(output_dir, report_presentation=report_presentation)
    reporter.start()
    return runtime, reporter, output_dir


def _send(reporter: NativeAllureReporter, *envelopes: Envelope) -> None:
    for envelope in envelopes:
        reporter.pytest_cuke_message_validated(config=None, message=envelope)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _single_result(output_dir: Path) -> dict[str, Any]:
    files = sorted(output_dir.glob("*-result.json"))
    assert len(files) == 1, files
    return _load_json(files[0])


def _containers(output_dir: Path) -> list[dict[str, Any]]:
    return [_load_json(path) for path in sorted(output_dir.glob("*-container.json"))]


def _calls(lifecycle: Any, name: str) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    return [payload for call_name, payload in lifecycle.calls if call_name == name]


def _attach_outcome_diagnostic(
    reporter: NativeAllureReporter,
    *,
    body: str,
    attempt_id: str | None = "tcs1",
    step_id: str | None = "ts1",
) -> None:
    reporter.pytest_cuke_message_validated(
        config=None,
        message=Envelope(
            attachment=Attachment(
                body=body,
                content_encoding=ContentEncoding.identity,
                media_type=PYTEST_STEP_OUTCOME_MEDIA_TYPE,
                test_case_started_id=attempt_id,
                test_step_id=step_id,
            )
        ),
    )


@pytest.mark.parametrize(
    "blocked_module",
    ["allure_commons", "allure_commons.lifecycle", "allure_commons.logger", "allure_commons.model2"],
)
def test_reporter_raises_actionable_dependency_error_when_any_allure_module_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocked_module: str,
) -> None:
    install_fake_allure(monkeypatch)
    monkeypatch.setitem(sys.modules, blocked_module, None)

    with pytest.raises(NativeAllureDependencyError, match=r"install pytest-cuke\[allure\]"):
        NativeAllureReporter(tmp_path)


def test_reporter_without_any_fake_allure_module_raises_dependency_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    block_allure_imports(monkeypatch)

    with pytest.raises(NativeAllureDependencyError, match="native Allure reporting requires the optional dependency"):
        NativeAllureReporter(tmp_path)


def test_reporter_expands_environment_and_user_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_allure(monkeypatch)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("NATIVE_ALLURE_ROOT", str(tmp_path))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    from_environment = NativeAllureReporter("$NATIVE_ALLURE_ROOT/results")
    from_user = NativeAllureReporter("~/allure-results")

    assert from_environment.output_dir == (tmp_path / "results").resolve()
    assert from_user.output_dir == (home / "allure-results").resolve()


def test_reporter_start_registers_hooks_and_stop_unregisters_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)

    assert output_dir.is_dir()
    hooks = runtime.registered_plugin()
    assert runtime.plugin_manager.register_calls == [hooks]

    reporter.stop()
    assert runtime.plugin_manager.unregister_calls == [hooks]
    assert runtime.plugin_manager.plugins == []
    assert list(output_dir.iterdir()) == []

    reporter.stop()
    assert runtime.plugin_manager.unregister_calls == [hooks]


def test_reporter_stop_before_start_is_noop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = install_fake_allure(monkeypatch)
    output_dir = tmp_path / "results"
    reporter = NativeAllureReporter(output_dir)

    reporter.stop()

    assert runtime.plugin_manager.unregister_calls == []
    assert not output_dir.exists()


def test_reporter_start_fails_when_output_directory_is_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = install_fake_allure(monkeypatch)
    blocked = tmp_path / "blocked"
    blocked.write_text("file blocks directory", encoding="utf-8")
    reporter = NativeAllureReporter(blocked)

    with pytest.raises(OSError):
        reporter.start()

    assert runtime.plugin_manager.register_calls == []


def test_reporter_requires_run_started_before_worker_run_started_in_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)
    batch = {
        "worker_id": "gw0",
        "envelopes": [
            {
                "testRunStarted": {
                    "id": "gw0:worker-run",
                    "timestamp": {"seconds": 1, "nanos": 0},
                }
            }
        ],
    }

    with pytest.raises(ValueError, match="Worker Messages arrived before the controller TestRunStarted"):
        reporter.pytest_cuke_message_batch(config=None, batch=batch)


@pytest.mark.parametrize(
    ("batch", "message"),
    [
        ({"worker_id": "", "envelopes": []}, "invalid pytest-cuke xdist Messages batch"),
        ({"worker_id": 3, "envelopes": []}, "invalid pytest-cuke xdist Messages batch"),
        ({"worker_id": "gw0", "envelopes": {}}, "invalid pytest-cuke xdist Messages batch"),
        ({"worker_id": "gw0", "envelopes": ["not-an-object"]}, "non-object envelope in a pytest-cuke xdist batch"),
    ],
)
def test_reporter_rejects_invalid_worker_batches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    batch: dict[str, Any],
    message: str,
) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)

    with pytest.raises(AllureConversionError, match=message):
        reporter.pytest_cuke_message_batch(config=None, batch=batch)


def test_reporter_batch_ignores_singular_worker_envelopes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(reporter, _run_started())
    reporter.pytest_cuke_message_batch(
        config=None,
        batch={
            "worker_id": "gw0",
            "envelopes": [
                {
                    "testRunStarted": {
                        "id": "gw0:wrun",
                        "timestamp": {"seconds": 1, "nanos": 0},
                    }
                }
            ],
        },
    )
    _send(reporter, _run_finished())

    container = _containers(output_dir)[0]
    assert container["name"] == "Test session"
    assert container["stop"] == 10000


def test_run_hooks_create_update_and_stop_session_fixtures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    before_hook = Hook(id="hb", source_reference=SourceReference(), name=None, type=HookType.before_test_run)
    after_hook = Hook(
        id="ha",
        source_reference=SourceReference(),
        name="Custom after run",
        type=HookType.after_test_run,
    )
    _send(
        reporter,
        _run_started(),
        Envelope(hook=before_hook),
        Envelope(hook=after_hook),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="hb",
                id="hrb",
                test_run_started_id="run",
                timestamp=_time(2),
            )
        ),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="ha",
                id="hra",
                test_run_started_id="run",
                timestamp=_time(3),
            )
        ),
        Envelope(
            test_run_hook_finished=RunHookFinished(
                result=StepResult(
                    duration=Duration(seconds=0, nanos=1),
                    status=Status.passed,
                ),
                test_run_hook_started_id="hrb",
                timestamp=_time(4),
            )
        ),
        Envelope(
            test_run_hook_finished=RunHookFinished(
                result=StepResult(
                    duration=Duration(seconds=0, nanos=1),
                    status=Status.failed,
                    exception=ExceptionMessage(type="RuntimeError", message="after hook exploded"),
                ),
                test_run_hook_started_id="hra",
                timestamp=_time(5),
            )
        ),
        _run_finished(timestamp_seconds=6),
    )

    containers = _containers(output_dir)
    session = next(container for container in containers if container["name"] == "Test session")
    before_fixture = session["befores"][0]
    after_fixture = session["afters"][0]
    assert before_fixture["name"] == "Before test run"
    assert before_fixture["status"] == "passed"
    assert before_fixture["stage"] == "finished"
    assert before_fixture["start"] == 2000
    assert before_fixture["stop"] == 4000
    assert after_fixture["name"] == "Custom after run"
    assert after_fixture["status"] == "failed"
    assert after_fixture["statusDetails"] == {"message": "after hook exploded"}
    assert after_fixture["start"] == 3000
    assert after_fixture["stop"] == 5000
    lifecycle = runtime.lifecycle
    assert len(_calls(lifecycle, "stop_before_fixture")) == 1
    assert len(_calls(lifecycle, "stop_after_fixture")) == 1


def test_run_hook_attachment_and_default_after_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    hook = Hook(id="ha", source_reference=SourceReference(), name=None, type=HookType.after_test_run)
    _send(
        reporter,
        _run_started(),
        Envelope(hook=hook),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="ha",
                id="hra",
                test_run_started_id="run",
                timestamp=_time(2),
            )
        ),
        Envelope(
            attachment=Attachment(
                body="run hook evidence",
                content_encoding=ContentEncoding.identity,
                media_type="text/plain",
                file_name="hook.txt",
                test_run_hook_started_id="hra",
            )
        ),
        Envelope(
            test_run_hook_finished=RunHookFinished(
                result=StepResult(
                    duration=Duration(seconds=0, nanos=1),
                    status=Status.passed,
                ),
                test_run_hook_started_id="hra",
                timestamp=_time(4),
            )
        ),
        _run_finished(timestamp_seconds=5),
    )

    session = next(container for container in _containers(output_dir) if container["name"] == "Test session")
    fixture = session["afters"][0]
    assert fixture["name"] == "After test run"
    assert fixture["attachments"][0]["name"] == "hook.txt"
    assert fixture["attachments"][0]["type"] == "text/plain"
    attachment_file = output_dir / fixture["attachments"][0]["source"]
    assert attachment_file.read_bytes() == b"run hook evidence"


def test_worker_run_hooks_are_ignored_while_controller_run_hooks_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    worker_hook = Hook(
        id="worker-hook",
        source_reference=SourceReference(),
        name="Worker session hook",
        type=HookType.before_test_run,
    )
    controller_hook = Hook(
        id="controller-hook",
        source_reference=SourceReference(),
        name="Before cleanup",
        type=HookType.before_test_run,
    )
    _send(
        reporter,
        _run_started(),
        Envelope(hook=worker_hook),
        Envelope(hook=controller_hook),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="worker-hook",
                id="wh-start",
                test_run_started_id="run",
                timestamp=_time(2),
                worker_id="gw0",
            )
        ),
        Envelope(
            test_run_hook_finished=RunHookFinished(
                result=StepResult(duration=Duration(seconds=0, nanos=1), status=Status.passed),
                test_run_hook_started_id="wh-start",
                timestamp=_time(3),
            )
        ),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="controller-hook",
                id="ch-start",
                test_run_started_id="run",
                timestamp=_time(4),
            )
        ),
        Envelope(
            test_run_hook_finished=RunHookFinished(
                result=StepResult(
                    duration=Duration(seconds=0, nanos=1),
                    status=Status.passed,
                ),
                test_run_hook_started_id="ch-start",
                timestamp=_time(5),
            )
        ),
        _run_finished(timestamp_seconds=6),
    )

    session = next(container for container in _containers(output_dir) if container["name"] == "Test session")
    assert len(session["befores"]) == 1
    assert session["befores"][0]["name"] == "Before cleanup"
    assert session["befores"][0]["status"] == "passed"


def test_run_hook_unknown_references_are_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(reporter, _run_started())

    with pytest.raises(AllureConversionError, match="test run hook start refers to unknown hook"):
        _send(
            reporter,
            Envelope(
                test_run_hook_started=RunHookStarted(
                    hook_id="missing",
                    id="hs",
                    test_run_started_id="run",
                    timestamp=_time(2),
                )
            ),
        )

    with pytest.raises(AllureConversionError, match="test run hook finish refers to unknown hook start"):
        _send(
            reporter,
            Envelope(
                test_run_hook_finished=RunHookFinished(
                    result=StepResult(duration=Duration(seconds=0, nanos=1), status=Status.passed),
                    test_run_hook_started_id="missing",
                    timestamp=_time(3),
                )
            ),
        )


def test_run_finished_rejects_active_scenario_and_run_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(reporter, _run_started(), Envelope(pickle=_pickle()), Envelope(test_case=_case()), _case_started())

    with pytest.raises(AllureConversionError, match="active scenario attempts: tcs1"):
        _send(reporter, _run_finished())

    _send(reporter, _case_finished())
    hook = Hook(id="h", source_reference=SourceReference(), name="Before", type=HookType.before_test_run)
    _send(
        reporter,
        Envelope(hook=hook),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="h",
                id="hs",
                test_run_started_id="run",
                timestamp=_time(2),
            )
        ),
    )
    with pytest.raises(AllureConversionError, match="active run hooks: hs"):
        _send(reporter, _run_finished())


def test_scenario_metadata_steps_and_fixture_reporting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    location = Location(line=1, column=1)
    feature_tag = Tag(id="ftag", location=location, name="@feature-tag")
    rule_tag = Tag(id="rtag", location=location, name="@rule-tag")
    scenario_tag = Tag(id="stag", location=location, name="@scenario-tag")
    header = TableRow(
        id="header",
        location=location,
        cells=[
            TableCell(location=location, value="customer"),
            TableCell(location=location, value="plan"),
        ],
    )
    row = TableRow(
        id="row1",
        location=location,
        cells=[
            TableCell(location=location, value="Ada"),
            TableCell(location=location, value="premium"),
        ],
    )
    examples = Examples(
        description="",
        id="examples",
        keyword="Examples",
        location=location,
        name="plans",
        table_body=[row],
        tags=[],
        table_header=header,
    )
    scenario = Scenario(
        description="Scenario description",
        examples=[examples],
        id="scen1",
        keyword="Scenario Outline",
        location=Location(line=5, column=3),
        name="Submit <customer> profile",
        steps=[
            Step(
                id="step-ast-1",
                keyword="Given ",
                location=location,
                text="the profile is <customer>",
            )
        ],
        tags=[scenario_tag],
    )
    rule = Rule(
        children=[RuleChild(scenario=scenario)],
        description="Rule description",
        id="rule1",
        keyword="Rule",
        location=Location(line=3, column=1),
        name="Profile submission",
        tags=[rule_tag],
    )
    feature = Feature(
        children=[FeatureChild(rule=rule)],
        description="Feature description",
        keyword="Feature",
        language="en",
        location=location,
        name="Native profile",
        tags=[feature_tag],
    )
    gherkin = GherkinDocument(comments=[], feature=feature, uri="features/foo.feature")
    pickle = _pickle(
        name="Submit <customer> profile",
        ast_node_ids=["scen1", "row1"],
        tags=[
            PickleTag(ast_node_id="stag", name="@pickle-scenario-tag"),
            PickleTag(ast_node_id="unknown", name="@pickle-only"),
        ],
        steps=[
            PickleStep(
                ast_node_ids=["step-ast-1"],
                id="ps1",
                text="the profile is <customer>",
                argument=PickleStepArgument(
                    doc_string=PickleDocString(content='{"customer": "Ada"}', media_type="application/json")
                ),
            ),
            PickleStep(
                ast_node_ids=[],
                id="ps2",
                text="table step",
                argument=PickleStepArgument(
                    data_table=PickleTable(
                        rows=[PickleTableRow(cells=[PickleTableCell(value="a"), PickleTableCell(value="b")])]
                    )
                ),
            ),
            PickleStep(ast_node_ids=["missing"], id="ps3", text="plain step"),
        ],
    )
    test_case = _case(
        test_steps=[
            StepMessage(
                id="ts1",
                pickle_step_id="ps1",
                step_definition_ids=[],
                step_match_arguments_lists=[
                    StepMatchArgumentsList(
                        step_match_arguments=[
                            StepMatchArgument(group=Group(value="Ada"), parameter_type_name="customer"),
                            StepMatchArgument(group=Group(value=None), parameter_type_name="ignored"),
                            StepMatchArgument(group=Group(value="premium")),
                        ]
                    )
                ],
            ),
            StepMessage(id="ts2", pickle_step_id="ps2", step_definition_ids=[]),
            StepMessage(id="ts3", pickle_step_id="ps3", step_definition_ids=[]),
            StepMessage(id="ts-before", hook_id="hook-before"),
            StepMessage(id="ts-after", hook_id="hook-after"),
            StepMessage(id="ts-after-default", hook_id="hook-after-default"),
        ]
    )
    hook_before = Hook(
        id="hook-before",
        source_reference=SourceReference(),
        name=None,
        type=HookType.before_test_case,
    )
    hook_after = Hook(
        id="hook-after",
        source_reference=SourceReference(),
        name="After cleanup",
        type=HookType.after_test_case,
    )
    hook_after_default = Hook(
        id="hook-after-default",
        source_reference=SourceReference(),
        name=None,
        type=HookType.after_test_case,
    )
    _send(
        reporter,
        _run_started(),
        Envelope(gherkin_document=gherkin),
        Envelope(pickle=pickle),
        Envelope(test_case=test_case),
        Envelope(hook=hook_before),
        Envelope(hook=hook_after),
        Envelope(hook=hook_after_default),
        _case_started(),
        _step_started(step_id="ts1"),
        _step_finished(step_id="ts1", result=_step_result(Status.passed)),
        _step_started(step_id="ts2"),
        _step_finished(
            step_id="ts2",
            result=_step_result(
                Status.failed,
                exception=ExceptionMessage(type="AssertionError", message="boom", stack_trace="exception trace"),
            ),
        ),
        _step_started(step_id="ts3"),
        _step_finished(step_id="ts3", result=_step_result(Status.skipped, message="skip reason")),
        _step_started(step_id="ts-before"),
        _step_finished(step_id="ts-before"),
        _step_started(step_id="ts-after"),
        _step_finished(
            step_id="ts-after",
            result=_step_result(Status.passed),
        ),
        _step_started(step_id="ts-after-default"),
        _step_finished(step_id="ts-after-default"),
        _case_finished(seconds=6),
        _run_finished(timestamp_seconds=7),
    )

    result = _single_result(output_dir)
    assert result["name"] == "Submit Ada profile"
    assert result["fullName"] == "features/foo.feature:Submit <customer> profile"
    assert result["testCaseId"] == "features/foo.feature:5:3:Submit <customer> profile"
    assert result["historyId"]
    assert result["titlePath"] == ["Native profile", "Profile submission", "Submit Ada profile"]
    assert result["description"] == "Feature description\n\nRule description\n\nScenario description"
    assert result["stage"] == "finished"
    assert result["status"] == "failed"
    assert result["start"] == 1000
    assert result["stop"] == 6000
    assert result["statusDetails"] == {
        "message": "boom",
        "trace": "exception trace",
    }
    labels = {(label["name"], label["value"]) for label in result["labels"]}
    assert {
        ("tag", "@scenario-tag"),
        ("tag", "@pickle-only"),
        ("tag", "@feature-tag"),
        ("tag", "@rule-tag"),
        ("feature", "Native profile"),
        ("parentSuite", "Native profile"),
        ("rule", "Profile submission"),
        ("suite", "Profile submission"),
        ("scenario", "Submit <customer> profile"),
    }.issubset(labels)
    parameters = [(parameter["name"], parameter["value"]) for parameter in result["parameters"]]
    assert parameters == [("customer", "Ada"), ("plan", "premium"), ("pickleId", "p1")]

    steps = result["steps"]
    assert [step["name"] for step in steps] == [
        "Given the profile is <customer>",
        "table step",
        "plain step",
    ]
    first, second, third = steps
    assert first["description"] == 'application/json\n\n{"customer": "Ada"}'
    assert first["descriptionHtml"] == 'application/json\n\n{"customer": "Ada"}'
    assert [(parameter["name"], parameter["value"]) for parameter in first["parameters"]] == [
        ("docString", '{"customer": "Ada"}'),
        ("customer", "Ada"),
        ("argument3", "premium"),
    ]
    assert second["description"] == "| a | b |"
    assert [(parameter["name"], parameter["value"]) for parameter in second["parameters"]] == [
        ("dataTable", "| a | b |")
    ]
    assert second["status"] == "failed"
    assert second["statusDetails"] == {
        "message": "boom",
        "trace": "exception trace",
    }
    assert third["status"] == "skipped"
    assert third["statusDetails"] == {"message": "skip reason"}

    containers = _containers(output_dir)
    case_container = next(
        container for container in containers if container["name"] == "Scenario fixtures: Submit Ada profile"
    )
    assert [fixture["name"] for fixture in case_container["befores"]] == ["Before"]
    assert [fixture["name"] for fixture in case_container["afters"]] == ["After cleanup", "After"]
    assert all(fixture["status"] == "passed" for fixture in case_container["befores"] + case_container["afters"])
    assert all(
        fixture["stage"] == "finished" for fixture in case_container["befores"] + case_container["afters"]
    )
    assert len(_calls(runtime.lifecycle, "stop_before_fixture")) == 1
    assert len(_calls(runtime.lifecycle, "stop_after_fixture")) == 2


def test_scenario_without_gherkin_uses_pickle_name_and_ignores_unmatched_documents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    location = Location(line=1, column=1)
    empty_document = GherkinDocument(comments=[], feature=None, uri="empty.feature")
    unmatched_scenario = Scenario(
        description="",
        examples=[],
        id="other-scenario",
        keyword="Scenario",
        location=location,
        name="Other",
        steps=[],
        tags=[],
    )
    unmatched_document = GherkinDocument(
        comments=[],
        feature=Feature(
            children=[
                FeatureChild(),
                FeatureChild(scenario=unmatched_scenario),
                FeatureChild(
                    rule=Rule(
                        children=[RuleChild()],
                        description="",
                        id="other-rule",
                        keyword="Rule",
                        location=location,
                        name="Other Rule",
                        tags=[],
                    )
                ),
            ],
            description="",
            keyword="Feature",
            language="en",
            location=location,
            name="Other Feature",
            tags=[],
        ),
        uri="other.feature",
    )
    _send(
        reporter,
        _run_started(),
        Envelope(gherkin_document=empty_document),
        Envelope(gherkin_document=unmatched_document),
        Envelope(pickle=_pickle(name="Plain pickle", ast_node_ids=["no-match"])),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )

    result = _single_result(output_dir)
    assert result["name"] == "Plain pickle"
    assert result["titlePath"] == ["Plain pickle"]
    assert result["fullName"] == "features/foo.feature:Plain pickle"
    assert not any(label["name"] in {"feature", "rule", "scenario"} for label in result.get("labels", []))
    assert result["parameters"] == [{"name": "pickleId", "value": "p1"}]
    assert result["status"] == "passed"
    assert "description" not in result


def test_scenario_outline_metadata_errors_for_missing_row_and_mismatched_header(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for row_found in (False, True):
        _runtime, reporter, _output_dir = _start_reporter(tmp_path / str(row_found), monkeypatch)
        location = Location(line=1, column=1)
        header = TableRow(
            id="header",
            location=location,
            cells=[TableCell(location=location, value="customer")],
        )
        rows = (
            [
                TableRow(
                    id="row1",
                    location=location,
                    cells=[
                        TableCell(location=location, value="Ada"),
                        TableCell(location=location, value="extra"),
                    ],
                )
            ]
            if row_found
            else []
        )
        scenario = Scenario(
            description="",
            examples=[
                Examples(
                    description="",
                    id="examples",
                    keyword="Examples",
                    location=location,
                    name="examples",
                    table_body=rows,
                    tags=[],
                    table_header=header,
                )
            ],
            id="scen1",
            keyword="Scenario Outline",
            location=location,
            name="Outline <customer>",
            steps=[],
            tags=[],
        )
        feature = Feature(
            children=[FeatureChild(scenario=scenario)],
            description="",
            keyword="Feature",
            language="en",
            location=location,
            name="Feature",
            tags=[],
        )
        _send(
            reporter,
            Envelope(gherkin_document=GherkinDocument(comments=[], feature=feature, uri="features/foo.feature")),
            Envelope(pickle=_pickle(ast_node_ids=["scen1", "row1"])),
            Envelope(test_case=_case()),
        )
        expected = "does not match its Examples header" if row_found else "could not match outline row"
        with pytest.raises(AllureConversionError, match=expected):
            _send(reporter, _case_started())


def test_case_start_and_step_errors_for_unknown_references(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(reporter, _run_started())

    with pytest.raises(AllureConversionError, match="test case start refers to unknown test case"):
        _send(reporter, _case_started(case_id="missing"))

    _send(reporter, Envelope(test_case=_case(pickle_id="missing")))
    with pytest.raises(AllureConversionError, match="refers to unknown pickle"):
        _send(reporter, _case_started(case_id="tc1"))

    _send(
        reporter,
        Envelope(pickle=_pickle()),
        Envelope(
            test_case=_case(
                test_steps=[
                    StepMessage(id="ts-pickle-missing", pickle_step_id="ps-missing"),
                    StepMessage(id="ts-hook-missing", hook_id="hook-missing"),
                ]
            )
        ),
        _case_started(),
    )
    with pytest.raises(AllureConversionError, match="duplicate active test case attempt"):
        _send(reporter, _case_started())

    with pytest.raises(AllureConversionError, match="test step start refers to unknown test case attempt"):
        _send(reporter, _step_started(attempt_id="missing", step_id="ts1"))
    with pytest.raises(AllureConversionError, match="has no test step"):
        _send(reporter, _step_started(step_id="missing"))
    with pytest.raises(AllureConversionError, match="has no step"):
        _send(reporter, _step_started(step_id="ts-pickle-missing"))
    with pytest.raises(AllureConversionError, match="test step refers to unknown hook"):
        _send(reporter, _step_started(step_id="ts-hook-missing"))
    with pytest.raises(AllureConversionError, match="test step finish refers to unknown test case attempt"):
        _send(reporter, _step_finished(attempt_id="missing", step_id="ts1"))
    with pytest.raises(AllureConversionError, match="test step finish refers to unknown step"):
        _send(reporter, _step_finished(step_id="missing"))
    with pytest.raises(AllureConversionError, match="test case finish refers to unknown test case attempt"):
        _send(reporter, _case_finished(attempt_id="missing"))


def test_step_outcome_metadata_updates_step_and_handles_invalid_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle(steps=[PickleStep(ast_node_ids=[], id="ps1", text="step")])),
        Envelope(test_case=_case(test_steps=[StepMessage(id="ts1", pickle_step_id="ps1")])),
        _case_started(),
        _step_started(step_id="ts1"),
    )
    diagnostic = {
        "testCaseStartedId": "tcs1",
        "testStepId": "ts1",
        "actualResult": {
            "message": "tolerated failure",
            "exception": {"stackTrace": "tolerated trace"},
        },
    }
    _attach_outcome_diagnostic(reporter, body=json.dumps(diagnostic))
    _attach_outcome_diagnostic(reporter, body="[]")
    _attach_outcome_diagnostic(
        reporter,
        body=json.dumps({"actualResult": {"message": "no ids"}}),
        attempt_id=None,
        step_id=None,
    )
    _attach_outcome_diagnostic(
        reporter,
        body=json.dumps(
            {"testCaseStartedId": "missing", "testStepId": "ts1", "actualResult": {"message": "x"}}
        ),
        attempt_id="missing",
    )
    _attach_outcome_diagnostic(
        reporter,
        body=json.dumps(
            {"testCaseStartedId": "tcs1", "testStepId": "missing", "actualResult": {"message": "x"}}
        ),
        step_id="missing",
    )
    with pytest.raises(AllureConversionError, match="step outcome metadata contains invalid JSON"):
        _attach_outcome_diagnostic(reporter, body="{broken")
    _send(reporter, _step_finished(step_id="ts1"), _case_finished(), _run_finished())

    result = _single_result(output_dir)
    assert result["status"] == "passed"
    assert result["steps"][0]["status"] == "passed"
    assert result["steps"][0]["statusDetails"] == {
        "message": "tolerated failure",
        "trace": "tolerated trace",
    }


def test_report_presentation_can_override_scenario_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Presentation:
        def __init__(self, outcome: tuple[str, str] | None) -> None:
            self.outcome = outcome
            self.attempt_ids: list[str] = []

        def scenario_outcome(self, attempt_id: str) -> tuple[str, str] | None:
            self.attempt_ids.append(attempt_id)
            return self.outcome

    presentation = Presentation(("broken", "presentation override"))
    _runtime, reporter, output_dir = _start_reporter(
        tmp_path,
        monkeypatch,
        report_presentation=presentation,
    )
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )

    result = _single_result(output_dir)
    assert presentation.attempt_ids == ["tcs1"]
    assert result["status"] == "broken"
    assert result["statusDetails"] == {"message": "presentation override"}

    normal_presentation = Presentation(None)
    _runtime2, reporter2, output_dir2 = _start_reporter(
        tmp_path / "normal",
        monkeypatch,
        report_presentation=normal_presentation,
    )
    _send(
        reporter2,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )
    assert _single_result(output_dir2)["status"] == "passed"


def test_undefined_step_marks_scenario_broken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle(steps=[PickleStep(ast_node_ids=[], id="ps1", text="undefined step")])),
        Envelope(test_case=_case(test_steps=[StepMessage(id="ts1", pickle_step_id="ps1")])),
        _case_started(),
        _step_started(step_id="ts1"),
        _step_finished(
            step_id="ts1",
            result=_step_result(Status.undefined, message="step is undefined"),
        ),
        _case_finished(),
        _run_finished(),
    )

    result = _single_result(output_dir)
    assert result["status"] == "broken"
    assert result["statusDetails"] == {"message": "step is undefined"}
    assert result["steps"][0]["status"] == "broken"


def test_attachments_for_case_step_and_unscoped_fallbacks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    pickle = _pickle(steps=[PickleStep(ast_node_ids=[], id="ps1", text="step")])
    case = _case(test_steps=[StepMessage(id="ts1", pickle_step_id="ps1")])
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=pickle),
        Envelope(test_case=case),
        Envelope(
            attachment=Attachment(
                body="run level before any case",
                content_encoding=ContentEncoding.identity,
                media_type="text/plain",
                file_name="run-level.txt",
            )
        ),
        Envelope(
            attachment=Attachment(
                body=json.dumps({"testCaseId": "tc1"}),
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="case-metadata.json",
            )
        ),
        Envelope(
            attachment=Attachment(
                body=json.dumps({"testCaseId": "unmapped"}),
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="unmapped.json",
            )
        ),
        _case_started(),
        _step_started(step_id="ts1"),
        Envelope(
            attachment=Attachment(
                body="step evidence",
                content_encoding=ContentEncoding.identity,
                media_type="text/plain",
                file_name="step.txt",
                test_case_started_id="tcs1",
                test_step_id="ts1",
            )
        ),
        Envelope(
            attachment=Attachment(
                body=base64.b64encode(b"\x00\x7f\xffbinary").decode("ascii"),
                content_encoding=ContentEncoding.base64,
                media_type="application/x-unknown",
                test_case_started_id="tcs1",
            )
        ),
        _step_finished(step_id="ts1"),
        _case_finished(),
        Envelope(
            attachment=Attachment(
                body=json.dumps({"testCaseId": "tc1"}),
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="late.json",
            )
        ),
        _run_finished(),
    )

    result = _single_result(output_dir)
    attachments = result["attachments"]
    by_name = {attachment["name"]: attachment for attachment in attachments}
    assert by_name["Cucumber run-level fallback: run-level.txt"]["type"] == "text/plain"
    assert by_name["case-metadata.json"]["type"] == "application/json"
    assert by_name["Cucumber unmapped testCaseId 'unmapped' fallback: unmapped.json"]["type"] == "application/json"
    assert by_name["Cucumber unmapped testCaseId 'unmapped' fallback: unmapped.json"]["source"].endswith(".json")
    assert by_name["late.json"]["type"] == "application/json"
    binary_name = next(name for name in by_name if name.startswith("attachment-"))
    assert by_name[binary_name]["type"] == "application/x-unknown"
    assert by_name[binary_name]["source"].endswith(".attach")
    assert (output_dir / by_name["Cucumber run-level fallback: run-level.txt"]["source"]).read_bytes() == (
        b"run level before any case"
    )
    assert (output_dir / by_name[binary_name]["source"]).read_bytes() == b"\x00\x7f\xffbinary"
    step = result["steps"][0]
    assert step["attachments"][0]["name"] == "step.txt"
    assert (output_dir / step["attachments"][0]["source"]).read_bytes() == b"step evidence"


def test_unscoped_attachment_after_first_result_and_pending_unmapped_case_at_session_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    pickle_a = _pickle(pickle_id="p1", name="First")
    case_a = _case(case_id="tc1", pickle_id="p1")
    pickle_b = _pickle(pickle_id="p2", name="Never runs")
    case_b = _case(case_id="tc2", pickle_id="p2")
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=pickle_a),
        Envelope(pickle=pickle_b),
        Envelope(test_case=case_a),
        Envelope(test_case=case_b),
        _case_started(),
        _case_finished(),
        Envelope(
            attachment=Attachment(
                body=json.dumps({"testCaseId": "tc2"}),
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="pending-case.json",
            )
        ),
        Envelope(
            attachment=Attachment(
                body=json.dumps({"testCaseId": "tc1"}),
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="after-finish.json",
            )
        ),
        Envelope(
            attachment=Attachment(
                body="malformed json",
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="malformed.json",
            )
        ),
        _run_finished(),
    )

    result = _single_result(output_dir)
    names = {attachment["name"] for attachment in result["attachments"]}
    assert "Cucumber unmapped testCaseId 'tc2' fallback: pending-case.json" in names
    assert "after-finish.json" in names
    assert "Cucumber run-level fallback: malformed.json" in names


def test_attachment_errors_for_unknown_parents_and_unsafe_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle(steps=[PickleStep(ast_node_ids=[], id="ps1", text="step")])),
        Envelope(test_case=_case(test_steps=[StepMessage(id="ts1", pickle_step_id="ps1")])),
        _case_started(),
        _step_started(step_id="ts1"),
    )

    with pytest.raises(AllureConversionError, match="refers to unknown scenario"):
        _send(
            reporter,
            Envelope(
                attachment=Attachment(
                    body="x",
                    content_encoding=ContentEncoding.identity,
                    media_type="text/plain",
                    file_name="x.txt",
                    test_case_started_id="missing",
                )
            ),
        )
    with pytest.raises(AllureConversionError, match="refers to unknown step"):
        _send(
            reporter,
            Envelope(
                attachment=Attachment(
                    body="x",
                    content_encoding=ContentEncoding.identity,
                    media_type="text/plain",
                    file_name="x.txt",
                    test_case_started_id="tcs1",
                    test_step_id="missing",
                )
            ),
        )
    with pytest.raises(AllureConversionError, match="refers to unknown test run hook"):
        _send(
            reporter,
            Envelope(
                attachment=Attachment(
                    body="x",
                    content_encoding=ContentEncoding.identity,
                    media_type="text/plain",
                    file_name="x.txt",
                    test_run_hook_started_id="missing",
                )
            ),
        )
    with pytest.raises(AllureConversionError, match="unsafe attachment file name"):
        _send(
            reporter,
            Envelope(
                attachment=Attachment(
                    body="x",
                    content_encoding=ContentEncoding.identity,
                    media_type="text/plain",
                    file_name="../escape.txt",
                    test_case_started_id="tcs1",
                )
            ),
        )
    with pytest.raises(AllureConversionError, match="malformed BASE64 content"):
        _send(
            reporter,
            Envelope(
                attachment=Attachment(
                    body="!!!",
                    content_encoding=ContentEncoding.base64,
                    media_type="text/plain",
                    file_name="bad.bin",
                    test_case_started_id="tcs1",
                )
            ),
        )
    _send(reporter, _step_finished(step_id="ts1"), _case_finished(), _run_finished())
    assert _single_result(output_dir)["status"] == "passed"


def test_external_attachment_is_converted_to_uri_list_attachment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        Envelope(
            external_attachment=ExternalAttachment(
                media_type="video/mp4",
                url="https://example.com/videos/clip.mp4",
                test_case_started_id="tcs1",
            )
        ),
        Envelope(
            external_attachment=ExternalAttachment(
                media_type="video/mp4",
                url="https://example.com/",
                test_case_started_id="tcs1",
            )
        ),
        _case_finished(),
        _run_finished(),
    )

    result = _single_result(output_dir)
    by_name = {attachment["name"]: attachment for attachment in result["attachments"]}
    assert by_name["clip.mp4"]["type"] == "text/uri-list"
    assert (output_dir / by_name["clip.mp4"]["source"]).read_bytes() == b"https://example.com/videos/clip.mp4"
    assert by_name["external-attachment.txt"]["type"] == "text/uri-list"


def test_unscoped_attachments_without_completed_case_fail_session_finish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path / "run", monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(
            attachment=Attachment(
                body="orphan",
                content_encoding=ContentEncoding.identity,
                media_type="text/plain",
                file_name="orphan.txt",
            )
        ),
    )
    with pytest.raises(AllureConversionError, match="cannot preserve unscoped Cucumber attachments"):
        _send(reporter, _run_finished())

    _runtime2, reporter2, _output_dir2 = _start_reporter(tmp_path / "case", monkeypatch)
    _send(
        reporter2,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        Envelope(
            attachment=Attachment(
                body=json.dumps({"testCaseId": "tc1"}),
                content_encoding=ContentEncoding.identity,
                media_type="application/json",
                file_name="case.json",
            )
        ),
    )
    with pytest.raises(AllureConversionError, match="cannot preserve unscoped Cucumber attachments"):
        _send(reporter2, _run_finished())


def test_run_finished_stage_status_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cases = [
        (
            "success",
            {},
            None,
            None,
        ),
        (
            "failed-tests-only",
            {"success": False, "message": "pytest session exit status: 1"},
            "PytestExitCode",
            "1",
        ),
        (
            "reporting-failure",
            {
                "success": False,
                "message": "pytest session exit status: 1; Messages reporting failed",
            },
            "MessageReportingError",
            "Messages reporting failed",
        ),
        (
            "exception-message-fallback",
            {"success": False},
            "RuntimeError",
            "exception fallback message",
        ),
        (
            "generic-failure",
            {"success": False},
            "RuntimeError",
            None,
        ),
    ]
    for label, finished_kwargs, exception_type, exception_message in cases:
        _runtime, reporter, output_dir = _start_reporter(tmp_path / label, monkeypatch)
        _send(
            reporter,
            _run_started(),
            Envelope(pickle=_pickle()),
            Envelope(test_case=_case()),
            _case_started(),
            _case_finished(),
        )
        exception = (
            ExceptionMessage(
                type=exception_type,
                message=exception_message,
                stack_trace="run stack trace",
            )
            if exception_type is not None
            else None
        )
        _send(
            reporter,
            _run_finished(
                success=finished_kwargs.get("success", True),
                message=finished_kwargs.get("message"),
                exception=exception,
            ),
        )
        session = next(container for container in _containers(output_dir) if container["name"] == "Test session")
        assert session["stop"] == 10000
        if label == "success":
            assert "afters" not in session
        else:
            fixture = session["afters"][0]
            assert fixture["name"] == "pytest test run"
            assert fixture["stage"] == "finished"
            assert fixture["start"] == 10000
            assert fixture["stop"] == 10000
            if label == "failed-tests-only":
                assert fixture["status"] == "passed"
                assert "statusDetails" not in fixture
            else:
                assert fixture["status"] == "broken"
                assert fixture["statusDetails"]["trace"] == "run stack trace"
                if label == "reporting-failure":
                    assert "Messages reporting failed" in fixture["statusDetails"]["message"]
                elif label == "exception-message-fallback":
                    assert fixture["statusDetails"]["message"] == "exception fallback message"
                elif label == "generic-failure":
                    assert fixture["statusDetails"]["message"] == "Test run failed"


def test_partial_session_on_stop_persists_completed_results_and_active_hooks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    before_hook = Hook(id="hb", source_reference=SourceReference(), name="Before run", type=HookType.before_test_run)
    after_hook = Hook(id="ha", source_reference=SourceReference(), name="After run", type=HookType.after_test_run)
    _send(
        reporter,
        _run_started(),
        Envelope(hook=before_hook),
        Envelope(hook=after_hook),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="hb",
                id="hbs",
                test_run_started_id="run",
                timestamp=_time(2),
            )
        ),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="ha",
                id="has",
                test_run_started_id="run",
                timestamp=_time(3),
            )
        ),
        Envelope(pickle=_pickle(pickle_id="p1", name="Completed")),
        Envelope(test_case=_case(case_id="tc1", pickle_id="p1")),
        _case_started(attempt_id="tcs1", case_id="tc1"),
        _case_finished(attempt_id="tcs1"),
        Envelope(pickle=_pickle(pickle_id="p2", name="Active")),
        Envelope(test_case=_case(case_id="tc2", pickle_id="p2")),
        _case_started(attempt_id="tcs2", case_id="tc2"),
    )

    reporter.stop()

    result = _single_result(output_dir)
    assert result["name"] == "Completed"
    session = next(container for container in _containers(output_dir) if container["name"] == "Test session")
    assert len(session["children"]) == 1
    assert session["children"][0] == result["uuid"]
    assert session["stop"] > 0
    for fixture in session["befores"] + session["afters"]:
        assert fixture["status"] == "unknown"
        assert fixture["stage"] == "finished"
        assert fixture["stop"] == session["stop"]
    # The session container was already reported; calling the partial path again is a no-op.
    reported_before = len(_containers(output_dir))
    reporter._finish_partial_session()
    assert len(_containers(output_dir)) == reported_before


def test_partial_session_reports_container_without_active_hooks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
    )

    reporter.stop()

    session = next(container for container in _containers(output_dir) if container["name"] == "Test session")
    assert len(session["children"]) == 1
    assert session["stop"] > 0


def test_partial_session_with_only_active_case_skips_unfinished_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
    )

    reporter.stop()

    assert list(output_dir.glob("*-result.json")) == []
    session = next(container for container in _containers(output_dir) if container["name"] == "Test session")
    assert session.get("children", []) == []


def test_result_writing_honors_indent_environment_and_reports_io_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALLURE_INDENT_OUTPUT", "1")
    _runtime, reporter, output_dir = _start_reporter(tmp_path / "indent", monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )
    result_file = next(output_dir.glob("*-result.json"))
    assert "\n  " in result_file.read_text(encoding="utf-8")

    monkeypatch.delenv("ALLURE_INDENT_OUTPUT")
    _runtime2, reporter2, output_dir2 = _start_reporter(tmp_path / "compact", monkeypatch)
    _send(
        reporter2,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )
    result_file2 = next(output_dir2.glob("*-result.json"))
    assert "\n" not in result_file2.read_text(encoding="utf-8")

    _runtime3, reporter3, _output_dir3 = _start_reporter(tmp_path / "error", monkeypatch)
    _send(
        reporter3,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
    )
    blocked = tmp_path / "blocked-output"
    blocked.write_text("file blocks output", encoding="utf-8")
    reporter3.output_dir = blocked
    with pytest.raises(AllureConversionError, match="cannot write native Allure result"):
        _send(reporter3, _case_finished())


def test_trace_helpers_accept_camel_and_snake_wire_payloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_allure(monkeypatch)
    reporter = NativeAllureReporter(tmp_path / "results")
    step_wire = {"testStepFinished": {"testStepResult": {"exception": {"stackTrace": "camel step"}}}}
    snake_step_wire = {"test_step_finished": {"test_step_result": {"exception": {"stackTrace": "snake step"}}}}
    assert reporter._step_trace(step_wire) == "camel step"
    assert reporter._step_trace(snake_step_wire) == "snake step"
    assert reporter._step_trace({}) is None
    assert reporter._step_trace({"testStepFinished": "not-object"}) is None
    assert reporter._step_trace({"testStepFinished": {"testStepResult": "not-object"}}) is None
    assert reporter._step_trace({"testStepFinished": {"testStepResult": {"exception": "not-object"}}}) is None
    assert reporter._step_trace({"testStepFinished": {"testStepResult": {"exception": {"stackTrace": 1}}}}) is None

    hook_wire = {"testRunHookFinished": {"result": {"exception": {"stackTrace": "camel hook"}}}}
    snake_hook_wire = {"test_run_hook_finished": {"result": {"exception": {"stackTrace": "snake hook"}}}}
    assert reporter._hook_trace(hook_wire) == "camel hook"
    assert reporter._hook_trace(snake_hook_wire) == "snake hook"
    assert reporter._hook_trace({}) is None
    assert reporter._hook_trace({"testRunHookFinished": "not-object"}) is None
    assert reporter._hook_trace({"testRunHookFinished": {"result": "not-object"}}) is None
    assert reporter._hook_trace({"testRunHookFinished": {"result": {"exception": "not-object"}}}) is None
    assert reporter._hook_trace({"testRunHookFinished": {"result": {"exception": {"stackTrace": 1}}}}) is None

    run_wire = {"testRunFinished": {"exception": {"stackTrace": "camel run"}}}
    snake_run_wire = {"test_run_finished": {"exception": {"stackTrace": "snake run"}}}
    assert reporter._run_trace(run_wire) == "camel run"
    assert reporter._run_trace(snake_run_wire) == "snake run"
    assert reporter._run_trace({}) is None
    assert reporter._run_trace({"testRunFinished": "not-object"}) is None
    assert reporter._run_trace({"testRunFinished": {"exception": "not-object"}}) is None
    assert reporter._run_trace({"testRunFinished": {"exception": {"stackTrace": 1}}}) is None
    assert reporter._allure_status_value("not-a-status") is FakeStatus.BROKEN


def _start_active_case(reporter: NativeAllureReporter, *, with_step: bool = True) -> None:
    pickle_steps = [PickleStep(ast_node_ids=[], id="ps1", text="step")] if with_step else []
    test_steps = [StepMessage(id="ts1", pickle_step_id="ps1")] if with_step else []
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle(steps=pickle_steps)),
        Envelope(test_case=_case(test_steps=test_steps)),
        _case_started(),
    )
    if with_step:
        _send(reporter, _step_started(step_id="ts1"))


def _find_step(steps: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    for step in steps:
        if step.get("name") == name:
            return step
        nested = _find_step(step.get("steps", []), name)
        if nested is not None:
            return nested
    return None


def _api_step_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "step",
        "name": "API step",
        "status": "passed",
        "start": 1000,
        "stop": 1100,
        "parameters": [],
        "steps": [],
        "attachments": [],
        "statusDetails": None,
    }
    payload.update(overrides)
    return payload


def _api_attachment_payload(**overrides: Any) -> dict[str, Any]:
    body = b"api attachment bytes"
    payload: dict[str, Any] = {
        "kind": "attachment",
        "name": "api.bin",
        "mediaType": "application/octet-stream",
        "extension": "bin",
        "body": base64.b64encode(body).decode("ascii"),
        "size": len(body),
    }
    payload.update(overrides)
    return payload


def _send_api_message(
    reporter: NativeAllureReporter,
    *,
    media_type: str,
    body: str,
    content_encoding: ContentEncoding = ContentEncoding.identity,
    attempt_id: str | None = "tcs1",
    step_id: str | None = None,
) -> None:
    reporter.pytest_cuke_message_validated(
        config=None,
        message=Envelope(
            attachment=Attachment(
                body=body,
                content_encoding=content_encoding,
                media_type=media_type,
                test_case_started_id=attempt_id,
                test_step_id=step_id,
            )
        ),
    )


def test_registered_api_hooks_report_steps_attachments_and_statuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _start_active_case(reporter, with_step=True)
    plugin = runtime.registered_plugin()

    plugin.start_step(uuid="outer", title="Outer API step", params={"n": 1, "s": "x"})
    plugin.start_step(uuid="inner", title="Inner API step", params=None)
    plugin.attach_data(
        body="api body",
        name="api.txt",
        attachment_type=SimpleNamespace(mime_type="text/plain", extension="txt"),
        extension=None,
    )
    source_file = tmp_path / "source.json"
    source_file.write_text('{"a": 1}', encoding="utf-8")
    plugin.attach_file(
        source=str(source_file),
        name="source.json",
        attachment_type="application/json",
        extension=".json",
    )
    plugin.stop_step(uuid="inner", exc_type=None, exc_val=None, exc_tb=None)
    try:
        raise AssertionError("api assertion sentinel")
    except AssertionError as error:
        assertion_error = error
    plugin.stop_step(
        uuid="outer",
        exc_type=AssertionError,
        exc_val=assertion_error,
        exc_tb=assertion_error.__traceback__,
    )

    plugin.start_step(uuid="skip", title="Skip API step", params={})
    plugin.stop_step(
        uuid="skip",
        exc_type=pytest.skip.Exception,
        exc_val=pytest.skip.Exception("api skip reason"),
        exc_tb=None,
    )
    plugin.start_step(uuid="broken", title="Broken API step", params=None)
    plugin.stop_step(
        uuid="broken",
        exc_type=None,
        exc_val=RuntimeError("api runtime sentinel"),
        exc_tb=None,
    )
    plugin.start_step(uuid="type-only", title="Type only API step", params=None)
    plugin.stop_step(uuid="type-only", exc_type=ValueError, exc_val=None, exc_tb=None)

    calls_before_unknown = len(runtime.lifecycle.calls)
    plugin.stop_step(uuid="missing", exc_type=None, exc_val=None, exc_tb=None)
    assert len(runtime.lifecycle.calls) == calls_before_unknown

    _send(reporter, _step_finished(step_id="ts1"), _case_finished(), _run_finished())

    result = _single_result(output_dir)
    outer = _find_step(result["steps"], "Outer API step")
    assert outer is not None
    assert outer["status"] == "failed"
    assert outer["parameters"] == [{"name": "n", "value": "1"}, {"name": "s", "value": "x"}]
    assert outer["statusDetails"]["message"] == "api assertion sentinel"
    assert "AssertionError: api assertion sentinel" in outer["statusDetails"]["trace"]

    inner = outer["steps"][0]
    assert inner["name"] == "Inner API step"
    assert inner["status"] == "passed"
    assert "parameters" not in inner
    inner_attachments = {attachment["name"]: attachment for attachment in inner["attachments"]}
    assert inner_attachments["api.txt"]["type"] == "text/plain"
    assert inner_attachments["source.json"]["type"] == "application/json"
    assert (output_dir / inner_attachments["api.txt"]["source"]).read_bytes() == b"api body"
    assert (output_dir / inner_attachments["source.json"]["source"]).read_bytes() == b'{"a": 1}'

    skipped = _find_step(result["steps"], "Skip API step")
    assert skipped is not None
    assert skipped["status"] == "skipped"
    assert skipped["statusDetails"]["message"] == "api skip reason"
    broken = _find_step(result["steps"], "Broken API step")
    assert broken is not None
    assert broken["status"] == "broken"
    assert broken["statusDetails"]["message"] == "api runtime sentinel"
    type_only = _find_step(result["steps"], "Type only API step")
    assert type_only is not None
    assert type_only["status"] == "broken"
    assert "statusDetails" not in type_only


def test_api_hooks_ignore_events_without_an_active_case(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    plugin = runtime.registered_plugin()

    plugin.start_step(uuid="api", title="No case", params={"a": 1})
    plugin.attach_data(body=b"x", name="x.txt", attachment_type="text/plain", extension=None)
    plugin.attach_file(source=str(tmp_path / "missing.txt"), name="x", attachment_type="text/plain", extension=None)
    plugin.stop_step(uuid="api", exc_type=None, exc_val=None, exc_tb=None)

    assert runtime.lifecycle.calls == []
    assert runtime.logger.reported_attached_data == []
    assert runtime.logger.reported_attached_files == []
    reporter.stop()
    assert list(output_dir.iterdir()) == []


def test_api_hooks_use_result_parent_when_no_step_is_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _start_active_case(reporter, with_step=False)
    plugin = runtime.registered_plugin()

    plugin.start_step(uuid="api-root", title="Root API step", params=None)
    plugin.attach_data(body="data", name="data.txt", attachment_type="text/plain", extension=None)
    plugin.stop_step(uuid="api-root", exc_type=None, exc_val=None, exc_tb=None)
    plugin.attach_data(body="result data", name="result.txt", attachment_type="text/plain", extension=None)
    _send(reporter, _case_finished(), _run_finished())

    result = _single_result(output_dir)
    root = _find_step(result["steps"], "Root API step")
    assert root is not None
    assert root["attachments"][0]["name"] == "data.txt"
    assert result["attachments"][0]["name"] == "result.txt"


def test_api_attachment_properties_cover_type_and_extension_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)
    _start_active_case(reporter, with_step=False)
    plugin = runtime.registered_plugin()
    cases = [
        ("plain", "text/plain", None, "text/plain", "txt"),
        ("none", None, None, None, "attach"),
        ("bad-mime", SimpleNamespace(mime_type=123, extension=""), None, None, "attach"),
        (
            "unknown-mime",
            SimpleNamespace(mime_type="application/x-unknown", extension=None),
            None,
            "application/x-unknown",
            "attach",
        ),
        (
            "object-extension",
            SimpleNamespace(mime_type="application/json", extension="weird"),
            None,
            "application/json",
            "weird",
        ),
        ("explicit-extension", "text/plain", ".log", "text/plain", "log"),
        ("guessed-extension", "image/png", None, "image/png", "png"),
        ("empty-extension-guess", SimpleNamespace(mime_type="text/csv", extension=""), None, "text/csv", "csv"),
    ]
    for name, attachment_type, extension, expected_media_type, expected_extension in cases:
        plugin.attach_data(body="x", name=name, attachment_type=attachment_type, extension=extension)
        kwargs = _calls(runtime.lifecycle, "_attach")[-1][1]
        assert kwargs["attachment_type"] == expected_media_type
        assert kwargs["extension"] == expected_extension
    with pytest.raises(AllureConversionError, match="unsafe Allure attachment extension"):
        plugin.attach_data(body="x", name="bad", attachment_type="text/plain", extension="../evil")
    reporter.stop()


def test_native_api_step_and_attachment_messages_materialize_nested_structure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _start_active_case(reporter, with_step=True)
    nested_body = b"nested attachment bytes"
    nested_attachment = {
        "name": "nested.txt",
        "mediaType": "text/plain",
        "extension": ".txt",
        "body": base64.b64encode(nested_body).decode("ascii"),
        "size": len(nested_body),
    }
    child_step = _api_step_payload(
        name="Child API step",
        status="failed",
        start=1001,
        stop=1002,
        parameters=[{"name": "p", "value": "v"}],
        statusDetails={"message": "child message", "trace": "child trace", "ignored": 1},
    )
    root_payload = _api_step_payload(
        name="Root API step",
        status="passed",
        start=1000,
        stop=1100,
        parameters=[{"name": "n", "value": "1"}],
        statusDetails={"message": "root msg", "ignored": "x"},
        steps=[child_step],
        attachments=[nested_attachment],
    )
    no_details_payload = _api_step_payload(
        name="No details API step",
        statusDetails={"ignored": 1},
    )
    _send_api_message(
        reporter,
        media_type=_NATIVE_API_STEP_MEDIA_TYPE,
        body=json.dumps(root_payload),
        step_id=None,
    )
    _send_api_message(
        reporter,
        media_type=_NATIVE_API_STEP_MEDIA_TYPE,
        body=json.dumps(no_details_payload),
        step_id="ts1",
    )
    direct_body = b"direct attachment bytes"
    direct_payload = _api_attachment_payload(
        name="direct.bin",
        body=base64.b64encode(direct_body).decode("ascii"),
        size=len(direct_body),
    )
    _send_api_message(
        reporter,
        media_type=_NATIVE_API_ATTACHMENT_MEDIA_TYPE,
        body=json.dumps(direct_payload),
        step_id="ts1",
    )
    _send(reporter, _step_finished(step_id="ts1"), _case_finished(), _run_finished())

    result = _single_result(output_dir)
    root = _find_step(result["steps"], "Root API step")
    assert root is not None
    assert root["status"] == "passed"
    assert root["stage"] == "finished"
    assert root["start"] == 1000
    assert root["stop"] == 1100
    assert root["parameters"] == [{"name": "n", "value": "1"}]
    assert root["statusDetails"] == {"message": "root msg"}
    child = root["steps"][0]
    assert child["name"] == "Child API step"
    assert child["status"] == "failed"
    assert child["parameters"] == [{"name": "p", "value": "v"}]
    assert child["statusDetails"] == {"message": "child message", "trace": "child trace"}
    nested = root["attachments"][0]
    assert nested["name"] == "nested.txt"
    assert nested["type"] == "text/plain"
    assert (output_dir / nested["source"]).read_bytes() == nested_body
    no_details = _find_step(result["steps"], "No details API step")
    assert no_details is not None
    assert "statusDetails" not in no_details
    direct = _find_step(result["steps"], "step")["attachments"][0]
    assert direct["name"] == "direct.bin"
    assert direct["type"] == "application/octet-stream"
    assert (output_dir / direct["source"]).read_bytes() == direct_body
    assert len(_calls(runtime.lifecycle, "stop_step")) >= 4


@pytest.mark.parametrize(
    ("media_type", "body", "content_encoding", "attempt_id", "step_id", "expected_message"),
    [
        (_NATIVE_API_STEP_MEDIA_TYPE, "not json", ContentEncoding.identity, "tcs1", None, "invalid JSON"),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            base64.b64encode(b"\xff\xfe").decode("ascii"),
            ContentEncoding.base64,
            "tcs1",
            None,
            "invalid JSON",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            "!!!",
            ContentEncoding.base64,
            "tcs1",
            None,
            "invalid JSON",
        ),
        (_NATIVE_API_STEP_MEDIA_TYPE, "[]", ContentEncoding.identity, "tcs1", None, "must contain a 'step' payload"),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_attachment_payload()),
            ContentEncoding.identity,
            "tcs1",
            None,
            "must contain a 'step' payload",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_step_payload()),
            ContentEncoding.identity,
            "tcs1",
            None,
            "must contain a 'attachment' payload",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload()),
            ContentEncoding.identity,
            None,
            None,
            "has no test case attempt reference",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload()),
            ContentEncoding.identity,
            "missing",
            None,
            "refers to unknown attempt",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload()),
            ContentEncoding.identity,
            "tcs1",
            "missing",
            "refers to unknown step",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(name="")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "has no name",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(name=1)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "has no name",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(status="weird")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "invalid status",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(start=-1)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "start timestamp must be a non-negative integer",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(start=True)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "start timestamp must be a non-negative integer",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(start="100")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "start timestamp must be a non-negative integer",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(stop=-2)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "stop timestamp must be a non-negative integer",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(stop=False)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "stop timestamp must be a non-negative integer",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(parameters={})),
            ContentEncoding.identity,
            "tcs1",
            None,
            "parameters, steps, and attachments must be arrays",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(steps={})),
            ContentEncoding.identity,
            "tcs1",
            None,
            "parameters, steps, and attachments must be arrays",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(attachments={})),
            ContentEncoding.identity,
            "tcs1",
            None,
            "parameters, steps, and attachments must be arrays",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(statusDetails="x")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "statusDetails must be an object or null",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(parameters=[1])),
            ContentEncoding.identity,
            "tcs1",
            None,
            "contains an invalid parameter",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(parameters=[{"name": 1, "value": "v"}])),
            ContentEncoding.identity,
            "tcs1",
            None,
            "contains an invalid parameter",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(parameters=[{"name": "n", "value": 1}])),
            ContentEncoding.identity,
            "tcs1",
            None,
            "parameter values must be strings",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(steps=[1])),
            ContentEncoding.identity,
            "tcs1",
            None,
            "nested steps must be objects",
        ),
        (
            _NATIVE_API_STEP_MEDIA_TYPE,
            json.dumps(_api_step_payload(attachments=[1])),
            ContentEncoding.identity,
            "tcs1",
            None,
            "step attachments must be objects",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(name=123)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "invalid name or media type",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(mediaType="")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "invalid name or media type",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(extension=None)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "extension must be a string",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(body=123)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "body must be base64 text",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(body="!!!")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "malformed base64 content",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(size=True)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "size does not match its content",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(size=999)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "size does not match its content",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(size=None)),
            ContentEncoding.identity,
            "tcs1",
            None,
            "size does not match its content",
        ),
        (
            _NATIVE_API_ATTACHMENT_MEDIA_TYPE,
            json.dumps(_api_attachment_payload(extension="../evil")),
            ContentEncoding.identity,
            "tcs1",
            None,
            "unsafe Allure attachment extension",
        ),
    ],
)
def test_native_api_messages_reject_invalid_payloads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    media_type: str,
    body: str,
    content_encoding: ContentEncoding,
    attempt_id: str | None,
    step_id: str | None,
    expected_message: str,
) -> None:
    _runtime, reporter, _output_dir = _start_reporter(tmp_path, monkeypatch)
    _start_active_case(reporter, with_step=True)

    with pytest.raises(AllureConversionError, match=expected_message):
        _send_api_message(
            reporter,
            media_type=media_type,
            body=body,
            content_encoding=content_encoding,
            attempt_id=attempt_id,
            step_id=step_id,
        )


def test_duplicate_run_started_reuses_session_container(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(reporter, _run_started(), _run_started(), _run_finished())

    containers = _containers(output_dir)
    assert len(containers) == 1
    assert containers[0]["name"] == "Test session"
    assert containers[0]["stop"] == 10000


def test_stop_after_run_finished_does_not_report_partial_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(
        reporter,
        _run_started(),
        Envelope(pickle=_pickle()),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )
    containers_before = _containers(output_dir)
    result_before = _single_result(output_dir)
    hooks = runtime.registered_plugin()

    reporter.stop()

    assert runtime.plugin_manager.unregister_calls == [hooks]
    assert _containers(output_dir) == containers_before
    assert _single_result(output_dir) == result_before


def test_direct_feature_scenario_sets_title_path_and_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    location = Location(line=1, column=1)
    scenario = Scenario(
        description="",
        examples=[],
        id="scen-direct",
        keyword="Scenario",
        location=location,
        name="Direct scenario",
        steps=[],
        tags=[],
    )
    feature = Feature(
        children=[FeatureChild(scenario=scenario)],
        description="",
        keyword="Feature",
        language="en",
        location=location,
        name="Direct feature",
        tags=[],
    )
    _send(
        reporter,
        _run_started(),
        Envelope(
            gherkin_document=GherkinDocument(comments=[], feature=feature, uri="features/foo.feature")
        ),
        Envelope(pickle=_pickle(name="Direct scenario", ast_node_ids=["scen-direct"])),
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )

    result = _single_result(output_dir)
    assert result["titlePath"] == ["Direct feature", "Direct scenario"]
    labels = {(label["name"], label["value"]) for label in result["labels"]}
    assert ("feature", "Direct feature") in labels
    assert ("parentSuite", "Direct feature") in labels
    assert ("scenario", "Direct scenario") in labels
    assert not any(name in {"rule", "suite"} for name, _value in labels)


def test_run_hooks_without_run_started_create_session_container(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    hook = Hook(id="h", source_reference=SourceReference(), name="Before", type=HookType.before_test_run)
    _send(
        reporter,
        Envelope(hook=hook),
        Envelope(
            test_run_hook_started=RunHookStarted(
                hook_id="h",
                id="hs",
                test_run_started_id="run",
                timestamp=_time(2),
            )
        ),
        Envelope(
            test_run_hook_finished=RunHookFinished(
                result=StepResult(duration=Duration(seconds=0, nanos=1), status=Status.passed),
                test_run_hook_started_id="hs",
                timestamp=_time(3),
            )
        ),
        _run_finished(timestamp_seconds=4),
    )

    containers = _containers(output_dir)
    assert len(containers) == 1
    session = containers[0]
    assert session["name"] == "Test session"
    assert "start" not in session
    assert session["stop"] == 4000
    assert session["befores"][0]["name"] == "Before"


def test_validated_controller_envelope_uses_remapped_worker_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    _send(reporter, _run_started())
    reporter.pytest_cuke_message_batch(
        config=None,
        batch={
            "worker_id": "gw0",
            "envelopes": [
                {
                    "testRunStarted": {
                        "id": "gw0:wrun",
                        "timestamp": {"seconds": 1, "nanos": 0},
                    }
                }
            ],
        },
    )
    _send(
        reporter,
        Envelope(
            test_run_finished=RunFinished(
                success=True,
                timestamp=_time(2),
                test_run_started_id="gw0:wrun",
            )
        ),
    )

    session = _containers(output_dir)[0]
    assert session["name"] == "Test session"
    assert session["stop"] == 2000


def test_duplicate_structural_envelopes_are_ignored_by_validated_hook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime, reporter, output_dir = _start_reporter(tmp_path, monkeypatch)
    pickle_envelope = Envelope(pickle=_pickle())
    _send(
        reporter,
        _run_started(),
        pickle_envelope,
        pickle_envelope,
        Envelope(test_case=_case()),
        _case_started(),
        _case_finished(),
        _run_finished(),
    )

    assert _single_result(output_dir)["name"] == "Scenario"
