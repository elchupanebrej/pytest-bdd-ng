from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from allure_stream_support import (
    attachment_env,
    basic_scenario,
    case_finished,
    case_started,
    examples_table,
    feature_document,
    finished_run,
    gherkin_rule,
    gherkin_scenario,
    gherkin_tag,
    hook_env,
    match_arguments,
    only_container,
    only_result,
    pickle_data_table,
    pickle_doc_string,
    pickle_env,
    pickle_step,
    pickle_tag,
    read_json,
    run_conversion,
    started_run,
    step_finished,
    step_started,
    test_case_env as case_env,
    test_step as make_test_step,
    write_stream,
)
from pytest_cuke.allure_conversion import AllureConversionError, convert_allure_messages
from pytest_cuke.const import PYTEST_OUTCOME_MEDIA_TYPE, PYTEST_STEP_OUTCOME_MEDIA_TYPE
from pytest_cuke.model.message_types import (
    AttachmentContentEncoding,
    Envelope,
    ExceptionMessage,
    GherkinDocument,
    Hook,
    HookType,
    PickleStepArgument,
    Status,
    TestStep as Step,
    message_to_dict,
)


def _history_id(test_case_id: str, parameters: list[dict[str, str]]) -> str:
    identity = json.dumps(
        {"testCaseId": test_case_id, "parameters": parameters},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.md5(identity.encode("utf-8")).hexdigest()


def _insert_before_case_finished(envelopes: list[Envelope], *items: Envelope) -> list[Envelope]:
    index = next(i for i, envelope in enumerate(envelopes) if envelope.test_case_finished is not None)
    return [*envelopes[:index], *items, *envelopes[index:]]


def _insert_after_step_started(envelopes: list[Envelope], *items: Envelope) -> list[Envelope]:
    index = next(i for i, envelope in enumerate(envelopes) if envelope.test_step_started is not None)
    return [*envelopes[: index + 1], *items, *envelopes[index + 1 :]]


def _insert_after_step_finished(envelopes: list[Envelope], *items: Envelope) -> list[Envelope]:
    index = next(i for i, envelope in enumerate(envelopes) if envelope.test_step_finished is not None)
    return [*envelopes[: index + 1], *items, *envelopes[index + 1 :]]


def _run_with_doc(tmp_path: Path, doc: GherkinDocument, **scenario_kwargs: Any) -> dict[str, Any]:
    envelopes = basic_scenario(**scenario_kwargs)
    envelopes.insert(1, Envelope(gherkin_document=doc))
    return only_result(run_conversion(tmp_path, envelopes))


def _attachment_by_name(result: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [item for item in result.get("attachments", []) if item["name"] == name]
    assert len(matches) == 1, result.get("attachments")
    return matches[0]


def _file_bytes(output_dir: Path, attachment: dict[str, Any]) -> bytes:
    return (output_dir / attachment["source"]).read_bytes()


def _scenario_outcome_attachment(attempt_id: str, outcome: str, **extra: Any) -> Envelope:
    payload = {"testCaseStartedId": attempt_id, "outcome": outcome, **extra}
    return attachment_env(json.dumps(payload), media_type=PYTEST_OUTCOME_MEDIA_TYPE)


def _step_outcome_attachment(
    attempt_id: str | None, step_id: str | None, payload: dict[str, Any]
) -> Envelope:
    body = attachment_env(
        json.dumps(payload),
        media_type=PYTEST_STEP_OUTCOME_MEDIA_TYPE,
        case_started_id=attempt_id,
        step_id=step_id,
    )
    return body


def test_gherkin_document_populates_metadata_labels_and_description(tmp_path: Path) -> None:
    scenario = gherkin_scenario(
        scenario_id="ast1",
        name="Scenario",
        description="  scenario desc  ",
        line=3,
        column=7,
        tags=[
            gherkin_tag("s-tag", "@from-gherkin"),
            gherkin_tag("s-extra", "@scenario-only"),
        ],
    )
    rule = gherkin_rule(
        rule_id="rule1",
        name="Rule",
        description="rule desc",
        tags=[gherkin_tag("r-tag", "@rule-tag"), gherkin_tag("r-extra", "@rule-extra")],
        scenarios=[scenario],
    )
    doc = feature_document(
        uri="a.feature",
        feature_name="Feature",
        feature_description=" feature desc ",
        feature_tags=[gherkin_tag("f-tag", "@feature-tag"), gherkin_tag("f-extra", "@feature-extra")],
        rules=[rule],
    )

    result = _run_with_doc(
        tmp_path,
        doc,
        pickle_tags=[
            pickle_tag("s-tag", "@pickle-renamed"),
            pickle_tag("f-tag", "@feature-pickle"),
            pickle_tag("unknown-tag", "@pickle-only"),
            pickle_tag("r-tag", "@rule-pickle"),
        ],
    )

    assert result["name"] == "Scenario"
    assert result["fullName"] == "a.feature:Scenario"
    assert result["testCaseId"] == "a.feature:3:7:Scenario"
    assert result["historyId"] == _history_id("a.feature:3:7:Scenario", [])
    assert result["description"] == "feature desc\n\nrule desc\n\nscenario desc"
    assert result["parameters"] == []
    assert result["labels"] == [
        {"name": "tag", "value": "@from-gherkin"},
        {"name": "tag", "value": "@feature-pickle"},
        {"name": "tag", "value": "@pickle-only"},
        {"name": "tag", "value": "@rule-pickle"},
        {"name": "tag", "value": "@scenario-only"},
        {"name": "tag", "value": "@feature-extra"},
        {"name": "tag", "value": "@rule-extra"},
    ]


def test_gherkin_document_matching_prefers_pickle_uri_and_skips_empty_documents(tmp_path: Path) -> None:
    wrong_scenario = gherkin_scenario(scenario_id="ast1", name="Wrong document")
    wrong_doc = feature_document(uri="other.feature", scenarios=[wrong_scenario])
    empty_doc = GherkinDocument(comments=[], feature=None, uri="empty.feature")
    unrelated = gherkin_scenario(scenario_id="other-id", name="Unrelated")
    matched = gherkin_scenario(scenario_id="ast1", name="Matched", description="matched description")
    matched_doc = feature_document(uri="a.feature", scenarios=[unrelated, matched])
    envelopes = basic_scenario()
    envelopes[1:1] = [
        Envelope(gherkin_document=empty_doc),
        Envelope(gherkin_document=wrong_doc),
        Envelope(gherkin_document=matched_doc),
    ]

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["name"] == "Matched"
    assert result["description"] == "matched description"
    assert result["testCaseId"] == "a.feature:3:None:Matched"


def test_scenario_missing_from_gherkin_documents_uses_pickle_identity_and_raw_tags(tmp_path: Path) -> None:
    doc = feature_document(uri="a.feature", scenarios=[gherkin_scenario(scenario_id="different")])

    result = _run_with_doc(
        tmp_path,
        doc,
        scenario_name="Fallback",
        pickle_ast=("missing",),
        pickle_tags=[pickle_tag("unknown", "@raw")],
    )

    assert result["name"] == "Fallback"
    assert result["fullName"] == "a.feature:Fallback"
    assert result["testCaseId"] == "a.feature:Fallback"
    assert result["historyId"] == _history_id("a.feature:Fallback", [])
    assert result["labels"] == [{"name": "tag", "value": "@raw"}]
    assert "description" not in result


def test_outline_row_parameters_replace_placeholders_and_feed_history_id(tmp_path: Path) -> None:
    examples = examples_table(
        header=["name", "place"],
        rows=[("other-row", 6, ["Bob", "Rome"]), ("row1", 7, ["Alice", "Paris"])],
    )
    scenario = gherkin_scenario(
        scenario_id="ast1",
        name="Scenario <name> at <place> <unknown>",
        line=3,
        column=7,
        examples=[
            examples_table(
                examples_id="ex0",
                header=["name", "place"],
                rows=[("other-row", 6, ["Bob", "Rome"])],
            ),
            examples,
        ],
    )
    doc = feature_document(uri="a.feature", rules=[gherkin_rule(scenarios=[scenario])])

    result = _run_with_doc(
        tmp_path,
        doc,
        scenario_name="Scenario <name> at <place> <unknown>",
        pickle_ast=("ast1", "row1"),
    )

    assert result["name"] == "Scenario Alice at Paris <unknown>"
    assert result["parameters"] == [
        {"name": "name", "value": "Alice"},
        {"name": "place", "value": "Paris"},
    ]
    assert result["fullName"] == "a.feature:Scenario <name> at <place> <unknown>"
    assert result["testCaseId"] == "a.feature:3:7:Scenario <name> at <place> <unknown>"
    assert result["historyId"] == _history_id(
        "a.feature:3:7:Scenario <name> at <place> <unknown>",
        [{"name": "name", "value": "Alice"}, {"name": "place", "value": "Paris"}],
    )


def test_outline_row_mismatched_header_cells_is_rejected(tmp_path: Path) -> None:
    examples = examples_table(header=["name", "place"], rows=[("row1", 6, ["Alice"])])
    scenario = gherkin_scenario(scenario_id="ast1", name="Scenario <name>", examples=[examples])
    doc = feature_document(uri="a.feature", scenarios=[scenario])
    envelopes = basic_scenario(pickle_ast=("ast1", "row1"))
    envelopes.insert(1, Envelope(gherkin_document=doc))

    with pytest.raises(AllureConversionError, match="does not match its Examples header"):
        run_conversion(tmp_path, envelopes)


@pytest.mark.parametrize("header_missing", [False, True])
def test_outline_row_that_cannot_be_matched_is_rejected(tmp_path: Path, header_missing: bool) -> None:
    examples = examples_table(header=["name"], rows=[("row1", 6, ["Alice"])])
    if header_missing:
        examples = replace(examples, table_header=None)
    scenario = gherkin_scenario(
        scenario_id="ast1",
        name="Scenario <name>",
        examples=[examples] if header_missing else [replace(examples, table_body=[])],
    )
    doc = feature_document(uri="a.feature", scenarios=[scenario])
    envelopes = basic_scenario(pickle_ast=("ast1", "row1"))
    envelopes.insert(1, Envelope(gherkin_document=doc))

    with pytest.raises(AllureConversionError, match="could not match outline row 'row1'"):
        run_conversion(tmp_path, envelopes)


@pytest.mark.parametrize(
    ("uri", "expected_identity"),
    [
        ("dir\\sub\\a.feature", "dir/sub/a.feature:Scenario"),
        ("./a.feature", "a.feature:Scenario"),
        (".", "Scenario"),
    ],
)
def test_source_uri_is_normalized_into_scenario_identity(
    tmp_path: Path, uri: str, expected_identity: str
) -> None:
    result = only_result(run_conversion(tmp_path, basic_scenario(uri=uri)))

    assert result["fullName"] == expected_identity
    assert result["testCaseId"] == expected_identity


@pytest.mark.parametrize(
    ("media_type", "description"),
    [
        ("text/markdown", "text/markdown\n\nline one\nline two"),
        (None, "\n\nline one\nline two"),
    ],
)
def test_doc_string_step_argument_presentation(
    tmp_path: Path, media_type: str | None, description: str
) -> None:
    envelopes = basic_scenario(
        step_arguments=pickle_doc_string("line one\nline two", media_type=media_type),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    step = result["steps"][0]
    assert step["description"] == description
    assert step["descriptionHtml"] == description
    assert step["parameters"] == [{"name": "docString", "value": "line one\nline two"}]


def test_data_table_step_argument_presentation(tmp_path: Path) -> None:
    envelopes = basic_scenario(step_arguments=pickle_data_table([["a", "b"], ["1", "2"]]))

    result = only_result(run_conversion(tmp_path, envelopes))

    step = result["steps"][0]
    assert step["description"] == "| a | b |\n| 1 | 2 |"
    assert step["descriptionHtml"] == "| a | b |\n| 1 | 2 |"
    assert step["parameters"] == [{"name": "dataTable", "value": "| a | b |\n| 1 | 2 |"}]


def test_empty_step_argument_is_ignored_and_match_arguments_are_presented(tmp_path: Path) -> None:
    envelopes = basic_scenario(
        step_arguments=PickleStepArgument(),
        step_matches=[
            match_arguments(("Alice", "name"), (None, "ignored"), ("42", None)),
        ],
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    step = result["steps"][0]
    assert "description" not in step
    assert step["parameters"] == [
        {"name": "name", "value": "Alice"},
        {"name": "argument3", "value": "42"},
    ]


def test_scenario_hook_steps_become_before_and_after_fixtures(tmp_path: Path) -> None:
    envelopes: list[Envelope] = [
        started_run(seconds=1),
        pickle_env(steps=[pickle_step("ps1", "step")]),
        Envelope(
            test_case=case_env(
                steps=[
                    Step(id="hs1", hook_id="h-before"),
                    Step(id="ts1", pickle_step_id="ps1"),
                    Step(id="hs2", hook_id="h-after"),
                ]
            ).test_case
        ),
        Envelope(
            hook=Hook(
                id="h-before",
                source_reference=hook_env().hook.source_reference,
                name=None,
                type=HookType.before_test_case,
            )
        ),
        Envelope(
            hook=Hook(
                id="h-after",
                source_reference=hook_env().hook.source_reference,
                name="After cleanup",
                type=HookType.after_test_case,
            )
        ),
        case_started(attempt_id="tcs1", seconds=2),
        step_started(attempt_id="tcs1", step_id="hs1", seconds=3),
        step_finished(
            attempt_id="tcs1",
            step_id="hs1",
            seconds=4,
            message="before hook detail",
        ),
        step_started(attempt_id="tcs1", step_id="ts1", seconds=5),
        step_finished(attempt_id="tcs1", step_id="ts1", seconds=6),
        step_started(attempt_id="tcs1", step_id="hs2", seconds=7),
        step_finished(
            attempt_id="tcs1",
            step_id="hs2",
            seconds=8,
            status=Status.failed,
            message="cleanup failed",
        ),
        case_finished(attempt_id="tcs1", seconds=9),
        finished_run(seconds=10),
    ]

    output = run_conversion(tmp_path, envelopes)
    result = only_result(output)
    scenario_container = only_container(output)

    assert result["status"] == "failed"
    assert result["steps"] == [
        {
            "name": "step",
            "status": "passed",
            "stage": "finished",
            "start": 5000,
            "stop": 6000,
        }
    ]
    assert result["statusDetails"] == {"message": "cleanup failed"}
    assert scenario_container["befores"] == [
        {
            "uuid": scenario_container["befores"][0]["uuid"],
            "name": "Before",
            "status": "passed",
            "stage": "finished",
            "start": 3000,
            "stop": 4000,
            "statusDetails": {"message": "before hook detail"},
        }
    ]
    assert scenario_container["afters"][0]["name"] == "After cleanup"
    assert scenario_container["afters"][0]["status"] == "failed"
    assert scenario_container["afters"][0]["statusDetails"] == {"message": "cleanup failed"}


def test_scenario_hook_with_unsupported_name_is_rejected(tmp_path: Path) -> None:
    envelopes: list[Envelope] = [
        started_run(seconds=1),
        pickle_env(steps=[]),
        case_env(steps=[Step(id="hs1", hook_id="h1")]),
        Envelope(
            hook=Hook(
                id="h1",
                source_reference=hook_env().hook.source_reference,
                name="Setup",
                type=HookType.before_test_case,
            )
        ),
        case_started(attempt_id="tcs1", seconds=2),
        step_started(attempt_id="tcs1", step_id="hs1", seconds=3),
        step_finished(
            attempt_id="tcs1",
            step_id="hs1",
            seconds=4,
            message="before hook detail",
        ),
        case_finished(attempt_id="tcs1", seconds=5),
        finished_run(seconds=6),
    ]

    with pytest.raises(AllureConversionError, match="unsupported name 'Setup'"):
        run_conversion(tmp_path, envelopes)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (Status.passed, "passed"),
        (Status.failed, "failed"),
        (Status.skipped, "skipped"),
        (Status.pending, "broken"),
        (Status.undefined, "broken"),
        (Status.ambiguous, "broken"),
        (Status.unknown, "unknown"),
    ],
)
def test_step_status_ids_map_to_allure_statuses(tmp_path: Path, status: Status, expected: str) -> None:
    result = only_result(run_conversion(tmp_path, basic_scenario(status=status)))

    assert result["status"] == expected
    assert result["steps"][0]["status"] == expected


def test_failure_details_merge_exception_and_result_message_with_stack_trace(tmp_path: Path) -> None:
    envelopes = basic_scenario(
        status=Status.failed,
        result_message="result message",
        result_exception=ExceptionMessage(
            type="AssertionError", message="exception message", stack_trace="line1\nline2"
        ),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    expected = {"message": "exception message\n\nresult message", "trace": "line1\nline2"}
    assert result["steps"][0]["statusDetails"] == expected
    assert result["statusDetails"] == expected


def test_failure_details_deduplicate_same_exception_and_result_message(tmp_path: Path) -> None:
    envelopes = basic_scenario(
        status=Status.failed,
        result_message="same message",
        result_exception=ExceptionMessage(type="AssertionError", message="same message"),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["statusDetails"] == {"message": "same message"}
    assert result["steps"][0]["statusDetails"] == {"message": "same message"}


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, None),
        ({"result_message": "only result"}, {"message": "only result"}),
        ({"result_exception": ExceptionMessage(type="OnlyError")}, None),
        (
            {"result_exception": ExceptionMessage(type="TraceError", stack_trace="trace only")},
            {"trace": "trace only"},
        ),
        (
            {"result_exception": ExceptionMessage(type="OnlyError", message="exception only")},
            {"message": "exception only"},
        ),
        (
            {
                "result_exception": ExceptionMessage(type="OnlyError", message="same"),
                "result_message": "same",
            },
            {"message": "same"},
        ),
        (
            {
                "result_exception": ExceptionMessage(type="OnlyError"),
                "result_message": "result text",
            },
            {"message": "result text"},
        ),
    ],
)
def test_failure_detail_variants(
    tmp_path: Path, kwargs: dict[str, Any], expected: dict[str, str] | None
) -> None:
    envelopes = basic_scenario(status=Status.failed, **kwargs)

    result = only_result(run_conversion(tmp_path, envelopes))

    step = result["steps"][0]
    if expected is None:
        assert "statusDetails" not in step
        assert "statusDetails" not in result
    else:
        assert step["statusDetails"] == expected
        assert result["statusDetails"] == expected


def test_result_status_details_prefer_failed_over_unknown(tmp_path: Path) -> None:
    envelopes: list[Envelope] = [
        started_run(),
        pickle_env(steps=[pickle_step("ps1", "first"), pickle_step("ps2", "second")]),
        case_env(
            steps=[
                make_test_step("ts1", pickle_step_id="ps1"),
                make_test_step("ts2", pickle_step_id="ps2"),
            ]
        ),
        case_started(attempt_id="tcs1", seconds=2),
        step_started(attempt_id="tcs1", step_id="ts1", seconds=3),
        step_finished(
            attempt_id="tcs1",
            step_id="ts1",
            seconds=4,
            status=Status.unknown,
            message="unknown failure",
        ),
        step_started(attempt_id="tcs1", step_id="ts2", seconds=5),
        step_finished(
            attempt_id="tcs1",
            step_id="ts2",
            seconds=6,
            status=Status.failed,
            message="failed failure",
        ),
        case_finished(attempt_id="tcs1", seconds=7),
        finished_run(seconds=8),
    ]

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["status"] == "failed"
    assert result["statusDetails"] == {"message": "failed failure"}


def test_scenario_and_step_attachments_materialize_identity_and_base64(tmp_path: Path) -> None:
    binary = b"\x00binary\xffdata"
    envelopes = basic_scenario()
    envelopes = _insert_after_step_started(
        envelopes,
        attachment_env(
            "scenario note",
            file_name="note.txt",
            case_started_id="tcs1",
        ),
        attachment_env(
            base64.b64encode(binary).decode("ascii"),
            media_type="application/octet-stream",
            file_name="blob.bin",
            encoding=AttachmentContentEncoding.base64,
            case_started_id="tcs1",
            step_id="ts1",
        ),
        attachment_env("unnamed scenario body", case_started_id="tcs1"),
    )

    output = run_conversion(tmp_path, envelopes)
    result = only_result(output)
    step_attachment = result["steps"][0]["attachments"][0]
    scenario_attachments = result["attachments"]

    assert scenario_attachments[0]["name"] == "note.txt"
    assert scenario_attachments[1]["name"].startswith("attachment-")
    assert step_attachment["name"] == "blob.bin"
    assert scenario_attachments[0]["type"] == "text/plain"
    assert step_attachment["type"] == "application/octet-stream"
    assert _file_bytes(output, scenario_attachments[0]) == b"scenario note"
    assert _file_bytes(output, scenario_attachments[1]) == b"unnamed scenario body"
    assert _file_bytes(output, step_attachment) == binary


@pytest.mark.parametrize(
    "file_name",
    ["", ".", "..", "a/b.txt", "a\\b.txt", "a/../b.txt", "/absolute.txt", "C:\\tmp\\x.txt", "bad\x00name"],
)
def test_unsafe_attachment_file_names_are_rejected(tmp_path: Path, file_name: str) -> None:
    envelopes = basic_scenario()
    envelopes = _insert_after_step_started(
        envelopes,
        attachment_env("body", file_name=file_name, case_started_id="tcs1", step_id="ts1"),
    )
    output = tmp_path / "out"

    with pytest.raises(AllureConversionError, match="unsafe attachment file name"):
        convert_allure_messages(write_stream(tmp_path / "messages.ndjson", envelopes), output)

    assert not output.exists()


def test_malformed_base64_attachment_is_rejected(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes = _insert_after_step_started(
        envelopes,
        attachment_env(
            "not-base64!!",
            file_name="bad.bin",
            encoding=AttachmentContentEncoding.base64,
            case_started_id="tcs1",
            step_id="ts1",
        ),
    )

    with pytest.raises(AllureConversionError, match="malformed BASE64 content"):
        run_conversion(tmp_path, envelopes)


def test_unscoped_attachments_map_by_case_id_and_fall_back_to_first_result(tmp_path: Path) -> None:
    envelopes = basic_scenario()
    envelopes = _insert_before_case_finished(
        envelopes,
        attachment_env(json.dumps({"testCaseId": "tc1"}), media_type="application/json", file_name="mapped.json"),
        attachment_env("run log", file_name="run.log"),
        attachment_env("broken json", media_type="application/json", file_name="broken.json"),
        attachment_env("[]", media_type="application/json", file_name="list.json"),
        attachment_env('{"testCaseId": 5}', media_type="application/json", file_name="number.json"),
        attachment_env('{"testCaseId": ""}', media_type="application/json", file_name="empty.json"),
        attachment_env('{"testCaseId": "missing"}', media_type="application/json", file_name="unmapped.json"),
    )

    output = run_conversion(tmp_path, envelopes)
    result = only_result(output)
    names = [attachment["name"] for attachment in result["attachments"]]

    assert names == [
        "mapped.json",
        "Cucumber run-level fallback: run.log",
        "Cucumber run-level fallback: broken.json",
        "Cucumber run-level fallback: list.json",
        "Cucumber run-level fallback: number.json",
        "Cucumber run-level fallback: empty.json",
        "Cucumber unmapped testCaseId 'missing' fallback: unmapped.json",
    ]
    assert _file_bytes(output, result["attachments"][0]) == json.dumps({"testCaseId": "tc1"}).encode()
    assert _file_bytes(output, result["attachments"][1]) == b"run log"


def test_retry_results_share_mapped_unscoped_attachment(tmp_path: Path) -> None:
    envelopes: list[Envelope] = [
        started_run(seconds=1),
        pickle_env(),
        case_env(),
        case_started(attempt_id="tcs1", attempt=0, seconds=2),
        step_started(attempt_id="tcs1", seconds=3),
        step_finished(attempt_id="tcs1", seconds=4, status=Status.failed),
        case_finished(attempt_id="tcs1", seconds=5, will_be_retried=True),
        case_started(attempt_id="tcs2", attempt=1, seconds=6),
        step_started(attempt_id="tcs2", seconds=7),
        step_finished(attempt_id="tcs2", seconds=8, status=Status.passed),
        case_finished(attempt_id="tcs2", seconds=9),
        attachment_env(json.dumps({"testCaseId": "tc1"}), media_type="application/json", file_name="mapped.json"),
        finished_run(seconds=10),
    ]

    output = run_conversion(tmp_path, envelopes)
    results = [read_json(path) for path in sorted(output.glob("*-result.json"))]

    assert len(results) == 2
    for result in results:
        attachment = _attachment_by_name(result, "mapped.json")
        assert _file_bytes(output, attachment) == json.dumps({"testCaseId": "tc1"}).encode()


def test_unknown_single_payload_envelopes_become_raw_extension_attachments(tmp_path: Path) -> None:
    raw_lines = [
        '{"customExtension":   {"value": 1}}',
        '{"secondExtension": true}',
    ]
    envelopes: list[Any] = basic_scenario()
    envelopes[-1:-1] = raw_lines

    output = run_conversion(tmp_path, envelopes)
    result = only_result(output)
    attachments = result["attachments"]

    assert [item["name"] for item in attachments] == [
        "Cucumber extension 1",
        "Cucumber extension 2",
    ]
    assert [item["type"] for item in attachments] == ["application/json", "application/json"]
    assert _file_bytes(output, attachments[0]) == raw_lines[0].encode()
    assert _file_bytes(output, attachments[1]) == raw_lines[1].encode()


def test_unknown_payload_fields_next_to_known_payload_are_rejected(tmp_path: Path) -> None:
    payload = message_to_dict(started_run())
    payload["custom"] = {"value": 1}
    source = write_stream(tmp_path / "messages.ndjson", [payload])

    with pytest.raises(AllureConversionError, match="unknown top-level payload field"):
        convert_allure_messages(source, tmp_path / "out")


def test_run_diagnostics_attach_message_exception_and_raw_trace(tmp_path: Path) -> None:
    envelopes = basic_scenario(
        success=False,
        finish_message="run failed",
        finish_exception=ExceptionMessage(
            type="RunError", message="boom", stack_trace="trace\nline"
        ),
    )

    output = run_conversion(tmp_path, envelopes)
    result = only_result(output)

    assert result["status"] == "passed"
    attachment = _attachment_by_name(result, "Cucumber test run diagnostics")
    assert attachment["type"] == "application/json"
    assert json.loads(_file_bytes(output, attachment)) == {
        "success": False,
        "message": "run failed",
        "exception": {"type": "RunError", "message": "boom", "stackTrace": "trace\nline"},
    }


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"success": False}, {"success": False}),
        ({"success": True, "finish_exception": ExceptionMessage(type="Warning")}, {"success": True, "exception": {"type": "Warning"}}),
        (
            {"success": False, "finish_message": "only message"},
            {"success": False, "message": "only message"},
        ),
    ],
)
def test_run_diagnostic_variants(tmp_path: Path, kwargs: dict[str, Any], expected: dict[str, Any]) -> None:
    output = run_conversion(tmp_path, basic_scenario(**kwargs))
    result = only_result(output)

    attachment = _attachment_by_name(result, "Cucumber test run diagnostics")
    assert json.loads(_file_bytes(output, attachment)) == expected


def test_successful_run_without_diagnostics_has_no_run_attachment(tmp_path: Path) -> None:
    result = only_result(run_conversion(tmp_path, basic_scenario()))

    assert result.get("attachments", []) == []


@pytest.mark.parametrize(
    ("skip_as_failed", "expected_step_status", "expected_step_message"),
    [
        (False, "skipped", None),
        (True, "failed", "skipped (not executed): skipped reason"),
    ],
)
def test_skip_outcome_metadata_and_policy(
    tmp_path: Path,
    skip_as_failed: bool,
    expected_step_status: str,
    expected_step_message: str | None,
) -> None:
    envelopes = basic_scenario(status=Status.skipped)
    envelopes = _insert_after_step_finished(
        envelopes,
        _scenario_outcome_attachment("tcs1", "skip", reason="skipped reason"),
    )

    result = only_result(
        run_conversion(tmp_path, envelopes, kwargs={"skip_as_failed": skip_as_failed})
    )

    assert result["status"] == ("failed" if skip_as_failed else "skipped")
    assert result["statusDetails"] == {"message": "skipped reason"}
    step = result["steps"][0]
    assert step["status"] == expected_step_status
    if expected_step_message is None:
        assert "statusDetails" not in step
    else:
        assert step["statusDetails"] == {"message": expected_step_message}


@pytest.mark.parametrize(
    ("xfail_as_failed", "expected_status", "expected_message"),
    [
        (False, "skipped", "xfail: known issue\nactual failure"),
        (True, "failed", "actual failure"),
    ],
)
def test_xfail_outcome_metadata_and_policy(
    tmp_path: Path, xfail_as_failed: bool, expected_status: str, expected_message: str
) -> None:
    envelopes = basic_scenario(status=Status.failed, result_message="actual failure")
    envelopes = _insert_after_step_finished(
        envelopes,
        _scenario_outcome_attachment("tcs1", "xfail", reason="known issue"),
    )

    result = only_result(
        run_conversion(tmp_path, envelopes, kwargs={"xfail_as_failed": xfail_as_failed})
    )

    assert result["status"] == expected_status
    assert result["statusDetails"] == {"message": expected_message}
    assert result["steps"][0]["status"] == expected_status
    assert result["steps"][0]["statusDetails"] == {"message": expected_message}


def test_unexecuted_xfail_as_failed_reports_not_executed_message(tmp_path: Path) -> None:
    envelopes = basic_scenario(status=Status.skipped)
    envelopes = _insert_after_step_finished(
        envelopes,
        _scenario_outcome_attachment("tcs1", "xfail", executed=False, reason="not implemented"),
    )

    result = only_result(run_conversion(tmp_path, envelopes, kwargs={"xfail_as_failed": True}))

    assert result["status"] == "failed"
    assert result["statusDetails"] == {"message": "xfail (not executed): not implemented"}
    assert result["steps"][0]["status"] == "failed"


def test_xpass_strict_overrides_passed_scenario_status(tmp_path: Path) -> None:
    envelopes = basic_scenario(status=Status.passed)
    envelopes = _insert_after_step_finished(
        envelopes,
        _scenario_outcome_attachment("tcs1", "xpass-strict", reason="unexpected pass"),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["status"] == "failed"
    assert result["statusDetails"] == {"message": "XPASS(strict): unexpected pass"}
    assert result["steps"][0]["status"] == "passed"


def test_tolerated_step_outcome_as_failed_restores_diagnostic_result(tmp_path: Path) -> None:
    diagnostic = {
        "testCaseStartedId": "tcs1",
        "testStepId": "ts1",
        "outcome": "tolerated-failure",
        "actualResult": {
            "status": "FAILED",
            "message": "tolerated assertion",
            "exception": {
                "type": "AssertionError",
                "message": "tolerated assertion",
                "stackTrace": "tolerated trace",
            },
        },
    }
    envelopes = basic_scenario(status=Status.passed)
    envelopes = _insert_after_step_started(
        envelopes,
        _step_outcome_attachment(
            None, None, {**diagnostic, "actualResult": diagnostic["actualResult"]}
        ),
    )

    result = only_result(run_conversion(tmp_path, envelopes, kwargs={"tolerated_as_failed": True}))

    assert result["status"] == "failed"
    assert result["steps"][0]["status"] == "failed"
    assert result["steps"][0]["statusDetails"] == {
        "message": "tolerated assertion",
        "trace": "tolerated trace",
    }


@pytest.mark.parametrize(
    ("wip_as_failed", "expected_step_status", "expected_result_status"),
    [(False, "skipped", "skipped"), (True, "failed", "failed")],
)
def test_wip_skipped_step_outcome_and_policy(
    tmp_path: Path, wip_as_failed: bool, expected_step_status: str, expected_result_status: str
) -> None:
    step_payload = {
        "testCaseStartedId": "tcs1",
        "testStepId": "ts1",
        "outcome": "wip-skipped",
        "diagnosticResult": {
            "status": "FAILED",
            "message": "wip failure",
            "exception": {
                "type": "AssertionError",
                "message": "wip failure",
                "stackTrace": "wip trace",
            },
        },
    }
    envelopes = basic_scenario(status=Status.skipped)
    envelopes = _insert_after_step_started(
        envelopes,
        _step_outcome_attachment("tcs1", "ts1", step_payload),
    )
    envelopes = _insert_after_step_finished(
        envelopes,
        _scenario_outcome_attachment("tcs1", "skip", reason="wip reason"),
    )

    result = only_result(run_conversion(tmp_path, envelopes, kwargs={"wip_as_failed": wip_as_failed}))

    assert result["status"] == expected_result_status
    assert result["statusDetails"] == {"message": "wip reason"}
    assert result["steps"][0]["status"] == expected_step_status
    assert result["steps"][0]["statusDetails"] == {
        "message": "wip failure",
        "trace": "wip trace",
    }


def test_step_outcome_diagnostic_missing_details_is_ignored(tmp_path: Path) -> None:
    envelopes = basic_scenario(status=Status.passed)
    envelopes = _insert_after_step_started(
        envelopes,
        _step_outcome_attachment("tcs1", "ts1", {"testCaseStartedId": "tcs1", "testStepId": "ts1", "actualResult": {}}),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["status"] == "passed"
    assert "statusDetails" not in result["steps"][0]


def test_step_outcome_diagnostic_with_non_object_json_is_ignored(tmp_path: Path) -> None:
    envelopes = basic_scenario(status=Status.passed)
    envelopes = _insert_after_step_started(
        envelopes,
        attachment_env("[]", media_type=PYTEST_STEP_OUTCOME_MEDIA_TYPE),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["status"] == "passed"


def test_step_outcome_diagnostic_invalid_json_is_rejected(tmp_path: Path) -> None:
    envelopes = basic_scenario(status=Status.passed)
    envelopes = _insert_after_step_started(
        envelopes,
        attachment_env("not json", media_type=PYTEST_STEP_OUTCOME_MEDIA_TYPE),
    )

    with pytest.raises(AllureConversionError, match="step outcome metadata contains invalid JSON"):
        run_conversion(tmp_path, envelopes)


@pytest.mark.parametrize(
    ("actual_result", "expected_details"),
    [
        (
            {
                "status": "FAILED",
                "exception": {"message": "from exception", "stackTrace": "trace only"},
            },
            {"message": "from exception", "trace": "trace only"},
        ),
        (
            {"status": "FAILED", "message": "only message"},
            {"message": "only message"},
        ),
    ],
)
def test_step_outcome_diagnostic_message_fallback_variants(
    tmp_path: Path, actual_result: dict[str, Any], expected_details: dict[str, str]
) -> None:
    payload = {
        "testCaseStartedId": "tcs1",
        "testStepId": "ts1",
        "outcome": "tolerated-failure",
        "actualResult": actual_result,
    }
    envelopes = basic_scenario(status=Status.passed)
    envelopes = _insert_after_step_started(
        envelopes,
        _step_outcome_attachment(None, None, payload),
    )

    result = only_result(run_conversion(tmp_path, envelopes))

    assert result["status"] == "passed"
    assert result["steps"][0]["statusDetails"] == expected_details
