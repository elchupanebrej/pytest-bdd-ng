from __future__ import annotations

import builtins
from types import SimpleNamespace

import pytest

from pytest_cuke import utils
from pytest_cuke.utils import (
    DefaultMapping,
    Empty,
    IdGenerator,
    _itemgetter,
    get_caller_module_path,
    getitemdefault,
    inject_fixture,
    is_local_url,
    is_url_parsable,
)


def test_get_caller_module_path_returns_the_calling_file() -> None:
    assert get_caller_module_path().endswith("test_utils_extra.py")


def test_inject_fixture_is_a_noop_when_pytest_fixture_internals_are_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def blocked_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "_pytest.fixtures":
            raise ImportError("fixtures unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)

    assert inject_fixture(object(), "fixture", 1) is None


def test_inject_fixture_falls_back_to_legacy_fixture_def_and_cleans_up(monkeypatch: pytest.MonkeyPatch) -> None:
    import _pytest.fixtures

    created = []

    class LegacyFixtureDef:
        def __init__(self, *args: object, **kwargs: object) -> None:
            if kwargs.get("_ispytest"):
                raise TypeError("legacy constructor")
            self.args = args
            self.kwargs = kwargs
            self.cached_result = None
            created.append(self)

    monkeypatch.setattr(_pytest.fixtures, "FixtureDef", LegacyFixtureDef)
    finalizers = []
    request = SimpleNamespace(
        config=object(),
        _fixturemanager=SimpleNamespace(_arg2fixturedefs={}),
        _fixture_defs={},
        fixturenames=[],
        _pyfuncitem=SimpleNamespace(_fixtureinfo=SimpleNamespace(names_closure=[])),
        addfinalizer=finalizers.append,
    )

    inject_fixture(request, "fixture", 42)

    fd = created[-1]
    assert fd.cached_result == (42, 0, None)
    assert request._fixture_defs["fixture"] is fd
    assert request._fixturemanager._arg2fixturedefs["fixture"] == [fd]
    assert request._pyfuncitem._fixtureinfo.names_closure == ["fixture"]

    finalizers[0]()

    assert "fixture" not in request._fixture_defs
    assert request._fixturemanager._arg2fixturedefs["fixture"] == []
    assert request._pyfuncitem._fixtureinfo.names_closure == []


def test_inject_fixture_restores_previous_fixture_and_keeps_existing_fixture_name(monkeypatch: pytest.MonkeyPatch) -> None:
    import _pytest.fixtures

    created = []

    class RuntimeFixtureDef:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self.args = args
            self.kwargs = kwargs
            self.cached_result = None
            created.append(self)

    monkeypatch.setattr(_pytest.fixtures, "FixtureDef", RuntimeFixtureDef)
    old_fd = object()
    finalizers = []
    request = SimpleNamespace(
        config=object(),
        _fixturemanager=SimpleNamespace(_arg2fixturedefs={"fixture": []}),
        _fixture_defs={"fixture": old_fd},
        fixturenames=["fixture"],
        addfinalizer=finalizers.append,
    )

    inject_fixture(request, "fixture", "value")

    fd = created[-1]
    assert request._fixture_defs["fixture"] is fd
    assert request._fixturemanager._arg2fixturedefs["fixture"] == [fd]

    finalizers[0]()

    assert request._fixture_defs["fixture"] is old_fd
    assert request._fixturemanager._arg2fixturedefs["fixture"] == []


def test_inject_fixture_tolerates_requests_without_optional_fixture_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    import _pytest.fixtures

    class MinimalFixtureDef:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self.cached_result = None

    monkeypatch.setattr(_pytest.fixtures, "FixtureDef", MinimalFixtureDef)
    finalizers = []
    request = SimpleNamespace(config=object(), fixturenames=[], addfinalizer=finalizers.append)

    inject_fixture(request, "fixture", 1)
    finalizers[0]()

    assert request.fixturenames == []


def test_inject_fixture_finalizer_skips_missing_definition_and_closure_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import _pytest.fixtures

    class MinimalFixtureDef:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self.cached_result = None

    monkeypatch.setattr(_pytest.fixtures, "FixtureDef", MinimalFixtureDef)
    sentinel = object()
    finalizers = []
    request = SimpleNamespace(
        config=object(),
        _fixturemanager=SimpleNamespace(_arg2fixturedefs={"fixture": [sentinel]}),
        _fixture_defs={},
        fixturenames=[],
        _pyfuncitem=SimpleNamespace(_fixtureinfo=SimpleNamespace(names_closure=[])),
        addfinalizer=finalizers.append,
    )

    inject_fixture(request, "fixture", 1)
    fd = request._fixture_defs["fixture"]
    request._fixturemanager._arg2fixturedefs["fixture"].remove(fd)
    request._pyfuncitem._fixtureinfo.names_closure.remove("fixture")

    finalizers[0]()

    assert request._fixturemanager._arg2fixturedefs["fixture"] == [sentinel]
    assert request._pyfuncitem._fixtureinfo.names_closure == []
    assert "fixture" not in request._fixture_defs


def test_default_mapping_callable_intercessor_caches_values() -> None:
    mapping = DefaultMapping({...: lambda key: f"value-{key}"})

    assert mapping["missing"] == "value-missing"
    assert mapping["missing"] == "value-missing"
    assert mapping["missing"] is not None
    assert DefaultMapping({...: ...})["key"] == "key"
    with pytest.raises(KeyError):
        DefaultMapping({...: DefaultMapping.Skip})["missing"]


def test_itemgetter_handles_empty_single_and_multiple_keys() -> None:
    assert _itemgetter()(object()) == []
    assert _itemgetter("")({}) == []
    assert _itemgetter("only")({"only": 1}) == [1]
    assert _itemgetter("first", "second")({"first": 1, "second": 2}) == (1, 2)


def test_getitemdefault_rejects_ambiguous_and_missing_values() -> None:
    assert getitemdefault({}, "key", default_factory=lambda: "made") == "made"
    assert getitemdefault({"key": "found"}, "key") == "found"

    with pytest.raises(ValueError, match="Both 'default' and 'default_factory'"):
        getitemdefault({}, "key", default=1, default_factory=lambda: 2)
    with pytest.raises(KeyError):
        getitemdefault({}, "key")

    sentinel = object()
    with pytest.raises(KeyError):
        getitemdefault({"key": sentinel}, "key", treat_as_empty=sentinel)
    with pytest.raises(KeyError):
        getitemdefault({}, "key", default_factory=lambda: sentinel, treat_as_empty=sentinel)


def test_id_generator_from_stash_without_mapping_returns_a_fresh_generator() -> None:
    generator = IdGenerator.from_stash(object())

    assert isinstance(generator, IdGenerator)
    assert next(generator) == "0"


def test_url_helpers_classify_local_remote_and_invalid_inputs() -> None:
    assert is_local_url("/tmp/feature.feature") is True
    assert is_local_url("https://example.test/feature.feature") is False
    assert is_local_url(object()) is False
    assert is_url_parsable("https://example.test/feature.feature") is True
    assert is_url_parsable("http://[::1") is False
    assert utils.Empty is Empty
