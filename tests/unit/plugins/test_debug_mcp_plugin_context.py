from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pydantic")

from pytest_cuke.debug_mcp.options import DebugMcpOptions
from pytest_cuke.debug_mcp.plugin import (
    DebugMcpPlugin,
    _active_step,
    _artifact_root,
    _bdd_context,
    _cache_discovery_path,
    _fixture_snapshot,
    _inspect_value,
    _outline_context,
    _worker_id_for_node,
)
from pytest_cuke.debug_mcp.xdist import XdistDiscoveryError
from pytest_cuke.model import Feature, Scenario, Step, Tag
from pytest_cuke.model.examples import Examples, ExternalExampleRowSource
from pytest_cuke.model.scenario_run import ScenarioRun, StepRun
from pytest_cuke.model.session_run import RunContext
from pytest_cuke.model.table import TableCell, TableRow

pytestmark = pytest.mark.unit


def test_bdd_context_returns_full_context_from_callspec_and_none_for_non_bdd() -> None:
    plain_config = SimpleNamespace()
    plain_item = SimpleNamespace(
        nodeid="tests/test_plain.py::test_failure",
        config=plain_config,
        callspec=SimpleNamespace(params={}),
    )
    assert _bdd_context(plain_item) is None

    feature = Feature(
        name="Debug feature",
        filename="features/debug.feature",
        tags=(Tag("@feature"), Tag("@debug")),
    )
    scenario = Scenario(
        name="Scenario: inspect failure",
        tags=(Tag("@scenario"), Tag("@debug")),
    )
    item = SimpleNamespace(
        nodeid="features/debug.feature::Scenario: inspect failure",
        config=SimpleNamespace(),
        callspec=SimpleNamespace(params={"feature": feature, "scenario": scenario}),
    )

    context = _bdd_context(item)

    assert context == {
        "feature_path": "features/debug.feature",
        "feature_name": "Debug feature",
        "scenario_name": "Scenario: inspect failure",
        "step_keyword": None,
        "step_text": None,
        "tags": ["debug", "feature", "scenario"],
        "outline_row": None,
        "breadcrumb": {
            "nodeid": "features/debug.feature::Scenario: inspect failure",
            "feature_path": "features/debug.feature",
            "feature_name": "Debug feature",
            "scenario_name": "Scenario: inspect failure",
            "step": {"keyword": None, "text": None},
            "outline_row": None,
            "outline_identity": None,
        },
    }


def test_bdd_context_prefers_scenario_run_scenario_and_active_step() -> None:
    step = Step(name="I inspect the failure", keyword="When ")
    row = TableRow(
        cells=(TableCell(value="alice"),),
        line=30,
        id="row-1",
    )
    original = Scenario(
        name="Scenario Outline: inspect <name>",
        id="orig-id",
        examples=(
            Examples(
                header=TableRow(cells=(TableCell(value="name"),)),
                rows=(row,),
            ),
        ),
    )
    expanded = Scenario(
        name="Scenario Outline: inspect <name>[row-1]",
        source_ast_node_ids=("orig-id", "row-1"),
    )
    feature = Feature(
        name="Outline feature",
        uri="file:features/outline.feature",
        tags=(Tag("@feature"),),
        scenarios=(original,),
    )
    config = SimpleNamespace()
    run_context = RunContext.from_config(config)
    nodeid = "features/outline.feature::Scenario Outline: inspect <name>[row-1]"
    scenario_run = ScenarioRun(
        feature=feature,
        scenario=expanded,
        nodeid=nodeid,
        current_step_run=StepRun(step=step, status="running"),
    )
    run_context.scenario_runs_by_nodeid[nodeid] = scenario_run
    item = SimpleNamespace(
        nodeid=nodeid,
        config=config,
        callspec=SimpleNamespace(params={"feature": "not-a-feature", "scenario": None}),
    )

    context = _bdd_context(item)

    assert context is not None
    assert context["feature_path"] == "file:features/outline.feature"
    assert context["feature_name"] == "Outline feature"
    assert context["scenario_name"] == "Scenario Outline: inspect <name>[row-1]"
    assert context["step_keyword"] == "When"
    assert context["step_text"] == "I inspect the failure"
    assert context["tags"] == ["feature"]
    assert context["outline_row"] == {"name": "alice"}
    assert context["breadcrumb"]["step"] == {"keyword": "When", "text": "I inspect the failure"}
    assert context["breadcrumb"]["outline_identity"] == {
        "section_index": 1,
        "row_index": 1,
        "source_line": 30,
        "row_id": "row-1",
    }


def test_bdd_context_uses_callspec_fallbacks_when_scenario_run_lacks_models() -> None:
    step = Step(name="first step", keyword="Given")
    feature = Feature(name="Fallback feature", tags=())
    scenario = Scenario(name="Fallback scenario", steps=(step,))
    config = SimpleNamespace()
    run_context = RunContext.from_config(config)
    nodeid = "tests/test_feature.py::test_bdd"
    run_context.scenario_runs_by_nodeid[nodeid] = ScenarioRun(nodeid=nodeid)
    item = SimpleNamespace(
        nodeid=nodeid,
        config=config,
        callspec=SimpleNamespace(params={"feature": feature, "scenario": scenario}),
    )

    context = _bdd_context(item)

    assert context is not None
    assert context["feature_name"] == "Fallback feature"
    assert context["scenario_name"] == "Fallback scenario"
    assert context["feature_path"] is None
    assert context["step_keyword"] is None


def test_active_step_selects_current_then_failed_then_last_step() -> None:
    first = Step(name="first", keyword="Given")
    second = Step(name="second", keyword="Then")

    assert _active_step(None) is None
    assert _active_step(ScenarioRun()) is None
    assert _active_step(ScenarioRun(current_step_run=StepRun(step=first, status="running"))) is first

    failed = ScenarioRun(
        steps=[
            StepRun(step=first, status="failed"),
            StepRun(step=None, status="passed"),
            StepRun(step=second, status="passed"),
        ],
        current_step_run=StepRun(step=None, status="running"),
    )
    assert _active_step(failed) is first

    passed_only = ScenarioRun(
        steps=[
            StepRun(step=first, status="passed"),
            StepRun(step=second, status="passed"),
        ]
    )
    assert _active_step(passed_only) is second


def test_outline_context_uses_external_source_identity_and_skips_other_originals() -> None:
    source = ExternalExampleRowSource(
        path="examples/rows.csv",
        marker_line=4,
        section_index=1,
        row_index=2,
        source_line=42,
        row_id="row-2",
    )
    row = TableRow(cells=(TableCell(value="alice"),), line=42, id="row-2")
    other_original = Scenario(
        name="Other scenario",
        id="other-id",
        examples=(
            Examples(
                header=TableRow(cells=(TableCell(value="name"),)),
                rows=(TableRow(cells=(TableCell(value="ignored"),), id="row-2"),),
            ),
        ),
    )
    original = Scenario(
        name="Original scenario",
        id="orig-id",
        examples=(
            Examples(
                header=TableRow(cells=(TableCell(value="name"),)),
                rows=(row,),
            ),
        ),
    )
    expanded = Scenario(
        name="Expanded scenario",
        source_ast_node_ids=("orig-id", "row-2"),
        external_example_source=source,
    )
    feature = Feature(name="Feature", scenarios=(other_original, original))

    values, identity = _outline_context(feature, expanded)

    assert values == {"name": "alice"}
    assert identity == {
        "path": "examples/rows.csv",
        "section_index": 1,
        "row_index": 2,
        "source_line": 42,
        "row_id": "row-2",
    }


def test_outline_context_skips_headerless_examples_and_non_matching_rows() -> None:
    mismatch = TableRow(cells=(TableCell(value="wrong"),), line=20, id="other-row")
    match = TableRow(cells=(TableCell(value="bob"),), line=30, id="row-3")
    original = Scenario(
        name="Original",
        id="orig-id",
        examples=(
            Examples(header=None, rows=(TableRow(cells=(TableCell(value="ignored"),), id="row-3"),)),
            Examples(
                header=TableRow(cells=(TableCell(value="name"),)),
                rows=(mismatch, match),
            ),
        ),
    )
    expanded = Scenario(name="Expanded", source_ast_node_ids=("orig-id", "row-3"))
    feature = Feature(name="Feature", scenarios=(original,))

    values, identity = _outline_context(feature, expanded)

    assert values == {"name": "bob"}
    assert identity == {
        "section_index": 2,
        "row_index": 2,
        "source_line": 30,
        "row_id": "row-3",
    }


def test_outline_context_returns_none_without_match_and_matches_source_row_index() -> None:
    original = Scenario(
        name="Original",
        id="orig-id",
        examples=(
            Examples(
                header=TableRow(cells=(TableCell(value="name"),)),
                rows=(TableRow(cells=(TableCell(value="alice"),), line=10, id="known-row"),),
            ),
        ),
    )
    feature = Feature(name="Feature", scenarios=(original,))
    expanded = Scenario(name="Expanded", source_ast_node_ids=("orig-id", "missing-row"))

    assert _outline_context(feature, expanded) == (None, None)

    source = ExternalExampleRowSource(
        path="rows.csv",
        marker_line=1,
        section_index=1,
        row_index=2,
        source_line=55,
        row_id=None,
    )
    first = TableRow(cells=(TableCell(value="alice"),), line=50, id="first-row")
    second = TableRow(cells=(TableCell(value="bob"),), line=55, id="second-row")
    matching_original = Scenario(
        name="Original",
        id="orig-id",
        examples=(
            Examples(
                header=TableRow(cells=(TableCell(value="name"),)),
                rows=(first, second),
            ),
        ),
    )
    matching_feature = Feature(name="Feature", scenarios=(matching_original,))
    expanded_with_source = Scenario(
        name="Expanded",
        source_ast_node_ids=("orig-id", "unused-row"),
        external_example_source=source,
    )

    values, identity = _outline_context(matching_feature, expanded_with_source)
    assert values == {"name": "bob"}
    assert identity == {
        "path": "rows.csv",
        "section_index": 1,
        "row_index": 2,
        "source_line": 55,
        "row_id": None,
    }


def test_inspect_value_bounds_and_renders_containers_strings_and_objects() -> None:
    class Widget:
        def __repr__(self) -> str:
            return "W" * 600

    assert _inspect_value(None) is None
    assert _inspect_value(True) is True
    assert _inspect_value(3.5) == 3.5
    assert _inspect_value("a" * 600) == "a" * 500
    assert _inspect_value(["x"], depth=2) == "<list>"
    assert _inspect_value({"key": {"nested": ["x"]}}) == {"key": {"nested": "<list>"}}
    assert _inspect_value({"a": 1, "b": ["x"], "c": {"k": 2}}) == {"a": 1, "b": ["x"], "c": {"k": 2}}
    assert _inspect_value(tuple(range(25))) == list(range(20))
    dict_value = {str(index): index for index in range(25)}
    inspected_dict = _inspect_value(dict_value)
    assert len(inspected_dict) == 20
    assert "20" not in inspected_dict
    assert _inspect_value({1: "one"}) == {"1": "one"}
    assert _inspect_value(Widget()) == f"<Widget: {'W' * 500}>"


def test_fixture_snapshot_handles_missing_funcargs_and_caps_sorted_names() -> None:
    assert _fixture_snapshot(SimpleNamespace(funcargs=None)) == {}
    assert _fixture_snapshot(SimpleNamespace(funcargs=["not", "a", "dict"])) == {}
    funcargs = {f"fixture_{index:02d}": index for index in range(55)}
    snapshot = _fixture_snapshot(SimpleNamespace(funcargs=funcargs))
    assert len(snapshot) == 50
    assert list(snapshot) == [f"fixture_{index:02d}" for index in range(50)]
    assert snapshot["fixture_00"] == 0
    assert "fixture_54" not in snapshot


def test_cache_discovery_path_falls_back_for_invalid_or_empty_cache_settings(tmp_path: Path) -> None:
    def invalid_ini(name: str) -> str:
        raise ValueError("cache_dir is unavailable")

    config_without_ini = SimpleNamespace(
        rootpath=tmp_path,
        option=SimpleNamespace(cache_dir=None),
        getini=invalid_ini,
    )
    assert _cache_discovery_path(config_without_ini) == (
        tmp_path / ".pytest_cache" / "cuke" / "debug-mcp" / "session.json"
    )

    config_with_empty_cache = SimpleNamespace(
        rootpath=tmp_path,
        option=SimpleNamespace(cache_dir=""),
        getini=lambda name: "ignored",
    )
    assert _cache_discovery_path(config_with_empty_cache) == (
        tmp_path / ".pytest_cache" / "cuke" / "debug-mcp" / "session.json"
    )

    config_with_rootdir = SimpleNamespace(
        rootdir=tmp_path,
        option=SimpleNamespace(cache_dir="relative-cache"),
    )
    assert _cache_discovery_path(config_with_rootdir) == (
        tmp_path / "relative-cache" / "cuke" / "debug-mcp" / "session.json"
    )


def test_artifact_root_supports_absolute_roots_and_rootdir_fallback(tmp_path: Path) -> None:
    config = SimpleNamespace(rootdir=tmp_path)
    absolute = tmp_path / "artifacts"
    assert _artifact_root(config, absolute, "unused") == absolute.resolve()
    relative = Path("reports/debug-artifacts")
    assert _artifact_root(config, relative, "unused") == (tmp_path / relative).resolve()


def test_worker_id_for_node_resolves_workerinput_gateway_and_rejects_unknown_nodes() -> None:
    assert _worker_id_for_node(SimpleNamespace(workerinput={"gateway": "gw-gateway"})) == "gw-gateway"
    assert _worker_id_for_node(SimpleNamespace(workerinput={"gateway_id": "gw-id"})) == "gw-id"
    assert _worker_id_for_node(SimpleNamespace(gateway=SimpleNamespace(id="gw-fallback"))) == "gw-fallback"

    with pytest.raises(XdistDiscoveryError, match="has no worker or gateway identity"):
        _worker_id_for_node(SimpleNamespace(workerinput={}, gateway=SimpleNamespace(id="   ")))
    with pytest.raises(XdistDiscoveryError, match="has no worker or gateway identity"):
        _worker_id_for_node(SimpleNamespace(workerinput={"workerid": ""}, gateway=None))


def test_plugin_session_id_uses_run_context_when_available() -> None:
    config = SimpleNamespace()
    context = RunContext.from_config(config)
    context.run_id = "run-ctx-9"
    plugin = DebugMcpPlugin(config=config, options=DebugMcpOptions(enabled=True))
    assert plugin._session_id() == "run-ctx-9"
