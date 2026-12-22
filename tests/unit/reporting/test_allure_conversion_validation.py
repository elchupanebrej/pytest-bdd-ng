from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

import pytest_cuke.allure_conversion as conversion
from allure_stream_support import (
    attachment_env,
    basic_scenario,
    case_finished,
    case_started,
    containers,
    finished_run,
    hook_env,
    only_result,
    pickle_env,
    pickle_step,
    read_json,
    run_conversion,
    run_hook_finished,
    run_hook_started,
    started_run,
    step_finished,
    step_started,
    test_case_env as case_env,
    test_step as make_test_step,
    write_stream,
)
from pytest_cuke.allure_conversion import (
    AllureConversionError,
    _message_validation_errors,
    _read_envelopes,
    _validation_summary,
    convert_allure_messages,
)
from pytest_cuke.model.message_types import (
    Envelope,
    ExceptionMessage,
    HookType,
    Status,
    TestStep as Step,
    Timestamp,
    message_to_dict,
)


def _without(envelopes: list[Envelope], predicate: Callable[[Envelope], bool]) -> list[Envelope]:
    return [envelope for envelope in envelopes if not predicate(envelope)]


def _replace_last_finished(envelopes: list[Envelope], **kwargs: Any) -> list[Envelope]:
    result = list(envelopes)
    result[-1] = finished_run(**kwargs)
    return result


def test_missing_input_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="cannot read input"):
        convert_allure_messages(tmp_path / "missing.ndjson", tmp_path / "out")


def test_directory_input_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "messages"
    source.mkdir()

    with pytest.raises(AllureConversionError, match="cannot read input"):
        convert_allure_messages(source, tmp_path / "out")


def test_non_utf8_input_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "messages.ndjson"
    source.write_bytes(b"\xff\xfe\n")

    with pytest.raises(AllureConversionError, match="not valid UTF-8"):
        convert_allure_messages(source, tmp_path / "out")


def test_non_object_json_line_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "messages.ndjson"
    source.write_text("[]\n", encoding="utf-8")

    with pytest.raises(AllureConversionError, match="must be an object"):
        convert_allure_messages(source, tmp_path / "out")


def test_crlf_stream_and_blank_lines_are_accepted(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    source = write_stream(
        tmp_path / "messages.ndjson",
        [json.dumps(message_to_dict(envelope)) + "\r\n\n" for envelope in envelopes[:-1]]
        + [json.dumps(message_to_dict(envelopes[-1]))],
        newline="",
    )

    output = tmp_path / "out"
    convert_allure_messages(source, output)
    result = only_result(output)

    assert result["name"] == "Scenario"


def test_schema_validation_diagnostics_report_paths(tmp_path: Path) -> None:
    started = message_to_dict(started_run())
    finished = message_to_dict(finished_run())
    combined = {**started, **finished}
    source = write_stream(tmp_path / "messages.ndjson", [combined])

    with pytest.raises(AllureConversionError, match="Envelope must contain exactly one payload"):
        convert_allure_messages(source, tmp_path / "out")

    invalid = {
        "testRunStarted": {
            "id": "run",
            "timestamp": {"seconds": "bad", "nanos": 0},
        }
    }
    source = write_stream(tmp_path / "messages.ndjson", [invalid])
    with pytest.raises(AllureConversionError, match=r"testRunStarted\.timestamp\.seconds"):
        convert_allure_messages(source, tmp_path / "out")


def test_envelope_conversion_errors_are_reported_with_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write_stream(tmp_path / "messages.ndjson", [started_run()])

    class DetailedError(ValueError):
        def errors(self) -> list[dict[str, Any]]:
            return [{"loc": ("testRunStarted", "id"), "msg": "bad id"}]

    class NonListError(ValueError):
        def errors(self) -> str:
            return "not a list"

    for error, expected in [
        (DetailedError("detail"), "testRunStarted.id: bad id"),
        (NonListError("weird"), "weird"),
        (ValueError("plain"), "plain"),
    ]:

        def fail(_payload: Any, _error: BaseException = error) -> Any:
            raise _error

        with monkeypatch.context() as patch:
            patch.setattr(conversion, "envelope_from_dict", fail)
            with pytest.raises(AllureConversionError, match="invalid Cucumber message") as excinfo:
                convert_allure_messages(source, tmp_path / "out")
        assert expected in str(excinfo.value)


def test_validation_summary_handles_error_shapes() -> None:
    class DetailedError(Exception):
        def errors(self) -> list[dict[str, Any]]:
            return [{"loc": ["a", 1], "msg": "bad field"}]

    assert _validation_summary(DetailedError("ignored")) == "a.1: bad field"
    assert _validation_summary(ValueError("plain")) == "plain"


def test_message_validation_errors_include_pydantic_only_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        import pydantic
    except ModuleNotFoundError:
        pydantic = None  # type: ignore[assignment]
    if pydantic is not None:
        assert pydantic.ValidationError in _message_validation_errors()

    def missing_pydantic(name: str) -> Any:
        error = ModuleNotFoundError("No module named 'pydantic'")
        error.name = "pydantic"
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(conversion, "import_module", missing_pydantic)
        assert _message_validation_errors() == (TypeError, ValueError)

    def broken_import(name: str) -> Any:
        error = ModuleNotFoundError("No module named 'other'")
        error.name = "other"
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(conversion, "import_module", broken_import)
        with pytest.raises(ModuleNotFoundError, match="other"):
            _message_validation_errors()


def test_stack_trace_normalization_edge_cases() -> None:
    hook_payload = {
        "testRunHookFinished": {
            "testRunHookStartedId": "rhs1",
            "result": {"exception": {"type": "HookError", "stackTrace": "hook trace"}},
        }
    }
    normalized = conversion._without_exception_stack_trace(hook_payload)
    assert normalized.run_hook_trace == ("rhs1", "hook trace")
    assert "stackTrace" not in normalized.validation_payload["testRunHookFinished"]["result"]["exception"]

    snake_payload = {
        "test_step_finished": {
            "test_step_result": {
                "exception": {"type": "SnakeError", "stackTrace": "snake trace"},
            }
        }
    }
    normalized = conversion._without_exception_stack_trace(snake_payload)
    assert normalized.step_trace == "snake trace"
    assert "stackTrace" not in normalized.validation_payload["test_step_finished"]["test_step_result"]["exception"]

    snake_hook_payload = {
        "test_run_hook_finished": {
            "test_run_hook_started_id": "snake-hook",
            "result": {"exception": {"type": "SnakeError", "stackTrace": "snake hook trace"}},
        }
    }
    normalized = conversion._without_exception_stack_trace(snake_hook_payload)
    assert normalized.run_hook_trace == ("snake-hook", "snake hook trace")

    non_dict_result = {
        "testRunHookFinished": {"testRunHookStartedId": "rhs1", "result": "not an object"}
    }
    normalized = conversion._without_exception_stack_trace(non_dict_result)
    assert normalized.run_hook_trace is None
    assert normalized.validation_payload is non_dict_result

    missing_hook_id = {
        "testRunHookFinished": {
            "result": {"exception": {"type": "HookError", "stackTrace": "hook trace"}},
        }
    }
    with pytest.raises(AllureConversionError, match="has no started hook id"):
        conversion._without_exception_stack_trace(missing_hook_id)

    empty_hook_id = {
        "test_run_hook_finished": {
            "test_run_hook_started_id": "",
            "result": {"exception": {"type": "HookError", "stackTrace": "hook trace"}},
        }
    }
    with pytest.raises(AllureConversionError, match="has no started hook id"):
        conversion._without_exception_stack_trace(empty_hook_id)

    with pytest.raises(AllureConversionError, match="stackTrace must be a string"):
        conversion._without_exception_stack_trace(
            {"testRunFinished": {"exception": {"type": "E", "stackTrace": 42}}}
        )

    with pytest.raises(AllureConversionError, match="must be an object"):
        conversion._payload_without_stack_trace(
            {"testStepFinished": "bad"},
            "testStepFinished",
            {"type": "E", "stackTrace": "trace"},
            nested_result_key="testStepResult",
        )

    with pytest.raises(AllureConversionError, match="result 'testStepResult' must be an object"):
        conversion._payload_without_stack_trace(
            {"testStepFinished": {"testStepResult": []}},
            "testStepFinished",
            {"type": "E", "stackTrace": "trace"},
            nested_result_key="testStepResult",
        )


def test_non_stack_trace_events_keep_payload_unchanged() -> None:
    payload = {
        "testRunFinished": {
            "success": True,
            "timestamp": {"seconds": 1, "nanos": 0},
            "exception": {"type": "E", "message": "no trace"},
        }
    }
    normalized = conversion._without_exception_stack_trace(payload)
    assert normalized.step_trace is None
    assert normalized.run_trace is None
    assert normalized.run_hook_trace is None
    assert normalized.validation_payload is payload


def test_duplicate_exception_trace_records_are_rejected(tmp_path: Path) -> None:
    step_trace_envelope = Envelope(
        test_step_finished=basic_scenario(
            status=Status.failed,
            result_exception=ExceptionMessage(type="E", stack_trace="trace"),
        )[5].test_step_finished
    )
    source = write_stream(
        tmp_path / "steps.ndjson",
        [step_trace_envelope, step_trace_envelope],
    )
    with pytest.raises(AllureConversionError, match="duplicate exception stack trace"):
        _read_envelopes(source)

    run_trace = finished_run(
        success=False,
        exception=ExceptionMessage(type="E", stack_trace="trace"),
    )
    source = write_stream(tmp_path / "runs.ndjson", [run_trace, run_trace])
    with pytest.raises(AllureConversionError, match="duplicate run exception stack trace"):
        _read_envelopes(source)

    hook_finished = basic_hook_finished_with_trace()
    source = write_stream(tmp_path / "hooks.ndjson", [hook_finished, hook_finished])
    with pytest.raises(AllureConversionError, match="duplicate run hook exception stack trace"):
        _read_envelopes(source)


def basic_hook_finished_with_trace() -> Envelope:
    from allure_stream_support import run_hook_finished

    return run_hook_finished(
        exception=ExceptionMessage(type="HookError", stack_trace="hook trace"),
    )


def test_stack_trace_on_wrong_envelope_kind_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write_stream(
        tmp_path / "messages.ndjson",
        [
            {
                "testStepFinished": {
                    "testCaseStartedId": "a",
                    "testStepId": "s",
                    "timestamp": {"seconds": 1, "nanos": 0},
                    "testStepResult": {
                        "duration": {"seconds": 0, "nanos": 1},
                        "status": "PASSED",
                        "exception": {"type": "E", "stackTrace": "trace"},
                    },
                }
            }
        ],
    )
    monkeypatch.setattr(
        conversion,
        "envelope_from_dict",
        lambda payload: started_run(),
    )
    with pytest.raises(AllureConversionError, match="has no test step"):
        _read_envelopes(source)

    source = write_stream(
        tmp_path / "messages.ndjson",
        [
            {
                "testRunFinished": {
                    "success": False,
                    "timestamp": {"seconds": 2, "nanos": 0},
                    "exception": {"type": "E", "stackTrace": "trace"},
                }
            }
        ],
    )
    monkeypatch.setattr(
        conversion,
        "envelope_from_dict",
        lambda payload: started_run(),
    )
    with pytest.raises(AllureConversionError, match="has no test run finish"):
        _read_envelopes(source)


def test_partial_stream_keeps_completed_attempt_and_marks_output(tmp_path: Path) -> None:
    complete = basic_scenario()[:-1]
    partial_events = [
        pickle_env(pickle_id="p2", name="Partial", uri="b.feature"),
        case_env(case_id="tc2", pickle_id="p2"),
        case_started(attempt_id="tcs2", case_id="tc2", seconds=2),
        step_started(attempt_id="tcs2", seconds=3),
        step_finished(attempt_id="tcs2", seconds=4),
        attachment_env("dropped attempt attachment", case_started_id="tcs2"),
        attachment_env("dropped hook attachment", hook_started_id="rhs-missing"),
        attachment_env("unscoped partial attachment", file_name="orphan.log"),
        hook_env(hook_id="h2", hook_type=HookType.before_test_run),
        run_hook_started(started_id="rhs-unpaired", hook_id="h2", run_id="run", seconds=2),
        run_hook_finished(started_id="rhs-unknown", seconds=5),
        case_finished(attempt_id="tcs-unknown", seconds=5),
    ]
    source = write_stream(
        tmp_path / "messages.ndjson",
        [*complete, *partial_events, "{broken-json"],
    )
    output = tmp_path / "out"

    with pytest.raises(AllureConversionError, match=r"allure\.incomplete\.json") as excinfo:
        convert_allure_messages(source, output)

    assert "invalid JSON" in str(excinfo.value)
    result = only_result(output)
    assert result["name"] == "Scenario"
    marker = read_json(output / "allure.incomplete.json")
    assert marker["incomplete"] is True
    assert marker["source"] == str(source)
    assert "invalid JSON" in marker["reason"]
    assert len(containers(output)) == 1
    assert result["attachments"][0]["name"] == "Cucumber run-level fallback: orphan.log"


def test_missing_run_finish_marks_partial_results(tmp_path: Path) -> None:
    source = write_stream(tmp_path / "messages.ndjson", basic_scenario()[:-1])
    output = tmp_path / "out"

    with pytest.raises(AllureConversionError, match="missing test_run_finished message"):
        convert_allure_messages(source, output)

    marker = read_json(output / "allure.incomplete.json")
    assert marker["reason"] == "missing test_run_finished message"
    assert len(list(output.glob("*-result.json"))) == 1


def test_output_write_oserror_is_wrapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = write_stream(tmp_path / "messages.ndjson", basic_scenario())

    def fail(output_dir: Path, artifacts: list[tuple[str, bytes]]) -> None:
        raise OSError("disk unavailable")

    monkeypatch.setattr(conversion, "_write_artifacts_transactionally", fail)

    with pytest.raises(AllureConversionError, match=r"cannot write Allure results.*disk unavailable"):
        convert_allure_messages(source, tmp_path / "out")


def _run_with_envelopes(tmp_path: Path, envelopes: list[Envelope], **kwargs: Any) -> dict[str, Any]:
    return only_result(run_conversion(tmp_path, envelopes, kwargs=kwargs))


def test_run_without_pickles_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="no pickle messages"):
        run_conversion(
            tmp_path,
            [started_run(), finished_run()],
        )


def test_run_without_test_cases_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="no test case messages"):
        run_conversion(tmp_path, [started_run(), pickle_env(), finished_run()])


def test_test_case_referring_to_missing_pickle_is_rejected(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes[2] = case_env(pickle_id="missing")

    with pytest.raises(AllureConversionError, match="refers to missing pickle 'missing'"):
        run_conversion(tmp_path, envelopes)


def test_multiple_test_cases_for_one_pickle_are_rejected(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes.insert(3, case_env(case_id="tc2", pickle_id="p1"))

    with pytest.raises(AllureConversionError, match="multiple test cases refer to pickle 'p1'"):
        run_conversion(tmp_path, envelopes)


def test_pickle_without_test_case_is_rejected(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes.insert(2, pickle_env(pickle_id="p2", name="Other"))

    with pytest.raises(AllureConversionError, match="pickle 'p2' has no test case"):
        run_conversion(tmp_path, envelopes)


def test_duplicate_message_ids_are_rejected(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes.insert(2, pickle_env())

    with pytest.raises(AllureConversionError, match="duplicate pickle id 'p1'"):
        run_conversion(tmp_path, envelopes)


def test_expected_singleton_run_messages_are_enforced(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes.insert(1, finished_run(run_id="other"))
    with pytest.raises(AllureConversionError, match="expected exactly one test run finished message, found 2"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    del envelopes[0]
    with pytest.raises(AllureConversionError, match="expected exactly one test run started message, found 0"):
        run_conversion(tmp_path, envelopes)


def test_test_case_steps_validation_errors(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    pickle_envelope = envelopes[1].pickle
    pickle_envelope.steps = [pickle_step("ps1", "first"), pickle_step("ps1", "second")]
    with pytest.raises(AllureConversionError, match="duplicate pickle step in pickle 'p1'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario(
        test_steps=[
            make_test_step("ts1", pickle_step_id="ps1"),
            make_test_step("ts1", pickle_step_id="ps1"),
        ]
    )
    with pytest.raises(AllureConversionError, match="duplicate test step id 'ts1'"):
        run_conversion(tmp_path, envelopes)

    for step in [
        Step(id="ts1", pickle_step_id="ps1", hook_id="h1"),
        Step(id="ts1"),
    ]:
        envelopes = basic_scenario(test_steps=[step])
        with pytest.raises(AllureConversionError, match="must reference exactly one pickle step or hook"):
            run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario(test_steps=[Step(id="ts1", pickle_step_id="missing")])
    with pytest.raises(AllureConversionError, match="refers to missing pickle step 'missing'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario(
        test_steps=[
            make_test_step("ts1", pickle_step_id="ps1"),
            make_test_step("ts2", pickle_step_id="ps1"),
        ]
    )
    with pytest.raises(AllureConversionError, match="maps pickle step 'ps1' more than once"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario(
        pickle_steps=[],
        test_steps=[Step(id="ts1", hook_id="missing")],
    )
    with pytest.raises(AllureConversionError, match="refers to missing hook 'missing'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario(test_steps=[Step(id="ts1", hook_id="h1")])
    envelopes.insert(2, hook_env(hook_id="h1"))
    with pytest.raises(AllureConversionError, match=r"does not represent pickle steps \['ps1'\]"):
        run_conversion(tmp_path, envelopes)


def test_lifecycle_position_and_cardinality_errors(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes[0], envelopes[-1] = envelopes[-1], envelopes[0]
    assert envelopes[0].test_run_finished is not None
    envelopes[0] = finished_run(seconds=2)
    envelopes[-1] = started_run(seconds=1)
    with pytest.raises(AllureConversionError, match="test run finished before it started"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(4, case_started(seconds=2))
    with pytest.raises(AllureConversionError, match="duplicate test attempt id 'tcs1'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes[3] = case_started(case_id="missing")
    with pytest.raises(AllureConversionError, match="refers to missing test case 'missing'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(7, case_finished(seconds=5))
    with pytest.raises(AllureConversionError, match="duplicate test case finish for attempt 'tcs1'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(5, step_started(seconds=3))
    with pytest.raises(AllureConversionError, match="duplicate test step start"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(6, step_finished(seconds=4))
    with pytest.raises(AllureConversionError, match="duplicate test step finish"):
        run_conversion(tmp_path, envelopes)

    with pytest.raises(AllureConversionError, match="contains no test attempts"):
        run_conversion(
            tmp_path,
            [started_run(), pickle_env(), case_env(), finished_run()],
        )

    envelopes = _without(basic_scenario(), lambda e: e.test_case_finished is not None)
    with pytest.raises(AllureConversionError, match="test attempts did not finish"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(7, case_finished(attempt_id="unknown", seconds=5))
    with pytest.raises(AllureConversionError, match="refer to unknown attempts"):
        run_conversion(tmp_path, envelopes)


def test_lifecycle_step_and_case_coverage_errors(tmp_path: Path) -> None:
    envelopes = _without(basic_scenario(), lambda e: e.test_step_finished is not None)
    with pytest.raises(AllureConversionError, match="test steps did not finish"):
        run_conversion(tmp_path, envelopes)

    envelopes = _without(basic_scenario(), lambda e: e.test_step_started is not None)
    with pytest.raises(AllureConversionError, match="test step finishes have no matching start"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(2, pickle_env(pickle_id="p2", name="Other"))
    envelopes.insert(3, case_env(case_id="tc2", pickle_id="p2"))
    with pytest.raises(AllureConversionError, match=r"test cases have no completed attempt: \['tc2'\]"):
        run_conversion(tmp_path, envelopes)


def test_lifecycle_timestamp_and_attempt_boundary_errors(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="test run timestamps are out of order"):
        run_conversion(tmp_path, basic_scenario(start_s=10, finish_s=5))

    envelopes = basic_scenario()
    envelopes[3], envelopes[0] = envelopes[0], envelopes[3]
    with pytest.raises(AllureConversionError, match="outside the test run lifecycle"):
        run_conversion(tmp_path, envelopes)

    with pytest.raises(AllureConversionError, match="starts before the run timestamp"):
        run_conversion(tmp_path, basic_scenario(start_s=3, case_start_s=2))

    with pytest.raises(AllureConversionError, match="timestamps are out of order"):
        run_conversion(tmp_path, basic_scenario(case_start_s=6, case_finish_s=5))

    with pytest.raises(AllureConversionError, match="finishes after the run timestamp"):
        run_conversion(tmp_path, basic_scenario(case_finish_s=6, finish_s=5))


def test_lifecycle_step_order_timestamp_and_ownership_errors(tmp_path: Path) -> None:
    envelopes = basic_scenario(
        pickle_steps=[pickle_step("ps1", "first"), pickle_step("ps2", "second")],
        test_steps=[
            make_test_step("ts1", pickle_step_id="ps1"),
            make_test_step("ts2", pickle_step_id="ps2"),
        ],
    )
    with pytest.raises(AllureConversionError, match="is missing test step starts"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario(case_finish_s=8, finish_s=9)
    envelopes.insert(6, step_started(attempt_id="tcs1", step_id="ts2", seconds=5))
    envelopes.insert(7, step_finished(attempt_id="tcs1", step_id="ts2", seconds=6))
    with pytest.raises(AllureConversionError, match="has unknown test step starts"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    step_start = next(e for e in envelopes if e.test_step_started is not None)
    step_finish = next(e for e in envelopes if e.test_step_finished is not None)
    envelopes = [e for e in envelopes if e is not step_start and e is not step_finish]
    case_index = next(i for i, e in enumerate(envelopes) if e.test_case_started is not None)
    envelopes[case_index:case_index] = [step_start, step_finish]
    with pytest.raises(AllureConversionError, match="outside attempt 'tcs1' lifecycle"):
        run_conversion(tmp_path, envelopes)

    envelopes = [
        started_run(),
        pickle_env(steps=[pickle_step("ps1", "first"), pickle_step("ps2", "second")]),
        case_env(
            steps=[
                make_test_step("ts1", pickle_step_id="ps1"),
                make_test_step("ts2", pickle_step_id="ps2"),
            ]
        ),
        case_started(seconds=2),
        step_started(step_id="ts2", seconds=3),
        step_finished(step_id="ts2", seconds=4),
        step_started(step_id="ts1", seconds=5),
        step_finished(step_id="ts1", seconds=6),
        case_finished(seconds=8),
        finished_run(seconds=20),
    ]
    with pytest.raises(AllureConversionError, match="test steps are not in declared order"):
        run_conversion(tmp_path, envelopes)

    with pytest.raises(AllureConversionError, match="timestamps are out of order in attempt"):
        run_conversion(tmp_path, basic_scenario(step_start_s=5, step_finish_s=4))

    with pytest.raises(AllureConversionError, match="finishes before its last step timestamp"):
        run_conversion(tmp_path, basic_scenario(step_start_s=3, step_finish_s=8, case_finish_s=5, finish_s=10))

    envelopes = basic_scenario()
    envelopes.insert(7, step_started(attempt_id="ghost", step_id="ts1", seconds=5))
    envelopes.insert(8, step_finished(attempt_id="ghost", step_id="ts1", seconds=6))
    with pytest.raises(AllureConversionError, match="refers to unknown attempt 'ghost'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes = _without(
        envelopes,
        lambda e: e.test_case_finished is not None,
    )
    envelopes.insert(
        6,
        case_finished(seconds=5),
    )
    envelopes.insert(
        6,
        attachment_env("unknown attempt attachment", case_started_id="ghost"),
    )
    with pytest.raises(AllureConversionError, match="refers to unknown attempt 'ghost'"):
        run_conversion(tmp_path, envelopes)


def test_retry_sequence_validation_errors(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="retry attempts must be contiguous from 0"):
        run_conversion(tmp_path, basic_scenario(attempt=1))


def _retry_envelopes(
    *,
    first_finish_retry: bool = True,
    second_attempt: int = 1,
    first_finish_seconds: int = 5,
    second_start_seconds: int = 6,
    second_finish_seconds: int = 9,
    reverse_second_start: bool = False,
) -> list[Envelope]:
    events: list[Envelope] = [
        started_run(seconds=1),
        pickle_env(),
        case_env(),
        case_started(attempt_id="tcs1", attempt=0, seconds=2),
        step_started(attempt_id="tcs1", seconds=3),
        step_finished(attempt_id="tcs1", seconds=4, status=Status.failed),
        case_finished(attempt_id="tcs1", seconds=first_finish_seconds, will_be_retried=first_finish_retry),
        case_started(attempt_id="tcs2", attempt=second_attempt, seconds=second_start_seconds),
        step_started(attempt_id="tcs2", seconds=max(second_start_seconds + 1, 7)),
        step_finished(
            attempt_id="tcs2",
            seconds=max(second_start_seconds + 2, 8),
            status=Status.passed,
        ),
        case_finished(attempt_id="tcs2", seconds=max(second_finish_seconds, second_start_seconds + 3)),
        finished_run(seconds=20),
    ]
    if reverse_second_start:
        # Put the second attempt start before the first attempt finish.
        events[6], events[7] = events[7], events[6]
    return events


def test_retry_sequence_validation_errors_for_multiple_attempts(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="has duplicate retry attempt number 0"):
        run_conversion(
            tmp_path,
            _retry_envelopes(second_attempt=0),
        )

    with pytest.raises(AllureConversionError, match="has willBeRetried=false"):
        run_conversion(tmp_path, _retry_envelopes(first_finish_retry=False))

    with pytest.raises(AllureConversionError, match="started before attempt 0 finished"):
        run_conversion(tmp_path, _retry_envelopes(reverse_second_start=True))

    with pytest.raises(AllureConversionError, match="has a timestamp before attempt 0 finished"):
        run_conversion(
            tmp_path,
            _retry_envelopes(
                first_finish_seconds=7,
                second_start_seconds=6,
                second_finish_seconds=9,
            ),
        )

    with pytest.raises(AllureConversionError, match="declares a retry, but attempt 1 is missing"):
        run_conversion(tmp_path, basic_scenario(will_be_retried=True))


def test_valid_retry_produces_two_results(tmp_path: Path) -> None:
    output = run_conversion(tmp_path, _retry_envelopes())
    results = [read_json(path) for path in sorted(output.glob("*-result.json"))]

    assert sorted(result["status"] for result in results) == ["failed", "passed"]


def test_attachment_correlation_errors(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes = _without(envelopes, lambda e: e.test_case_finished is not None)
    envelopes.insert(6, attachment_env("late", case_started_id="tcs1"))
    envelopes.insert(6, case_finished(seconds=5))
    with pytest.raises(AllureConversionError, match="scenario attachment is outside"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(
        5,
        attachment_env("unknown step", case_started_id="tcs1", step_id="missing"),
    )
    with pytest.raises(AllureConversionError, match="refers to unknown test step 'missing'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(
        4,
        attachment_env("outside step", case_started_id="tcs1", step_id="ts1"),
    )
    with pytest.raises(AllureConversionError, match="is outside test step 'ts1'"):
        run_conversion(tmp_path, envelopes)

    envelopes = basic_scenario()
    envelopes.insert(
        6,
        attachment_env("unknown step", case_started_id="tcs1", step_id="missing"),
    )
    with pytest.raises(AllureConversionError, match="refers to unknown test step 'missing'"):
        run_conversion(tmp_path, envelopes)


@pytest.mark.parametrize("attempt_number", [-1, True, "zero"])
def test_retry_sequence_rejects_invalid_attempt_numbers(attempt_number: Any) -> None:
    attempts = {
        "a1": {
            "started": SimpleNamespace(id="a1", test_case_id="tc1", attempt=attempt_number),
            "start_position": 1,
        }
    }
    case_finishes = {
        "a1": (
            2,
            SimpleNamespace(will_be_retried=False, timestamp=Timestamp(seconds=2, nanos=0)),
        )
    }
    with pytest.raises(AllureConversionError, match="has invalid attempt number"):
        conversion._validate_retry_sequences(attempts, case_finishes)


def test_materialize_attachments_rejects_unsupported_step_target() -> None:
    attachment = attachment_env("payload", case_started_id="tcs1", step_id="ts1")
    envelopes = [started_run(), started_run(), attachment]
    with pytest.raises(AllureConversionError, match="unsupported test step 'ts1'"):
        conversion._materialize_attachments(
            envelopes,
            "tcs1",
            0,
            10,
            {"ts1": (1, 9)},
            {},
            {"uuid": "result"},
        )
