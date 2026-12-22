from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytest_cuke.compatibility.parser import LegacyParserAdapter
from pytest_cuke.exceptions import FeatureConcreteParseError
from pytest_cuke.feature_sources import FeatureSourceError
from pytest_cuke.model import DocString, Feature, Scenario, Step
from pytest_cuke.model.examples import Examples, ExternalExampleRowSource, ExternalExamplesSource
from pytest_cuke.model.table import DataTable, TableCell, TableRow
from pytest_cuke.model.tag import Tag
from pytest_cuke.parser import GherkinParser, MarkdownParser, ParserRegistry, default_parser_registry
from pytest_cuke.scenario_locator import (
    FileScenarioLocator,
    ScenarioLocatorFilterMixin,
    UrlScenarioLocator,
    _notify_feature_read,
    _parser_backend_options,
    _parser_from_config_hook,
    _resolve_parser_provider,
    _strict_heading_policy_enabled,
    enforce_feature_heading_policy,
)


def _feature_file(root: Path, name: str = "one.feature") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Feature: Example\n  Scenario: One\n    Given a step\n", encoding="utf-8")
    return path


class _FakeResponse:
    def __init__(self, content: str, *, content_type: str = "text/x.cucumber.gherkin+plain", url: str = "") -> None:
        self._content = content.encode("utf-8")
        self.headers = SimpleNamespace(get_content_type=lambda: content_type)
        self._url = url

    def read(self) -> bytes:
        return self._content

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class _Parser:
    supports_external_examples = False

    def parse(self, *args: object, **kwargs: object) -> Feature:
        raise AssertionError("direct parse is not expected in these locator tests")

    def parse_text(self, content: str, uri: str | None = None, **kwargs: object) -> Feature:
        return Feature(name="Remote", uri=uri or "remote.feature")


class _ExternalParser(_Parser):
    supports_external_examples = True

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.contents: list[str] = []

    def parse_text(self, content: str, uri: str | None = None, **kwargs: object) -> Feature:
        self.contents.append(content)
        if self.error is not None:
            raise self.error
        return Feature(name="External", uri=uri or "remote.feature")


def _context_config(responses: dict[str, _FakeResponse]):
    monkeypatch_target = pytest.MonkeyPatch()

    @contextmanager
    def opener(config: object, url: str, **kwargs: object):
        yield responses[url]

    monkeypatch_target.setattr("pytest_cuke.scenario_locator.open_http_source", opener)
    return monkeypatch_target


def test_filter_scenarios_expands_example_rows_and_skips_empty_sections() -> None:
    header = TableRow(cells=(TableCell("who"), TableCell("what")), line=10, id="header")
    normal_row = TableRow(cells=(TableCell("Alice"), TableCell("tea")), line=11, id="r1")
    short_row = TableRow(cells=(TableCell("Bob"),), line=0, id=None)
    external_row = TableRow(cells=(TableCell("Cara"), TableCell("coffee")), line=30, id="r3")
    external = ExternalExamplesSource(path="rows.csv", marker_line=4, section_index=5, header_line=5, row_lines=(12,))
    examples = Examples(header=header, rows=(normal_row, short_row), tags=(Tag("@example"),), line=9)
    skipped = Examples(header=None, rows=(normal_row,), line=20)
    external_examples = Examples(
        header=header, rows=(external_row,), tags=(Tag("@remote"),), line=25, external_source=external
    )
    step = Step(
        name="<who> drinks <what>",
        keyword="Given ",
        line=4,
        doc_string=DocString(content="<who> has <what>", line=5),
        data_table=DataTable(
            rows=(TableRow(cells=(TableCell("<who>"), TableCell("<what>"))),),
            line=6,
        ),
    )
    scenario = Scenario(
        name="Outline",
        line=3,
        id="scenario-id",
        keyword="Scenario Outline",
        tags=(Tag("@base"),),
        steps=(step,),
        examples=(skipped, examples, external_examples),
    )
    feature = Feature(name="Examples", uri="features/examples.feature", scenarios=(scenario,))

    expanded = list(ScenarioLocatorFilterMixin().filter_scenarios(feature))

    assert [item.name for _, item in expanded] == [
        "Outline[table_rows:[line: 11]]",
        "Outline[table_rows:[section: 2, row: 2]]",
        "Outline[external_examples:[section: 5, row: 1]]",
    ]
    normal, synthetic, remote = (item for _, item in expanded)
    assert normal.id == "scenario-id-r1"
    assert normal.steps[0].name == "Alice drinks tea"
    assert normal.steps[0].doc_string is not None
    assert normal.steps[0].doc_string.content == "Alice has tea"
    assert normal.steps[0].data_table is not None
    assert normal.steps[0].data_table.rows[0].cells[0].value == "Alice"
    assert {tag.clean_name for tag in normal.tags} == {"base", "example"}
    assert synthetic.id == "scenario-id-synthetic-section-2-row-2"
    assert synthetic.steps[0].name == "Bob drinks <what>"
    assert synthetic.steps[0].data_table is not None
    assert synthetic.steps[0].data_table.rows[0].cells[1].value == "<what>"
    assert remote.id is not None and "-external-" in remote.id
    assert remote.id.endswith("-section-5-row-1")
    assert remote.name == "Outline[external_examples:[section: 5, row: 1]]"
    assert remote.external_example_source == ExternalExampleRowSource(
        path="rows.csv", marker_line=4, section_index=5, row_index=1, source_line=12, row_id="r3"
    )
    assert remote.source_ast_node_ids == ("scenario-id", "r3")

    filtered = list(
        ScenarioLocatorFilterMixin(filter_=lambda config, feat, sc: sc.name.endswith("[line: 11]]")).filter_scenarios(
            feature
        )
    )
    assert [item.name for _, item in filtered] == ["Outline[table_rows:[line: 11]]"]


class _Hook:
    def __init__(self, callback):
        self.callback = callback
        self.calls = []

    def get_hookimpls(self):
        return [object()]

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return self.callback(**kwargs)


def test_read_hooks_emit_feature_document_and_pickle_when_configured() -> None:
    scenario = Scenario(name="Hook scenario", steps=(Step(name="a step", keyword="Given "),))
    feature = Feature(
        name="Hook feature",
        uri="features/hook.feature",
        filename="features/hook.feature",
        scenarios=(scenario,),
    )
    source_hook = _Hook(lambda **kwargs: None)
    feature_hook = _Hook(lambda **kwargs: None)
    pickle_hook = _Hook(lambda **kwargs: None)
    config = SimpleNamespace(
        hook=SimpleNamespace(
            pytest_cuke_source_read=source_hook,
            pytest_cuke_feature_read=feature_hook,
            pytest_cuke_pickle_read=pickle_hook,
        )
    )

    document = _notify_feature_read(config, feature)

    assert document is not None
    assert source_hook.calls == []
    assert len(feature_hook.calls) == 1
    assert feature_hook.calls[0]["gherkin_document"] is document

    sourced = Feature(
        name="Sourced",
        uri="features/sourced.feature",
        source_content="Feature: Sourced",
        source_media_type=None,
        scenarios=(Scenario(name="One"),),
    )
    _notify_feature_read(config, sourced)
    assert len(source_hook.calls) == 1
    assert source_hook.calls[0]["source"].data == "Feature: Sourced"
    assert source_hook.calls[0]["source"].media_type == "text/x.cucumber.gherkin+plain"

    only_pickle = SimpleNamespace(hook=SimpleNamespace(pytest_cuke_pickle_read=pickle_hook))
    yielded = list(ScenarioLocatorFilterMixin().filter_scenarios(feature, only_pickle))
    assert [item.name for _, item in yielded] == ["Hook scenario"]
    assert len(pickle_hook.calls) == 1


def test_resolve_parser_provider_handles_factories_classes_and_instances() -> None:
    parser = _Parser()
    sentinel = _Parser()

    assert _resolve_parser_provider(lambda: sentinel, None) is sentinel
    assert isinstance(_resolve_parser_provider(_Parser, None), _Parser)
    assert _resolve_parser_provider(parser, None) is parser

    class CallableWithParse(_Parser):
        def __call__(self):
            raise AssertionError("parser with parse() should not be called as a factory")

    callable_parser = CallableWithParse()
    assert _resolve_parser_provider(callable_parser, None) is callable_parser


def test_parser_from_config_hook_returns_none_without_usable_hook() -> None:
    assert _parser_from_config_hook(SimpleNamespace(), Path("x.feature"), None) is None

    hook = SimpleNamespace(
        pytest_cuke_get_mimetype=lambda config, path: None,
        pytest_cuke_get_parser=lambda config, mimetype: None,
    )
    assert _parser_from_config_hook(SimpleNamespace(hook=hook), Path("x.feature"), None) is None

    parser = _Parser()
    hook = SimpleNamespace(
        pytest_cuke_get_mimetype=lambda config, path: "text/x-custom",
        pytest_cuke_get_parser=lambda config, mimetype: None,
    )
    assert _parser_from_config_hook(SimpleNamespace(hook=hook), Path("x.feature"), "text/x-custom") is None
    hook = SimpleNamespace(
        pytest_cuke_get_mimetype=lambda config, path: "text/x-custom",
        pytest_cuke_get_parser=lambda config, mimetype: parser,
    )
    assert _parser_from_config_hook(SimpleNamespace(hook=hook), Path("x.feature"), None) is parser


def test_url_locator_reports_download_failure() -> None:
    @contextmanager
    def failing_opener(config, url, **kwargs):
        raise OSError("network down")
        yield

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr("pytest_cuke.scenario_locator.open_http_source", failing_opener)
        locator = UrlScenarioLocator(url_paths=["https://example.test/features/f.feature"])
        with pytest.raises(FeatureSourceError, match="Could not load feature source"):
            list(locator.resolve_features())
    finally:
        monkeypatch.undo()


@pytest.mark.parametrize(
    ("locator", "registry"),
    [
        (UrlScenarioLocator(url_paths=["https://example.test/features/f.feature"], parser_type=_Parser), None),
        (UrlScenarioLocator(url_paths=["https://example.test/features/f.feature"]), None),
    ],
)
def test_url_locator_uses_explicit_parser_type_and_registry_path(locator: UrlScenarioLocator, registry) -> None:
    responses = {"https://example.test/features/f.feature": _FakeResponse("Feature: Remote\n", url="https://example.test/features/f.feature")}
    monkeypatch = _context_config(responses)
    try:
        features = list(locator.resolve_features(registry=registry))
    finally:
        monkeypatch.undo()

    assert [feature.name for feature in features] == ["Remote"]
    assert features[0].source_content == "Feature: Remote\n"
    assert features[0].source_media_type == "text/x.cucumber.gherkin+plain"


def test_url_locator_uses_supplied_registry_path_and_raises_when_no_parser_matches() -> None:
    url = "https://example.test/features/unknown.unknown"
    responses = {url: _FakeResponse("raw", content_type="application/octet-stream", url=url)}
    registry = ParserRegistry()
    monkeypatch = _context_config(responses)
    try:
        locator = UrlScenarioLocator(url_paths=[url])
        with pytest.raises(FeatureSourceError, match="No parser is registered"):
            list(locator.resolve_features(registry=registry))
    finally:
        monkeypatch.undo()


def test_url_locator_raises_explicit_source_error_from_parser() -> None:
    url = "https://example.test/features/f.feature"
    responses = {url: _FakeResponse("Feature: Remote\n", url=url)}

    class SourceErrorParser(_Parser):
        def parse_text(self, content: str, uri: str | None = None, **kwargs: object) -> Feature:
            raise FeatureSourceError("inner source failure")

    monkeypatch = _context_config(responses)
    try:
        locator = UrlScenarioLocator(url_paths=[url], parser=SourceErrorParser())
        with pytest.raises(FeatureSourceError, match="inner source failure"):
            list(locator.resolve_features())
    finally:
        monkeypatch.undo()


def test_url_locator_expands_external_examples_and_remaps_parse_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://example.test/features/f.feature"
    responses = {url: _FakeResponse("Feature: Remote\n", url=url)}
    expansion = SimpleNamespace(content="expanded content", bindings=("binding",), line_map=("line-map",))
    calls: list[object] = []
    monkeypatch.setattr("pytest_cuke.scenario_locator.expand_external_examples", lambda content, base, open_url: expansion)
    monkeypatch.setattr(
        "pytest_cuke.scenario_locator.attach_external_examples_sources",
        lambda feature, bindings: calls.append(("attach", feature, bindings)) or feature,
    )
    monkeypatch.setattr(
        "pytest_cuke.scenario_locator.map_feature_source_lines",
        lambda feature, line_map: calls.append(("map", feature, line_map)) or feature,
    )
    opener = _context_config(responses)
    try:
        parser = _ExternalParser()
        locator = UrlScenarioLocator(url_paths=[url], parser=parser)
        features = list(locator.resolve_features())
        assert [feature.name for feature in features] == ["External"]
        assert parser.contents == ["expanded content"]
        assert [entry[0] for entry in calls] == ["attach", "map"]
        assert features[0].source_content == "Feature: Remote\n"

        remapped = []

        def remap(error, expansion_value, content, source_url):
            remapped.append((str(error), expansion_value, content, source_url))

        monkeypatch.setattr("pytest_cuke.scenario_locator.remap_parse_error", remap)
        failing = _ExternalParser(error=FeatureConcreteParseError("bad", 2, "line", url))
        locator = UrlScenarioLocator(url_paths=[url], parser=failing)
        with pytest.raises(FeatureSourceError, match="Could not parse feature source"):
            list(locator.resolve_features())
        assert len(remapped) == 1
        assert remapped[0][1] is expansion and remapped[0][2] == "Feature: Remote\n" and remapped[0][3] == url
    finally:
        opener.undo()


def test_url_locator_registry_with_empty_media_type_falls_back_to_path_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://example.test/f.feature"
    responses = {url: _FakeResponse("Feature: Remote\n  Scenario: S\n    Given x\n", content_type="", url=url)}
    opener = _context_config(responses)
    try:
        locator = UrlScenarioLocator(url_paths=[url])
        features = list(locator.resolve_features(registry=default_parser_registry))
    finally:
        opener.undo()

    assert [feature.name for feature in features] == ["Remote"]


def test_url_locator_wraps_plain_parse_errors_without_external_examples(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://example.test/features/f.feature"
    responses = {url: _FakeResponse("Feature: Remote\n", url=url)}

    class FailingParser(_Parser):
        def parse_text(self, content: str, uri: str | None = None, **kwargs: object) -> Feature:
            raise FeatureConcreteParseError("bad feature", 1, "line", url)

    opener = _context_config(responses)
    try:
        locator = UrlScenarioLocator(url_paths=[url], parser=FailingParser())
        with pytest.raises(FeatureSourceError, match="Could not parse feature source"):
            list(locator.resolve_features())
    finally:
        opener.undo()


def test_file_locator_skips_missing_absolute_paths_and_finds_registry_parser(tmp_path: Path) -> None:
    feature = _feature_file(tmp_path)
    missing = tmp_path / "missing.feature"
    locator = FileScenarioLocator(feature_paths=[missing], features_base_dir=tmp_path)
    assert list(locator._gen_feature_paths(tmp_path)) == []

    requests = FileScenarioLocator(feature_paths=[feature], features_base_dir=tmp_path).build_batch_requests(
        registry=default_parser_registry
    )
    assert len(requests) == 1
    assert isinstance(requests[0].parser, GherkinParser)


def test_file_locator_generates_paths_from_string_arguments(tmp_path: Path) -> None:
    features = tmp_path / "features"
    one = _feature_file(features, "one.feature")
    two = features / "nested" / "two.feature.md"
    two.parent.mkdir(parents=True)
    two.write_text("# Feature: Two\n## Scenario: Two\n* Given two\n", encoding="utf-8")
    (features / "notes.txt").write_text("ignored", encoding="utf-8")

    def names(paths: list[object]) -> list[str]:
        locator = FileScenarioLocator(feature_paths=paths, features_base_dir=features)
        return sorted(path.name for path in locator._gen_feature_paths(features))

    assert names([str(features)]) == ["one.feature", "two.feature.md"]
    assert names([str(one)]) == ["one.feature"]
    assert names([str(features / "*.feature")]) == ["one.feature"]
    assert names(["."]) == ["one.feature", "two.feature.md"]
    assert names([""]) == ["one.feature", "two.feature.md"]
    assert names(["**/*.feature"]) == ["one.feature"]
    assert names(["nested"]) == ["two.feature.md"]
    assert names(["one.feature"]) == ["one.feature"]
    assert names(["missing.feature"]) == []


def test_file_locator_builds_portable_file_uris(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "features"
    nested = base / "nested"
    feature = base / "one.feature"

    assert FileScenarioLocator._build_file_uri(base, Path("one.feature")) == "file:one.feature"
    assert FileScenarioLocator._build_file_uri(nested, feature) == "file:../one.feature"

    def broken_commonpath(paths):
        raise ValueError("different drives")

    monkeypatch.setattr("pytest_cuke.scenario_locator.commonpath", broken_commonpath)
    assert FileScenarioLocator._build_file_uri(base, feature) == f"file:{feature.as_posix()}"


def test_file_locator_rejects_missing_relative_root_but_allows_absolute_sources(tmp_path: Path) -> None:
    missing_root = tmp_path / "absent"
    relative = FileScenarioLocator(feature_paths=["features/one.feature"], features_base_dir=missing_root)
    with pytest.raises(FeatureSourceError, match="Local feature root"):
        relative.build_batch_requests()

    feature = _feature_file(tmp_path, "one.feature")
    absolute = FileScenarioLocator(feature_paths=[str(feature)], features_base_dir=missing_root)
    requests = absolute.build_batch_requests()
    assert len(requests) == 1
    assert requests[0].path == feature


def test_file_locator_selects_parser_from_type_mimetype_registry_and_config(tmp_path: Path) -> None:
    feature = _feature_file(tmp_path)

    by_type = FileScenarioLocator(feature_paths=[feature], features_base_dir=tmp_path, parser_type=GherkinParser)
    request = by_type.build_batch_requests()[0]
    assert isinstance(request.parser, GherkinParser)
    assert dict(request.parser_options)["parser_mode"] == "auto"

    by_mimetype = FileScenarioLocator(
        feature_paths=[feature], features_base_dir=tmp_path, mimetype="text/x-gherkin"
    )
    assert isinstance(by_mimetype.build_batch_requests()[0].parser, GherkinParser)

    unknown_mimetype = FileScenarioLocator(
        feature_paths=[feature], features_base_dir=tmp_path, mimetype="application/x.unknown"
    )
    assert unknown_mimetype.build_batch_requests() == []

    by_registry = FileScenarioLocator(feature_paths=[feature], features_base_dir=tmp_path)
    assert by_registry.build_batch_requests(registry=ParserRegistry()) == []

    empty = FileScenarioLocator(feature_paths=[feature], features_base_dir=tmp_path)
    empty_registry = ParserRegistry()
    request = empty.build_batch_requests(registry=empty_registry)
    assert request == []

    class LegacyParser:
        id_generator = None

        def parse(self, *args: object, **kwargs: object) -> object:
            raise AssertionError("not parsed")

    adapter = LegacyParserAdapter(parser=LegacyParser(), config=None)
    with_adapter = FileScenarioLocator(feature_paths=[feature], features_base_dir=tmp_path, parser=adapter, parse_args={"x": 1})
    request = with_adapter.build_batch_requests()[0]
    assert request.parser is adapter
    assert dict(request.parser_options)["_pytest_cuke_parse_args"] == {"x": 1}


def test_strict_heading_policy_controls_enforcement_and_tolerates_bad_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _strict_heading_policy_enabled(None) is False

    class BadOptionConfig:
        def __init__(self, option_error: Exception, ini_value: object = None, ini_error: Exception | None = None):
            self.option_error = option_error
            self.ini_value = ini_value
            self.ini_error = ini_error
            self.rootpath = tmp_path

        def getoption(self, name: str, default: object = None) -> object:
            if name == "cuke_strict":
                raise self.option_error
            return default

        def getini(self, name: str) -> object:
            if name == "cuke_strict":
                if self.ini_error is not None:
                    raise self.ini_error
                return self.ini_value
            return None

    assert _strict_heading_policy_enabled(BadOptionConfig(AttributeError("no option"), ini_value=True)) is True
    assert _strict_heading_policy_enabled(BadOptionConfig(ValueError("bad option"), ini_error=KeyError("no ini"))) is False
    assert _strict_heading_policy_enabled(SimpleNamespace()) is False

    feature = _feature_file(tmp_path)
    calls = []
    monkeypatch.setattr(
        "pytest_cuke.scenario_locator.enforce_feature_heading_policy",
        lambda parsed, source: calls.append((parsed, source)),
    )
    strict = SimpleNamespace(
        rootpath=tmp_path,
        getoption=lambda name, default=None: True if name == "cuke_strict" else default,
        getini=lambda name: None,
    )
    locator = FileScenarioLocator(feature_paths=[feature], features_base_dir=tmp_path)
    features = list(locator.resolve_features(config=strict))
    assert len(features) == 1 and len(calls) == 1
    assert calls[0][0] is features[0]

    lax = SimpleNamespace(
        rootpath=tmp_path,
        getoption=lambda name, default=None: default,
        getini=lambda name: False,
    )
    calls.clear()
    assert len(list(locator.resolve_features(config=lax))) == 1
    assert calls == []


def test_parser_backend_options_only_apply_to_builtin_parsers() -> None:
    config = SimpleNamespace(option=SimpleNamespace(cuke_parser=None), getoption=lambda name: None, getini=lambda name: None)

    assert _parser_backend_options(GherkinParser(), config) == {"parser_mode": "auto"}
    assert _parser_backend_options(MarkdownParser(), config) == {"parser_mode": "auto"}
    assert _parser_backend_options(_Parser(), config) == {}
    assert enforce_feature_heading_policy is not None
