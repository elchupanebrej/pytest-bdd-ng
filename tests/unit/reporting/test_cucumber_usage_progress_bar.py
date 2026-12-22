from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytest_cuke import cucumber_progress_bar, cucumber_usage


class _PluginManager:
    def __init__(self, plugin: object | None) -> None:
        self._plugin = plugin

    def get_plugin(self, name: str) -> object | None:
        return self._plugin


class _Config:
    def __init__(
        self,
        *,
        option: object = None,
        ini: object = "",
        plugin: object | None = None,
        rootpath: Path = Path("/workspace/root"),
    ) -> None:
        self._option = option
        self._ini = ini
        self.pluginmanager = _PluginManager(plugin)
        self.rootpath = rootpath

    def getoption(self, name: str, default: object = None) -> object:
        return self._option

    def getini(self, name: str) -> object:
        return self._ini


class _Stream:
    def __init__(self, *, fileno: int = 5, isatty: bool = True) -> None:
        self._fileno = fileno
        self._isatty = isatty

    def fileno(self) -> int:
        return self._fileno

    def isatty(self) -> bool:
        return self._isatty


def _terminal_plugin(stream: object) -> SimpleNamespace:
    return SimpleNamespace(_tw=SimpleNamespace(_file=stream))


def _adapter_text(request: object) -> str:
    return request.command[3]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("plugin", "expected"),
    [
        (None, False),
        (SimpleNamespace(isatty=lambda: True), True),
        (SimpleNamespace(isatty=lambda: False), False),
        (SimpleNamespace(isatty=True), True),
        (SimpleNamespace(isatty=False), False),
        (_terminal_plugin(_Stream(isatty=True)), True),
        (_terminal_plugin(_Stream(isatty=False)), False),
        (_terminal_plugin(object()), False),
        (SimpleNamespace(), False),
    ],
)
def test_usage_terminal_detection_controls_tty_layout(plugin: object, expected: bool) -> None:
    config = _Config(option="-", plugin=plugin)
    (request,) = cucumber_usage.selected_usage_formatter_requests(config)
    assert f"const useTtyLayout = {str(expected).lower()};" in _adapter_text(request)


@pytest.mark.parametrize(
    ("plugin", "expected"),
    [
        (None, False),
        (SimpleNamespace(isatty=lambda: True), True),
        (SimpleNamespace(isatty=lambda: False), False),
        (SimpleNamespace(isatty=True), True),
        (SimpleNamespace(isatty=False), False),
        (_terminal_plugin(_Stream(isatty=True)), True),
        (_terminal_plugin(_Stream(isatty=False)), False),
        (_terminal_plugin(object()), False),
        (SimpleNamespace(), False),
    ],
)
def test_progress_bar_terminal_detection_controls_tty_layout(plugin: object, expected: bool) -> None:
    config = _Config(option=True, plugin=plugin)
    (request,) = cucumber_progress_bar.selected_progress_bar_formatter_requests(config)
    assert f"const useTtyLayout = {str(expected).lower()};" in _adapter_text(request)


@pytest.mark.parametrize(
    ("plugin", "terminal_size", "env_columns", "expected"),
    [
        (
            _terminal_plugin(_Stream()),
            SimpleNamespace(columns=120),
            None,
            120,
        ),
        (
            _terminal_plugin(_Stream()),
            OSError("not a terminal"),
            "99",
            99,
        ),
        (
            _terminal_plugin(_Stream()),
            ValueError("bad fd"),
            None,
            80,
        ),
        (
            _terminal_plugin(_Stream()),
            SimpleNamespace(columns=0),
            "0",
            80,
        ),
        (
            _terminal_plugin(_Stream()),
            SimpleNamespace(columns=-3),
            "negative",
            80,
        ),
        (
            _terminal_plugin(object()),
            None,
            "77",
            77,
        ),
        (
            None,
            None,
            "not-a-number",
            80,
        ),
        (
            None,
            None,
            None,
            80,
        ),
    ],
)
def test_usage_terminal_columns_prefers_terminal_size_then_columns_then_default(
    plugin: object,
    terminal_size: object,
    env_columns: str | None,
    expected: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if env_columns is None:
        monkeypatch.delenv("COLUMNS", raising=False)
    else:
        monkeypatch.setenv("COLUMNS", env_columns)

    if isinstance(terminal_size, Exception):

        def raising_get_terminal_size(fd: int) -> os.terminal_size:
            raise terminal_size

        monkeypatch.setattr(cucumber_usage.os, "get_terminal_size", raising_get_terminal_size)
    else:
        monkeypatch.setattr(
            cucumber_usage.os,
            "get_terminal_size",
            lambda fd: terminal_size,
        )

    config = _Config(option="-", plugin=plugin)
    (request,) = cucumber_usage.selected_usage_formatter_requests(config)
    assert f"const terminalColumns = {expected};" in _adapter_text(request)


@pytest.mark.parametrize(
    ("plugin", "terminal_size", "env_columns", "expected"),
    [
        (
            _terminal_plugin(_Stream()),
            SimpleNamespace(columns=120),
            None,
            120,
        ),
        (
            _terminal_plugin(_Stream()),
            OSError("not a terminal"),
            "99",
            99,
        ),
        (
            _terminal_plugin(_Stream()),
            ValueError("bad fd"),
            None,
            80,
        ),
        (
            _terminal_plugin(_Stream()),
            SimpleNamespace(columns=0),
            "0",
            80,
        ),
        (
            _terminal_plugin(object()),
            None,
            "77",
            77,
        ),
        (
            None,
            None,
            "not-a-number",
            80,
        ),
        (
            None,
            None,
            None,
            80,
        ),
    ],
)
def test_progress_bar_terminal_columns_prefers_terminal_size_then_columns_then_default(
    plugin: object,
    terminal_size: object,
    env_columns: str | None,
    expected: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if env_columns is None:
        monkeypatch.delenv("COLUMNS", raising=False)
    else:
        monkeypatch.setenv("COLUMNS", env_columns)

    if isinstance(terminal_size, Exception):

        def raising_get_terminal_size(fd: int) -> os.terminal_size:
            raise terminal_size

        monkeypatch.setattr(cucumber_progress_bar.os, "get_terminal_size", raising_get_terminal_size)
    else:
        monkeypatch.setattr(
            cucumber_progress_bar.os,
            "get_terminal_size",
            lambda fd: terminal_size,
        )

    config = _Config(option=True, plugin=plugin)
    (request,) = cucumber_progress_bar.selected_progress_bar_formatter_requests(config)
    assert f"const terminalColumns = {expected};" in _adapter_text(request)


def test_usage_selection_reads_option_and_ini_and_builds_terminal_request() -> None:
    assert cucumber_usage.usage_formatter_selected(_Config(option=None, ini="")) is False
    assert cucumber_usage.selected_usage_formatter_requests(_Config(option=None, ini="")) == ()

    config = _Config(option="-", ini="from-ini.txt", plugin=SimpleNamespace(isatty=True), rootpath=Path("/repo"))
    assert cucumber_usage.usage_formatter_selected(config) is True
    (request,) = cucumber_usage.selected_usage_formatter_requests(config)

    assert request.name == "cucumber-usage"
    assert request.output_path is None
    assert request.bypass_capture is True
    assert request.working_directory == Path("/repo")
    assert request.required_executables == ("node", "npm")
    assert request.required_npm_packages == ("@cucumber/cucumber",)
    assert request.timeout_seconds == 30.0
    assert request.command[:3] == ("node", "--input-type=module", "-e")
    assert "const useTtyLayout = true;" in request.command[3]
    assert "No step definitions" in request.command[3]


def test_usage_selection_reads_ini_file_path_and_disables_tty_layout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("COLUMNS", raising=False)
    config = _Config(
        option=None,
        ini=str(tmp_path / "usage.txt"),
        plugin=SimpleNamespace(isatty=True),
        rootpath=tmp_path,
    )
    assert cucumber_usage.usage_formatter_selected(config) is True

    (request,) = cucumber_usage.selected_usage_formatter_requests(config)

    assert request.output_path == tmp_path / "usage.txt"
    assert request.bypass_capture is False
    assert request.working_directory == tmp_path
    assert "const useTtyLayout = false;" in request.command[3]
    assert "const terminalColumns = 80;" in request.command[3]


def test_usage_selection_treats_non_string_and_empty_options_as_disabled() -> None:
    assert cucumber_usage.usage_formatter_selected(_Config(option=5, ini="from-ini.txt")) is False
    assert cucumber_usage.selected_usage_formatter_requests(_Config(option=5, ini="from-ini.txt")) == ()
    assert cucumber_usage.usage_formatter_selected(_Config(option="", ini="from-ini.txt")) is False


def test_progress_bar_selection_reads_option_and_ini_and_builds_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("COLUMNS", raising=False)
    assert cucumber_progress_bar.progress_bar_formatter_selected(_Config(option=None, ini=False)) is False
    assert cucumber_progress_bar.selected_progress_bar_formatter_requests(_Config(option=None, ini=False)) == ()

    ini_config = _Config(option=None, ini=True, rootpath=tmp_path)
    assert cucumber_progress_bar.progress_bar_formatter_selected(ini_config) is True
    (ini_request,) = cucumber_progress_bar.selected_progress_bar_formatter_requests(ini_config)
    assert ini_request.name == "cucumber-progress-bar"
    assert ini_request.bypass_capture is True
    assert ini_request.output_path is None
    assert ini_request.working_directory == tmp_path
    assert ini_request.required_executables == ("node",)
    assert ini_request.required_npm_packages == ("@cucumber/pretty-formatter",)
    assert ini_request.timeout_seconds == 15.0
    assert ini_request.command[:3] == ("node", "--input-type=module", "-e")
    assert "const useTtyLayout = false;" in ini_request.command[3]

    option_disabled = _Config(option=False, ini=True)
    assert cucumber_progress_bar.progress_bar_formatter_selected(option_disabled) is False

    option_enabled = _Config(option=True, ini=False, plugin=SimpleNamespace(isatty=True))
    assert cucumber_progress_bar.progress_bar_formatter_selected(option_enabled) is True
    (request,) = cucumber_progress_bar.selected_progress_bar_formatter_requests(option_enabled)
    assert "const useTtyLayout = true;" in request.command[3]
    assert "const terminalColumns = 80;" in request.command[3]
