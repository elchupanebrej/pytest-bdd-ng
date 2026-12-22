"""Minimal faithful fake of the optional allure-python-commons runtime for unit tests."""

from __future__ import annotations

import dataclasses
import json
import sys
from enum import Enum
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any


class FakeStatus(Enum):
    PASSED = "passed"
    FAILED = "failed"
    BROKEN = "broken"
    SKIPPED = "skipped"
    UNKNOWN = "unknown"


@dataclasses.dataclass
class FakeLabel:
    name: str
    value: str


@dataclasses.dataclass
class FakeParameter:
    name: str
    value: str


@dataclasses.dataclass
class FakeStatusDetails:
    message: str | None = None
    trace: str | None = None


@dataclasses.dataclass
class FakeTestAfterResult:
    name: str
    status: Any
    stage: str
    start: int
    stop: int
    statusDetails: FakeStatusDetails | None = None


class FakeItem:
    def __init__(self, uuid: str) -> None:
        self.uuid = uuid
        self.name: str | None = None
        self.fullName: str | None = None
        self.testCaseId: str | None = None
        self.historyId: str | None = None
        self.titlePath: list[str] = []
        self.description: str | None = None
        self.descriptionHtml: str | None = None
        self.status: Any = None
        self.stage: str | None = None
        self.start: int | None = None
        self.stop: int | None = None
        self.statusDetails: FakeStatusDetails | None = None
        self.labels: list[FakeLabel] = []
        self.parameters: list[FakeParameter] = []
        self.steps: list[FakeItem] = []
        self.attachments: list[dict[str, Any]] = []
        self.children: list[str] = []
        self.befores: list[FakeItem] = []
        self.afters: list[FakeItem] = []


def _serialize(value: Any, filter: Any = None) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {
            key: _serialize(item, filter=filter)
            for key, item in value.items()
            if filter is None or filter(key, item)
        }
    if isinstance(value, (list, tuple)):
        return [_serialize(item, filter=filter) for item in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        pairs = [(field.name, getattr(value, field.name)) for field in dataclasses.fields(value)]
    elif hasattr(value, "__dict__"):
        pairs = list(vars(value).items())
    else:
        return value
    return {
        key: _serialize(item, filter=filter)
        for key, item in pairs
        if filter is None or filter(key, item)
    }


def fake_asdict(value: Any, filter: Any = None) -> Any:
    return _serialize(value, filter=filter)


class _LifecycleContext:
    def __init__(self, item: FakeItem | None, *, error: str | None = None) -> None:
        self._item = item
        self._error = error

    def __enter__(self) -> FakeItem:
        if self._item is None:
            raise KeyError(self._error)
        return self._item

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class FakeAllureLifecycle:
    def __init__(self) -> None:
        self._items: dict[str, FakeItem] = {}
        self.calls: list[tuple[str, Any]] = []

    def _record(self, call_name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((call_name, (args, kwargs)))

    def _existing(self, name: str, uuid: str) -> FakeItem:
        item = self._items.get(uuid)
        if item is None:
            raise KeyError(f"{name}: unknown item {uuid}")
        return item

    def start_container(self, uuid: str) -> _LifecycleContext:
        self._record("start_container", uuid=uuid)
        container = FakeItem(uuid)
        self._items[uuid] = container
        return _LifecycleContext(container)

    def update_container(self, uuid: str) -> _LifecycleContext:
        self._record("update_container", uuid=uuid)
        return _LifecycleContext(self._existing("update_container", uuid))

    def schedule_test_case(self, uuid: str) -> _LifecycleContext:
        self._record("schedule_test_case", uuid=uuid)
        result = FakeItem(uuid)
        self._items[uuid] = result
        return _LifecycleContext(result)

    def update_test_case(self, uuid: str) -> _LifecycleContext:
        self._record("update_test_case", uuid=uuid)
        return _LifecycleContext(self._existing("update_test_case", uuid))

    def start_step(self, *, parent_uuid: str, uuid: str) -> _LifecycleContext:
        self._record("start_step", parent_uuid=parent_uuid, uuid=uuid)
        parent = self._items.get(parent_uuid)
        if parent is None:
            return _LifecycleContext(None, error=f"start_step unknown parent {parent_uuid}")
        step = FakeItem(uuid)
        parent.steps.append(step)
        self._items[uuid] = step
        return _LifecycleContext(step)

    def update_step(self, uuid: str) -> _LifecycleContext:
        self._record("update_step", uuid=uuid)
        return _LifecycleContext(self._existing("update_step", uuid))

    def stop_step(self, uuid: str) -> None:
        self._record("stop_step", uuid=uuid)
        self._existing("stop_step", uuid)

    def _start_fixture(self, kind: str, parent_uuid: str, uuid: str) -> _LifecycleContext:
        self._record(f"start_{kind}_fixture", parent_uuid=parent_uuid, uuid=uuid)
        parent = self._items.get(parent_uuid)
        if parent is None:
            return _LifecycleContext(None, error=f"start_{kind}_fixture unknown parent {parent_uuid}")
        fixture = FakeItem(uuid)
        if kind == "before":
            parent.befores.append(fixture)
        else:
            parent.afters.append(fixture)
        self._items[uuid] = fixture
        return _LifecycleContext(fixture)

    def start_before_fixture(self, *, parent_uuid: str, uuid: str) -> _LifecycleContext:
        return self._start_fixture("before", parent_uuid, uuid)

    def start_after_fixture(self, *, parent_uuid: str, uuid: str) -> _LifecycleContext:
        return self._start_fixture("after", parent_uuid, uuid)

    def update_before_fixture(self, uuid: str) -> _LifecycleContext:
        self._record("update_before_fixture", uuid=uuid)
        return _LifecycleContext(self._existing("update_before_fixture", uuid))

    def update_after_fixture(self, uuid: str) -> _LifecycleContext:
        self._record("update_after_fixture", uuid=uuid)
        return _LifecycleContext(self._existing("update_after_fixture", uuid))

    def stop_before_fixture(self, uuid: str) -> None:
        self._record("stop_before_fixture", uuid=uuid)
        self._existing("stop_before_fixture", uuid)

    def stop_after_fixture(self, uuid: str) -> None:
        self._record("stop_after_fixture", uuid=uuid)
        self._existing("stop_after_fixture", uuid)

    def _attach(
        self,
        *,
        uuid: str,
        name: str,
        attachment_type: Any,
        extension: str,
        parent_uuid: str,
    ) -> str:
        self._record(
            "_attach",
            uuid=uuid,
            name=name,
            attachment_type=attachment_type,
            extension=extension,
            parent_uuid=parent_uuid,
        )
        parent = self._items.get(parent_uuid)
        if parent is None:
            raise KeyError(f"_attach: unknown parent {parent_uuid}")
        file_name = f"{uuid}-attachment.{extension}"
        parent.attachments.append({"name": name, "source": file_name, "type": attachment_type})
        return file_name

    def _get_item(self, *, uuid: str) -> FakeItem | None:
        return self._items.get(uuid)

    def _pop_item(self, *, uuid: str) -> FakeItem | None:
        return self._items.pop(uuid, None)


class FakeAllureFileLogger:
    def __init__(self, output_dir: str) -> None:
        self.output_dir = Path(output_dir)
        self.reported_containers: list[dict[str, Any]] = []
        self.reported_attached_data: list[tuple[bytes, str]] = []
        self.reported_attached_files: list[tuple[str, str]] = []

    def report_container(self, container: FakeItem) -> None:
        data = fake_asdict(container, filter=lambda _key, value: value or value is False)
        self.reported_containers.append(data)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        destination = self.output_dir / f"{container.uuid}-container.json"
        destination.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def report_attached_data(self, *, body: bytes | str, file_name: str) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.reported_attached_data.append((data, file_name))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / file_name).write_bytes(data)

    def report_attached_file(self, *, source: str, file_name: str) -> None:
        self.reported_attached_files.append((source, file_name))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / file_name).write_bytes(Path(source).read_bytes())


class FakePluginManager:
    def __init__(self) -> None:
        self.plugins: list[Any] = []
        self.register_calls: list[Any] = []
        self.unregister_calls: list[Any] = []

    def register(self, plugin: Any) -> None:
        self.plugins.append(plugin)
        self.register_calls.append(plugin)

    def unregister(self, plugin: Any) -> None:
        self.unregister_calls.append(plugin)
        if plugin in self.plugins:
            self.plugins.remove(plugin)


def _hookimpl(function: Any, *args: Any, **kwargs: Any) -> Any:
    return function


class FakeAllureRuntime:
    def __init__(self) -> None:
        self.plugin_manager = FakePluginManager()
        self.lifecycles: list[FakeAllureLifecycle] = []
        self.loggers: list[FakeAllureFileLogger] = []

    @property
    def lifecycle(self) -> FakeAllureLifecycle:
        assert self.lifecycles, "no AllureLifecycle was constructed"
        return self.lifecycles[-1]

    @property
    def logger(self) -> FakeAllureFileLogger:
        assert self.loggers, "no AllureFileLogger was constructed"
        return self.loggers[-1]

    def registered_plugin(self) -> Any:
        assert self.plugin_manager.plugins, "no Allure API hooks were registered"
        return self.plugin_manager.plugins[-1]


def _module(name: str, **attributes: Any) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def install_fake_allure(monkeypatch: Any) -> FakeAllureRuntime:
    runtime = FakeAllureRuntime()

    def make_lifecycle() -> FakeAllureLifecycle:
        lifecycle = FakeAllureLifecycle()
        runtime.lifecycles.append(lifecycle)
        return lifecycle

    def make_logger(output_dir: str) -> FakeAllureFileLogger:
        logger = FakeAllureFileLogger(output_dir)
        runtime.loggers.append(logger)
        return logger

    allure_commons = _module(
        "allure_commons",
        hookimpl=_hookimpl,
        plugin_manager=runtime.plugin_manager,
    )
    lifecycle_module = _module("allure_commons.lifecycle", AllureLifecycle=make_lifecycle)
    logger_module = _module(
        "allure_commons.logger",
        AllureFileLogger=make_logger,
        asdict=fake_asdict,
        INDENT=2,
    )
    model2 = _module(
        "allure_commons.model2",
        Label=FakeLabel,
        Parameter=FakeParameter,
        Status=FakeStatus,
        StatusDetails=FakeStatusDetails,
        TestAfterResult=FakeTestAfterResult,
    )
    allure_commons.lifecycle = lifecycle_module
    allure_commons.logger = logger_module
    allure_commons.model2 = model2
    for name, module in (
        ("allure_commons", allure_commons),
        ("allure_commons.lifecycle", lifecycle_module),
        ("allure_commons.logger", logger_module),
        ("allure_commons.model2", model2),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    return runtime


def block_allure_imports(monkeypatch: Any) -> None:
    for name in ("allure_commons", "allure_commons.lifecycle", "allure_commons.logger", "allure_commons.model2"):
        monkeypatch.setitem(sys.modules, name, None)


class FakeWorkerConfig:
    def __init__(self) -> None:
        self.messages: list[Any] = []
        self.calls: list[dict[str, Any]] = []
        self.hook = SimpleNamespace(pytest_cuke_message=self._record_message)

    def _record_message(self, *, config: Any, message: Any) -> None:
        assert config is self
        self.calls.append({"config": config, "message": message})
        self.messages.append(message)
