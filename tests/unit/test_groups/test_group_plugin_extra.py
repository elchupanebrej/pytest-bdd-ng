from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from _pytest.outcomes import Failed

from pytest_cuke.test_groups import plugin as groups_plugin
from pytest_cuke.test_groups.assignment import TestGroupAssignment, TestGroupAssignmentSource
from pytest_cuke.test_groups.barrier import TestGroupBarrierTimeout
from pytest_cuke.test_groups.plugin import TestGroupPlugin, _is_local_xdist_spec, _test_group_state_dir
from pytest_cuke.test_groups.transport import BarrierSnapshot


class _FakeConfig:
    def __init__(
        self,
        rootpath: Path,
        *,
        inis: dict[str, object] | None = None,
        option: dict[str, object] | None = None,
        workerinput: object = ...,
    ) -> None:
        self.rootpath = rootpath
        self._inis: dict[str, object] = {
            "cuke_test_group_order": [],
            "cuke_test_group_default": "",
            "cuke_test_group_paths": [],
            "cuke_test_group_barrier_timeout": "60",
            "cuke_test_group_relay": "",
            "markers": [],
        }
        self._inis.update(inis or {})
        option_values = {"dist": None, "tx": None}
        option_values.update(option or {})
        self.option = SimpleNamespace(**option_values)
        if workerinput is not ...:
            self.workerinput = workerinput
        self.warnings: list[pytest.PytestWarning] = []
        self.markers_added: list[tuple[str, str]] = []
        self.pluginmanager = SimpleNamespace(getplugin=lambda name: None)

    def getini(self, name: str) -> object:
        return self._inis[name]

    def addinivalue_line(self, name: str, line: str) -> None:
        self.markers_added.append((name, line))
        if name == "markers":
            self._inis["markers"] = [*self._inis["markers"], line]  # type: ignore[list-item]

    def issue_config_time_warning(self, warning: pytest.PytestWarning, stacklevel: int = 0) -> None:
        self.warnings.append(warning)


class _Item:
    def __init__(
        self,
        nodeid: str,
        path: Path | None = None,
        *,
        own_markers: list[object] | None = None,
        chain: list[object] | None = None,
        fspath: Path | None = None,
    ) -> None:
        self.nodeid = nodeid
        self.path = path
        self.fspath = fspath if fspath is not None else path
        self.own_markers = list(own_markers or [])
        self.chain = list(chain or [])
        self.added_markers: list[object] = []
        self.existing_markers: dict[str, object] = {}

    def listchain(self) -> list[object]:
        return [self, *self.chain]

    def get_closest_marker(self, name: str) -> object | None:
        return self.existing_markers.get(name)

    def add_marker(self, marker: object) -> None:
        self.added_markers.append(marker)
        if isinstance(marker, str):
            self.existing_markers[marker] = marker


def _plugin(root: Path, **kwargs: object) -> TestGroupPlugin:
    config = _FakeConfig(root, **kwargs)
    return TestGroupPlugin(config)


def test_plugin_init_registers_missing_markers_and_reports_config_warnings(tmp_path: Path) -> None:
    config = _FakeConfig(
        tmp_path,
        inis={
            "cuke_test_group_order": ["unit", "integration", "unit"],
            "cuke_test_group_default": "missing",
            "cuke_test_group_paths": ["tests/unit/** = integration", "malformed"],
            "markers": ["unit: existing"],
        },
    )

    plugin = TestGroupPlugin(config)

    assert plugin.group_configuration.order == ("unit", "integration")
    assert plugin.group_configuration.default_group == "unit"
    assert len(plugin.group_configuration.warnings) == 3
    assert len(config.warnings) == 3
    assert all(isinstance(warning, pytest.PytestWarning) for warning in config.warnings)
    assert config.markers_added == [("markers", "integration: pytest-cuke suite test group")]
    assert plugin._worker is False
    assert plugin._xdist_workers_configured is False
    assert plugin._shutdown_published is False
    assert plugin.barrier is None and plugin.relay is None and plugin.assignments == {}


def test_plugin_init_uses_pytest_warning_when_config_has_no_warning_hook(tmp_path: Path) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit", "unit"]})
    config.issue_config_time_warning = None  # type: ignore[method-assign]

    with pytest.warns(pytest.PytestWarning, match="Duplicate test group"):
        plugin = TestGroupPlugin(config)

    assert plugin.group_configuration.order == ("unit",)


def test_plugin_init_rejects_invalid_group_configuration(tmp_path: Path) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"], "cuke_test_group_barrier_timeout": "nope"})

    with pytest.raises(pytest.UsageError, match="cuke_test_group_barrier_timeout"):
        TestGroupPlugin(config)


@pytest.mark.parametrize(
    ("option", "relay", "raises"),
    [
        ({"dist": "each"}, "", True),
        ({"tx": "ssh"}, "", True),
        ({"tx": ("popen", "ssh")}, "", True),
        ({"tx": "popen"}, "", False),
        ({"tx": (" ", "popen --tx")}, "", False),
        ({"tx": "ssh"}, "127.0.0.1:8889", False),
        ({"dist": None, "tx": None}, "", False),
    ],
)
def test_plugin_rejects_unsupported_xdist_modes(
    tmp_path: Path, option: dict[str, object], relay: str, raises: bool
) -> None:
    config = _FakeConfig(
        tmp_path,
        inis={"cuke_test_group_order": ["unit"], "cuke_test_group_relay": relay},
        option=option,
    )

    if raises:
        with pytest.raises(pytest.UsageError, match="pytest-xdist"):
            TestGroupPlugin(config)
    else:
        assert TestGroupPlugin(config).group_configuration.enabled is True


def test_plugin_configure_starts_relay_and_unconfigure_stops_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, str, str]] = []
    stops: list[bool] = []

    class FakeRelay:
        def stop(self) -> None:
            stops.append(True)

    def fake_start_relay(port: int, *, credential: str, host: str = "") -> FakeRelay:
        calls.append((port, credential, host))
        return FakeRelay()

    monkeypatch.setattr(groups_plugin, "start_relay", fake_start_relay)
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"], "cuke_test_group_relay": "127.0.0.1:9999"})
    plugin = TestGroupPlugin(config)

    plugin.pytest_configure(config)

    assert len(calls) == 1
    assert calls[0][0] == 9999 and calls[0][2] == "127.0.0.1"
    assert plugin.relay_credential == calls[0][1] and plugin.relay_credential
    assert isinstance(plugin.relay, FakeRelay)

    plugin.pytest_unconfigure(config)
    assert plugin.relay is None and stops == [True]

    plugin.pytest_unconfigure(config)
    assert stops == [True]


def test_plugin_configure_reports_relay_bind_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_start(port: int, *, credential: str, host: str = ""):
        raise OSError("address in use")

    monkeypatch.setattr(groups_plugin, "start_relay", failing_start)
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"], "cuke_test_group_relay": "127.0.0.1:9998"})
    plugin = TestGroupPlugin(config)

    with pytest.raises(pytest.UsageError, match=r"cannot bind port 9998.*127.0.0.1:9998"):
        plugin.pytest_configure(config)


def test_plugin_configure_skips_relay_for_worker_disabled_or_no_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(groups_plugin, "start_relay", lambda *a, **k: calls.append("start"))
    configs = [
        _FakeConfig(tmp_path, inis={"cuke_test_group_order": []}),
        _FakeConfig(
            tmp_path,
            inis={"cuke_test_group_order": ["unit"], "cuke_test_group_relay": "127.0.0.1:9997"},
            workerinput={},
        ),
        _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"], "cuke_test_group_relay": ""}),
    ]

    for config in configs:
        plugin = TestGroupPlugin(config)
        plugin.pytest_configure(config)
        assert plugin.relay is None

    assert calls == []


def test_plugin_session_lifecycle_and_shutdown_suppresses_filesystem_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"]})
    plugin = TestGroupPlugin(config)
    session = SimpleNamespace(shouldstop=False, shouldfail=False)

    plugin.pytest_sessionstart(session)
    assert plugin._session is session

    plugin.pytest_sessionfinish(session, 0)
    assert plugin._shutdown_published is False

    class FailingState:
        def __init__(self, *args: object, **kwargs: object) -> None:
            raise OSError("disk full")

    monkeypatch.setattr(groups_plugin, "FilesystemBarrierState", FailingState)
    plugin._xdist_workers_configured = True
    plugin._state_dir = tmp_path / "state"

    plugin.pytest_sessionfinish(session, 1)

    assert plugin._shutdown_published is True


def test_plugin_shutdown_without_relay_or_state_dir_still_marks_published(tmp_path: Path) -> None:
    plugin = TestGroupPlugin(_FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"]}))
    plugin._worker = False
    plugin._xdist_workers_configured = True
    plugin._state_dir = None
    plugin.relay = None

    plugin.pytest_sessionfinish(SimpleNamespace(), 0)

    assert plugin._shutdown_published is True


def test_plugin_configure_node_shares_identity_and_respects_early_returns(tmp_path: Path) -> None:
    disabled_config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": []})
    disabled = TestGroupPlugin(disabled_config)
    disabled_node = SimpleNamespace(workerinput={})
    disabled.pytest_configure_node(disabled_node)
    assert disabled_node.workerinput == {}

    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"]})
    plugin = TestGroupPlugin(config)
    bad_node = SimpleNamespace(workerinput="not-a-dict")
    plugin.pytest_configure_node(bad_node)
    assert bad_node.workerinput == "not-a-dict"
    assert plugin._xdist_workers_configured is False

    node = SimpleNamespace(workerinput={})
    plugin.pytest_configure_node(node)

    assert node.workerinput == {"cuke_test_group_run_id": plugin.run_id}
    assert plugin._state_dir == tmp_path / ".pytest_cache" / "pytest-cuke-test-groups" / plugin.run_id
    assert plugin._xdist_workers_configured is True


def test_plugin_testnodedown_reports_dead_worker_pending_receipts(tmp_path: Path) -> None:
    marked: list[tuple[str, str]] = []
    output: list[tuple[str, bool]] = []
    snapshot = BarrierSnapshot(
        manifest={"groups": ["unit"], "items": [{"nodeid": "tests/test_a.py::test_a", "group": "unit", "ordinal": 0}]},
        receipts={},
        owners={"tests/test_a.py::test_a": "gw0"},
        dead_workers=("gw0",),
        shutdown=False,
    )
    relay = SimpleNamespace(
        state=SimpleNamespace(
            mark_worker_down=lambda worker, detail: marked.append((worker, detail)),
            snapshot=lambda: snapshot,
        )
    )
    plugin = object.__new__(TestGroupPlugin)
    plugin.relay = relay
    plugin.config = SimpleNamespace(
        pluginmanager=SimpleNamespace(
            getplugin=lambda name: SimpleNamespace(write_line=lambda text, *, red: output.append((text, red)))
        )
    )
    plugin.pytest_testnodedown(SimpleNamespace(workerid="gw0"), RuntimeError("boom"))
    assert marked == [("gw0", "boom")]
    assert len(output) == 1 and output[0][1] is True
    assert "gw0" in output[0][0] and "tests/test_a.py::test_a" in output[0][0]

    marked.clear()
    plugin.pytest_testnodedown(SimpleNamespace(workerid=None, gateway=SimpleNamespace(id="gw1")), None)
    assert marked == [("gw1", "")]

    marked.clear()
    plugin.pytest_testnodedown(SimpleNamespace(workerid="", gateway=None), RuntimeError("x"))
    assert marked == []

    plugin.relay = None
    plugin.pytest_testnodedown(SimpleNamespace(workerid="gw0"), RuntimeError("x"))
    assert marked == []

    plugin.relay = relay
    empty_snapshot = SimpleNamespace(
        state=SimpleNamespace(
            mark_worker_down=lambda worker, detail: marked.append((worker, detail)),
            snapshot=lambda: BarrierSnapshot(manifest=None, receipts={}),
        )
    )
    plugin.relay = empty_snapshot
    plugin.pytest_testnodedown(SimpleNamespace(workerid="gw0"), RuntimeError("x"))
    assert marked == [("gw0", "x")]
    assert len(output) == 1

    plugin.relay = relay
    plugin.config.pluginmanager = SimpleNamespace(getplugin=lambda name: None)
    plugin.pytest_testnodedown(SimpleNamespace(workerid="gw0"), RuntimeError("y"))
    assert len(output) == 1


def test_plugin_collection_modifyitems_adds_missing_group_markers(tmp_path: Path) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit", "integration"], "cuke_test_group_default": "unit"})
    plugin = TestGroupPlugin(config)
    first = _Item("tests/unit/test_one.py::test_one", tmp_path / "tests/unit/test_one.py")
    second = _Item("tests/integration/test_two.py::test_two", tmp_path / "tests/integration/test_two.py")
    second.existing_markers["integration"] = "already marked"
    session = SimpleNamespace(items=[first, second])

    generator = plugin.pytest_collection_modifyitems(session, config, [first, second])
    next(generator)
    with pytest.raises(StopIteration):
        next(generator)

    assert plugin.assignments[first.nodeid].group == "unit"
    assert plugin.assignments[second.nodeid].group == "integration"
    assert first.added_markers == ["unit"]
    assert second.added_markers == []


def test_plugin_collection_modifyitems_yields_and_returns_when_disabled(tmp_path: Path) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": []})
    plugin = TestGroupPlugin(config)
    item = _Item("tests/unit/test_one.py::test_one", tmp_path / "tests/unit/test_one.py")

    assert list(plugin.pytest_collection_modifyitems(SimpleNamespace(items=[item]), config, [item])) == [None]
    assert plugin.assignments == {} and item.added_markers == []


def test_plugin_collection_finish_sorts_controller_items_and_returns_for_disabled(tmp_path: Path) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit", "integration"], "cuke_test_group_default": "unit"})
    plugin = TestGroupPlugin(config)
    later = _Item("later")
    earlier = _Item("earlier")
    plugin.assignments = {
        "later": TestGroupAssignment(
            nodeid="later", group="integration", ordinal=1, source=TestGroupAssignmentSource.DEFAULT
        ),
        "earlier": TestGroupAssignment(
            nodeid="earlier", group="unit", ordinal=0, source=TestGroupAssignmentSource.DEFAULT
        ),
    }
    session = SimpleNamespace(items=[later, earlier])

    plugin.pytest_collection_finish(session)

    assert [item.nodeid for item in session.items] == ["earlier", "later"]
    assert plugin.barrier is None

    disabled_config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": []})
    disabled = TestGroupPlugin(disabled_config)
    disabled.pytest_collection_finish(session)
    assert [item.nodeid for item in session.items] == ["earlier", "later"]

    empty_worker_config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"]}, workerinput={})
    empty_worker = TestGroupPlugin(empty_worker_config)
    empty_worker.pytest_collection_finish(SimpleNamespace(items=[]))
    assert empty_worker.barrier is None


def test_plugin_collection_finish_worker_uses_relay_or_filesystem_barrier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, ...]] = []

    class FakeBarrier:
        @classmethod
        def for_relay(cls, relay, *, timeout, groups, worker_id, credential):
            calls.append(("relay", relay, timeout, groups, worker_id, credential))
            return SimpleNamespace(initialize=lambda assignments: calls.append(("initialized", tuple(assignments))))

        @classmethod
        def for_state_directory(cls, state_dir, *, timeout, groups):
            calls.append(("state", state_dir, timeout, groups))
            return SimpleNamespace(initialize=lambda assignments: calls.append(("initialized", tuple(assignments))))

    monkeypatch.setattr(groups_plugin, "TestGroupBarrier", FakeBarrier)
    item = _Item("tests/unit/test_a.py::test_a")
    assignment = TestGroupAssignment(
        nodeid=item.nodeid, group="unit", ordinal=0, source=TestGroupAssignmentSource.DIRECTORY
    )

    relay_config = _FakeConfig(
        tmp_path,
        inis={"cuke_test_group_order": ["unit", "integration"], "cuke_test_group_relay": "127.0.0.1:8888"},
        workerinput={"cuke_test_group_relay_credential": "credential", "workerid": "gw0"},
    )
    relay_plugin = TestGroupPlugin(relay_config)
    relay_plugin.assignments[item.nodeid] = assignment
    session = SimpleNamespace(items=[item])
    relay_plugin.pytest_collection_finish(session)

    assert calls[0] == ("relay", ("127.0.0.1", 8888), 60.0, ("unit", "integration"), "gw0", "credential")
    assert calls[1][0] == "initialized"
    assert relay_plugin.barrier is not None

    calls.clear()
    state_config = _FakeConfig(
        tmp_path,
        inis={"cuke_test_group_order": ["unit"], "cuke_test_group_barrier_timeout": "12.5"},
        workerinput={"cuke_test_group_run_id": "run-42"},
    )
    state_plugin = TestGroupPlugin(state_config)
    state_plugin.assignments[item.nodeid] = assignment
    state_plugin.pytest_collection_finish(SimpleNamespace(items=[item]))

    assert calls[0] == (
        "state",
        tmp_path / ".pytest_cache" / "pytest-cuke-test-groups" / "run-42",
        12.5,
        ("unit",),
    )
    assert calls[1][0] == "initialized"
    assert state_plugin.barrier is not None

    for config, message in (
        (
            _FakeConfig(
                tmp_path,
                inis={"cuke_test_group_order": ["unit"], "cuke_test_group_relay": "127.0.0.1:8887"},
                workerinput={},
            ),
            "relay credential",
        ),
        (
            _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit"]}, workerinput={}),
            "barrier ID",
        ),
    ):
        plugin = TestGroupPlugin(config)
        plugin.assignments[item.nodeid] = assignment
        with pytest.raises(pytest.UsageError, match=message):
            plugin.pytest_collection_finish(SimpleNamespace(items=[item]))


def test_plugin_runtest_setup_claims_items_and_handles_early_group_and_timeout(tmp_path: Path) -> None:
    plugin = object.__new__(TestGroupPlugin)
    plugin.assignments = {}
    plugin.barrier = None
    plugin.pytest_runtest_setup(SimpleNamespace(nodeid="any"))

    claims: list[str] = []
    waited: list[object] = []
    assignments = [
        TestGroupAssignment(
            nodeid="unit-item", group="unit", ordinal=0, source=TestGroupAssignmentSource.DIRECTORY
        ),
        TestGroupAssignment(
            nodeid="integration-item", group="integration", ordinal=1, source=TestGroupAssignmentSource.DIRECTORY
        ),
    ]
    plugin.assignments = {item.nodeid: item for item in assignments}
    plugin.barrier = SimpleNamespace(claim=claims.append, wait_for_earlier_groups=waited.append)

    plugin.pytest_runtest_setup(SimpleNamespace(nodeid="unit-item"))
    assert claims == ["unit-item"] and waited == []

    def timeout(_assignment):
        raise TestGroupBarrierTimeout("timed out waiting")

    plugin.barrier = SimpleNamespace(claim=claims.append, wait_for_earlier_groups=timeout)
    with pytest.raises(Failed, match="timed out waiting"):
        plugin.pytest_runtest_setup(SimpleNamespace(nodeid="integration-item"))
    assert claims == ["unit-item", "integration-item"]


def test_plugin_assignment_for_uses_item_and_conftest_markers_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _FakeConfig(tmp_path, inis={"cuke_test_group_order": ["unit", "integration"], "cuke_test_group_default": "unit"})
    plugin = TestGroupPlugin(config)

    conftest_item = _Item(
        "conftest",
        tmp_path / "tests/unit/test_a.py",
        chain=[SimpleNamespace(own_markers=[SimpleNamespace(name="integration")])],
    )
    assigned = plugin._assignment_for(conftest_item)
    assert assigned.group == "integration"
    assert assigned.source is TestGroupAssignmentSource.CONFTEST_MARKER

    item_marker = _Item(
        "item-marker",
        tmp_path / "tests/unit/test_b.py",
        own_markers=[SimpleNamespace(name="integration")],
    )
    assigned = plugin._assignment_for(item_marker)
    assert assigned.group == "integration"
    assert assigned.source is TestGroupAssignmentSource.ITEM_MARKER

    fspath_item = _Item("fspath", path=None, fspath=tmp_path / "tests/unit/test_c.py")
    assigned = plugin._assignment_for(fspath_item)
    assert assigned.group == "unit"
    assert assigned.source is TestGroupAssignmentSource.DIRECTORY

    outside = _Item("outside", path=Path("/outside/root/test_outside.py"))
    assigned = plugin._assignment_for(outside)
    assert assigned.group == "unit"
    assert assigned.source is TestGroupAssignmentSource.DEFAULT

    existing = TestGroupAssignment(
        nodeid="existing", group="integration", ordinal=1, source=TestGroupAssignmentSource.DEFAULT
    )
    plugin.assignments["existing"] = existing
    assert plugin._assignment_for(SimpleNamespace(nodeid="existing")) is existing

    monkeypatch.setattr(groups_plugin, "assign_test_group", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="Enabled test-group configuration produced no assignment"):
        plugin._assignment_for(_Item("missing-assignment", tmp_path / "tests/unit/test_missing.py"))


def test_xdist_spec_detection_and_state_dir_sanitization(tmp_path: Path) -> None:
    assert _is_local_xdist_spec(SimpleNamespace(popen=True)) is True
    assert _is_local_xdist_spec(SimpleNamespace(popen=False)) is False
    assert _is_local_xdist_spec("popen --tx") is True
    assert _is_local_xdist_spec("execnet='popen --tx'") is True
    assert _is_local_xdist_spec("execnet='ssh'") is False
    assert _is_local_xdist_spec("ssh") is False

    config = _FakeConfig(tmp_path)
    assert _test_group_state_dir(config, "../a b") == (
        tmp_path / ".pytest_cache" / "pytest-cuke-test-groups" / ".._a_b"
    )
