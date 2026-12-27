from __future__ import annotations

import pytest

from pytest_cuke.model import message_types as messages
from pytest_cuke.model.message_stream_validation import MessageStreamValidator
from pytest_cuke.model.message_validation import MessageValidationError


def _ts(seconds: int = 1) -> messages.Timestamp:
    return messages.Timestamp(seconds=seconds, nanos=0)


def _result() -> messages.TestStepResult:
    return messages.TestStepResult(
        duration=messages.Duration(seconds=0, nanos=0),
        status=messages.Status.passed,
    )


def _start(run_id: str = "run-1", seconds: int = 1) -> messages.Envelope:
    return messages.Envelope(
        test_run_started=messages.TestRunStarted(id=run_id, timestamp=_ts(seconds))
    )


def _finish(
    run_id: str | None = None,
    seconds: int = 10,
    success: bool = True,
) -> messages.Envelope:
    return messages.Envelope(
        test_run_finished=messages.TestRunFinished(
            success=success,
            timestamp=_ts(seconds),
            test_run_started_id=run_id,
        )
    )


def _hook(hook_id: str, hook_type: messages.HookType) -> messages.Envelope:
    return messages.Envelope(
        hook=messages.Hook(
            id=hook_id,
            type=hook_type,
            source_reference=messages.SourceReference(
                uri="steps.py", location=messages.Location(line=1)
            ),
        )
    )


def _hook_started(
    started_id: str,
    hook_id: str,
    run_id: str = "run-1",
    seconds: int = 2,
) -> messages.Envelope:
    return messages.Envelope(
        test_run_hook_started=messages.TestRunHookStarted(
            id=started_id,
            hook_id=hook_id,
            test_run_started_id=run_id,
            timestamp=_ts(seconds),
        )
    )


def _hook_finished(started_id: str, seconds: int = 3) -> messages.Envelope:
    return messages.Envelope(
        test_run_hook_finished=messages.TestRunHookFinished(
            test_run_hook_started_id=started_id,
            result=_result(),
            timestamp=_ts(seconds),
        )
    )


def _pickle(pickle_id: str = "pickle-1", step_id: str = "pstep-1") -> messages.Envelope:
    return messages.Envelope(
        pickle=messages.Pickle(
            ast_node_ids=["scenario-ast"],
            id=pickle_id,
            language="en",
            name="scenario",
            steps=[messages.PickleStep(ast_node_ids=["step-ast"], id=step_id, text="step")],
            tags=[],
            uri="features/example.feature",
        )
    )


def _test_case(
    case_id: str = "case-1",
    pickle_id: str = "pickle-1",
    step_id: str = "tstep-1",
    pickle_step_id: str | None = "pstep-1",
) -> messages.Envelope:
    return messages.Envelope(
        test_case=messages.TestCase(
            id=case_id,
            pickle_id=pickle_id,
            test_steps=[messages.TestStep(id=step_id, pickle_step_id=pickle_step_id)],
        )
    )


def _case_started(
    case_id: str = "case-1",
    started_id: str = "attempt-1",
    seconds: int = 3,
) -> messages.Envelope:
    return messages.Envelope(
        test_case_started=messages.TestCaseStarted(
            attempt=0,
            id=started_id,
            test_case_id=case_id,
            timestamp=_ts(seconds),
        )
    )


def _case_finished(started_id: str = "attempt-1", seconds: int = 5) -> messages.Envelope:
    return messages.Envelope(
        test_case_finished=messages.TestCaseFinished(
            test_case_started_id=started_id,
            timestamp=_ts(seconds),
            will_be_retried=False,
        )
    )


def _step_started(
    started_id: str = "attempt-1",
    step_id: str = "tstep-1",
    seconds: int = 4,
) -> messages.Envelope:
    return messages.Envelope(
        test_step_started=messages.TestStepStarted(
            test_case_started_id=started_id,
            test_step_id=step_id,
            timestamp=_ts(seconds),
        )
    )


def _step_finished(
    started_id: str = "attempt-1",
    step_id: str = "tstep-1",
    seconds: int = 4,
) -> messages.Envelope:
    return messages.Envelope(
        test_step_finished=messages.TestStepFinished(
            test_case_started_id=started_id,
            test_step_id=step_id,
            test_step_result=_result(),
            timestamp=_ts(seconds),
        )
    )


def _attachment(**kwargs: object) -> messages.Attachment:
    return messages.Attachment(
        body="payload",
        content_encoding=messages.ContentEncoding.identity,
        media_type="text/plain",
        **kwargs,
    )


def _install_case(validator: MessageStreamValidator) -> None:
    validator.accept(_pickle())
    validator.accept(_test_case())
    validator.accept(_start())
    validator.accept(_case_started())


def test_accept_after_finish_is_rejected_without_changing_finish_diagnostics() -> None:
    validator = MessageStreamValidator()
    assert validator.finish() == ()

    with pytest.raises(MessageValidationError) as captured:
        validator.accept(_start())

    diagnostic = captured.value.diagnostics[0]
    assert diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
    assert diagnostic.position == 0
    assert diagnostic.payload_kind == "test_run_started"
    assert "after stream validation has finished" in diagnostic.message
    assert validator.finish() == ()
    assert validator.diagnostics == captured.value.diagnostics


def test_finish_reports_active_run_hooks_and_unstarted_run_hook_definitions() -> None:
    validator = MessageStreamValidator()
    validator.accept(_start())
    validator.accept(_hook("hook-before", messages.HookType.before_test_run))
    validator.accept(_hook("hook-after", messages.HookType.after_test_run))
    validator.accept(_hook_started("hrun-1", "hook-before"))

    diagnostics = validator.finish()

    assert all(diagnostic.code == "INCOMPLETE_LIFECYCLE" for diagnostic in diagnostics)
    assert [diagnostic.position for diagnostic in diagnostics] == [4, 4, 4]
    texts = [diagnostic.message for diagnostic in diagnostics]
    assert "test_run_started has no matching test_run_finished" in texts
    assert any("test_run_hook_started 'hrun-1' has no matching test_run_hook_finished" in text for text in texts)
    assert any(
        "run hook definition 'hook-after' has no matching test_run_hook_started" in text
        for text in texts
    )
    assert not any("hook-before" in text for text in texts)
    offending = {diagnostic.message: diagnostic.offending_ids for diagnostic in diagnostics}
    assert offending["test_run_hook_started 'hrun-1' has no matching test_run_hook_finished"] == (
        "hrun-1",
    )
    assert offending[
        "run hook definition 'hook-after' has no matching test_run_hook_started"
    ] == ("hook-after",)


def test_duplicate_run_started_and_envelopes_after_run_finished_are_rejected() -> None:
    duplicate = MessageStreamValidator()
    duplicate.accept(_start())

    with pytest.raises(MessageValidationError) as captured:
        duplicate.accept(_start(seconds=2))

    assert captured.value.diagnostics[0].code == "OUT_OF_ORDER_LIFECYCLE"
    assert "test_run_started may appear only once" in captured.value.diagnostics[0].message
    assert captured.value.diagnostics[0].position == 1

    after_finish = MessageStreamValidator()
    after_finish.accept(_start())
    after_finish.accept(_finish(run_id="run-1"))

    with pytest.raises(MessageValidationError) as captured_finish:
        after_finish.accept(_hook("hook-1", messages.HookType.before_test_run))

    diagnostic = captured_finish.value.diagnostics[0]
    assert diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
    assert diagnostic.position == 2
    assert "No messages may follow test_run_finished" in diagnostic.message


def test_run_finished_rejects_active_cases_steps_hooks_and_orphan_reference() -> None:
    validator = MessageStreamValidator()
    _install_case(validator)
    validator.accept(_step_started())

    with pytest.raises(MessageValidationError) as captured:
        validator.accept(_finish(run_id="other-run"))

    diagnostics = captured.value.diagnostics
    assert [diagnostic.code for diagnostic in diagnostics] == [
        "OUT_OF_ORDER_LIFECYCLE",
        "OUT_OF_ORDER_LIFECYCLE",
        "ORPHAN_REFERENCE",
    ]
    assert diagnostics[0].offending_ids == ("attempt-1",)
    assert "while test case attempts were active" in diagnostics[0].message
    assert diagnostics[1].offending_ids == ("attempt-1", "tstep-1")
    assert "while test steps were active" in diagnostics[1].message
    assert diagnostics[2].offending_ids == ("other-run",)
    assert diagnostics[2].instance_path == ("testRunStartedId",)
    assert "refers to unknown test_run_started 'other-run'" in diagnostics[2].message

    hook_validator = MessageStreamValidator()
    hook_validator.accept(_start())
    hook_validator.accept(_hook("hook-before", messages.HookType.before_test_run))
    hook_validator.accept(_hook_started("hrun-1", "hook-before"))

    with pytest.raises(MessageValidationError) as captured_hook:
        hook_validator.accept(_finish())

    hook_diagnostics = captured_hook.value.diagnostics
    assert any(
        diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
        and "while test run hooks were active" in diagnostic.message
        and diagnostic.offending_ids == ("hrun-1",)
        for diagnostic in hook_diagnostics
    )


def test_run_hook_started_requires_run_known_run_hook_and_known_hook_id() -> None:
    validator = MessageStreamValidator()
    validator.accept(_hook("hook-run", messages.HookType.before_test_run))
    validator.accept(_hook("hook-case", messages.HookType.before_test_case))

    with pytest.raises(MessageValidationError) as captured:
        validator.accept(_hook_started("hstart-1", "hook-case", run_id="missing-run"))

    diagnostics = captured.value.diagnostics
    assert all(diagnostic.code in {"OUT_OF_ORDER_LIFECYCLE", "ORPHAN_REFERENCE"} for diagnostic in diagnostics)
    messages_by_code = [(diagnostic.code, diagnostic.message, diagnostic.offending_ids, diagnostic.instance_path) for diagnostic in diagnostics]
    assert (
        "OUT_OF_ORDER_LIFECYCLE",
        "test_run_hook_started appeared before test_run_started",
        ("hstart-1",),
        None,
    ) in messages_by_code
    assert any(
        code == "ORPHAN_REFERENCE"
        and "refers to unknown test_run_started 'missing-run'" in message
        and offending == ("missing-run",)
        and instance_path == ("testRunStartedId",)
        for code, message, offending, instance_path in messages_by_code
    )
    assert any(
        code == "ORPHAN_REFERENCE"
        and "refers to hook 'hook-case' that is not a run hook" in message
        and offending == ("hook-case",)
        and instance_path == ("hookId",)
        for code, message, offending, instance_path in messages_by_code
    )

    with pytest.raises(MessageValidationError) as captured_unknown:
        validator.accept(_hook_started("hstart-2", "ghost", run_id="run-1"))

    assert any(
        diagnostic.code == "ORPHAN_REFERENCE"
        and "refers to unknown hook 'ghost'" in diagnostic.message
        and diagnostic.offending_ids == ("ghost",)
        and diagnostic.instance_path == ("hookId",)
        for diagnostic in captured_unknown.value.diagnostics
    )


def test_run_hook_started_rejects_duplicates_concurrent_hooks_and_case_order() -> None:
    duplicate = MessageStreamValidator()
    duplicate.accept(_start())
    duplicate.accept(_hook("hook-before", messages.HookType.before_test_run))
    duplicate.accept(_hook_started("h1", "hook-before"))

    with pytest.raises(MessageValidationError) as captured:
        duplicate.accept(_hook_started("h1", "hook-before"))

    duplicate_diagnostics = captured.value.diagnostics
    assert any(
        diagnostic.code == "DUPLICATE_LIFECYCLE_ID"
        and diagnostic.message == "Duplicate test_run_hook_started id 'h1'"
        and diagnostic.offending_ids == ("h1",)
        for diagnostic in duplicate_diagnostics
    )
    assert any(
        diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
        and "appeared while another run hook was active" in diagnostic.message
        and diagnostic.offending_ids == ("h1", "h1")
        for diagnostic in duplicate_diagnostics
    )

    before_after_case = MessageStreamValidator()
    _install_case(before_after_case)
    before_after_case.accept(_hook("hook-before", messages.HookType.before_test_run))
    with pytest.raises(MessageValidationError) as captured_before:
        before_after_case.accept(_hook_started("h2", "hook-before"))
    assert any(
        "before-test-run hook started after a test case had started" in diagnostic.message
        and diagnostic.offending_ids == ("hook-before",)
        for diagnostic in captured_before.value.diagnostics
    )

    after_during_case = MessageStreamValidator()
    _install_case(after_during_case)
    after_during_case.accept(_hook("hook-after", messages.HookType.after_test_run))
    with pytest.raises(MessageValidationError) as captured_after:
        after_during_case.accept(_hook_started("h3", "hook-after"))
    assert any(
        "after-test-run hook started while test case attempts were active" in diagnostic.message
        and diagnostic.offending_ids == ("attempt-1",)
        for diagnostic in captured_after.value.diagnostics
    )


def test_run_hook_finished_rejects_unknown_and_already_finished_start() -> None:
    validator = MessageStreamValidator()
    with pytest.raises(MessageValidationError) as captured:
        validator.accept(_hook_finished("missing-hook-start"))

    diagnostic = captured.value.diagnostics[0]
    assert diagnostic.code == "ORPHAN_REFERENCE"
    assert diagnostic.offending_ids == ("missing-hook-start",)
    assert diagnostic.instance_path == ("testRunHookStartedId",)
    assert "refers to unknown test_run_hook_started 'missing-hook-start'" in diagnostic.message

    duplicate = MessageStreamValidator()
    duplicate.accept(_start())
    duplicate.accept(_hook("hook-before", messages.HookType.before_test_run))
    duplicate.accept(_hook_started("h1", "hook-before"))
    duplicate.accept(_hook_finished("h1"))

    with pytest.raises(MessageValidationError) as captured_duplicate:
        duplicate.accept(_hook_finished("h1"))

    assert captured_duplicate.value.diagnostics[0].code == "OUT_OF_ORDER_LIFECYCLE"
    assert "test_run_hook_started 'h1' was already finished" in captured_duplicate.value.diagnostics[0].message
    assert captured_duplicate.value.diagnostics[0].offending_ids == ("h1",)


def test_case_started_requires_run_started_and_no_active_hooks() -> None:
    missing_run = MessageStreamValidator()
    missing_run.accept(_pickle())
    missing_run.accept(_test_case())

    with pytest.raises(MessageValidationError) as captured:
        missing_run.accept(_case_started())

    assert any(
        diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
        and "test_case_started appeared before test_run_started" in diagnostic.message
        and diagnostic.offending_ids == ("attempt-1",)
        for diagnostic in captured.value.diagnostics
    )

    active_before_hook = MessageStreamValidator()
    active_before_hook.accept(_start())
    active_before_hook.accept(_pickle())
    active_before_hook.accept(_test_case())
    active_before_hook.accept(_hook("hook-before", messages.HookType.before_test_run))
    active_before_hook.accept(_hook_started("h1", "hook-before"))
    with pytest.raises(MessageValidationError) as captured_hook:
        active_before_hook.accept(_case_started())
    assert any(
        "test_case_started appeared while a test run hook was active" in diagnostic.message
        and diagnostic.offending_ids == ("h1",)
        for diagnostic in captured_hook.value.diagnostics
    )

    after_hook = MessageStreamValidator()
    after_hook.accept(_start())
    after_hook.accept(_pickle())
    after_hook.accept(_test_case())
    after_hook.accept(_hook("hook-after", messages.HookType.after_test_run))
    after_hook.accept(_hook_started("h2", "hook-after"))
    with pytest.raises(MessageValidationError) as captured_after:
        after_hook.accept(_case_started())
    assert any(
        "test_case_started appeared while a test run hook was active" in diagnostic.message
        and diagnostic.offending_ids == ("h2",)
        for diagnostic in captured_after.value.diagnostics
    )
    assert any(
        "test_case_started appeared after an after-test-run hook started" in diagnostic.message
        and diagnostic.offending_ids == ("attempt-1",)
        for diagnostic in captured_after.value.diagnostics
    )


def test_case_finished_rejects_unknown_duplicate_and_active_steps() -> None:
    validator = MessageStreamValidator()
    with pytest.raises(MessageValidationError) as captured:
        validator.accept(_case_finished("ghost-attempt"))

    diagnostic = captured.value.diagnostics[0]
    assert diagnostic.code == "ORPHAN_REFERENCE"
    assert diagnostic.offending_ids == ("ghost-attempt",)
    assert diagnostic.instance_path == ("testCaseStartedId",)
    assert "refers to unknown test_case_started 'ghost-attempt'" in diagnostic.message

    duplicate = MessageStreamValidator()
    _install_case(duplicate)
    duplicate.accept(_case_finished())
    with pytest.raises(MessageValidationError) as captured_duplicate:
        duplicate.accept(_case_finished())
    assert captured_duplicate.value.diagnostics[0].code == "OUT_OF_ORDER_LIFECYCLE"
    assert "test_case_started 'attempt-1' was already finished" in captured_duplicate.value.diagnostics[0].message

    active_steps = MessageStreamValidator()
    _install_case(active_steps)
    active_steps.accept(_step_started())
    with pytest.raises(MessageValidationError) as captured_steps:
        active_steps.accept(_case_finished())
    assert any(
        "test_case_finished appeared while steps for 'attempt-1' were active" in diagnostic.message
        and diagnostic.offending_ids == ("attempt-1", "tstep-1")
        for diagnostic in captured_steps.value.diagnostics
    )


def test_step_lifecycle_rejects_finished_case_unknown_step_duplicates_and_orphans() -> None:
    finished_case = MessageStreamValidator()
    _install_case(finished_case)
    finished_case.accept(_case_finished())
    with pytest.raises(MessageValidationError) as captured_finished:
        finished_case.accept(_step_started())
    assert captured_finished.value.diagnostics[0].code == "OUT_OF_ORDER_LIFECYCLE"
    assert "test_step_started appeared after test_case_started 'attempt-1' was finished" in captured_finished.value.diagnostics[0].message

    unknown_step = MessageStreamValidator()
    _install_case(unknown_step)
    with pytest.raises(MessageValidationError) as captured_unknown:
        unknown_step.accept(_step_started(step_id="unknown-step"))
    diagnostic = captured_unknown.value.diagnostics[0]
    assert diagnostic.code == "ORPHAN_REFERENCE"
    assert diagnostic.offending_ids == ("attempt-1", "unknown-step")
    assert diagnostic.instance_path == ("testStepId",)
    assert "refers to unknown test_step 'unknown-step' for case attempt 'attempt-1'" in diagnostic.message

    duplicate_step = MessageStreamValidator()
    _install_case(duplicate_step)
    duplicate_step.accept(_step_started())
    with pytest.raises(MessageValidationError) as captured_duplicate:
        duplicate_step.accept(_step_started())
    duplicate_diagnostic = captured_duplicate.value.diagnostics[0]
    assert duplicate_diagnostic.code == "DUPLICATE_LIFECYCLE_ID"
    assert duplicate_diagnostic.offending_ids == ("attempt-1", "tstep-1")
    assert "Duplicate test_step_started" in duplicate_diagnostic.message

    already_finished = MessageStreamValidator()
    _install_case(already_finished)
    already_finished.accept(_step_started())
    finished_envelope = _step_finished()
    assert already_finished.accept(finished_envelope) == finished_envelope
    with pytest.raises(MessageValidationError) as captured_repeat:
        already_finished.accept(finished_envelope)
    repeat_diagnostic = captured_repeat.value.diagnostics[0]
    assert repeat_diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
    assert repeat_diagnostic.offending_ids == ("attempt-1", "tstep-1")
    assert "was already finished" in repeat_diagnostic.message

    unfinished = MessageStreamValidator()
    _install_case(unfinished)
    with pytest.raises(MessageValidationError) as captured_orphan:
        unfinished.accept(_step_finished())
    orphan_diagnostic = captured_orphan.value.diagnostics[0]
    assert orphan_diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
    assert "test_step_finished has no matching test_step_started for 'tstep-1'" in orphan_diagnostic.message
    assert orphan_diagnostic.offending_ids == ("attempt-1", "tstep-1")


def test_test_case_rejects_orphan_pickle_run_hook_step_and_definition_references() -> None:
    validator = MessageStreamValidator()
    envelope = messages.Envelope(
        test_case=messages.TestCase(
            id="case-1",
            pickle_id="missing-pickle",
            test_run_started_id="missing-run",
            test_steps=[
                messages.TestStep(
                    id="tstep-1",
                    hook_id="missing-hook",
                    pickle_step_id="missing-pickle-step",
                    step_definition_ids=["missing-definition"],
                )
            ],
        )
    )

    with pytest.raises(MessageValidationError) as captured:
        validator.accept(envelope)

    diagnostics = captured.value.diagnostics
    assert all(diagnostic.code == "ORPHAN_REFERENCE" for diagnostic in diagnostics)
    assert any(
        "refers to unknown pickle 'missing-pickle'" in diagnostic.message
        and diagnostic.offending_ids == ("missing-pickle",)
        and diagnostic.instance_path == ("pickleId",)
        for diagnostic in diagnostics
    )
    assert any(
        "refers to unknown test_run_started 'missing-run'" in diagnostic.message
        and diagnostic.offending_ids == ("missing-run",)
        and diagnostic.instance_path == ("testRunStartedId",)
        for diagnostic in diagnostics
    )
    assert any(
        "refers to unknown hook 'missing-hook'" in diagnostic.message
        and diagnostic.offending_ids == ("missing-hook",)
        and diagnostic.instance_path == ("testSteps", 0, "hookId")
        for diagnostic in diagnostics
    )
    assert any(
        "refers to unknown pickle step 'missing-pickle-step'" in diagnostic.message
        and diagnostic.offending_ids == ("missing-pickle-step",)
        and diagnostic.instance_path == ("testSteps", 0, "pickleStepId")
        for diagnostic in diagnostics
    )
    assert any(
        "refers to unknown step definition 'missing-definition'" in diagnostic.message
        and diagnostic.offending_ids == ("missing-definition",)
        and diagnostic.instance_path == ("testSteps", 0, "stepDefinitionIds", 0)
        for diagnostic in diagnostics
    )


def test_attachment_validates_run_hook_finished_and_step_references() -> None:
    validator = MessageStreamValidator()
    orphan = messages.Envelope(
        attachment=_attachment(
            test_run_started_id="missing-run",
            test_run_hook_started_id="missing-hook-run",
            test_step_id="missing-step",
        )
    )

    with pytest.raises(MessageValidationError) as captured:
        validator.accept(orphan)

    diagnostics = captured.value.diagnostics
    assert all(diagnostic.code == "ORPHAN_REFERENCE" for diagnostic in diagnostics)
    assert any(
        "attachment refers to unknown test_run_started 'missing-run'" in diagnostic.message
        and diagnostic.instance_path == ("testRunStartedId",)
        for diagnostic in diagnostics
    )
    assert any(
        "attachment refers to unknown test_run_hook_started 'missing-hook-run'" in diagnostic.message
        and diagnostic.instance_path == ("testRunHookStartedId",)
        for diagnostic in diagnostics
    )
    assert any(
        "attachment refers to unknown test_step 'missing-step'" in diagnostic.message
        and diagnostic.instance_path == ("testStepId",)
        for diagnostic in diagnostics
    )

    finished_hook = MessageStreamValidator()
    finished_hook.accept(_start())
    finished_hook.accept(_hook("hook-before", messages.HookType.before_test_run))
    finished_hook.accept(_hook_started("h1", "hook-before"))
    finished_hook.accept(_hook_finished("h1"))
    after_finished = messages.Envelope(
        attachment=_attachment(test_run_started_id="run-1", test_run_hook_started_id="h1")
    )
    with pytest.raises(MessageValidationError) as captured_hook:
        finished_hook.accept(after_finished)
    hook_diagnostic = captured_hook.value.diagnostics[0]
    assert hook_diagnostic.code == "OUT_OF_ORDER_LIFECYCLE"
    assert "attachment appeared after test_run_hook_started 'h1' finished" in hook_diagnostic.message
    assert hook_diagnostic.offending_ids == ("h1",)

    with_case = MessageStreamValidator()
    _install_case(with_case)
    with_case.accept(_step_started())
    valid_case_attachment = messages.Envelope(
        attachment=_attachment(
            test_case_started_id="attempt-1",
            test_step_id="tstep-1",
            test_run_started_id="run-1",
        )
    )
    assert with_case.accept(valid_case_attachment) == valid_case_attachment

    without_case_attempt = MessageStreamValidator()
    without_case_attempt.accept(_pickle())
    without_case_attempt.accept(_test_case())
    without_case_attempt.accept(_start())
    standalone_step_attachment = messages.Envelope(attachment=_attachment(test_step_id="tstep-1"))
    assert without_case_attempt.accept(standalone_step_attachment) == standalone_step_attachment
