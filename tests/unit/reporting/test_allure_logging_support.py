from __future__ import annotations

import builtins
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import attr
import pytest
from pluggy import HookimplMarker

try:
    from pydantic import BaseModel
except ModuleNotFoundError:  # optional test dependency on PyPy coverage lanes
    BaseModel = None  # type: ignore[assignment,misc]

import pytest_cuke.allure_logging as allure_mod
from pytest_cuke.allure_logging import AllurePytestBDD


if BaseModel is not None:

    class _SampleModel(BaseModel):
        name: str
        count: int = 2

else:
    _SampleModel = None  # type: ignore[assignment,misc]


@attr.define
class _Inner:
    value: int


@attr.define
class _Outer:
    inner: _Inner
    model: _SampleModel
    scalar: int


class _FakeCache:
    def __init__(self, existing: list[tuple[object, str]] | None = None) -> None:
        self.entries = list(existing or [])
        self.pushed: list[object] = []

    def get(self, item: object) -> str | None:
        for key, value in self.entries:
            if key is item or key == item:
                return value
        return None

    def push(self, item: object) -> str:
        self.pushed.append(item)
        value = f"pushed-{len(self.pushed)}"
        self.entries.append((item, value))
        return value


def _fake_modules() -> dict[str, ModuleType]:
    allure_commons = ModuleType("allure_commons")
    allure_commons.__path__ = []

    class FakeLabel:
        def __init__(self, *, name: str, value: str) -> None:
            self.name = name
            self.value = value

    class FakeParameter:
        def __init__(self, *, name: str, value: object) -> None:
            self.name = name
            self.value = value

    class FakeStepResult:
        pass

    label_type = SimpleNamespace(FRAMEWORK="framework", LANGUAGE="language", FEATURE="feature")
    status = SimpleNamespace(BROKEN="broken")
    plugin_manager = MagicMock()

    _allure = ModuleType("allure_commons._allure")
    _allure.StepContext = MagicMock(name="StepContext")
    model2 = ModuleType("allure_commons.model2")
    model2.Label = FakeLabel
    model2.Parameter = FakeParameter
    model2.Status = status
    model2.TestStepResult = FakeStepResult
    types_mod = ModuleType("allure_commons.types")
    types_mod.LabelType = label_type
    utils = ModuleType("allure_commons.utils")
    utils.md5 = lambda value: f"md5:{value}"
    utils.now = lambda: 42
    utils.platform_label = lambda: "linux"

    allure_commons.hookimpl = HookimplMarker("allure")
    allure_commons.plugin_manager = plugin_manager
    allure_commons._allure = _allure
    allure_commons.model2 = model2
    allure_commons.types = types_mod
    allure_commons.utils = utils

    class AllureListener:
        pass

    allure_pytest = ModuleType("allure_pytest")
    allure_pytest.__path__ = []
    listener_mod = ModuleType("allure_pytest.listener")
    listener_mod.AllureListener = AllureListener
    allure_pytest.listener = listener_mod

    return {
        "allure_commons": allure_commons,
        "allure_commons._allure": _allure,
        "allure_commons.model2": model2,
        "allure_commons.types": types_mod,
        "allure_commons.utils": utils,
        "allure_pytest": allure_pytest,
        "allure_pytest.listener": listener_mod,
    }


def _load_installed_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    for name, module in _fake_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr("pytest_cuke.compatibility.allure.ALLURE_INSTALLED", True)
    path = Path(allure_mod.__file__)
    spec = importlib.util.spec_from_file_location("_allure_logging_import_probe", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_import_with_allure_installed_binds_optional_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_installed_module(monkeypatch)

    assert module.ALLURE_INSTALLED is True
    assert module.allure_plugin_manager is sys.modules["allure_commons"].plugin_manager
    assert module.Label is sys.modules["allure_commons.model2"].Label
    assert module.Parameter is sys.modules["allure_commons.model2"].Parameter
    assert module.Status is sys.modules["allure_commons.model2"].Status
    assert module.TestStepResult is sys.modules["allure_commons.model2"].TestStepResult
    assert module.LabelType is sys.modules["allure_commons.types"].LabelType
    assert module.md5("id") == "md5:id"
    assert module.now() == 42
    assert module.platform_label() == "linux"


def _register_config(*, has_plugin: bool = True, report_dir: str | None = "/tmp/allure") -> MagicMock:
    config = MagicMock()
    config.pluginmanager.hasplugin.return_value = has_plugin
    config.option.allure_report_dir = report_dir
    config.pluginmanager.register.return_value = "pytest-plugin"
    return config


def test_register_if_allure_accessible_registers_on_older_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", True)
    listener_type = type("AllureListener", (), {})
    listener = listener_type()
    listener.allure_logger = "logger"
    listener._cache = "cache"
    manager = MagicMock()
    manager.get_plugins.return_value = [object(), listener]
    manager.register.return_value = "allure-plugin"
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    monkeypatch.setattr(allure_mod, "AllureListener", listener_type)
    monkeypatch.setattr(allure_mod, "PYTEST81", False)
    config = _register_config()

    result = AllurePytestBDD.register_if_allure_accessible(config)

    assert result is not None
    assert result.allure_logger == "logger"
    assert result._cache == "cache"
    assert result.allure_plugin_name == "allure-plugin"
    assert result.pytest_plugin_name == "pytest-plugin"
    manager.register.assert_called_once_with(result)
    config.pluginmanager.register.assert_called_once_with(result)


def test_register_if_allure_accessible_skips_newer_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", True)
    manager = MagicMock()
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    monkeypatch.setattr(allure_mod, "AllureListener", type("AllureListener", (), {}))
    monkeypatch.setattr(allure_mod, "PYTEST81", True)
    config = _register_config()

    assert AllurePytestBDD.register_if_allure_accessible(config) is None
    manager.get_plugins.assert_not_called()
    config.pluginmanager.register.assert_not_called()


@pytest.mark.parametrize(
    "installed, manager, listener",
    [
        (False, MagicMock(), type("AllureListener", (), {})),
        (True, None, type("AllureListener", (), {})),
        (True, MagicMock(), None),
    ],
)
def test_register_if_allure_accessible_requires_dependencies(
    monkeypatch: pytest.MonkeyPatch, installed: bool, manager: object, listener: object
) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", installed)
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    monkeypatch.setattr(allure_mod, "AllureListener", listener)
    config = _register_config()

    assert AllurePytestBDD.register_if_allure_accessible(config) is None


@pytest.mark.parametrize(("has_plugin", "report_dir"), [(False, "/tmp/allure"), (True, None), (True, "")])
def test_register_if_allure_accessible_requires_allure_pytest_and_report_dir(
    monkeypatch: pytest.MonkeyPatch, has_plugin: bool, report_dir: str | None
) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", True)
    manager = MagicMock()
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    monkeypatch.setattr(allure_mod, "AllureListener", type("AllureListener", (), {}))
    monkeypatch.setattr(allure_mod, "PYTEST81", False)
    config = _register_config(has_plugin=has_plugin, report_dir=report_dir)

    assert AllurePytestBDD.register_if_allure_accessible(config) is None
    manager.get_plugins.assert_not_called()


@pytest.mark.parametrize("installed, manager", [(False, MagicMock()), (True, None)])
def test_unregister_returns_without_allure_dependencies(
    monkeypatch: pytest.MonkeyPatch, installed: bool, manager: object
) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", installed)
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    config = _register_config()
    bdd = AllurePytestBDD(MagicMock(), MagicMock())
    bdd.allure_plugin_name = "allure-plugin"
    bdd.pytest_plugin_name = "pytest-plugin"

    bdd.unregister(config)

    config.pluginmanager.unregister.assert_not_called()


def test_unregister_removes_both_plugins_when_accessible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", True)
    manager = MagicMock()
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    config = _register_config()
    bdd = AllurePytestBDD(MagicMock(), MagicMock())
    bdd.allure_plugin_name = "allure-plugin"
    bdd.pytest_plugin_name = "pytest-plugin"

    bdd.unregister(config)

    manager.unregister.assert_called_once_with(name="allure-plugin")
    config.pluginmanager.unregister.assert_called_once_with(name="pytest-plugin")


@pytest.mark.parametrize(("has_plugin", "report_dir"), [(False, "/tmp/allure"), (True, "")])
def test_unregister_skips_when_allure_pytest_is_not_active(
    monkeypatch: pytest.MonkeyPatch, has_plugin: bool, report_dir: str
) -> None:
    monkeypatch.setattr(allure_mod, "ALLURE_INSTALLED", True)
    manager = MagicMock()
    monkeypatch.setattr(allure_mod, "allure_plugin_manager", manager)
    config = _register_config(has_plugin=has_plugin, report_dir=report_dir)
    bdd = AllurePytestBDD(MagicMock(), MagicMock())

    bdd.unregister(config)

    manager.unregister.assert_not_called()
    config.pluginmanager.unregister.assert_not_called()


def test_report_result_serializes_pydantic_and_nested_attrs(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("pydantic")
    allure_commons = ModuleType("allure_commons")
    allure_commons.__path__ = []
    logger = ModuleType("allure_commons.logger")
    logger.asdict = attr.asdict
    allure_commons.logger = logger
    monkeypatch.setitem(sys.modules, "allure_commons", allure_commons)
    monkeypatch.setitem(sys.modules, "allure_commons.logger", logger)

    bdd = AllurePytestBDD(MagicMock(), MagicMock())
    payload = _Outer(inner=_Inner(value=7), model=_SampleModel(name="sample"), scalar=9)

    hook = bdd.report_result(None)
    next(hook)
    try:
        assert logger.asdict(payload, recurse=True) == {
            "inner": {"value": 7},
            "model": {"name": "sample", "count": 2},
            "scalar": 9,
        }
        assert logger.asdict(_Inner(value=7), recurse=False) == {"value": 7}
    finally:
        with pytest.raises(StopIteration):
            next(hook)
    assert logger.asdict is attr.asdict


def test_is_pydantic_model_handles_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def missing_pydantic(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pydantic":
            raise ModuleNotFoundError("No module named 'pydantic'", name="pydantic")
        return real_import(name, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "__import__", missing_pydantic)
        assert allure_mod._is_pydantic_model(123) is False

    def broken_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pydantic":
            raise ModuleNotFoundError("broken", name="something_else")
        return real_import(name, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "__import__", broken_import)
        with pytest.raises(ModuleNotFoundError, match="broken"):
            allure_mod._is_pydantic_model(123)


def test_before_step_call_wraps_step_definition_with_step_context(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_step_context(title: str, params: dict[str, Any]) -> Any:
        calls.append((title, params))

        def decorator(func: Any) -> Any:
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                return ("wrapped", func(*args, **kwargs))

            return wrapper

        return decorator

    monkeypatch.setattr(allure_mod, "StepContext", fake_step_context)
    step = SimpleNamespace(keyword="Given", text="a thing")
    run = SimpleNamespace(require_step=lambda label: step)
    def step_func(value: int) -> int:
        return value + 1

    definition = SimpleNamespace(func=step_func)
    bdd = AllurePytestBDD(MagicMock(), MagicMock())

    bdd.pytest_cuke_before_step_call(object(), run, step_func, {"value": 4}, definition)

    assert calls == [("Given a thing", {"value": 4})]
    assert definition.func(4) == ("wrapped", 5)


def test_before_step_call_is_noop_without_step_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "StepContext", None)
    original = lambda: "original"  # noqa: E731
    definition = SimpleNamespace(func=original)
    bdd = AllurePytestBDD(MagicMock(), MagicMock())

    bdd.pytest_cuke_before_step_call(object(), SimpleNamespace(), None, {}, definition)

    assert definition.func is original


def _scenario_run():
    feature = SimpleNamespace(name="My Feature", rel_filename="features/./my.feature")
    scenario = SimpleNamespace(name="My Scenario")
    run = SimpleNamespace(
        require_feature=lambda label: feature,
        require_scenario=lambda label: scenario,
        active_scenario_run=None,
    )
    return run, feature, scenario


def _install_scenario_fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "TestStepResult", lambda: {"marker": "step-result"})
    monkeypatch.setattr(allure_mod, "md5", lambda value: f"md5:{value}")
    monkeypatch.setattr(allure_mod, "now", lambda: 1234)
    monkeypatch.setattr(allure_mod, "Label", lambda *, name, value: {"name": name, "value": value})
    monkeypatch.setattr(
        allure_mod, "LabelType", SimpleNamespace(FRAMEWORK="framework", LANGUAGE="language", FEATURE="feature")
    )
    monkeypatch.setattr(allure_mod, "platform_label", lambda: "linux")


def test_before_scenario_records_metadata_labels_and_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_scenario_fakes(monkeypatch)
    monkeypatch.setattr(allure_mod, "Parameter", lambda *, name, value: {"name": name, "value": value})
    run, _feature, scenario = _scenario_run()
    node = SimpleNamespace(nodeid="tests/test_feature.py::test_case[1-param]", callspec=SimpleNamespace(params={"x": 1}))
    request = SimpleNamespace(node=node)
    scenario_result = SimpleNamespace()
    test_result = SimpleNamespace(labels=[])
    logger = MagicMock()
    logger.get_test.return_value = scenario_result
    logger.get_item.return_value = test_result
    cache = _FakeCache([(scenario, "scenario-uuid"), (node.nodeid, "test-uuid")])
    bdd = AllurePytestBDD(logger, cache)

    bdd.pytest_cuke_before_scenario(request, run)

    logger.start_step.assert_called_once_with("test-uuid", "scenario-uuid", {"marker": "step-result"})
    assert scenario_result.fullName == "features/my.feature:My Scenario"
    assert scenario_result.name == "My Scenario [1-param]"
    assert scenario_result.start == 1234
    assert scenario_result.historyId == "md5:tests/test_feature.py::test_case[1-param]"
    assert scenario_result.parameters == [{"name": "x", "value": 1}]
    assert test_result.labels == [
        {"name": "framework", "value": "pytest-bdd"},
        {"name": "language", "value": "linux"},
        {"name": "feature", "value": "My Feature"},
    ]
    assert cache.pushed == []


def test_before_scenario_pushes_missing_scenario_cache_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_scenario_fakes(monkeypatch)
    run, _feature, scenario = _scenario_run()
    request = SimpleNamespace(node=SimpleNamespace(nodeid="node-id"))
    scenario_result = SimpleNamespace()
    logger = MagicMock()
    logger.get_test.return_value = scenario_result
    logger.get_item.return_value = SimpleNamespace(labels=[])
    cache = _FakeCache([(request.node.nodeid, "test-uuid")])
    bdd = AllurePytestBDD(logger, cache)

    bdd.pytest_cuke_before_scenario(request, run)

    assert cache.pushed == [scenario]
    logger.start_step.assert_called_once()
    assert logger.start_step.call_args.args[1] == "pushed-1"
    logger.get_test.assert_called_once_with("pushed-1")
    assert scenario_result.parameters is None


@pytest.mark.parametrize("missing", ["TestStepResult", "md5", "now"])
def test_before_scenario_returns_early_without_optional_dependencies(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    _install_scenario_fakes(monkeypatch)
    monkeypatch.setattr(allure_mod, missing, None)
    logger = MagicMock()
    bdd = AllurePytestBDD(logger, MagicMock())

    bdd.pytest_cuke_before_scenario(SimpleNamespace(node=SimpleNamespace(nodeid="id")), SimpleNamespace())

    logger.start_step.assert_not_called()


@pytest.mark.parametrize("missing", ["Label", "LabelType", "platform_label"])
def test_before_scenario_skips_labels_when_any_label_dependency_is_missing(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    _install_scenario_fakes(monkeypatch)
    monkeypatch.setattr(allure_mod, missing, None)
    run, _feature, _scenario = _scenario_run()
    request = SimpleNamespace(node=SimpleNamespace(nodeid="node-id"))
    logger = MagicMock()
    logger.get_test.return_value = SimpleNamespace()
    test_result = SimpleNamespace(labels=[])
    logger.get_item.return_value = test_result
    bdd = AllurePytestBDD(logger, _FakeCache([("node-id", "test-uuid")]))

    bdd.pytest_cuke_before_scenario(request, run)

    assert test_result.labels == []


def test_after_scenario_updates_stop_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "now", lambda: 999)
    scenario = SimpleNamespace(name="Scenario")
    run = SimpleNamespace(
        require_scenario=lambda label: scenario,
        active_scenario_run=scenario,
    )
    scenario_result = SimpleNamespace()
    logger = MagicMock()
    logger.get_item.return_value = scenario_result
    cache = _FakeCache([(scenario, "scenario-uuid")])
    bdd = AllurePytestBDD(logger, cache)

    bdd.pytest_cuke_after_scenario(object(), run)

    assert scenario_result.stop == 999
    logger.stop_step.assert_called_once_with("scenario-uuid")


def test_after_scenario_returns_early_without_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "now", None)
    logger = MagicMock()
    bdd = AllurePytestBDD(logger, MagicMock())

    bdd.pytest_cuke_after_scenario(object(), SimpleNamespace())

    logger.stop_step.assert_not_called()


def test_step_func_lookup_error_marks_scenario_broken(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "Status", SimpleNamespace(BROKEN="broken"))
    scenario = SimpleNamespace(name="Scenario")
    run = SimpleNamespace(
        require_scenario=lambda label: scenario,
        require_step=lambda label: object(),
        active_scenario_run=scenario,
    )
    scenario_result = SimpleNamespace()
    logger = MagicMock()
    logger.get_item.return_value = scenario_result
    cache = _FakeCache([(scenario, "scenario-uuid")])
    bdd = AllurePytestBDD(logger, cache)
    error = LookupError("no step")

    bdd.pytest_cuke_step_func_lookup_error(object(), run, error)

    assert scenario_result.status == "broken"
    assert scenario_result.status_details is error
    logger.stop_step.assert_called_once_with("scenario-uuid")


def test_step_func_lookup_error_returns_early_without_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "Status", None)
    logger = MagicMock()
    bdd = AllurePytestBDD(logger, MagicMock())

    bdd.pytest_cuke_step_func_lookup_error(object(), SimpleNamespace(), LookupError("missing"))

    logger.stop_step.assert_not_called()


def test_get_params_uses_allure_parameter_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "Parameter", lambda *, name, value: {"name": name, "value": value})
    node = SimpleNamespace(callspec=SimpleNamespace(params={"alpha": 1, "beta": "two"}))

    assert AllurePytestBDD.get_params(node) == [
        {"name": "alpha", "value": 1},
        {"name": "beta", "value": "two"},
    ]


def test_get_params_returns_plain_dicts_without_allure_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allure_mod, "Parameter", None)
    node = SimpleNamespace(callspec=SimpleNamespace(params={"alpha": 1}))

    assert AllurePytestBDD.get_params(node) == [{"name": "alpha", "value": 1}]
