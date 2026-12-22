from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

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
    run_conversion,
    run_hook_finished,
    run_hook_started,
    started_run,
    step_finished,
    step_started,
    test_case_env as case_env,
)
from pytest_cuke.allure_conversion import AllureConversionError
from pytest_cuke.model.message_types import (
    AttachmentContentEncoding,
    Envelope,
    ExceptionMessage,
    HookType,
    Status,
)


def _base(**kwargs: Any) -> list[Envelope]:
    return basic_scenario(
        start_s=1,
        case_start_s=10,
        step_start_s=11,
        step_finish_s=12,
        case_finish_s=13,
        finish_s=20,
        **kwargs,
    )


def _prefix_hook(
    envelopes: list[Envelope],
    hook: Envelope,
    started: Envelope,
    finished: Envelope | None = None,
    *attachments: Envelope,
) -> list[Envelope]:
    events = list(envelopes)
    events.insert(1, hook)
    inserted = [started, *attachments]
    if finished is not None:
        inserted.append(finished)
    events[4:4] = inserted
    return events


def _suffix_hook(
    envelopes: list[Envelope],
    hook: Envelope,
    started: Envelope,
    finished: Envelope | None = None,
    *attachments: Envelope,
) -> list[Envelope]:
    events = list(envelopes)
    events.insert(1, hook)
    inserted = [started, *attachments]
    if finished is not None:
        inserted.append(finished)
    events[-1:-1] = inserted
    return events


def _before_hook(**kwargs: Any) -> Envelope:
    hook_kwargs: dict[str, Any] = {
        "hook_id": "h1",
        "hook_type": HookType.before_test_run,
        "name": None,
    }
    hook_kwargs.update(kwargs.pop("hook_kwargs", {}))
    return hook_env(**hook_kwargs)


def _run_hook_container(output_dir: Path) -> dict[str, Any]:
    found = [
        container
        for container in containers(output_dir)
        if container.get("befores") or container.get("afters")
    ]
    assert len(found) == 1, containers(output_dir)
    return found[0]


def _file_bytes(output_dir: Path, attachment: dict[str, Any]) -> bytes:
    return (output_dir / attachment["source"]).read_bytes()


def test_run_hooks_create_shared_container_with_attachments_and_details(tmp_path: Path) -> None:
    before_attachment = attachment_env(
        "before hook log",
        file_name="before.log",
        hook_started_id="rhs-before",
        run_started_id="run",
    )
    binary = b"\x01\x02hook binary"
    after_attachment = attachment_env(
        base64.b64encode(binary).decode("ascii"),
        media_type="application/octet-stream",
        file_name="after.bin",
        encoding=AttachmentContentEncoding.base64,
        hook_started_id="rhs-after",
        run_started_id="run",
    )
    events = _base()
    events = _prefix_hook(
        events,
        hook_env(hook_id="hb", hook_type=HookType.before_test_run, name=None),
        run_hook_started(started_id="rhs-before", hook_id="hb", run_id="run", seconds=2),
        run_hook_finished(
            started_id="rhs-before",
            seconds=3,
            status=Status.failed,
            message="hook result message",
            exception=ExceptionMessage(type="HookError", message="hook boom", stack_trace="hook trace"),
        ),
        before_attachment,
    )
    events = _suffix_hook(
        events,
        hook_env(hook_id="ha", hook_type=HookType.after_test_run, name="After suite"),
        run_hook_started(started_id="rhs-after", hook_id="ha", run_id="run", seconds=14),
        run_hook_finished(started_id="rhs-after", seconds=15, status=Status.passed),
        after_attachment,
    )

    output = run_conversion(tmp_path, events)
    result = only_result(output)
    container = _run_hook_container(output)

    assert container["children"] == [result["uuid"]]
    assert len(container["befores"]) == 1
    assert len(container["afters"]) == 1
    before = container["befores"][0]
    assert before["name"] == "Before test run"
    assert before["status"] == "failed"
    assert before["stage"] == "finished"
    assert before["start"] == 2000
    assert before["stop"] == 3000
    assert before["statusDetails"] == {
        "message": "hook boom\n\nhook result message",
        "trace": "hook trace",
    }
    assert before["attachments"][0]["name"] == "before.log"
    assert before["attachments"][0]["type"] == "text/plain"
    assert _file_bytes(output, before["attachments"][0]) == b"before hook log"
    after = container["afters"][0]
    assert after["name"] == "After suite"
    assert after["status"] == "passed"
    assert after["start"] == 14000
    assert after["stop"] == 15000
    assert "statusDetails" not in after
    assert after["attachments"][0]["name"] == "after.bin"
    assert _file_bytes(output, after["attachments"][0]) == binary
    assert result.get("attachments", []) == []


def test_run_finished_referring_to_other_start_is_rejected(tmp_path: Path) -> None:
    envelopes = [*_base()[:-1], finished_run(run_id="other", seconds=20)]

    with pytest.raises(AllureConversionError, match="test run finished refers to a different test run start"):
        run_conversion(tmp_path, envelopes)


def test_overlapping_run_hooks_are_rejected(tmp_path: Path) -> None:
    events = _base()
    events.insert(1, hook_env(hook_id="h1", hook_type=HookType.before_test_run))
    events.insert(2, hook_env(hook_id="h2", hook_type=HookType.before_test_run))
    events[5:5] = [
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
        run_hook_started(started_id="rhs2", hook_id="h2", run_id="run", seconds=3),
    ]

    with pytest.raises(AllureConversionError, match="test run hooks overlap"):
        run_conversion(tmp_path, events)


def test_duplicate_run_hook_start_is_rejected(tmp_path: Path) -> None:
    events = _base()
    events = _prefix_hook(
        events,
        _before_hook(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
    )
    events.insert(5, run_hook_finished(started_id="rhs1", seconds=3))
    events.insert(6, run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=4))

    with pytest.raises(AllureConversionError, match="duplicate test run hook start 'rhs1'"):
        run_conversion(tmp_path, events)


def test_run_hook_started_before_test_run_lifecycle_is_rejected(tmp_path: Path) -> None:
    base = _base()
    events = [
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
        hook_env(hook_id="h1", hook_type=HookType.before_test_run),
        *base,
    ]

    with pytest.raises(AllureConversionError, match="is outside the test run lifecycle"):
        run_conversion(tmp_path, events)


def test_run_hook_for_unknown_run_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        _before_hook(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="other", seconds=2),
    )

    with pytest.raises(AllureConversionError, match="refers to an unknown test run 'other'"):
        run_conversion(tmp_path, events)


def test_run_hook_for_unknown_hook_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        _before_hook(hook_id="h1"),
        run_hook_started(started_id="rhs1", hook_id="missing", run_id="run", seconds=2),
    )

    with pytest.raises(AllureConversionError, match="refers to unknown hook 'missing'"):
        run_conversion(tmp_path, events)


def test_run_hook_with_unsupported_type_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        hook_env(hook_id="h1", hook_type=HookType.before_test_case),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
    )

    with pytest.raises(AllureConversionError, match="unsupported test run hook type 'BEFORE_TEST_CASE'"):
        run_conversion(tmp_path, events)


def test_before_run_hook_started_after_case_is_rejected(tmp_path: Path) -> None:
    events = _base()
    events.insert(1, _before_hook())
    # After the hook envelope is inserted, case_started is at index 4.
    events.insert(5, run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2))

    with pytest.raises(AllureConversionError, match="before-test-run hook 'h1' started after a test case"):
        run_conversion(tmp_path, events)


def test_after_run_hook_started_before_cases_finish_is_rejected(tmp_path: Path) -> None:
    events = _base()
    events.insert(1, hook_env(hook_id="h1", hook_type=HookType.after_test_run, name="After"))
    events.insert(5, run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2))

    with pytest.raises(
        AllureConversionError, match="after-test-run hook 'h1' started before all test cases finished"
    ):
        run_conversion(tmp_path, events)


def test_run_hook_timestamp_outside_run_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        _before_hook(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=0),
    )

    with pytest.raises(AllureConversionError, match="timestamp is outside the test run"):
        run_conversion(tmp_path, events)


def test_duplicate_run_hook_finish_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        _before_hook(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
        run_hook_finished(started_id="rhs1", seconds=3),
    )
    # Insert the duplicate finish between the first finish and the case start.
    events.insert(6, run_hook_finished(started_id="rhs1", seconds=4))

    with pytest.raises(AllureConversionError, match="duplicate test run hook finish for 'rhs1'"):
        run_conversion(tmp_path, events)


def test_run_hook_finish_for_unknown_start_is_rejected(tmp_path: Path) -> None:
    events = _base()
    events.insert(4, run_hook_finished(started_id="missing", seconds=3))

    with pytest.raises(AllureConversionError, match="finish refers to unknown start 'missing'"):
        run_conversion(tmp_path, events)


def test_run_hook_finish_after_run_finish_is_rejected(tmp_path: Path) -> None:
    events = _base()
    events.insert(1, _before_hook())
    events.insert(4, run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2))
    events.append(run_hook_finished(started_id="rhs1", seconds=3))

    with pytest.raises(AllureConversionError, match="finish is outside its lifecycle"):
        run_conversion(tmp_path, events)


def test_run_hook_finish_timestamp_before_start_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        _before_hook(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
        run_hook_finished(started_id="rhs1", seconds=1),
    )

    with pytest.raises(AllureConversionError, match="timestamps are out of order"):
        run_conversion(tmp_path, events)


def test_unfinished_run_hook_is_rejected(tmp_path: Path) -> None:
    events = _prefix_hook(
        _base(),
        _before_hook(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
    )

    with pytest.raises(AllureConversionError, match="did not finish"):
        run_conversion(tmp_path, events)


def test_run_hook_attachment_errors(tmp_path: Path) -> None:
    events = _base()
    events.insert(4, attachment_env("orphan", hook_started_id="missing"))
    with pytest.raises(AllureConversionError, match="refers to unknown test run hook 'missing'"):
        run_conversion(tmp_path, events)

    events = _base()
    events.insert(1, _before_hook())
    events.insert(4, run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2))
    events.insert(5, run_hook_finished(started_id="rhs1", seconds=3))
    events.insert(6, attachment_env("outside", hook_started_id="rhs1"))
    with pytest.raises(AllureConversionError, match="is outside test run hook 'rhs1'"):
        run_conversion(tmp_path, events)

    events = _base()
    events.insert(1, _before_hook())
    events.insert(4, run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2))
    events.insert(
        5,
        attachment_env(
            "other run",
            hook_started_id="rhs1",
            run_started_id="other",
        ),
    )
    events.insert(6, run_hook_finished(started_id="rhs1", seconds=3))
    with pytest.raises(AllureConversionError, match="refers to an unknown test run 'other'"):
        run_conversion(tmp_path, events)


def test_run_hook_attachment_with_case_correlation_is_rejected(tmp_path: Path) -> None:
    events = [
        started_run(seconds=1),
        hook_env(hook_id="h1", hook_type=HookType.before_test_run, name=None),
        pickle_env(),
        case_env(),
        run_hook_started(started_id="rhs1", hook_id="h1", run_id="run", seconds=2),
        case_started(attempt_id="tcs1", seconds=10),
        step_started(attempt_id="tcs1", seconds=11),
        step_finished(attempt_id="tcs1", seconds=12),
        attachment_env(
            "conflict",
            file_name="conflict.txt",
            hook_started_id="rhs1",
            case_started_id="tcs1",
        ),
        case_finished(attempt_id="tcs1", seconds=13),
        run_hook_finished(started_id="rhs1", seconds=14),
        finished_run(seconds=20),
    ]

    with pytest.raises(AllureConversionError, match="conflicting test run and case correlations"):
        run_conversion(tmp_path, events)
