from __future__ import annotations

import argparse
import builtins
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from pytest_cuke import plugin as core_plugin
from pytest_cuke.allure_conversion import AllureConversionError
from pytest_cuke.model import Feature, Scenario, Step, StepType
from pytest_cuke.model.session_run import RunContext
from pytest_cuke.model.tag import Tag
from pytest_cuke.native_allure import NativeAllureDependencyError
from pytest_cuke.native_allure_worker import NativeAllureWorkerDependencyError
from pytest_cuke.parser import GherkinParser, MarkdownParser
from pytest_cuke.scenario_locator import FileScenarioLocator, UrlScenarioLocator
from pytest_cuke.utils import IdGenerator


def _fixture_callable(fixture_obj):
    return getattr(fixture_obj, "_fixture_function", getattr(fixture_obj, "__wrapped__", fixture_obj))


def test_trace_calls_pytest_set_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    monkeypatch.setattr(core_plugin.pytest, "set_trace", lambda: calls.append(True))

    core_plugin.trace()

    assert calls == [True]


def test_pytest_report_teststatus_only_overrides_selected_scenario_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    config = object()
    report = SimpleNamespace(when="call", outcome="passed", scenario=object())
    monkeypatch.setattr(core_plugin, "progress_formatter_selected", lambda config: True)
    monkeypatch.setattr(core_plugin, "progress_bar_formatter_selected", lambda config: False)
    assert core_plugin.pytest_report_teststatus(report, config) == ("passed", "", "")

    monkeypatch.setattr(core_plugin, "progress_formatter_selected", lambda config: False)
    monkeypatch.setattr(core_plugin, "progress_bar_formatter_selected", lambda config: True)
    assert core_plugin.pytest_report_teststatus(report, config) == ("passed", "", "")

    assert core_plugin.pytest_report_teststatus(SimpleNamespace(when="setup", outcome="passed", scenario=object()), config) is None
    assert core_plugin.pytest_report_teststatus(SimpleNamespace(when="call", outcome="passed"), config) is None
    monkeypatch.setattr(core_plugin, "progress_bar_formatter_selected", lambda config: False)
    assert core_plugin.pytest_report_teststatus(report, config) is None


def test_fixture_helpers_cover_existing_runner_context_and_generator_fallbacks() -> None:
    runner_fixture = _fixture_callable(core_plugin.pytestbdd_step_runner)
    assert isinstance(runner_fixture(), core_plugin.ScenarioRunner)
    sentinel = object()
    existing = SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: sentinel))
    assert runner_fixture(existing) is sentinel
    absent = SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: None))
    assert isinstance(runner_fixture(absent), core_plugin.ScenarioRunner)

    config = SimpleNamespace(stash={})
    context_fixture = _fixture_callable(core_plugin.run_context)
    first = context_fixture(config)
    assert isinstance(first, RunContext)
    assert context_fixture(config) is first

    id_fixture = _fixture_callable(core_plugin.pytestbdd_id_generator)
    generator = IdGenerator()
    assert id_fixture(SimpleNamespace(pytest_cuke_id_generator=generator)) is generator
    fallback = id_fixture(SimpleNamespace())
    assert isinstance(fallback, IdGenerator)
    assert id_fixture(SimpleNamespace(stash={})).namespace == ""


def test_option_parsers_and_generation_mode_detection() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="feature directory must not be empty"):
        core_plugin._non_empty_path("   ")
    assert core_plugin._non_empty_path(" features ") == " features "

    assert core_plugin._positive_integer("3") == 3
    with pytest.raises(argparse.ArgumentTypeError, match="positive integer"):
        core_plugin._positive_integer("nope")
    with pytest.raises(argparse.ArgumentTypeError, match="positive integer"):
        core_plugin._positive_integer("0")

    class MissingIniConfig:
        option = SimpleNamespace()

        def getini(self, name: str) -> object:
            raise KeyError(name)

    assert core_plugin._generation_mode_enabled(MissingIniConfig()) is False

    class OptionConfig:
        def __init__(self, option: SimpleNamespace, ini: object = False) -> None:
            self.option = option
            self._ini = ini
            self.asked: list[str] = []

        def getini(self, name: str) -> object:
            self.asked.append(name)
            return self._ini

    assert core_plugin._generation_mode_enabled(OptionConfig(SimpleNamespace(cuke_generate=True))) is True
    assert core_plugin._generation_mode_enabled(OptionConfig(SimpleNamespace())) is False
    assert core_plugin._generation_mode_enabled(
        OptionConfig(SimpleNamespace(), ini=True)
    ) is True


def test_item_fixture_definitions_falls_back_for_missing_manager_and_bad_signature() -> None:
    no_manager = object()
    no_definition = SimpleNamespace(session=SimpleNamespace(_fixturemanager=no_manager))
    assert core_plugin._item_fixture_definitions(no_definition, "fixture") == ()

    calls = []

    class BadSignatureLookup:
        __signature__ = "not a signature"

        def __call__(self, name: str, node: object) -> tuple[object, ...]:
            calls.append((name, node))
            return ("definition",)

    item = SimpleNamespace(session=SimpleNamespace(_fixturemanager=SimpleNamespace(getfixturedefs=BadSignatureLookup())))
    assert core_plugin._item_fixture_definitions(item, "fixture") == ("definition",)
    assert calls == [("fixture", item)]


def test_collection_match_request_and_empty_step_short_circuit() -> None:
    request = core_plugin._CollectionMatchRequest(object(), custom_parameter_registry=True)
    assert request.getfixturevalue("parameter_type_registry") is core_plugin.cucumber_expression.parameter_type_registry
    with pytest.raises(LookupError, match="unavailable during scenario collection validation"):
        request.getfixturevalue("feature")

    feature = Feature(name="F", filename="f.feature")
    scenario = Scenario(name="S", steps=())
    config = SimpleNamespace(option=SimpleNamespace(cuke_liberal_steps=False), getini=lambda name: False)
    assert core_plugin._scenario_has_matching_step(config, object(), feature, scenario) is False


def test_scenario_has_matching_step_uses_custom_parameter_registry_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feature = Feature(name="F", filename="f.feature")
    scenario = Scenario(
        name="S",
        steps=(Step(name="a {custom} step", keyword="Given ", type=StepType.context),),
    )
    config = SimpleNamespace(option=SimpleNamespace(cuke_liberal_steps=False), getini=lambda name: False)
    item = object()
    behaviour = {"kind": "notfound", "custom": True, "undefined": True}

    class FakeMatcher:
        class MatchAmbiguousError(RuntimeError):
            pass

        class MatchNotFoundError(RuntimeError):
            pass

        def __init__(self, config: object) -> None:
            self._undefined_parameter_types: dict[tuple[str, str], object] = {}

        def __call__(self, *args: object, **kwargs: object) -> object:
            if behaviour["kind"] == "ambiguous":
                raise self.MatchAmbiguousError("ambiguous")
            if behaviour["kind"] == "lookup":
                raise LookupError("fixture missing")
            if behaviour["undefined"]:
                self._undefined_parameter_types[("custom", "")] = None
            raise self.MatchNotFoundError("not found")

    monkeypatch.setattr(core_plugin, "Matcher", FakeMatcher)
    monkeypatch.setattr(core_plugin, "_has_uninspectable_step_registry", lambda item: False)
    monkeypatch.setattr(core_plugin, "_collection_step_registry", lambda item: object())
    monkeypatch.setattr(core_plugin, "_has_custom_parameter_type_registry", lambda item: behaviour["custom"])

    assert core_plugin._scenario_has_matching_step(config, item, feature, scenario) is True

    behaviour["custom"] = False
    assert core_plugin._scenario_has_matching_step(config, item, feature, scenario) is False

    behaviour["kind"] = "ambiguous"
    assert core_plugin._scenario_has_matching_step(config, item, feature, scenario) is True
    behaviour["kind"] = "lookup"
    assert core_plugin._scenario_has_matching_step(config, item, feature, scenario) is True


def test_scenario_identity_handles_file_uri_and_relative_sources(tmp_path: Path) -> None:
    file_uri_feature = SimpleNamespace(filename="file:///tmp/example/features/f.feature", uri="", rel_filename="")
    scenario = SimpleNamespace(line=12)
    assert core_plugin._scenario_identity((file_uri_feature, scenario), tmp_path) == (
        str(Path("/tmp/example/features/f.feature").resolve()),
        12,
    )

    relative_feature = SimpleNamespace(filename="features/f.feature", uri="", rel_filename="")
    assert core_plugin._scenario_identity((relative_feature, scenario), tmp_path) == (
        str((tmp_path / "features/f.feature").resolve()),
        12,
    )


def test_allure_option_helpers_and_same_directory_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    option_config = SimpleNamespace(
        option=SimpleNamespace(cuke_allure_messages_in="saved.ndjson", cuke_allure="out", allure_report_dir="adapter"),
        getini=lambda name: "",
    )
    assert core_plugin._allure_messages_input(option_config) == "saved.ndjson"
    assert core_plugin._allure_output_path(option_config) == "out"
    assert core_plugin._allure_adapter_output_path(option_config) == "adapter"

    non_string = SimpleNamespace(
        option=SimpleNamespace(cuke_allure_messages_in=5, cuke_allure=5, allure_report_dir=5),
        getini=lambda name: "ignored" if name != "cuke_allure_messages_in" else 7,
    )
    assert core_plugin._allure_messages_input(non_string) is None
    assert core_plugin._allure_output_path(non_string) is None
    assert core_plugin._allure_adapter_output_path(non_string) is None

    ini_config = SimpleNamespace(
        known_args_namespace=SimpleNamespace(cuke_allure_messages_in=None, cuke_allure=None, allure_report_dir=None),
        option=SimpleNamespace(cuke_allure_messages_in=None, cuke_allure=None),
        getini=lambda name: {"cuke_allure_messages_in": "ini.ndjson", "cuke_allure": "ini-out"}.get(name, ""),
    )
    assert core_plugin._allure_messages_input(ini_config) == "ini.ndjson"
    assert core_plugin._allure_output_path(ini_config) == "ini-out"
    assert core_plugin._allure_adapter_output_path(ini_config) is None

    first = tmp_path / "one"
    second = tmp_path / "two"
    first.mkdir()
    second.mkdir()
    assert core_plugin._same_output_directory(str(first), str(first)) is True
    assert core_plugin._same_output_directory(str(first), str(second)) is False
    assert core_plugin._same_output_directory(str(tmp_path / "new"), str(tmp_path / "new")) is True
    assert core_plugin._same_output_directory(str(tmp_path / "new"), str(tmp_path / "other")) is False

    monkeypatch.setenv("CUKE_OUT_DIR", str(first))
    assert core_plugin._same_output_directory("$CUKE_OUT_DIR", str(first)) is True

    monkeypatch.setattr(
        core_plugin.os.path,
        "samefile",
        lambda a, b: (_ for _ in ()).throw(OSError("stat failed")),
    )
    assert core_plugin._same_output_directory(str(first), str(first)) is True

    same_config = SimpleNamespace(
        known_args_namespace=SimpleNamespace(cuke_allure=str(first), allure_report_dir=str(first)),
        getini=lambda name: "",
    )
    with pytest.raises(pytest.UsageError, match="--cuke-allure and --alluredir must use different directories"):
        core_plugin._validate_allure_output_paths(same_config)
    different_config = SimpleNamespace(
        known_args_namespace=SimpleNamespace(cuke_allure=str(first), allure_report_dir=str(second)),
        getini=lambda name: "",
    )
    core_plugin._validate_allure_output_paths(different_config)


def test_pytest_load_initial_conftests_saved_messages_skips_conftests() -> None:
    namespace = SimpleNamespace(cuke_allure_messages_in="saved.ndjson", cuke_allure=None, allure_report_dir=None, noconftest=False)
    registered = []
    config = SimpleNamespace(
        known_args_namespace=namespace,
        getini=lambda name: "",
        pluginmanager=SimpleNamespace(register=lambda *args, **kwargs: registered.append((args, kwargs))),
    )

    core_plugin.pytest_load_initial_conftests(config)

    assert namespace.noconftest is True
    assert registered == []


def _configure_config(
    tmp_path: Path,
    *,
    option: dict[str, object] | None = None,
    ini: dict[str, object] | None = None,
    known: dict[str, object] | None = None,
) -> MagicMock:
    config = MagicMock()
    config.rootpath = tmp_path
    config.stash = {}
    config.pluginmanager = MagicMock()
    session_finish_hook = core_plugin.MessageSessionFinishHookAdapter()
    config.pluginmanager.get_plugin.return_value = session_finish_hook
    config.option = MagicMock()
    defaults = {
        "cuke_json": None,
        "cuke_report_policy": "normal",
        "cuke_xfail_as_failed": None,
        "cuke_skip_as_failed": None,
        "cuke_tolerated_as_failed": None,
        "cuke_wip_as_failed": None,
        "cuke_progress": False,
        "cuke_summary": False,
        "cuke_tolerant_status": None,
        "cuke_wip_status": None,
        "cuke_mcp_on_fail": None,
        "cuke_mcp_timeout": None,
        "cuke_mcp_lease": None,
        "cuke_mcp_host": None,
        "cuke_mcp_port": None,
        "cuke_mcp_max_holds": None,
        "cuke_mcp_expose_env": None,
        "cuke_mcp_redact_patterns": None,
        "cuke_mcp_registry": None,
        "cuke_mcp_artifacts": None,
        "cuke_features_dir": None,
        "cuke_features_base_url": None,
        "cuke_allure": None,
        "allure_report_dir": None,
        "cuke_allure_messages_in": None,
        "dist": None,
        "tx": None,
    }
    defaults.update(option or {})
    for name, value in defaults.items():
        setattr(config.option, name, value)
    config.getoption.side_effect = lambda name, default=None: getattr(config.option, name, default)
    ini_values: dict[str, object] = {
        "cuke_tolerant_status": "failed",
        "cuke_wip_status": "failed",
        "cuke_mcp_on_fail": False,
        "cuke_mcp_timeout": "30s",
        "cuke_mcp_lease": "10s",
        "cuke_mcp_host": "127.0.0.1",
        "cuke_mcp_port": "auto",
        "cuke_mcp_max_holds": "0",
        "cuke_mcp_expose_env": False,
        "cuke_mcp_redact_patterns": "",
        "cuke_mcp_registry": "",
        "cuke_mcp_artifacts": "",
        "cuke_features_dir": "",
        "cuke_features_base_url": "",
        "cuke_allure": "",
        "cuke_allure_messages_in": "",
    }
    ini_values.update(ini or {})
    config.getini.side_effect = lambda name: ini_values.get(name, "")
    known_values: dict[str, object] = {
        "cuke_allure_messages_in": None,
        "cuke_allure": None,
        "allure_report_dir": None,
        "noconftest": False,
    }
    known_values.update(known or {})
    config.known_args_namespace = SimpleNamespace(**known_values)
    return config


def test_pytest_configure_wraps_debug_mcp_option_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config = _configure_config(tmp_path)

    def fail(config: object) -> object:
        raise ValueError("bad debug mcp options")

    monkeypatch.setattr(core_plugin.DebugMcpOptions, "from_config", fail)
    with pytest.raises(pytest.UsageError, match="bad debug mcp options"):
        core_plugin.pytest_configure(config)


def test_pytest_configure_allure_messages_branch_requires_output_and_returns_early(tmp_path: Path) -> None:
    missing_output = _configure_config(
        tmp_path, known={"cuke_allure_messages_in": "saved.ndjson", "cuke_allure": None}
    )
    with pytest.raises(pytest.UsageError, match="--cuke-allure-messages-in requires --cuke-allure"):
        core_plugin.pytest_configure(missing_output)

    complete = _configure_config(
        tmp_path,
        known={"cuke_allure_messages_in": "saved.ndjson", "cuke_allure": str(tmp_path / "allure")},
    )
    assert core_plugin.pytest_configure(complete) is None
    assert complete.addinivalue_line.call_count == 0


@pytest.mark.parametrize(
    ("option", "ini", "message"),
    [
        ({"cuke_tolerant_status": "invalid"}, {"cuke_tolerant_status": "failed"}, "cuke_tolerant_status"),
        ({"cuke_wip_status": "invalid"}, {"cuke_wip_status": "failed"}, "cuke_wip_status"),
    ],
)
def test_pytest_configure_wraps_invalid_status_policy(
    tmp_path: Path, option: dict[str, object], ini: dict[str, object], message: str
) -> None:
    config = _configure_config(tmp_path, option=option, ini=ini)

    with pytest.raises(pytest.UsageError, match=message):
        core_plugin.pytest_configure(config)


def test_pytest_configure_wraps_invalid_feature_sources(tmp_path: Path) -> None:
    config = _configure_config(tmp_path, option={"cuke_features_base_url": "ftp://invalid.example"})

    with pytest.raises(pytest.UsageError, match=r"features-base-url|features_base_url"):
        core_plugin.pytest_configure(config)


def test_pytest_configure_initializes_native_allure_worker_and_controller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = str(tmp_path / "allure-results")
    events: list[object] = []

    class FakeWorker:
        def __init__(self, config: object) -> None:
            events.append(("worker-init", config))

        def start(self) -> None:
            events.append(("worker-start",))

    class FakeReporter:
        def __init__(self, output_dir: Path, *, report_presentation: object = None) -> None:
            events.append(("reporter-init", output_dir, report_presentation))

        def start(self) -> None:
            events.append(("reporter-start",))

    monkeypatch.setattr(core_plugin, "NativeAllureWorkerBridge", FakeWorker)
    monkeypatch.setattr(core_plugin, "NativeAllureReporter", FakeReporter)

    worker_config = _configure_config(tmp_path, known={"cuke_allure": out})
    worker_config.workerinput = {}
    core_plugin.pytest_configure(worker_config)
    assert events[0][0] == "worker-init" and events[1] == ("worker-start",)
    assert any(
        call.kwargs.get("name") == "pytest_cuke_native_allure_worker"
        for call in worker_config.pluginmanager.register.call_args_list
    )
    assert vars(worker_config)["__allure_plugin__"] is None

    events.clear()
    controller_config = _configure_config(tmp_path, known={"cuke_allure": out})
    controller_config.workerinput = None
    core_plugin.pytest_configure(controller_config)
    assert events[0][0] == "reporter-init" and events[0][1] == Path(out)
    assert events[1] == ("reporter-start",)
    assert any(
        call.kwargs.get("name") == "pytest_cuke_native_allure"
        for call in controller_config.pluginmanager.register.call_args_list
    )


def test_pytest_configure_wraps_native_allure_dependency_and_os_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = str(tmp_path / "allure-results")

    class FailingWorker:
        def __init__(self, config: object) -> None:
            raise NativeAllureWorkerDependencyError("missing worker allure")

    monkeypatch.setattr(core_plugin, "NativeAllureWorkerBridge", FailingWorker)
    worker_config = _configure_config(tmp_path, known={"cuke_allure": out})
    worker_config.workerinput = {}
    with pytest.raises(pytest.UsageError, match="missing worker allure"):
        core_plugin.pytest_configure(worker_config)

    class FailingReporter:
        def __init__(self, output_dir: Path, *, report_presentation: object = None) -> None:
            raise NativeAllureDependencyError("missing reporter allure")

    monkeypatch.setattr(core_plugin, "NativeAllureReporter", FailingReporter)
    controller_config = _configure_config(tmp_path, known={"cuke_allure": out})
    controller_config.workerinput = None
    with pytest.raises(pytest.UsageError, match="missing reporter allure"):
        core_plugin.pytest_configure(controller_config)

    class OsErrorReporter:
        def __init__(self, output_dir: Path, *, report_presentation: object = None) -> None:
            raise OSError("permission denied")

    monkeypatch.setattr(core_plugin, "NativeAllureReporter", OsErrorReporter)
    controller_config = _configure_config(tmp_path, known={"cuke_allure": out})
    controller_config.workerinput = None
    with pytest.raises(pytest.UsageError, match="cannot initialize native Allure reporting: permission denied"):
        core_plugin.pytest_configure(controller_config)


def test_pytest_configure_registers_optional_struct_bdd_and_test_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registered = []

    class FakeStructPlugin:
        pass

    monkeypatch.setattr(core_plugin, "STRUCT_BDD_INSTALLED", True)
    monkeypatch.setattr(core_plugin, "StructBDDPlugin", FakeStructPlugin, raising=False)
    config = _configure_config(tmp_path, ini={"cuke_test_group_order": ["unit"], "cuke_test_group_barrier_timeout": "60"})

    def register(plugin, name=None):
        registered.append((plugin, name))

    config.pluginmanager.register.side_effect = register
    core_plugin.pytest_configure(config)

    assert any(isinstance(plugin, FakeStructPlugin) for plugin, _ in registered)
    assert any(isinstance(plugin, core_plugin.TestGroupPlugin) and name == "pytest_cuke_test_groups" for plugin, name in registered)


def test_pytest_configure_enables_pydantic_debug_mcp_plugin_and_missing_dependency_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        core_plugin.DebugMcpOptions,
        "from_config",
        staticmethod(lambda config: SimpleNamespace(enabled=True)),
    )

    class FakeDebugPlugin:
        def __init__(self, config: object, options: object) -> None:
            self.config = config
            self.options = options

    fake_module = ModuleType("pytest_cuke.debug_mcp.plugin")
    fake_module.DebugMcpPlugin = FakeDebugPlugin  # type: ignore[attr-defined]
    fake_parent = ModuleType("pytest_cuke.debug_mcp")
    fake_parent.__path__ = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pytest_cuke.debug_mcp", fake_parent)
    monkeypatch.setitem(sys.modules, "pytest_cuke.debug_mcp.plugin", fake_module)
    config = _configure_config(tmp_path)
    core_plugin.pytest_configure(config)
    assert any(
        isinstance(call.args[0], FakeDebugPlugin) and call.kwargs.get("name") == "pytest_cuke_debug_mcp"
        for call in config.pluginmanager.register.call_args_list
    )

    real_import = builtins.__import__

    def pydantic_missing(name: str, *args: object, **kwargs: object) -> object:
        if name == "pytest_cuke.debug_mcp.plugin":
            raise ModuleNotFoundError("No module named 'pydantic'", name="pydantic")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", pydantic_missing)
    with pytest.raises(pytest.UsageError, match=r"Debug MCP requires Pydantic; install pytest-cuke\[debug-mcp\]"):
        core_plugin.pytest_configure(_configure_config(tmp_path))

    def other_missing(name: str, *args: object, **kwargs: object) -> object:
        if name == "pytest_cuke.debug_mcp.plugin":
            raise ModuleNotFoundError("No module named 'other'", name="other")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", other_missing)
    with pytest.raises(ModuleNotFoundError, match="other"):
        core_plugin.pytest_configure(_configure_config(tmp_path))


def _place_config(hook_impls: list[object] | None = None) -> tuple[SimpleNamespace, dict[str, object]]:
    class WorkerInteractor:
        pass

    adapter = core_plugin.MessageSessionFinishHookAdapter()
    message_plugin = core_plugin.MessagePlugin.__new__(core_plugin.MessagePlugin)
    message_plugin.is_disabled = False
    worker = WorkerInteractor()
    external = SimpleNamespace()

    def worker_finish() -> None:
        pass

    worker_finish.__name__ = "pytest_sessionfinish"

    adapter_impl = SimpleNamespace(plugin=adapter, hookwrapper=True, wrapper=False, function=adapter.pytest_sessionfinish)
    worker_impl = SimpleNamespace(plugin=worker, hookwrapper=False, wrapper=True, function=worker_finish)
    external_impl = SimpleNamespace(plugin=external, hookwrapper=True, wrapper=False, function=lambda: None)
    hookimpls = hook_impls if hook_impls is not None else [external_impl, worker_impl, adapter_impl]
    hook_call = SimpleNamespace(_hookimpls=hookimpls)
    plugins = {
        "pytest_cuke_messages_session_finish": adapter,
        "pytest_cuke_messages": message_plugin,
    }
    calls = {"unregister": [], "register": []}

    def unregister(*, name: str) -> None:
        calls["unregister"].append(name)

    def register(plugin: object, name: str | None = None) -> None:
        calls["register"].append((plugin, name))
        if name:
            plugins[name] = plugin

    plugin_manager = SimpleNamespace(
        get_plugin=plugins.get,
        unregister=unregister,
        register=register,
        hook=SimpleNamespace(pytest_sessionfinish=hook_call),
    )
    config = SimpleNamespace(pluginmanager=plugin_manager, workerinput={})
    return config, {"adapter": adapter, "message": message_plugin, "adapter_impl": adapter_impl, "worker_impl": worker_impl, "external_impl": external_impl, "calls": calls, "hook_call": hook_call}


def test_place_session_finish_adapter_early_returns_and_non_worker_config() -> None:
    plugin_manager = MagicMock()
    plugin_manager.get_plugin.return_value = None
    config = SimpleNamespace(pluginmanager=plugin_manager)
    core_plugin._place_session_finish_adapter(config)
    plugin_manager.unregister.assert_not_called()
    plugin_manager.register.assert_not_called()

    adapter = core_plugin.MessageSessionFinishHookAdapter()
    plugin_manager = MagicMock()
    plugin_manager.get_plugin.side_effect = lambda name: adapter if name == "pytest_cuke_messages_session_finish" else object()
    core_plugin._place_session_finish_adapter(SimpleNamespace(pluginmanager=plugin_manager))
    plugin_manager.unregister.assert_not_called()

    disabled = core_plugin.MessagePlugin.__new__(core_plugin.MessagePlugin)
    disabled.is_disabled = True
    plugin_manager = MagicMock()
    plugin_manager.get_plugin.side_effect = lambda name: adapter if name == "pytest_cuke_messages_session_finish" else disabled
    core_plugin._place_session_finish_adapter(SimpleNamespace(pluginmanager=plugin_manager))
    plugin_manager.unregister.assert_not_called()

    message_plugin = core_plugin.MessagePlugin.__new__(core_plugin.MessagePlugin)
    message_plugin.is_disabled = False
    plugin_manager = MagicMock()
    plugin_manager.get_plugin.side_effect = lambda name: adapter if name == "pytest_cuke_messages_session_finish" else message_plugin
    core_plugin._place_session_finish_adapter(SimpleNamespace(pluginmanager=plugin_manager))
    plugin_manager.unregister.assert_called_once_with(name="pytest_cuke_messages_session_finish")
    plugin_manager.register.assert_called_once_with(adapter, name="pytest_cuke_messages_session_finish")


def test_place_session_finish_adapter_reorders_wrappers_without_hookimpls() -> None:
    config, data = _place_config()
    hook_call = data["hook_call"]
    wrappers = list(hook_call._hookimpls)
    hook_call.__dict__.update({"_hookimpls": None, "_wrappers": wrappers, "_nonwrappers": [data["external_impl"]]})

    core_plugin._place_session_finish_adapter(config)

    assert wrappers == [data["external_impl"], data["adapter_impl"], data["worker_impl"]]


def test_place_session_finish_adapter_reports_unsupported_pluggy_and_missing_workers() -> None:
    config, data = _place_config()
    hook_call = data["hook_call"]
    hook_call.__dict__.update({"_hookimpls": None, "_wrappers": None, "_nonwrappers": None})
    with pytest.raises(pytest.UsageError, match="cannot order session-finish reporting"):
        core_plugin._place_session_finish_adapter(config)

    config, data = _place_config()
    data["hook_call"]._hookimpls = [data["adapter_impl"]]
    with pytest.raises(pytest.UsageError, match="cannot find pytest-xdist's worker-finish wrapper"):
        core_plugin._place_session_finish_adapter(config)

    config, data = _place_config()
    data["hook_call"]._hookimpls = []
    with pytest.raises(pytest.UsageError, match="cannot find pytest-xdist's worker-finish wrapper"):
        core_plugin._place_session_finish_adapter(config)

    config, data = _place_config()
    hook_call = data["hook_call"]
    hook_call.__dict__.update(
        {"_hookimpls": None, "_wrappers": [data["worker_impl"]], "_nonwrappers": [data["adapter_impl"]]}
    )
    with pytest.raises(pytest.UsageError, match="cannot find pytest-xdist's worker-finish wrapper"):
        core_plugin._place_session_finish_adapter(config)


class _BoundItem:
    def __init__(self, *, bound: bool, marker: object | None, feature: object | None = None, scenario: object | None = None) -> None:
        self.nodeid = "tests/test_bound.py::test_bound"
        self.callspec = SimpleNamespace(params={"feature": feature, "scenario": scenario})
        self._bound = bound
        self._marker = marker

    def get_closest_marker(self, name: str) -> object | None:
        if name == "pytest_cuke_scenario":
            return object() if self._bound else None
        if name == "scenarios":
            return self._marker
        return None


def test_has_valid_explicit_feature_binding_covers_invalid_and_valid_items(tmp_path: Path) -> None:
    config = SimpleNamespace(rootpath=tmp_path, getoption=lambda name, default=None: None, getini=lambda name: None)
    feature_file = tmp_path / "bound" / "f.feature"
    feature_file.parent.mkdir()
    feature_file.write_text("Feature: F\n  Scenario: S\n    Given x\n", encoding="utf-8")
    scenario = Scenario(name="S")
    feature = Feature(name="F", filename=str(feature_file), scenarios=(scenario,))

    assert core_plugin._has_valid_explicit_feature_binding([_BoundItem(bound=False, marker=None)], config) is False
    assert core_plugin._has_valid_explicit_feature_binding(
        [_BoundItem(bound=True, marker=None, feature=feature, scenario=scenario)], config
    ) is False
    assert core_plugin._has_valid_explicit_feature_binding(
        [
            _BoundItem(
                bound=True,
                marker=SimpleNamespace(kwargs={}),
                feature=feature,
                scenario=scenario,
            )
        ],
        config,
    ) is False
    no_filename = Feature(name="F", filename=None, scenarios=(scenario,))
    assert core_plugin._has_valid_explicit_feature_binding(
        [
            _BoundItem(
                bound=True,
                marker=SimpleNamespace(kwargs={"features_base_dir": str(feature_file.parent)}),
                feature=no_filename,
                scenario=scenario,
            )
        ],
        config,
    ) is False
    assert core_plugin._has_valid_explicit_feature_binding(
        [
            _BoundItem(
                bound=True,
                marker=SimpleNamespace(kwargs={"features_base_dir": str(tmp_path / "missing")}),
                feature=feature,
                scenario=scenario,
            )
        ],
        config,
    ) is False
    other_root = tmp_path / "other"
    other_root.mkdir()
    assert core_plugin._has_valid_explicit_feature_binding(
        [
            _BoundItem(
                bound=True,
                marker=SimpleNamespace(kwargs={"features_base_dir": str(other_root)}),
                feature=feature,
                scenario=scenario,
            )
        ],
        config,
    ) is False
    assert core_plugin._has_valid_explicit_feature_binding(
        [
            _BoundItem(
                bound=True,
                marker=SimpleNamespace(kwargs={"features_base_dir": str(feature_file.parent)}),
                feature=feature,
                scenario=scenario,
            )
        ],
        config,
    ) is True


def test_session_ordering_adapter_ignores_non_config_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = core_plugin._SessionFinishOrderingHookAdapter()
    adapter._session_started = True
    placed = []
    monkeypatch.setattr(core_plugin, "_place_session_finish_adapter", placed.append)
    plugin = object()
    manager = SimpleNamespace(
        get_plugin=lambda name: object() if name == "pytest_cuke_messages_session_finish" else SimpleNamespace(),
        hook=SimpleNamespace(pytest_sessionfinish=SimpleNamespace(get_hookimpls=lambda: [SimpleNamespace(plugin=plugin)])),
    )

    adapter.pytest_plugin_registered(plugin, manager)

    assert placed == []


def test_collection_finish_and_sessionfinish_without_runtime_context_or_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(core_plugin.RunContext, "find_in_config", staticmethod(lambda config: None))
    monkeypatch.setattr(core_plugin, "get_batch_service", lambda config: None)

    config = SimpleNamespace(stash={}, getoption=lambda name, default=None: False)
    core_plugin.pytest_collection_finish(SimpleNamespace(config=config, items=[]))
    core_plugin.pytest_sessionfinish(SimpleNamespace(config=config), 0)

    assert config.stash == {}


def test_finish_and_unconfigure_close_services_and_tolerate_minimal_plugins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed = []

    class Service:
        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(core_plugin, "get_batch_service", lambda config: Service())
    config = SimpleNamespace(stash={})
    core_plugin.pytest_sessionfinish(SimpleNamespace(config=config), 0)
    assert closed == [True]

    events = []
    service = SimpleNamespace(close=lambda: events.append("close"))
    session = SimpleNamespace(abort=lambda: events.append("abort"))
    pm = SimpleNamespace(
        get_plugin={
            "pytest_cuke_formatter_session": session,
            "pytest_cuke_native_allure": SimpleNamespace(stop=None),
            "pytest_cuke_native_allure_worker": SimpleNamespace(),
        }.get,
        unregister=lambda name=None: events.append(("unregister", name)),
    )
    config = SimpleNamespace(pluginmanager=pm, stash={}, __allure_plugin__=SimpleNamespace(unregister=lambda config: events.append("allure")))
    monkeypatch.setattr(core_plugin, "get_batch_service", lambda config: service)
    core_plugin.pytest_unconfigure(config)
    assert events == [
        "close",
        "abort",
        ("unregister", "pytest_cuke_formatter_session"),
        ("unregister", "pytest_cuke_messages_session_finish"),
        ("unregister", "pytest_cuke_messages"),
        ("unregister", "pytest_cuke_native_allure"),
        ("unregister", "pytest_cuke_native_allure_worker"),
        "allure",
    ]


def test_legacy_makemodule_and_build_filter_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    assert list(core_plugin._pytest_pycollect_makemodule_legacy(Path("x"), object())) == [None]

    def callable_filter(config, feature, scenario):
        return True

    assert core_plugin._build_filter(callable_filter) is callable_filter
    assert core_plugin._build_filter(None) is None
    string_filter = core_plugin._build_filter("Scenario")
    assert string_filter(None, None, SimpleNamespace(name="Scenario")) is True
    assert string_filter(None, None, SimpleNamespace(name="Scenario[param]")) is True
    assert string_filter(None, None, SimpleNamespace(name="Other")) is False


def test_build_scenario_locators_from_mark_handles_types_and_filters(tmp_path: Path) -> None:
    config = SimpleNamespace(rootpath=tmp_path, getoption=lambda name, default=None: None, getini=lambda name: "")
    undefined = SimpleNamespace(
        args=("a.feature", "https://example.test/f.feature"),
        kwargs={"features_path_type": None, "features_base_dir": str(tmp_path), "filter_": "Scenario"},
    )

    locators = list(core_plugin._build_scenario_locators_from_mark(undefined, config))

    assert len(locators) == 2
    assert isinstance(locators[0], FileScenarioLocator)
    assert isinstance(locators[1], UrlScenarioLocator)
    assert locators[0].feature_paths == ["a.feature", "https://example.test/f.feature"]
    assert locators[1].url_paths == ["a.feature", "https://example.test/f.feature"]
    assert locators[0].filter_ is not None

    urls = SimpleNamespace(
        args=("https://example.test/f.feature", "local.feature"),
        kwargs={"features_path_type": core_plugin.FeaturePathType.URL, "features_base_url": "https://example.test"},
    )
    url_locators = list(core_plugin._build_scenario_locators_from_mark(urls, config))
    assert url_locators[0].feature_paths == []
    assert url_locators[1].url_paths == ["https://example.test/f.feature", "local.feature"]

    paths = SimpleNamespace(
        args=("local.feature", "https://example.test/f.feature"),
        kwargs={"features_path_type": "path", "features_base_dir": str(tmp_path)},
    )
    path_locators = list(core_plugin._build_scenario_locators_from_mark(paths, config))
    assert path_locators[0].feature_paths == ["local.feature", "https://example.test/f.feature"]
    assert path_locators[1].url_paths == []

    invalid = SimpleNamespace(args=(), kwargs={"features_path_type": 123})
    with pytest.raises(ValueError, match="Unknown feature path type"):
        list(core_plugin._build_scenario_locators_from_mark(invalid, config))


def test_build_scenario_param_converts_tags_with_documents_cache(tmp_path: Path) -> None:
    feature = Feature(
        name="Feature",
        uri="features/f.feature",
        tags=(Tag(name="@featuretag"),),
    )
    scenario = Scenario(
        name="Scenario",
        tags=(Tag(name="@smoketag"),),
        steps=(Step(name="a step", keyword="Given "),),
    )
    hook_calls = []

    class TagHook:
        def get_hookimpls(self):
            return [SimpleNamespace(argnames=("tag", "pickle", "gherkin_document"))]

        def __call__(self, **kwargs):
            hook_calls.append(kwargs)
            if kwargs["tag"] == "smoketag":
                return [pytest.mark.skip]
            return None

    config = SimpleNamespace(hook=SimpleNamespace(pytest_cuke_convert_tag_to_marks=TagHook()))

    uncached = core_plugin._build_scenario_param(feature, scenario, config)
    assert uncached.id == "features/f.feature-Feature-Scenario"
    assert [mark.name for mark in uncached.marks] == ["skip"]
    assert len(hook_calls) == 2
    assert all("gherkin_document" in call and "pickle" in call for call in hook_calls)

    documents: dict[int, object] = {}
    cached = core_plugin._build_scenario_param(feature, scenario, config, documents=documents)
    document = documents[id(feature)]
    core_plugin._build_scenario_param(feature, scenario, config, documents=documents)
    assert id(feature) in documents
    assert cached.id == uncached.id
    assert hook_calls[-1]["gherkin_document"] is document


def test_pytest_generate_tests_returns_when_no_scenarios_and_runs_without_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = SimpleNamespace(rootpath=tmp_path, stash={}, getoption=lambda name, default=None: None, getini=lambda name: "")
    monkeypatch.setattr(core_plugin.RunContext, "find_in_config", staticmethod(lambda config: None))
    parametrized = []

    class Metafunc:
        def __init__(self, marks):
            self.config = config
            self.definition = SimpleNamespace(own_markers=marks)
            self.parametrize = lambda names, values: parametrized.append((names, values))

    empty_scenario_mark = SimpleNamespace(name="scenarios", args=(), kwargs={"features_base_dir": str(tmp_path)})
    metafunc = Metafunc([SimpleNamespace(name="pytest_cuke_scenario"), empty_scenario_mark])
    core_plugin.pytest_generate_tests(metafunc)
    names, values = parametrized[-1]
    assert names == ("feature", "scenario")
    assert len(values) == 1
    assert values[0].values == (None, None)

    feature_file = tmp_path / "f.feature"
    feature_file.write_text("Feature: F\n  Scenario: S\n    Given x\n", encoding="utf-8")
    scenario_mark = SimpleNamespace(name="scenarios", args=(str(feature_file),), kwargs={"features_base_dir": str(tmp_path)})
    metafunc = Metafunc([SimpleNamespace(name="pytest_cuke_scenario"), scenario_mark])
    core_plugin.pytest_generate_tests(metafunc)
    names, values = parametrized[-1]
    assert names == ("feature", "scenario")
    assert len(values) == 1
    assert isinstance(values[0].values[0], Feature)


def test_pytest_cmdline_main_handles_saved_messages_and_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def convert(messages: Path, output: Path, **kwargs: object) -> None:
        calls.append((messages, output, kwargs))

    monkeypatch.setattr(core_plugin, "convert_allure_messages", convert)
    config = _configure_config(
        tmp_path,
        option={"cuke_report_policy": "normal"},
        known={"cuke_allure_messages_in": "in.ndjson", "cuke_allure": str(tmp_path / "out")},
    )
    assert core_plugin.pytest_cmdline_main(config) == core_plugin.pytest.ExitCode.OK
    assert calls[0][0] == Path("in.ndjson")
    assert calls[0][1] == Path(tmp_path / "out")
    assert calls[0][2]["xfail_as_failed"] is False

    no_output = _configure_config(tmp_path, known={"cuke_allure_messages_in": "in.ndjson", "cuke_allure": None})
    with pytest.raises(pytest.UsageError, match="--cuke-allure-messages-in requires --cuke-allure"):
        core_plugin.pytest_cmdline_main(no_output)

    def failing_convert(messages: Path, output: Path, **kwargs: object) -> None:
        raise AllureConversionError("bad stream")

    monkeypatch.setattr(core_plugin, "convert_allure_messages", failing_convert)
    error_config = _configure_config(
        tmp_path, known={"cuke_allure_messages_in": "in.ndjson", "cuke_allure": str(tmp_path / "out")}
    )
    with pytest.raises(pytest.UsageError, match="cannot convert Cucumber Messages input: bad stream"):
        core_plugin.pytest_cmdline_main(error_config)

    monkeypatch.setattr(core_plugin.generation, "cmdline_main", lambda config: 7)
    assert core_plugin.pytest_cmdline_main(_configure_config(tmp_path)) == 7


def test_collect_file_legacy_mimetype_and_parser_fallback_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = SimpleNamespace(
        session=SimpleNamespace(
            config=SimpleNamespace(getoption=lambda name: False)
        )
    )
    assert core_plugin._pytest_collect_file_legacy(parent, "x.feature") is None

    assert core_plugin.pytest_cuke_get_mimetype(object(), Path("x.bdd.yaml")) == core_plugin.Mimetype.struct_bdd_yaml.value
    assert core_plugin.pytest_cuke_get_mimetype(object(), Path("x.feature")) == core_plugin.Mimetype.gherkin_plain.value
    assert core_plugin.pytest_cuke_get_mimetype(object(), Path("x.feature.md")) == core_plugin.Mimetype.markdown.value
    assert core_plugin.pytest_cuke_get_mimetype(object(), Path("x.txt")) is None

    monkeypatch.setattr(core_plugin, "STRUCT_BDD_INSTALLED", False)
    with pytest.raises(pytest.UsageError, match=r"pytest-cuke\[struct-bdd\]"):
        core_plugin.pytest_cuke_get_parser(object(), core_plugin.Mimetype.struct_bdd_yaml.value)
    with pytest.raises(pytest.UsageError, match=r"pytest-cuke\[struct-bdd\]"):
        core_plugin.pytest_cuke_is_collectible(object(), Path("x.bdd.yaml"))

    assert core_plugin.pytest_cuke_get_parser(object(), core_plugin.Mimetype.gherkin_plain.value) is GherkinParser
    assert core_plugin.pytest_cuke_get_parser(object(), core_plugin.Mimetype.markdown.value) is MarkdownParser
    assert core_plugin.pytest_cuke_get_parser(object(), "unknown") is None

    monkeypatch.setattr(core_plugin, "STRUCT_BDD_INSTALLED", True)
    assert core_plugin.pytest_cuke_get_parser(object(), core_plugin.Mimetype.struct_bdd_yaml.value) is None
    assert core_plugin.pytest_cuke_is_collectible(object(), Path("x.bdd.yaml")) is True
    assert core_plugin.pytest_cuke_is_collectible(object(), Path("x.feature")) is True
    assert core_plugin.pytest_cuke_is_collectible(object(), Path("x.url")) is True
    assert core_plugin.pytest_cuke_is_collectible(object(), Path("x.py")) is None
