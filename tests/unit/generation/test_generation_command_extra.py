from __future__ import annotations

import argparse
import ast
import hashlib
import json
import pathlib
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from pytest_cuke import generation_command as gc
from pytest_cuke.generation import StepDefinitionInspectionError
from pytest_cuke.generation_command import (
    GenerationCommandError,
    _available_name,
    _binding_matches,
    _binding_matches_feature_paths,
    _configured_features_base_dir,
    _existing_public_expressions,
    _inspect_target,
    _load_features,
    _load_target_module,
    _missing_scenarios,
    _normalized_step_type,
    _package_context,
    _path_expression,
    _pytest_context,
    _relative_feature_path,
    _render_additions,
    _report_result,
    _scenario_bindings,
    _StepInspectionPlugin,
    _unique_function_name,
    _unique_steps,
    run_generate_steps,
)
from pytest_cuke.model import Feature, Scenario, Step, StepType
from pytest_cuke.source_editor import SourceEditResult


@pytest.fixture(autouse=True)
def _disable_external_ruff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pytest_cuke.source_editor.shutil.which", lambda name: None)


def _namespace(**overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "feature": ["ignored.feature"],
        "target": None,
        "preview": False,
        "keep_on_error": False,
        "bind_scenarios": False,
        "json_output": False,
        "bind_only": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _write_feature(root: Path, name: str = "sample.feature") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Feature: Example\n  Scenario: One\n    Given a step\n", encoding="utf-8")
    return path


def _module(source: str, name: str = "target_module") -> tuple[ModuleType, ast.Module]:
    module = ModuleType(name)
    exec(compile(source, f"{name}.py", "exec"), module.__dict__)
    return module, ast.parse(source)


def _plain_module_name(target: Path) -> str:
    return f"_pytest_cuke_generation_{hashlib.sha256(str(target).encode()).hexdigest()[:16]}"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"preview": True}, "--preview requires --target"),
        ({"keep_on_error": True}, "--keep-on-error requires --target"),
        ({"bind_scenarios": True}, "--bind-scenarios requires --target"),
        ({"json_output": True}, "--json requires --target"),
        ({"bind_only": True}, "--bind-only requires --target"),
    ],
)
def test_run_generate_steps_validates_target_dependent_options(
    overrides: dict[str, object], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_generate_steps(_namespace(**overrides)) == 2

    captured = capsys.readouterr()
    if overrides.get("json_output"):
        assert json.loads(captured.out) == {"error": message, "status": "error"}
    else:
        assert captured.out == ""
    assert message in captured.err
    assert "cuke generate steps:" in captured.err


def test_run_generate_steps_reports_json_error_for_invalid_options(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_generate_steps(_namespace(preview=True, json_output=True)) == 2

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload == {"error": "--preview requires --target", "status": "error"}
    assert "--preview requires --target" in captured.err


def test_run_generate_steps_without_target_prints_steps_or_empty_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    feature = Feature(
        name="F",
        scenarios=(Scenario(name="S", steps=(Step(name="a thing", keyword="Given ", type=StepType.context),)),),
    )
    monkeypatch.setattr(gc, "_load_features", lambda arguments: [feature])

    assert run_generate_steps(_namespace()) == 0
    assert "@given('a thing')" in capsys.readouterr().out

    monkeypatch.setattr(gc, "_load_features", lambda arguments: [])
    assert run_generate_steps(_namespace()) == 0
    assert capsys.readouterr().out == "No steps found in the selected features.\n"


@pytest.mark.parametrize("suffix", ["missing.py", "target.txt", "directory.py"])
def test_run_generate_steps_rejects_invalid_targets(
    tmp_path: Path, suffix: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(gc, "_load_features", lambda arguments: [])
    target = tmp_path / suffix
    if suffix == "directory.py":
        target.mkdir()
    elif target.suffix == ".txt":
        target.write_text("value = 1\n", encoding="utf-8")

    assert run_generate_steps(_namespace(target=target)) == 2

    captured = capsys.readouterr()
    expected = "target file does not exist" if suffix == "missing.py" else "target must be an existing Python file"
    assert expected in captured.err
    assert captured.out == ""


def test_run_generate_steps_updates_target_and_reports_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "steps.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    feature_file = _write_feature(tmp_path / "features")
    feature = Feature(name="F", filename=str(feature_file), scenarios=())
    scenario = Scenario(name="Scenario one")
    step = Step(name="a thing", keyword="Given ", type=StepType.context)
    inspect_calls: list[tuple[object, ...]] = []
    missing_calls: list[tuple[object, ...]] = []

    monkeypatch.setattr(gc, "_load_features", lambda arguments: [feature])

    def fake_inspect(features, module, target_path, *, match_steps):
        inspect_calls.append((features, module, target_path, match_steps))
        return [step], tmp_path / "project", tmp_path / "features"

    def fake_missing(*args):
        missing_calls.append(args)
        return [(feature, scenario)]

    monkeypatch.setattr(gc, "_inspect_target", fake_inspect)
    monkeypatch.setattr(gc, "_missing_scenarios", fake_missing)

    assert (
        run_generate_steps(
            _namespace(target=target, bind_scenarios=True, json_output=True)
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "preview": False,
        "scenarios_added": 1,
        "status": "changed",
        "steps_added": 1,
        "target": str(target.resolve()),
    }
    content = target.read_text(encoding="utf-8")
    assert "VALUE = 1" in content
    assert "def step_a_thing():" in content
    assert "def test_scenario_one():" in content
    assert inspect_calls[0][0] == [feature]
    assert inspect_calls[0][3] is True
    assert len(missing_calls) == 1

    monkeypatch.setattr(gc, "_inspect_target", lambda *args, **kwargs: ([], tmp_path, tmp_path))
    monkeypatch.setattr(gc, "_missing_scenarios", lambda *args: [])
    before = target.read_bytes()
    assert run_generate_steps(_namespace(target=target, json_output=True)) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "unchanged", "target": str(target.resolve())}
    assert target.read_bytes() == before


def test_run_generate_steps_bind_only_skips_step_matching_and_reports_updated_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "steps.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    feature_file = _write_feature(tmp_path / "features")
    feature = Feature(name="F", filename=str(feature_file), scenarios=())
    scenario = Scenario(name="Scenario one")
    match_steps_seen: list[bool] = []

    monkeypatch.setattr(gc, "_load_features", lambda arguments: [feature])

    def fake_inspect(features, module, target_path, *, match_steps):
        match_steps_seen.append(match_steps)
        return [], tmp_path, tmp_path

    monkeypatch.setattr(gc, "_inspect_target", fake_inspect)
    monkeypatch.setattr(gc, "_missing_scenarios", lambda *args: [(feature, scenario)])

    assert run_generate_steps(_namespace(target=target, bind_only=True)) == 0
    out = capsys.readouterr().out
    assert f"Updated {target.resolve()}: added 0 step definition(s) and 1 scenario binding(s)." in out
    assert match_steps_seen == [False]
    assert "def test_scenario_one():" in target.read_text(encoding="utf-8")


def test_run_generate_steps_preview_prints_diff_or_no_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "steps.py"
    original = "VALUE = 1\n"
    target.write_text(original, encoding="utf-8")
    feature = Feature(name="F", filename=str(tmp_path / "features" / "f.feature"))
    monkeypatch.setattr(gc, "_load_features", lambda arguments: [feature])
    monkeypatch.setattr(
        gc,
        "_inspect_target",
        lambda *args, **kwargs: (
            [Step(name="a thing", keyword="Given ", type=StepType.context)],
            tmp_path,
            tmp_path,
        ),
    )

    assert run_generate_steps(_namespace(target=target, preview=True)) == 0
    out = capsys.readouterr().out
    assert "+++ " in out and "+@given('a thing')" in out
    assert target.read_text(encoding="utf-8") == original

    monkeypatch.setattr(gc, "_inspect_target", lambda *args, **kwargs: ([], tmp_path, tmp_path))
    assert run_generate_steps(_namespace(target=target, preview=True)) == 0
    assert capsys.readouterr().out == "No changes required.\n"
    assert target.read_text(encoding="utf-8") == original


def test_report_result_formats_preview_and_update_messages(capsys: pytest.CaptureFixture[str]) -> None:
    target = Path("/tmp/example-steps.py")

    _report_result(SourceEditResult(True, "diff-body"), target, 2, 3, preview=True)
    assert capsys.readouterr().out == "diff-body"
    _report_result(SourceEditResult(False), target, 0, 0, preview=True)
    assert capsys.readouterr().out == "No changes required.\n"
    _report_result(SourceEditResult(True, "diff-body"), target, 2, 3, preview=False)
    assert capsys.readouterr().out == (
        "Updated /tmp/example-steps.py: added 2 step definition(s) and 3 scenario binding(s).\n"
    )
    _report_result(SourceEditResult(False), target, 0, 0, preview=False)
    assert capsys.readouterr().out == "No changes required in /tmp/example-steps.py.\n"


def test_load_features_resolves_files_globs_and_reports_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    feature_file = _write_feature(tmp_path / "features")

    assert [feature.name for feature in _load_features([str(feature_file)])] == ["Example"]
    assert [feature.name for feature in _load_features([str(tmp_path / "features" / "*.feature")])] == ["Example"]

    with pytest.raises(GenerationCommandError, match="does not exist"):
        _load_features([str(tmp_path / "missing.feature")])
    with pytest.raises(GenerationCommandError, match="matched no files"):
        _load_features([str(tmp_path / "*.missing")])

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(GenerationCommandError, match="no supported feature files were found"):
        _load_features([str(empty)])

    class FailingLocator:
        def __init__(self, **kwargs: object) -> None:
            pass

        def resolve_features(self) -> list[object]:
            raise RuntimeError("parser exploded")

    monkeypatch.setattr(gc, "FileScenarioLocator", FailingLocator)
    with pytest.raises(GenerationCommandError, match="could not parse selected features: parser exploded"):
        _load_features([str(feature_file)])


def test_load_target_module_loads_plain_module_and_cleans_up_sys_path(tmp_path: Path) -> None:
    target = tmp_path / "steps.py"
    target.write_text("VALUE = 41 + 1\n", encoding="utf-8")
    target = target.resolve()
    before_count = sys.path.count(str(tmp_path))

    module, syntax_tree = _load_target_module(target)

    assert module.VALUE == 42
    assert isinstance(syntax_tree, ast.Module)
    assert module.__name__ not in sys.modules
    assert sys.path.count(str(tmp_path)) == before_count
    assert _package_context(target) == (None, target.parent)


def test_load_target_module_reports_syntax_and_invalid_python_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    syntax_error = tmp_path / "broken.py"
    syntax_error.write_text("def broken(:\n", encoding="utf-8")
    with pytest.raises(GenerationCommandError, match="target file contains syntax errors"):
        _load_target_module(syntax_error.resolve())

    target = tmp_path / "valid.py"
    target.write_text("value = 1\n", encoding="utf-8")

    def broken_parse(*args: object, **kwargs: object) -> object:
        raise ValueError("bad source value")

    monkeypatch.setattr(ast, "parse", broken_parse)
    with pytest.raises(GenerationCommandError, match="existing target is not valid Python: bad source value"):
        _load_target_module(target.resolve())


def test_load_target_module_loads_package_module_and_restores_original_modules(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    nested = package / "sub"
    nested.mkdir(parents=True)
    (package / "__init__.py").write_text("PACKAGE = 'pkg'\n", encoding="utf-8")
    (nested / "__init__.py").write_text("SUB = 'sub'\n", encoding="utf-8")
    target = nested / "mod.py"
    target.write_text("from .. import PACKAGE\nfrom . import SUB\nVALUE = PACKAGE + SUB\n", encoding="utf-8")
    target = target.resolve()

    assert _package_context(target) == ("pkg.sub", tmp_path.resolve())
    try:
        module, syntax_tree = _load_target_module(target)
        assert module.VALUE == "pkgsub"
        assert isinstance(syntax_tree, ast.Module)
        assert "pkg.sub.mod" not in sys.modules
        assert str(tmp_path) not in sys.path

        existing = ModuleType("pkg.sub.mod")
        existing.__file__ = str(tmp_path / "other.py")
        sys.modules["pkg.sub.mod"] = existing
        try:
            loaded, _ = _load_target_module(target)
            assert loaded is not existing
            assert loaded.VALUE == "pkgsub"
            assert sys.modules["pkg.sub.mod"] is existing
        finally:
            sys.modules.pop("pkg.sub.mod", None)
    finally:
        for name in ("pkg.sub.mod", "pkg.sub", "pkg"):
            sys.modules.pop(name, None)


def test_load_target_module_reuses_matching_preloaded_module(tmp_path: Path) -> None:
    target = tmp_path / "same.py"
    target.write_text("VALUE = 3\n", encoding="utf-8")
    target = target.resolve()
    module_name = _plain_module_name(target)
    existing = ModuleType(module_name)
    existing.__file__ = str(target)
    sys.modules[module_name] = existing
    try:
        loaded, _ = _load_target_module(target)

        assert loaded is existing
        assert loaded.__name__ == module_name
    finally:
        sys.modules.pop(module_name, None)


def test_load_target_module_reports_import_and_spec_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import_error = tmp_path / "boom.py"
    import_error.write_text("raise RuntimeError('import boom')\n", encoding="utf-8")
    with pytest.raises(GenerationCommandError, match=r"could not import target module.*import boom"):
        _load_target_module(import_error.resolve())
    assert not any(
        getattr(module, "__file__", None) == str(import_error.resolve()) for module in list(sys.modules.values())
    )

    target = tmp_path / "spec.py"
    target.write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(gc.importlib.util, "spec_from_file_location", lambda *args, **kwargs: None)
    with pytest.raises(GenerationCommandError, match="could not load target module"):
        _load_target_module(target.resolve())


@pytest.mark.parametrize(
    ("keyword", "step_type", "expected"),
    [
        ("And ", StepType.context, StepType.unknown),
        ("But ", StepType.action, StepType.unknown),
        ("* ", StepType.outcome, StepType.unknown),
        ("Given ", StepType.action, StepType.action),
        ("Whatever ", "context", StepType.context),
        ("Whatever ", "when", StepType.action),
        ("Whatever ", "then", StepType.outcome),
        ("Then ", None, StepType.outcome),
        ("When ", None, StepType.action),
        ("Given ", None, StepType.context),
        ("Other ", None, StepType.unknown),
    ],
)
def test_normalized_step_type_covers_keyword_and_raw_type_fallbacks(
    keyword: str, step_type: object, expected: StepType
) -> None:
    step = Step(name="a step", keyword=keyword, type=step_type)  # type: ignore[arg-type]

    assert _normalized_step_type(step) is expected


def test_unique_steps_sorts_and_deduplicates_by_normalized_type_and_text() -> None:
    first = Step(name="same", keyword="Given ", type=StepType.context, id="first")
    second = Step(name="same", keyword="Given ", type=StepType.context, id="second")
    beta = Step(name="beta", keyword="When ", type=StepType.action, id="beta")
    alpha = Step(name="alpha", keyword="Then ", type=StepType.outcome, id="alpha")
    feature = Feature(
        name="F",
        scenarios=(
            Scenario(name="S1", steps=(first, beta)),
            Scenario(name="S2", steps=(second, alpha)),
        ),
    )

    unique = _unique_steps([feature])

    assert [(step.type.value, step.text, step.id) for step in unique] == [
        ("Action", "beta", "beta"),
        ("Context", "same", "first"),
        ("Outcome", "alpha", "alpha"),
    ]


def test_pytest_context_detects_config_or_skips_non_pytest_pyproject(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    target = project / "steps.py"
    target.write_text("value = 1\n", encoding="utf-8")

    (project / "pyproject.toml").write_text("[project]\nname = 'example'\n", encoding="utf-8")
    (project / "tox.ini").write_text("[pytest]\n", encoding="utf-8")
    assert _pytest_context(target) == (project, project / "tox.ini")

    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = ''\n", encoding="utf-8")
    assert _pytest_context(target) == (project, project / "pyproject.toml")


def test_configured_features_base_dir_handles_options_callables_and_ini(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    seen: list[object] = []

    class Config:
        def __init__(self, option: object, ini: object) -> None:
            self.option = option
            self.ini = ini

        def getoption(self, name: str) -> object:
            assert name == "cuke_features_dir"
            return self.option

        def getini(self, name: str) -> object:
            assert name == "cuke_features_dir"
            return self.ini

    absolute = tmp_path / "absolute"
    assert _configured_features_base_dir(Config(str(absolute), None), project_root) == absolute.resolve()
    assert _configured_features_base_dir(Config("relative", None), project_root) == (project_root / "relative").resolve()
    assert _configured_features_base_dir(
        Config(lambda config: "from-callback", None), project_root
    ) == (project_root / "from-callback").resolve()
    assert _configured_features_base_dir(Config(None, "ini-dir"), project_root) == (
        project_root / "ini-dir"
    ).resolve()
    assert _configured_features_base_dir(Config(None, ""), project_root) == project_root.resolve()
    assert seen == []


def _inspection_session(tmp_path: Path, items: list[SimpleNamespace], setup_state: object) -> SimpleNamespace:
    config = SimpleNamespace(
        rootpath=tmp_path,
        getoption=lambda name: None,
        getini=lambda name: None,
    )
    return SimpleNamespace(config=config, items=items, _setupstate=setup_state)


def _inspection_item(nodeid: str, session: SimpleNamespace, *, fixturenames: set[str]) -> SimpleNamespace:
    request = SimpleNamespace(getfixturevalue=lambda name: f"{name}-value")
    return SimpleNamespace(
        nodeid=nodeid,
        session=session,
        fixturenames=fixturenames,
        _request=request,
    )


class _SetupState:
    def __init__(self, *, fail_teardown: Exception | None = None) -> None:
        self.calls: list[tuple[str, object]] = []
        self.teardown_calls: list[object] = []
        self.fail_teardown = fail_teardown

    def setup(self, item: object) -> None:
        self.calls.append(("setup", item))

    def prepare(self, item: object) -> None:
        self.calls.append(("prepare", item))

    def teardown_exact(self, *args: object) -> None:
        self.teardown_calls.append(args)
        if self.fail_teardown is not None:
            raise self.fail_teardown


def test_step_inspection_plugin_inspects_items_and_records_missing_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_state = _SetupState()
    session = SimpleNamespace(config=SimpleNamespace(rootpath=tmp_path, getoption=lambda name: None, getini=lambda name: None))
    session._setupstate = setup_state
    skipped = _inspection_item("skipped", session, fixturenames={"feature"})
    item = _inspection_item("item-1", session, fixturenames={"feature", "scenario"})
    session.items = [skipped, item]
    seen: list[tuple[object, ...]] = []

    def matches(request, feature, scenario, *, detect_ambiguity):
        seen.append((request, feature, scenario, detect_ambiguity))
        return (
            SimpleNamespace(ambiguous=False, matched=True, step=Step(name="matched", keyword="Given ")),
            SimpleNamespace(
                ambiguous=False,
                matched=False,
                step=Step(name="missing", keyword="Given ", type=StepType.context),
            ),
            SimpleNamespace(
                ambiguous=False,
                matched=False,
                step=Step(name="missing and", keyword="And ", type=StepType.unknown),
            ),
        )

    monkeypatch.setattr(gc, "iter_step_definition_matches", matches)
    plugin = _StepInspectionPlugin()

    plugin.pytest_collection_finish(session)

    assert plugin.error is None
    assert plugin.project_root == tmp_path.resolve()
    assert tuple(plugin.missing) == (("Context", "missing"), ("Unknown", "missing and"))
    assert len(seen) == 1
    assert seen[0][0] is item._request
    assert seen[0][1] == "feature-value" and seen[0][2] == "scenario-value"
    assert seen[0][3] is True
    assert setup_state.calls == [(("setup" if gc.PYTEST7 else "prepare"), item)]
    assert setup_state.teardown_calls == ([(None,)] if gc.PYTEST7 else [(item, None)])


def test_step_inspection_plugin_reports_ambiguous_match_and_returns_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_state = _SetupState()
    session = SimpleNamespace(config=SimpleNamespace(rootpath=tmp_path, getoption=lambda name: None, getini=lambda name: None))
    session._setupstate = setup_state
    item = _inspection_item("ambiguous", session, fixturenames={"feature", "scenario"})
    later = _inspection_item("later", session, fixturenames={"feature", "scenario"})
    session.items = [item, later]

    monkeypatch.setattr(
        gc,
        "iter_step_definition_matches",
        lambda *args, **kwargs: iter(
            (SimpleNamespace(ambiguous=True, matched=True, step=Step(name="dup", keyword="Given ")),)
        ),
    )
    plugin = _StepInspectionPlugin()

    plugin.pytest_collection_finish(session)

    assert plugin.error is not None
    assert "ambiguous existing step definitions for Given 'dup'" in plugin.error
    assert len(setup_state.calls) == 1
    assert setup_state.teardown_calls == [(None,) if gc.PYTEST7 else (item, None)]


def test_step_inspection_plugin_reports_setup_and_inspection_errors_and_teardown_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = SimpleNamespace(rootpath=tmp_path, getoption=lambda name: None, getini=lambda name: None)

    plugin = _StepInspectionPlugin()
    plugin.error = "primary failure"
    setup_state = _SetupState(fail_teardown=RuntimeError("teardown boom"))
    session = SimpleNamespace(config=config, _setupstate=setup_state)
    item = _inspection_item("fail-teardown", session, fixturenames={"feature", "scenario"})
    plugin._teardown_item(item)
    assert plugin.error == "primary failure (fixture teardown also failed: teardown boom)"

    plugin = _StepInspectionPlugin()
    plugin._teardown_item(item)
    assert plugin.error == "could not release pytest fixtures for fail-teardown: teardown boom"

    setup_state = _SetupState()
    session = SimpleNamespace(config=config, _setupstate=setup_state)
    item = _inspection_item("inspection-error", session, fixturenames={"feature", "scenario"})

    def raise_match_error(*args: object, **kwargs: object) -> object:
        raise RuntimeError("matcher exploded")

    monkeypatch.setattr(gc, "iter_step_definition_matches", raise_match_error)
    plugin = _StepInspectionPlugin()
    plugin._inspect_item(item)
    assert plugin.error == "could not inspect pytest fixtures for inspection-error: matcher exploded"
    assert setup_state.teardown_calls == [(None,) if gc.PYTEST7 else (item, None)]

    def raise_setup_error(item: object) -> None:
        raise StepDefinitionInspectionError("setup inspection failed")

    setup_state = _SetupState()
    setup_state.setup = raise_setup_error
    setup_state.prepare = raise_setup_error
    session = SimpleNamespace(config=config, _setupstate=setup_state)
    item = _inspection_item("setup-error", session, fixturenames={"feature", "scenario"})
    plugin = _StepInspectionPlugin()
    plugin._inspect_item(item)
    assert plugin.error == "setup inspection failed"
    assert len(setup_state.teardown_calls) == 1


def test_step_inspection_plugin_teardown_legacy_pytest_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    setup_state = _SetupState()
    session = SimpleNamespace(_setupstate=setup_state)
    item = SimpleNamespace(nodeid="legacy", session=session)
    plugin = _StepInspectionPlugin()
    monkeypatch.setattr(gc, "PYTEST7", False)

    plugin._teardown_item(item)

    assert setup_state.teardown_calls == [(item, None)]


def test_inspect_target_uses_fake_pytest_main_and_restores_process_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "steps.py"
    target.write_text("value = 1\n", encoding="utf-8")
    feature_file = _write_feature(tmp_path / "features")
    feature = SimpleNamespace(filename=str(feature_file), rel_filename="features/sample.feature")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    module = ModuleType("inspect_target_mod")
    prior = ModuleType("inspect_target_mod")
    sys.modules[module.__name__] = prior
    captured: dict[str, object] = {}

    def fake_main(args: list[str], plugins: list[object]) -> int:
        captured["args"] = args
        captured["cwd"] = Path.cwd()
        captured["module"] = sys.modules.get(module.__name__)
        inspector = plugins[0]
        inspector.missing = {
            ("Outcome", "later"): Step(name="later", keyword="Then ", type=StepType.outcome),
            ("Context", "first"): Step(name="first", keyword="Given ", type=StepType.context),
        }
        inspector.project_root = tmp_path / "project-root"
        inspector.features_base_dir = tmp_path / "features-root"
        return 0

    monkeypatch.setattr(gc.pytest, "main", fake_main)
    previous_cwd = Path.cwd()
    try:
        missing, project_root, features_base_dir = _inspect_target(
            [feature], module, target.resolve(), match_steps=False
        )
        assert [step.text for step in missing] == ["first", "later"]
        assert project_root == tmp_path / "project-root"
        assert features_base_dir == tmp_path / "features-root"
        assert captured["cwd"] == tmp_path
        assert captured["module"] is module
        assert "--collect-only" in captured["args"]
        assert "-c" in captured["args"]
        assert str(tmp_path / "pytest.ini") in captured["args"]
        assert sys.modules[module.__name__] is prior
        assert Path.cwd() == previous_cwd
    finally:
        sys.modules.pop(module.__name__, None)


def test_inspect_target_raises_inspector_error_and_reports_pytest_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "steps.py"
    target.write_text("value = 1\n", encoding="utf-8")
    feature_file = _write_feature(tmp_path / "features")
    feature = SimpleNamespace(filename=str(feature_file), rel_filename="features/sample.feature")
    module = ModuleType("inspect_error_mod")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")

    def error_main(args: list[str], plugins: list[object]) -> int:
        plugins[0].error = "inspection failed"
        return 0

    monkeypatch.setattr(gc.pytest, "main", error_main)
    with pytest.raises(GenerationCommandError, match="inspection failed"):
        _inspect_target([feature], module, target.resolve(), match_steps=True)
    assert module.__name__ not in sys.modules

    def diagnostic_main(args: list[str], plugins: list[object]) -> int:
        print("stdout diagnostic")
        print("stderr diagnostic", file=sys.stderr)
        return 2

    monkeypatch.setattr(gc.pytest, "main", diagnostic_main)
    with pytest.raises(GenerationCommandError) as error:
        _inspect_target([feature], module, target.resolve(), match_steps=False)
    assert "pytest could not collect the selected features with target module" in str(error.value)
    assert "(exit code 2)" in str(error.value)
    assert "stdout diagnostic" in str(error.value) and "stderr diagnostic" in str(error.value)

    monkeypatch.setattr(gc.pytest, "main", lambda args, plugins: 1)
    with pytest.raises(GenerationCommandError) as silent_error:
        _inspect_target([feature], module, target.resolve(), match_steps=False)
    assert str(silent_error.value).endswith("(exit code 1)")


def test_inspect_target_returns_fallback_roots_when_inspector_does_not_set_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "steps.py"
    target.write_text("value = 1\n", encoding="utf-8")
    feature = SimpleNamespace(
        filename=str(_write_feature(tmp_path / "features")), rel_filename="features/sample.feature"
    )
    module = ModuleType("inspect_fallback_mod")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")

    def fake_main(args: list[str], plugins: list[object]) -> int:
        assert isinstance(plugins[0], _StepInspectionPlugin)
        return 0

    monkeypatch.setattr(gc.pytest, "main", fake_main)

    missing, project_root, features_base_dir = _inspect_target(
        [feature], module, target.resolve(), match_steps=True
    )

    assert missing == []
    assert project_root == tmp_path
    assert features_base_dir == tmp_path


def test_scenario_bindings_extracts_single_and_grouped_pytestmarks() -> None:
    scenario_mark = SimpleNamespace(name="scenarios", args=("a.feature",), kwargs={"filter_": "S"})
    default_mark = SimpleNamespace(name="scenarios")
    other_mark = SimpleNamespace(name="mark")
    function = SimpleNamespace(pytestmark=scenario_mark)
    module = ModuleType("bindings_mod")
    module.a = function
    module.alias = function
    module.grouped = SimpleNamespace(pytestmark=[other_mark, scenario_mark])
    module.defaults = SimpleNamespace(pytestmark=default_mark)
    module.no_marks = SimpleNamespace()

    bindings = _scenario_bindings(module)

    assert bindings == [(("a.feature",), {"filter_": "S"}), (("a.feature",), {"filter_": "S"}), ((), {})]


def test_binding_matches_rejects_callables_and_checks_selectors_paths(tmp_path: Path) -> None:
    feature_file = _write_feature(tmp_path / "features")
    feature = SimpleNamespace(filename=str(feature_file), rel_filename="features/sample.feature")
    scenario = SimpleNamespace(name="Target scenario")
    target = tmp_path / "steps.py"

    with pytest.raises(GenerationCommandError, match="callable scenario filter"):
        _binding_matches(((), {"filter_": lambda config, feat, sc: True}), feature, scenario, target, tmp_path, tmp_path)
    assert _binding_matches(((), {"filter_": 5}), feature, scenario, target, tmp_path, tmp_path) is False
    assert _binding_matches(((), {"filter_": "Other"}), feature, scenario, target, tmp_path, tmp_path) is False
    assert _binding_matches(((), {"filter_": "Target scenario"}), feature, scenario, target, tmp_path, tmp_path) is True
    assert _binding_matches(((), {}), feature, scenario, target, tmp_path, tmp_path) is True
    assert _binding_matches(((str(feature_file),), {}), feature, scenario, target, tmp_path, tmp_path) is True
    assert _binding_matches((("missing.feature",), {}), feature, scenario, target, tmp_path, tmp_path) is False


def test_binding_matches_feature_paths_handles_uris_globs_directories_and_locators(tmp_path: Path) -> None:
    features_base = tmp_path / "features"
    feature_file = _write_feature(features_base / "dir")
    feature = SimpleNamespace(filename=str(feature_file), rel_filename="dir/sample.feature")
    target = tmp_path / "steps.py"
    (features_base / "other").mkdir(parents=True)

    def matches(paths: tuple[object, ...], options: dict[str, object] | None = None) -> bool:
        return _binding_matches_feature_paths(
            paths, options or {}, feature, target, tmp_path, features_base
        )

    with pytest.raises(GenerationCommandError, match="callable scenario feature base"):
        matches((), {"features_base_dir": lambda config: tmp_path})
    assert matches(("dir/sample.feature",)) is True
    assert matches((Path("dir/sample.feature"),)) is True
    assert matches((str(feature_file),), {"features_base_dir": "features"}) is True
    assert matches((feature_file.as_uri(),)) is True
    assert matches(("https://example.test/features/sample.feature",)) is False
    assert matches((r"C:\features\sample.feature",)) is False
    assert matches(("dir",)) is True
    assert matches(("other",)) is False
    assert matches(("dir/*.feature",)) is True
    assert matches((str(feature_file.parent / "*.feature"),)) is True
    assert matches(("other/*.feature",)) is False
    with pytest.raises(GenerationCommandError, match="custom scenario locator"):
        matches(("missing.feature",), {"locators": ["custom"]})
    assert matches(("missing.feature",), {"locators": []}) is False


def test_available_name_and_unique_function_name_resolve_collisions() -> None:
    assert _available_name({}, "preferred", "plain") == "plain"
    assert _available_name({"plain": 1}, "preferred", "plain") == "preferred"
    assert _available_name({"plain": 1, "preferred": 1}, "preferred", "plain") == "preferred_2"
    assert (
        _available_name({"plain": 1, "preferred": 1, "preferred_2": 1}, "preferred", "plain") == "preferred_3"
    )

    assert _unique_function_name("name", set()) == "name"
    assert _unique_function_name("name", {"name"}) == "name_2"
    assert _unique_function_name("name", {"name", "name_2"}) == "name_3"


def test_render_additions_handles_collisions_and_existing_public_expressions() -> None:
    module = ModuleType("render_module")
    module.given = object()
    module._pytest_cuke_given = object()
    module._pytest_cuke_given_2 = object()
    module.not_implemented = object()
    module._pytest_cuke_not_implemented = object()
    module.step_a_thing = object()
    module.step_a_thing_2 = object()
    step = Step(name="a thing", keyword="Given ", type=StepType.context)

    source = _render_additions([step], (), module, ast.parse(""))

    assert "from pytest_cuke import given as _pytest_cuke_given_3" in source
    assert "from pytest_cuke.steps import not_implemented as _pytest_cuke_not_implemented_2" in source
    assert "@_pytest_cuke_given_3('a thing')" in source
    assert "@_pytest_cuke_not_implemented_2" in source
    assert "def step_a_thing_3():" in source
    compile(source, "generated.py", "exec")


def test_render_additions_reuses_imports_aliases_and_path_expressions(tmp_path: Path) -> None:
    target = tmp_path / "steps.py"
    feature_file = _write_feature(tmp_path / "features")
    feature = Feature(name="F", filename=str(feature_file))
    scenario = Scenario(name="Scenario one")
    module, tree = _module(
        "from pytest_cuke import given as g, then\nfrom pathlib import Path as P\n"
    )
    steps = [
        Step(name="a thing", keyword="Given ", type=StepType.context),
        Step(name="done", keyword="Then ", type=StepType.outcome),
    ]

    source = _render_additions(steps, [(feature, scenario)], module, tree, target=target)

    assert "@g('a thing')" in source
    assert "@then('done')" in source
    assert "@scenario(P(__file__).parent / 'features/sample.feature', 'Scenario one')" in source
    assert "from pathlib import" not in source
    compile(source, "generated.py", "exec")

    import_module, import_tree = _module("import pytest_cuke as pc\nimport pathlib as pl\n")
    sourced = _render_additions(
        [Step(name="run", keyword="When ", type=StepType.action)],
        [(feature, scenario)],
        import_module,
        import_tree,
        target=target,
    )
    assert "@pc.when('run')" in sourced
    assert "@pc.scenario(pl.Path(__file__).parent / 'features/sample.feature', 'Scenario one')" in sourced
    assert "from pytest_cuke import" not in sourced
    compile(sourced, "generated.py", "exec")

    wildcard_module, wildcard_tree = _module("from pytest_cuke import *\n")
    wildcard_source = _render_additions(
        [Step(name="wild", keyword="Given ", type=StepType.context)], (), wildcard_module, wildcard_tree
    )
    assert "@given('wild')" in wildcard_source
    assert "from pytest_cuke import" not in wildcard_source


def test_render_additions_scenarios_without_target_and_name_collisions(tmp_path: Path) -> None:
    feature_file = _write_feature(tmp_path / "features")
    feature = Feature(name="F", filename=str(feature_file))
    scenario = Scenario(name="same name")
    target = tmp_path / "steps.py"

    no_target = _render_additions([], [(feature, scenario)], None, None)
    assert "from pytest_cuke import scenario" in no_target
    assert "from pathlib import Path" in no_target
    assert "def test_" not in no_target

    module = ModuleType("collision_mod")
    module.test_same_name = object()
    module.test_same_name_2 = object()
    source = _render_additions(
        [],
        [(feature, scenario), (feature, scenario)],
        module,
        ast.parse(""),
        target=target,
    )
    assert "def test_same_name_3():" in source
    assert "def test_same_name_4():" in source
    compile(source, "generated.py", "exec")


def test_path_and_existing_public_expression_helpers_cover_branches() -> None:
    assert _path_expression({}, None) == ("Path", "from pathlib import Path")
    assert _path_expression({"Path": object()}, None) == (
        "_pytest_cuke_Path",
        "from pathlib import Path as _pytest_cuke_Path",
    )
    assert _path_expression({"Path": object(), "_pytest_cuke_Path": object()}, None) == (
        "_pytest_cuke_Path_2",
        "from pathlib import Path as _pytest_cuke_Path_2",
    )
    assert _path_expression({"Path": Path}, ast.parse("from pathlib import Path\n")) == ("Path", None)
    assert _path_expression({"P": Path}, ast.parse("from pathlib import Path as P\n")) == ("P", None)
    assert _path_expression({"pl": pathlib}, ast.parse("import pathlib as pl\n")) == ("pl.Path", None)
    assert _path_expression({"pathlib": pathlib}, ast.parse("import pathlib\n")) == ("pathlib.Path", None)
    assert _path_expression(
        {"pathlib": SimpleNamespace(Path=object())}, ast.parse("import pathlib\n")
    ) == ("Path", "from pathlib import Path")
    assert _path_expression({}, ast.parse("from .pathlib import Path\n")) == ("Path", "from pathlib import Path")
    assert _path_expression({}, ast.parse("from pathlib import PurePath\n")) == ("Path", "from pathlib import Path")
    assert _path_expression({"P": object()}, ast.parse("from pathlib import Path as P\n")) == (
        "Path",
        "from pathlib import Path",
    )
    assert _path_expression({"P": object()}, ast.parse("from pathlib import PurePath, Path as P\n")) == (
        "Path",
        "from pathlib import Path",
    )

    assert _existing_public_expressions(("given",), {}, None) == ({}, set())
    result = _existing_public_expressions(
        ("given", "absent", "nope"),
        {"given": gc.pytest_cuke.given, "absent": object(), "nope": object()},
        ast.parse(
            "from pytest_cuke import *\nfrom pytest_cuke import given as g\n"
            "from . import pytest_cuke\nimport os, pytest_cuke\n"
        ),
    )
    assert result[0] == {"given": "given"}
    assert result[1] == set()
    assert _existing_public_expressions(
        ("given", "nope"),
        {"pytest_cuke": gc.pytest_cuke},
        ast.parse("import pytest_cuke\n"),
    )[0] == {"given": "pytest_cuke.given"}
    assert _existing_public_expressions(
        ("given",), {"g": object()}, ast.parse("from pytest_cuke import given as g\n")
    )[0] == {}
    assert _existing_public_expressions(
        ("given",), {"g": gc.pytest_cuke.given}, ast.parse("from pytest_cuke import given as g\n")
    )[0] == {"given": "g"}


def test_missing_scenarios_reports_unmatched_and_rejects_duplicate_bindings(tmp_path: Path) -> None:
    feature_file = _write_feature(tmp_path / "features")
    scenario = Scenario(name="S", line=2)
    feature = Feature(name="F", filename=str(feature_file), scenarios=(scenario,))
    target = tmp_path / "steps.py"
    matching_mark = SimpleNamespace(name="scenarios", args=(str(feature_file),), kwargs={})

    module = ModuleType("missing_mod")
    module.unbound = SimpleNamespace(pytestmark=matching_mark)
    assert _missing_scenarios([feature], module, target, tmp_path, tmp_path) == []

    empty_module = ModuleType("empty_mod")
    assert _missing_scenarios([feature], empty_module, target, tmp_path, tmp_path) == [(feature, scenario)]

    duplicate_module = ModuleType("duplicate_mod")
    duplicate_module.first = SimpleNamespace(pytestmark=matching_mark)
    duplicate_module.second = SimpleNamespace(pytestmark=matching_mark)
    with pytest.raises(GenerationCommandError, match="multiple existing scenario bindings match"):
        _missing_scenarios([feature], duplicate_module, target, tmp_path, tmp_path)


def test_render_additions_emits_only_pathlib_import_when_public_decorators_exist(tmp_path: Path) -> None:
    target = tmp_path / "steps.py"
    feature_file = _write_feature(tmp_path / "features")
    feature = Feature(name="F", filename=str(feature_file))
    scenario = Scenario(name="Scenario one")
    module = ModuleType("existing_scenario_module")
    module.scenario = gc.pytest_cuke.scenario
    tree = ast.parse("from pytest_cuke import scenario\n")

    source = _render_additions([], [(feature, scenario)], module, tree, target=target)

    assert "from pytest_cuke import" not in source
    assert source.startswith("from pathlib import Path\n\n@scenario(")
    compile(source, "generated.py", "exec")


def test_relative_feature_path_reports_cross_volume_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    feature = Feature(name="F", filename=str(tmp_path / "features" / "f.feature"))
    target = tmp_path / "steps.py"

    def fail_relpath(*args: object) -> str:
        raise ValueError("different drive")

    monkeypatch.setattr(gc.os.path, "relpath", fail_relpath)
    with pytest.raises(GenerationCommandError, match="must be on the same volume"):
        _relative_feature_path(feature, target)
