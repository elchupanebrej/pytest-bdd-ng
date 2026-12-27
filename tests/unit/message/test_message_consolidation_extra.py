from __future__ import annotations

import json

import pytest

from pytest_cuke.model.message_consolidation import (
    LiveMessageAdapter,
    MessageFragment,
    _EnvelopeRecord,
    _canonicalize_execnet_staged_uris,
    _case_attachment_attempts,
    _json_attachment_references,
    _record_attempt_number,
    _record_scenario_rank,
    _rewrite_references,
    _run_hook_phase,
    _semantic_clone,
    consolidate_message_fragments,
    drop_worker_run_hooks,
    namespace_envelope_ids,
    worker_run_hook_ids,
)
from pytest_cuke.model.message_extension import IDE_DIAGNOSTIC_MEDIA_TYPE, IDE_STEP_BINDING_MEDIA_TYPE
from pytest_cuke.model.message_types import (
    Duration,
    Envelope,
    Hook,
    HookType,
    Location,
    Meta,
    Pickle,
    PickleStep,
    Product,
    SourceReference,
    TestCase as CucumberTestCase,
    TestCaseFinished as CucumberTestCaseFinished,
    TestCaseStarted as CucumberTestCaseStarted,
    TestRunHookFinished as CucumberTestRunHookFinished,
    TestRunHookStarted as CucumberTestRunHookStarted,
    TestStep as CucumberTestStep,
    TestStepResult as CucumberTestStepResult,
    TestStepResultStatus as CucumberTestStepResultStatus,
    Timestamp,
    message_to_dict,
)


def _record(kind: str, payload: dict[str, object], *, fragment: int = 0, sequence: int = 0) -> _EnvelopeRecord:
    parts = kind.split("_")
    key = parts[0] + "".join(part.title() for part in parts[1:])
    return _EnvelopeRecord(
        envelope={key: payload},
        payload_kind=kind,
        worker_id="gw0",
        fragment_index=fragment,
        sequence_in_fragment=sequence,
    )


def _source_record(uri: object, data: str) -> _EnvelopeRecord:
    return _EnvelopeRecord(
        envelope={"source": {"uri": uri, "data": data, "mediaType": "text/x.cucumber.gherkin+plain"}},
        payload_kind="source",
        worker_id="gw0",
        fragment_index=0,
        sequence_in_fragment=0,
    )


def _pickle_envelope(pickle_id: str, name: str) -> dict[str, object]:
    return {
        "pickle": {
            "id": pickle_id,
            "uri": "features/f.feature",
            "name": name,
            "language": "en",
            "astNodeIds": [f"scenario-{pickle_id}"],
            "steps": [
                {
                    "id": f"step-{pickle_id}",
                    "astNodeIds": [f"step-node-{pickle_id}"],
                    "text": f"Given {name}",
                }
            ],
            "tags": [],
        }
    }


def test_namespace_envelope_ids_handles_non_string_ids_lists_and_invalid_json_attachments() -> None:
    envelope = {
        "testCaseStarted": {
            "id": 7,
            "testCaseId": "case-1",
            "attemptId": "attempt-1",
            "testRunStartedId": ["run-1", 2],
        },
        "attachment": {
            "mediaType": IDE_STEP_BINDING_MEDIA_TYPE,
            "body": "{not json",
            "testCaseStartedId": "attempt-1",
        },
    }

    namespaced = namespace_envelope_ids(envelope, worker_id="gw0")

    assert namespaced["testCaseStarted"] == {
        "id": 7,
        "testCaseId": "gw0:case-1",
        "attemptId": "gw0:attempt-1",
        "testRunStartedId": ["gw0:run-1", 2],
    }
    assert namespaced["attachment"]["body"] == "{not json"
    assert namespaced["attachment"]["testCaseStartedId"] == "gw0:attempt-1"

    body = json.dumps({"workerId": "gw9", "id": "nested", "refId": "reference"})
    nested = namespace_envelope_ids(
        {"attachment": {"mediaType": IDE_DIAGNOSTIC_MEDIA_TYPE, "body": body}}, worker_id="gw0"
    )
    assert json.loads(nested["attachment"]["body"]) == {
        "workerId": "gw9",
        "id": "gw9:nested",
        "refId": "gw9:reference",
    }


def test_worker_run_hook_ids_and_drop_run_hooks_cover_malformed_and_unrelated_envelopes() -> None:
    invalid = {"source": {"uri": "a"}, "pickle": {"id": "p"}}
    non_hook = {"testRunStarted": {"id": "run"}}
    hook_other = {"hook": {"id": "other", "type": "BEFORE_FEATURE"}}
    hook_no_id = {"hook": {"id": 5, "type": "BEFORE_TEST_RUN"}}
    hook_before = {"hook": {"id": "before", "type": "BEFORE_TEST_RUN"}}
    hook_after = {"hook": {"id": "after", "type": "AFTER_TEST_RUN"}}

    assert worker_run_hook_ids((invalid, non_hook, hook_other, hook_no_id, hook_before, hook_after)) == frozenset(
        {"before", "after"}
    )

    assert drop_worker_run_hooks((non_hook, invalid)) == (non_hook, invalid)

    envelopes = (
        non_hook,
        hook_after,
        hook_before,
        hook_no_id,
        {"testRunHookStarted": {"id": "started-after", "hookId": "after"}},
        {"testRunHookFinished": {"testRunHookStartedId": "started-after"}},
        {"attachment": {"testRunHookStartedId": "started-after", "body": "drop"}},
        {"attachment": {"testRunHookStartedId": "other-start", "body": "keep"}},
        {"attachment": {"body": "keep"}},
    )

    kept = drop_worker_run_hooks(envelopes, known_hook_ids=frozenset({"before"}))

    assert kept == (
        non_hook,
        hook_no_id,
        {"attachment": {"testRunHookStartedId": "other-start", "body": "keep"}},
        {"attachment": {"body": "keep"}},
    )


def test_semantic_clone_rewrite_references_and_attachment_reference_parsing() -> None:
    payload = {
        "id": "x",
        "workerId": "gw0",
        "testCaseId": "case",
        "nested": [{"pickleId": "pickle", "value": 1}],
    }

    assert _semantic_clone(payload, strip_reference_ids=True) == {"nested": [{"value": 1}]}
    assert _semantic_clone(payload, strip_reference_ids=False) == {
        "testCaseId": "case",
        "nested": [{"pickleId": "pickle", "value": 1}],
    }

    rewritten = _rewrite_references(
        {
            "attachment": {
                "mediaType": IDE_DIAGNOSTIC_MEDIA_TYPE,
                "body": "{broken",
                "testCaseId": 5,
                "testCaseStartedId": ["a", 3],
                "workerId": "gw0",
            }
        },
        {"a": "A"},
    )
    assert rewritten == {
        "attachment": {
            "mediaType": IDE_DIAGNOSTIC_MEDIA_TYPE,
            "body": "{broken",
            "testCaseId": 5,
            "testCaseStartedId": ["A", 3],
            "workerId": "gw0",
        }
    }

    invalid = _record("attachment", {"mediaType": IDE_STEP_BINDING_MEDIA_TYPE, "body": "not json"})
    plain = _record("attachment", {"mediaType": "text/plain", "body": json.dumps({"testCaseId": "case"})})
    valid = _record(
        "attachment",
        {"mediaType": IDE_STEP_BINDING_MEDIA_TYPE, "body": json.dumps({"testCaseId": "case", "pickleId": "p"})},
    )
    assert _json_attachment_references(invalid) == (None, None)
    assert _json_attachment_references(plain) == (None, None)
    assert _json_attachment_references(valid) == ("case", "p")


def test_record_scenario_rank_and_attempt_number_resolve_reference_edges() -> None:
    pickle_attachment = _record(
        "attachment",
        {"mediaType": IDE_STEP_BINDING_MEDIA_TYPE, "body": json.dumps({"pickleId": "p1"})},
    )
    assert (
        _record_scenario_rank(
            pickle_attachment, case_ranks={}, pickle_ranks={"p1": 3}, attempt_ranks={}, hook_started_ranks={}
        )
        == 3
    )

    top_level_pickle = _record("attachment", {"pickleId": "p1"})
    assert (
        _record_scenario_rank(
            top_level_pickle, case_ranks={}, pickle_ranks={"p1": 5}, attempt_ranks={}, hook_started_ranks={}
        )
        == 5
    )

    started_without_string_id = _record("test_case_started", {"id": 5, "testCaseId": "missing"})
    assert (
        _record_scenario_rank(
            started_without_string_id,
            case_ranks={},
            pickle_ranks={},
            attempt_ranks={"missing": 9},
            hook_started_ranks={},
        )
        is None
    )

    hook_attachment = _record("attachment", {"testRunHookStartedId": "h1"})
    assert (
        _record_scenario_rank(
            hook_attachment, case_ranks={}, pickle_ranks={}, attempt_ranks={}, hook_started_ranks={"h1": 4}
        )
        == 4
    )

    hook_record = _record("attachment", {"testRunHookStartedId": "hook-start"})
    assert (
        _record_attempt_number(
            hook_record,
            attempt_numbers={},
            hook_started_attempts={"hook-start": 2},
            attachment_attempts={},
        )
        == 2
    )


def test_case_attachment_attempts_handles_malformed_records_and_pickle_only_attachments() -> None:
    records = (
        _record("test_case_finished", {"testCaseStartedId": 5}, sequence=0),
        _record("test_case_started", {"testCaseId": 9, "attempt": 0, "id": "bad"}, sequence=1),
        _record("test_case_started", {"testCaseId": "case-1", "attempt": 0, "id": "started-1"}, sequence=2),
        _record("attachment", {"testCaseStartedId": "started-1", "body": "linked"}, sequence=3),
        _record("attachment", {"body": "{}"}, sequence=4),
        _record(
            "attachment",
            {"mediaType": IDE_STEP_BINDING_MEDIA_TYPE, "body": json.dumps({"pickleId": "pickle-1"})},
            sequence=5,
        ),
    )

    attempts = _case_attachment_attempts(records, case_ranks={"case-1": 0}, pickle_ranks={"pickle-1": 0})

    assert attempts == {(0, 5): 0}


def test_live_adapter_rejects_non_string_controller_and_worker_run_ids() -> None:
    adapter = LiveMessageAdapter()

    with pytest.raises(ValueError, match="Controller TestRunStarted has no string ID"):
        adapter.controller_envelope({"testRunStarted": {"id": 123}})
    with pytest.raises(ValueError, match="Worker 'gw0' TestRunStarted has no string ID"):
        adapter.worker_envelope({"testRunStarted": {"id": 123}}, worker_id="gw0")


def test_live_adapter_handles_hooks_without_string_identity_fields() -> None:
    adapter = LiveMessageAdapter()
    controller_envelope = {"hook": {"id": 5, "type": None}}
    assert adapter.controller_envelope(controller_envelope) == controller_envelope

    worker_envelope = {"hook": {"id": 5, "type": None, "name": "worker only"}}
    assert adapter.worker_envelope(worker_envelope, worker_id="gw0") == worker_envelope


def test_run_hook_phase_handles_before_after_unknown_and_plain_records() -> None:
    before = _record("test_run_hook_started", {"hookId": "before"})
    after = _record("test_run_hook_started", {"hookId": "after"})
    unknown = _record("test_run_hook_started", {"hookId": "missing"})
    finished = _record("test_run_hook_finished", {"testRunHookStartedId": "started"})
    attachment = _record("attachment", {"testRunHookStartedId": "unknown"})
    plain = _record("test_case_started", {})

    assert _run_hook_phase(before, {"before": "BEFORE_TEST_RUN"}, {}) == 0
    assert _run_hook_phase(after, {"after": "AFTER_TEST_RUN"}, {}) == 2
    assert _run_hook_phase(finished, {}, {"started": "BEFORE_TEST_RUN"}) == 0
    assert _run_hook_phase(unknown, {}, {}) == 1
    assert _run_hook_phase(attachment, {}, {}) == 1
    assert _run_hook_phase(plain, {}, {}) == 1


def test_consolidation_deduplicates_test_cases_routes_retries_and_handles_meta_and_hooks() -> None:
    timestamp = Timestamp(seconds=1, nanos=0)
    product = Product(name="pytest-cuke", version="2.3.1")
    meta = message_to_dict(
        Envelope(meta=Meta(protocol_version="34.2.1", implementation=product, runtime=product, os=product, cpu=product))
    )
    hook_before = message_to_dict(
        Envelope(
            hook=Hook(
                id="before",
                name="before",
                type=HookType.before_test_run,
                source_reference=SourceReference(uri="pytest-cuke:runtime", location=Location(line=1)),
            )
        )
    )
    hook_after = message_to_dict(
        Envelope(
            hook=Hook(
                id="after",
                name="after",
                type=HookType.after_test_run,
                source_reference=SourceReference(uri="pytest-cuke:runtime", location=Location(line=1)),
            )
        )
    )
    hook_started_before = {
        "testRunHookStarted": {
            "id": "hook-start-before",
            "testRunStartedId": "run",
            "hookId": "before",
            "workerId": "master",
            "testCaseStartedId": "started-1",
            "timestamp": {"seconds": 2, "nanos": 0},
        }
    }
    hook_started_after = message_to_dict(
        Envelope(
            test_run_hook_started=CucumberTestRunHookStarted(
                id="hook-start-after",
                test_run_started_id="run",
                worker_id="master",
                hook_id="after",
                timestamp=timestamp,
            )
        )
    )
    hook_finished_before = message_to_dict(
        Envelope(
            test_run_hook_finished=CucumberTestRunHookFinished(
                test_run_hook_started_id="hook-start-before",
                timestamp=timestamp,
                result=CucumberTestStepResult(
                    duration=Duration(seconds=0, nanos=0),
                    status=CucumberTestStepResultStatus.passed,
                ),
            )
        )
    )
    pickle_envelope = message_to_dict(
        Envelope(
            pickle=Pickle(
                ast_node_ids=["scenario-1"],
                id="pickle-1",
                language="en",
                name="scenario",
                steps=[PickleStep(ast_node_ids=["step-1"], id="pickle-step-1", text="Given x")],
                tags=[],
                uri="features/f.feature",
            )
        )
    )
    test_case = CucumberTestCase(
        id="case-1",
        pickle_id="pickle-1",
        test_steps=[CucumberTestStep(id="test-step-1", pickle_step_id="pickle-step-1", step_definition_ids=[])],
    )
    test_case_envelope = message_to_dict(Envelope(test_case=test_case))
    test_case_started = message_to_dict(
        Envelope(
            test_case_started=CucumberTestCaseStarted(
                attempt=2,
                id="started-1",
                test_case_id="case-1",
                timestamp=timestamp,
                worker_id="master",
            )
        )
    )
    test_case_finished = message_to_dict(
        Envelope(
            test_case_finished=CucumberTestCaseFinished(
                test_case_started_id="started-1",
                timestamp=timestamp,
                will_be_retried=False,
            )
        )
    )

    consolidated = consolidate_message_fragments(
        (
            MessageFragment(
                worker_id="gw0",
                role="worker",
                envelopes=(
                    test_case_envelope,
                    test_case_envelope,
                    hook_started_after,
                    hook_finished_before,
                    test_case_finished,
                    hook_after,
                    pickle_envelope,
                    test_case_started,
                    hook_started_before,
                    hook_before,
                    meta,
                ),
            ),
        )
    )

    assert consolidated.diagnostics == ()
    assert next(iter(consolidated.envelope_dicts[0])) == "meta"
    cases = [envelope["testCase"] for envelope in consolidated.envelope_dicts if "testCase" in envelope]
    assert len(cases) == 1
    assert cases[0]["id"] == "gw0:case-1"
    starts = [envelope["testCaseStarted"] for envelope in consolidated.envelope_dicts if "testCaseStarted" in envelope]
    assert starts[0]["testCaseId"] == "gw0:case-1"
    assert starts[0]["attempt"] == 2

    kinds = [next(iter(envelope)) for envelope in consolidated.envelope_dicts]
    before_started = kinds.index("testRunHookStarted")
    after_started = len(kinds) - 1 - kinds[::-1].index("testRunHookStarted")
    case_started_index = kinds.index("testCaseStarted")
    assert before_started < case_started_index < after_started


def test_consolidation_deduplicates_same_fragment_test_cases_and_rewrites_shared_ids() -> None:
    case = CucumberTestCase(
        id="case-1",
        pickle_id="pickle-1",
        test_steps=[CucumberTestStep(id="step-1", pickle_step_id="pstep-1", step_definition_ids=[])],
    )
    case_envelope = message_to_dict(Envelope(test_case=case))
    started_envelope = message_to_dict(
        Envelope(
            test_case_started=CucumberTestCaseStarted(
                attempt=0,
                id="attempt-1",
                test_case_id="case-1",
                timestamp=Timestamp(seconds=0, nanos=0),
                worker_id="gw0",
            )
        )
    )

    consolidated = consolidate_message_fragments(
        (
            MessageFragment(
                worker_id="gw0",
                role="worker",
                envelopes=(case_envelope, case_envelope, started_envelope),
            ),
        )
    )

    cases = [envelope["testCase"] for envelope in consolidated.envelope_dicts if "testCase" in envelope]
    assert len(cases) == 1
    assert cases[0]["id"] == "gw0:case-1"
    started = next(envelope["testCaseStarted"] for envelope in consolidated.envelope_dicts if "testCaseStarted" in envelope)
    assert started["testCaseId"] == "gw0:case-1"


def test_consolidation_assigns_fallback_rank_to_unmatched_worker_pickles() -> None:
    controller = MessageFragment(
        worker_id="master",
        role="controller",
        envelopes=(_pickle_envelope("pickle-a", "A"), _pickle_envelope("pickle-b", "B")),
    )
    worker = MessageFragment(
        worker_id="gw0",
        role="worker",
        envelopes=(_pickle_envelope("pickle-c", "C"),),
    )

    consolidated = consolidate_message_fragments((worker, controller))

    pickles = [envelope["pickle"] for envelope in consolidated.envelope_dicts if "pickle" in envelope]
    assert [pickle["name"] for pickle in pickles] == ["A", "B", "C"]
    assert consolidated.diagnostics == ()


def test_canonicalize_execnet_staged_uris_skips_non_string_ambiguous_and_mixed_sources() -> None:
    non_string = _source_record(None, "data")
    _canonicalize_execnet_staged_uris([non_string])
    assert non_string.envelope["source"]["uri"] is None

    local = _source_record("file:///C:/tmp/features/shared.feature", "data")
    staged = _source_record(
        "file:///C:/Temp/pytest-cuke-execnet-remote-1-x/pyexecnetcache/features/shared.feature", "data"
    )
    _canonicalize_execnet_staged_uris([local, staged])
    assert staged.envelope["source"]["uri"] == local.envelope["source"]["uri"]

    first = _source_record("file:///C:/tmp/a/features/shared.feature", "data")
    second = _source_record("file:///C:/tmp/b/features/shared.feature", "data")
    ambiguous_target = _source_record(
        "file:///C:/Temp/pytest-cuke-execnet-remote-1-x/pyexecnetcache/features/shared.feature", "data"
    )
    _canonicalize_execnet_staged_uris([first, second, ambiguous_target])
    assert ambiguous_target.envelope["source"]["uri"].endswith("/pyexecnetcache/features/shared.feature")

    mixed_local_first = _source_record("file:///C:/tmp/a/features/shared.feature", "first")
    mixed_local_second = _source_record("file:///C:/tmp/b/features/shared.feature", "second")
    mixed_staged_first = _source_record(
        "file:///C:/Temp/pytest-cuke-execnet-remote-1-x/pyexecnetcache/features/shared.feature", "first"
    )
    mixed_staged_second = _source_record(
        "file:///C:/Temp/pytest-cuke-execnet-remote-1-x/pyexecnetcache/features/shared.feature", "second"
    )
    _canonicalize_execnet_staged_uris(
        [mixed_local_first, mixed_local_second, mixed_staged_first, mixed_staged_second]
    )
    assert mixed_staged_first.envelope["source"]["uri"].endswith("/pyexecnetcache/features/shared.feature")
    assert mixed_staged_second.envelope["source"]["uri"].endswith("/pyexecnetcache/features/shared.feature")

    shared_local = _source_record("file:///C:/tmp/a/features/shared.feature", "first")
    shared_staged = _source_record(
        "file:///C:/Temp/pytest-cuke-execnet-remote-1-x/pyexecnetcache/features/shared.feature", "first"
    )
    conflicting_staged = _source_record(
        "file:///C:/Temp/pytest-cuke-execnet-remote-1-x/pyexecnetcache/features/shared.feature", "second"
    )
    _canonicalize_execnet_staged_uris([shared_local, shared_staged, conflicting_staged])
    assert shared_staged.envelope["source"]["uri"].endswith("/pyexecnetcache/features/shared.feature")
