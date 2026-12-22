"""Builders and assertions for synthetic Cucumber Messages conversion tests."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from pytest_cuke.model.message_types import (
    Attachment,
    AttachmentContentEncoding,
    Duration,
    Envelope,
    Examples,
    ExceptionMessage,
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
    Step as GherkinStep,
    StepMatchArgument,
    StepMatchArgumentsList,
    TableCell,
    TableRow,
    Tag,
    TestCase,
    TestCaseFinished,
    TestCaseStarted,
    TestRunFinished,
    TestRunHookFinished,
    TestRunHookStarted,
    TestRunStarted,
    TestStep,
    TestStepFinished,
    TestStepResult,
    TestStepStarted,
    Timestamp,
    message_to_dict,
)


def ts(seconds: int = 1, nanos: int = 0) -> Timestamp:
    return Timestamp(seconds=seconds, nanos=nanos)


def loc(line: int = 1, column: int | None = None) -> Location:
    return Location(line=line, column=column)


def dur(seconds: int = 0, nanos: int = 1) -> Duration:
    return Duration(seconds=seconds, nanos=nanos)


def started_run(run_id: str = "run", seconds: int = 1) -> Envelope:
    return Envelope(test_run_started=TestRunStarted(timestamp=ts(seconds), id=run_id))


def finished_run(
    run_id: str = "run",
    seconds: int = 10,
    *,
    success: bool = True,
    message: str | None = None,
    exception: ExceptionMessage | None = None,
) -> Envelope:
    return Envelope(
        test_run_finished=TestRunFinished(
            success=success,
            timestamp=ts(seconds),
            message=message,
            exception=exception,
            test_run_started_id=run_id,
        )
    )


def pickle_step(
    step_id: str = "ps1",
    text: str = "step",
    *,
    ast: tuple[str, ...] = ("ast1",),
    argument: PickleStepArgument | None = None,
) -> PickleStep:
    return PickleStep(ast_node_ids=list(ast), id=step_id, text=text, argument=argument)


def pickle_env(
    *,
    pickle_id: str = "p1",
    name: str = "Scenario",
    uri: str = "a.feature",
    ast: tuple[str, ...] = ("ast1",),
    steps: list[PickleStep] | None = None,
    tags: list[PickleTag] | None = None,
    language: str = "en",
) -> Envelope:
    return Envelope(
        pickle=Pickle(
            ast_node_ids=list(ast),
            id=pickle_id,
            language=language,
            name=name,
            steps=steps if steps is not None else [pickle_step()],
            tags=tags or [],
            uri=uri,
        )
    )


def pickle_tag(ast_node_id: str = "tag-ast", name: str = "@tag") -> PickleTag:
    return PickleTag(ast_node_id=ast_node_id, name=name)


def test_step(
    step_id: str = "ts1",
    *,
    pickle_step_id: str | None = "ps1",
    hook_id: str | None = None,
    matches: list[StepMatchArgumentsList] | None = None,
) -> TestStep:
    return TestStep(
        id=step_id,
        pickle_step_id=pickle_step_id,
        hook_id=hook_id,
        step_match_arguments_lists=matches,
    )


def test_case_env(
    *,
    case_id: str = "tc1",
    pickle_id: str = "p1",
    steps: list[TestStep] | None = None,
    run_id: str | None = None,
) -> Envelope:
    return Envelope(
        test_case=TestCase(
            id=case_id,
            pickle_id=pickle_id,
            test_steps=steps if steps is not None else [test_step()],
            test_run_started_id=run_id,
        )
    )


def case_started(
    *,
    attempt_id: str = "tcs1",
    case_id: str = "tc1",
    attempt: int = 0,
    seconds: int = 2,
) -> Envelope:
    return Envelope(
        test_case_started=TestCaseStarted(
            attempt=attempt, id=attempt_id, test_case_id=case_id, timestamp=ts(seconds)
        )
    )


def case_finished(
    *,
    attempt_id: str = "tcs1",
    seconds: int = 5,
    will_be_retried: bool = False,
) -> Envelope:
    return Envelope(
        test_case_finished=TestCaseFinished(
            test_case_started_id=attempt_id, timestamp=ts(seconds), will_be_retried=will_be_retried
        )
    )


def step_started(
    *,
    attempt_id: str = "tcs1",
    step_id: str = "ts1",
    seconds: int = 3,
) -> Envelope:
    return Envelope(
        test_step_started=TestStepStarted(
            test_case_started_id=attempt_id, test_step_id=step_id, timestamp=ts(seconds)
        )
    )


def step_finished(
    *,
    attempt_id: str = "tcs1",
    step_id: str = "ts1",
    seconds: int = 4,
    status: Status = Status.passed,
    message: str | None = None,
    exception: ExceptionMessage | None = None,
    duration: Duration | None = None,
) -> Envelope:
    return Envelope(
        test_step_finished=TestStepFinished(
            test_case_started_id=attempt_id,
            test_step_id=step_id,
            timestamp=ts(seconds),
            test_step_result=TestStepResult(
                duration=duration or dur(),
                status=status,
                exception=exception,
                message=message,
            ),
        )
    )


def attachment_env(
    body: str,
    *,
    media_type: str = "text/plain",
    file_name: str | None = None,
    encoding: AttachmentContentEncoding = AttachmentContentEncoding.identity,
    case_started_id: str | None = None,
    step_id: str | None = None,
    hook_started_id: str | None = None,
    run_started_id: str | None = None,
) -> Envelope:
    return Envelope(
        attachment=Attachment(
            body=body,
            content_encoding=encoding,
            media_type=media_type,
            file_name=file_name,
            test_case_started_id=case_started_id,
            test_step_id=step_id,
            test_run_hook_started_id=hook_started_id,
            test_run_started_id=run_started_id,
        )
    )


def hook_env(
    *,
    hook_id: str = "h1",
    name: str | None = None,
    hook_type: HookType | None = None,
    tag_expression: str | None = None,
) -> Envelope:
    return Envelope(
        hook=Hook(
            id=hook_id,
            source_reference=SourceReference(uri="steps.py"),
            name=name,
            type=hook_type,
            tag_expression=tag_expression,
        )
    )


def run_hook_started(
    *,
    started_id: str = "rhs1",
    hook_id: str = "h1",
    run_id: str = "run",
    seconds: int = 2,
) -> Envelope:
    return Envelope(
        test_run_hook_started=TestRunHookStarted(
            hook_id=hook_id,
            id=started_id,
            test_run_started_id=run_id,
            timestamp=ts(seconds),
        )
    )


def run_hook_finished(
    *,
    started_id: str = "rhs1",
    seconds: int = 5,
    status: Status = Status.passed,
    message: str | None = None,
    exception: ExceptionMessage | None = None,
) -> Envelope:
    return Envelope(
        test_run_hook_finished=TestRunHookFinished(
            result=TestStepResult(duration=dur(), status=status, exception=exception, message=message),
            test_run_hook_started_id=started_id,
            timestamp=ts(seconds),
        )
    )


def basic_scenario(
    *,
    scenario_name: str = "Scenario",
    uri: str = "a.feature",
    pickle_id: str = "p1",
    test_case_id: str = "tc1",
    attempt_id: str = "tcs1",
    attempt: int = 0,
    pickle_step_id: str = "ps1",
    test_step_id: str = "ts1",
    step_text: str = "step",
    status: Status = Status.passed,
    result_message: str | None = None,
    result_exception: ExceptionMessage | None = None,
    step_arguments: PickleStepArgument | None = None,
    step_matches: list[StepMatchArgumentsList] | None = None,
    pickle_steps: list[PickleStep] | None = None,
    pickle_tags: list[PickleTag] | None = None,
    test_steps: list[TestStep] | None = None,
    pickle_ast: tuple[str, ...] = ("ast1",),
    will_be_retried: bool = False,
    success: bool = True,
    finish_message: str | None = None,
    finish_exception: ExceptionMessage | None = None,
    start_s: int = 1,
    case_start_s: int = 2,
    step_start_s: int = 3,
    step_finish_s: int = 4,
    case_finish_s: int = 5,
    finish_s: int = 6,
) -> list[Envelope]:
    return [
        started_run(seconds=start_s),
        pickle_env(
            pickle_id=pickle_id,
            name=scenario_name,
            uri=uri,
            ast=pickle_ast,
            steps=pickle_steps
            if pickle_steps is not None
            else [pickle_step(pickle_step_id, step_text, argument=step_arguments)],
            tags=pickle_tags,
        ),
        test_case_env(
            case_id=test_case_id,
            pickle_id=pickle_id,
            steps=test_steps
            if test_steps is not None
            else [test_step(test_step_id, pickle_step_id=pickle_step_id, matches=step_matches)],
        ),
        case_started(attempt_id=attempt_id, case_id=test_case_id, attempt=attempt, seconds=case_start_s),
        step_started(attempt_id=attempt_id, step_id=test_step_id, seconds=step_start_s),
        step_finished(
            attempt_id=attempt_id,
            step_id=test_step_id,
            seconds=step_finish_s,
            status=status,
            message=result_message,
            exception=result_exception,
        ),
        case_finished(
            attempt_id=attempt_id,
            seconds=case_finish_s,
            will_be_retried=will_be_retried,
        ),
        finished_run(
            seconds=finish_s,
            success=success,
            message=finish_message,
            exception=finish_exception,
        ),
    ]


def feature_document(
    *,
    uri: str = "a.feature",
    feature_name: str = "Feature",
    feature_description: str = "",
    feature_tags: list[Tag] | None = None,
    scenarios: list[Scenario] | None = None,
    rules: list[Rule] | None = None,
    comments: list[Any] | None = None,
) -> GherkinDocument:
    children = [FeatureChild(scenario=scenario) for scenario in scenarios or []]
    children.extend(FeatureChild(rule=rule) for rule in rules or [])
    return GherkinDocument(
        comments=comments or [],
        uri=uri,
        feature=Feature(
            children=children,
            description=feature_description,
            keyword="Feature",
            language="en",
            location=loc(1),
            name=feature_name,
            tags=feature_tags or [],
        ),
    )


def gherkin_scenario(
    *,
    scenario_id: str = "ast1",
    name: str = "Scenario",
    description: str = "",
    line: int = 3,
    column: int | None = None,
    tags: list[Tag] | None = None,
    steps: list[GherkinStep] | None = None,
    examples: list[Examples] | None = None,
) -> Scenario:
    return Scenario(
        description=description,
        examples=examples or [],
        id=scenario_id,
        keyword="Scenario",
        location=loc(line, column),
        name=name,
        steps=steps or [],
        tags=tags or [],
    )


def gherkin_tag(tag_id: str = "tag-ast", name: str = "@tag") -> Tag:
    return Tag(id=tag_id, location=loc(1), name=name)


def gherkin_rule(
    *,
    rule_id: str = "rule1",
    name: str = "Rule",
    description: str = "",
    line: int = 2,
    tags: list[Tag] | None = None,
    scenarios: list[Scenario] | None = None,
) -> Rule:
    return Rule(
        children=[RuleChild(scenario=scenario) for scenario in scenarios or []],
        description=description,
        id=rule_id,
        keyword="Rule",
        location=loc(line),
        name=name,
        tags=tags or [],
    )


def examples_table(
    *,
    examples_id: str = "ex1",
    header: list[str] | None = None,
    rows: list[tuple[str, str, list[str]]] | None = None,
    tags: list[Tag] | None = None,
) -> Examples:
    header_values = header if header is not None else ["name"]
    header_row = TableRow(
        id=f"{examples_id}-header",
        location=loc(5),
        cells=[TableCell(location=loc(5), value=value) for value in header_values],
    )
    body_rows = []
    for row_id, line, cells in rows or []:
        body_rows.append(
            TableRow(
                id=row_id,
                location=loc(int(line)),
                cells=[TableCell(location=loc(int(line)), value=value) for value in cells],
            )
        )
    return Examples(
        description="",
        id=examples_id,
        keyword="Examples",
        location=loc(5),
        name="Examples",
        table_body=body_rows,
        tags=tags or [],
        table_header=header_row,
    )


def pickle_doc_string(content: str, media_type: str | None = None) -> PickleStepArgument:
    return PickleStepArgument(
        doc_string=PickleDocString(content=content, media_type=media_type)
    )


def pickle_data_table(rows: list[list[str]]) -> PickleStepArgument:
    return PickleStepArgument(
        data_table=PickleTable(
            rows=[
                PickleTableRow(cells=[PickleTableCell(value=value) for value in row])
                for row in rows
            ]
        )
    )


def match_arguments(
    *entries: tuple[str | None, str | None],
) -> StepMatchArgumentsList:
    return StepMatchArgumentsList(
        step_match_arguments=[
            StepMatchArgument(
                group=Group(value=value),
                parameter_type_name=name,
            )
            for value, name in entries
        ]
    )


def wire(envelope: Envelope | dict[str, Any]) -> dict[str, Any]:
    return envelope if isinstance(envelope, dict) else message_to_dict(envelope)


def write_stream(
    path: Path,
    items: list[Envelope | dict[str, Any] | str | bytes],
    *,
    newline: str = "\n",
) -> Path:
    parts: list[bytes] = []
    for item in items:
        if isinstance(item, bytes):
            parts.append(item)
        elif isinstance(item, str):
            parts.append(item.encode("utf-8"))
        else:
            parts.append(json.dumps(wire(item)).encode("utf-8"))
    path.write_bytes(newline.encode("utf-8").join(parts) + newline.encode("utf-8"))
    return path


def run_conversion(
    tmp_path: Path,
    items: list[Envelope | dict[str, Any] | str | bytes],
    *,
    kwargs: dict[str, Any] | None = None,
    source_name: str = "messages.ndjson",
    output_name: str = "allure-results",
) -> Path:
    from pytest_cuke.allure_conversion import convert_allure_messages

    source = write_stream(tmp_path / source_name, items)
    output = tmp_path / output_name
    convert_allure_messages(source, output, **(kwargs or {}))
    return output


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def only_result(output_dir: Path) -> dict[str, Any]:
    results = sorted(output_dir.glob("*-result.json"))
    assert len(results) == 1, [path.name for path in results]
    return read_json(results[0])


def only_container(output_dir: Path) -> dict[str, Any]:
    containers = sorted(output_dir.glob("*-container.json"))
    assert len(containers) == 1, [path.name for path in containers]
    return read_json(containers[0])


def containers(output_dir: Path) -> list[dict[str, Any]]:
    return [read_json(path) for path in sorted(output_dir.glob("*-container.json"))]


def result_json_path(output_dir: Path) -> Path:
    results = sorted(output_dir.glob("*-result.json"))
    assert len(results) == 1, [path.name for path in results]
    return results[0]


def replace_result(
    envelopes: list[Envelope], index: int, **changes: Any
) -> list[Envelope]:
    return [
        replace(envelope, **changes) if position == index else envelope
        for position, envelope in enumerate(envelopes)
    ]
