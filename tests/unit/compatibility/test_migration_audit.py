from __future__ import annotations

import json
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace

import pytest
from attrs import evolve

from pytest_cuke.compatibility import migration_audit as migration_audit_module
from pytest_cuke.compatibility.matrix import load_compatibility_config
from pytest_cuke.compatibility.migration_audit import (
    MigrationAuditError,
    build_migration_audit,
)
from pytest_cuke.parser import ParserRegistration

pytestmark = pytest.mark.unit

_DEMO_FEATURE = """\
Feature: Demo
  Scenario: Alpha
    Given a

  Scenario: Beta
    Given b
"""


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(text), encoding="utf-8")
    return path


def _project(
    project: Path,
    *,
    features_directory: str | None = None,
    feature_patterns: list[str] | None = None,
    test_patterns: list[str] | None = None,
    threshold: int = 80,
):
    lines: list[str] = []
    if features_directory is not None:
        lines.extend(
            [
                "[tool.pytest.ini_options]",
                f"cuke_features_dir = {json.dumps(features_directory)}",
                "",
            ]
        )
    lines.extend(
        [
            "[tool.pytest-cuke.compatibility]",
            'python-factors = ["3.11"]',
            'pytest-factors = ["8.0"]',
        ]
    )
    audit_options: list[str] = []
    if threshold != 80:
        audit_options.append(f"threshold-percent = {threshold}")
    if feature_patterns is not None:
        audit_options.append(f"feature-patterns = {json.dumps(feature_patterns)}")
    if test_patterns is not None:
        audit_options.append(f"test-registration-patterns = {json.dumps(test_patterns)}")
    if audit_options:
        lines.extend(["", "[tool.pytest-cuke.migration-audit]", *audit_options])
    config_path = _write(project / "pyproject.toml", "\n".join(lines) + "\n")
    return load_compatibility_config(config_path)


def _source_project(tmp_path: Path, source: str, *, feature_text: str = _DEMO_FEATURE):
    project = tmp_path / "project"
    config = _project(project)
    _write(project / "features" / "demo.feature", feature_text)
    _write(project / "tests" / "test_registration.py", dedent(source))
    return config


def test_payload_and_matching_identities_cover_feature_markdown_and_gherkin(tmp_path: Path) -> None:
    config = _project(tmp_path)
    _write(
        tmp_path / "features" / "login.feature",
        """
        Feature: Login
          Scenario:  ＡＢＣ   Login Works\x20
            Given a

          Scenario: Logout Works
            Given b
        """,
    )
    _write(
        tmp_path / "features" / "docs" / "guide.feature.md",
        """
        # Feature: Guide

        ## Scenario: Browse Docs

        * Given docs
        """,
    )
    _write(
        tmp_path / "features" / "plain.gherkin",
        """
        Feature: Plain
          Scenario: Plain Scenario
            Given p
        """,
    )
    _write(
        tmp_path / "tests" / "test_login.py",
        """
        from pytest_cuke import scenario, scenarios

        @scenario("features/login.feature", "  abc   login works ")
        def test_login(): pass

        @scenario("features/login.feature", scenario_name="LOGOUT   works")
        def test_logout(): pass

        @scenario("features/docs/guide.feature.md", "Browse Docs")
        def test_docs(): pass

        @scenarios("features/plain.gherkin")
        def test_plain(): pass
        """,
    )

    result = build_migration_audit(config)

    expected_ids = (
        "features/docs/guide.feature.md::browse docs",
        "features/login.feature::abc login works",
        "features/login.feature::logout works",
        "features/plain.gherkin::plain scenario",
    )
    assert result.feature_scenario_ids == expected_ids
    assert result.user_facing_test_scenario_ids == expected_ids
    assert result.duplicate_scenario_ids == ()
    assert result.identity_kind == "feature-path-and-scenario-title"
    assert result.summary.total_user_facing_scenarios == 4
    assert result.summary.user_facing_in_features == 4
    assert result.summary.coverage_percent == 100.0
    assert result.summary.threshold_percent == 80
    assert result.summary.threshold_met is True
    assert result.summary.duplicates_in_tests == 0
    assert result.to_payload() == {
        "totalUserFacingScenarios": 4,
        "userFacingInFeatures": 4,
        "coveragePercent": 100.0,
        "thresholdPercent": 80,
        "thresholdMet": True,
        "duplicatesInTests": 0,
        "featureScenarioIds": list(expected_ids),
        "userFacingTestScenarioIds": list(expected_ids),
        "duplicateScenarioIds": [],
        "identityKind": "feature-path-and-scenario-title",
    }


def test_coverage_rounding_and_threshold_override_with_test_only_identity(tmp_path: Path) -> None:
    config = _project(tmp_path)
    _write(
        tmp_path / "features" / "sample.feature",
        """
        Feature: Sample
          Scenario: One
            Given 1

          Scenario: Two
            Given 2
        """,
    )
    _write(
        tmp_path / "tests" / "test_extra.py",
        """
        from pytest_cuke import scenario

        @scenario("features/sample.feature", "Extra")
        def test_extra(): pass
        """,
    )

    default_result = build_migration_audit(config)
    assert default_result.feature_scenario_ids == (
        "features/sample.feature::one",
        "features/sample.feature::two",
    )
    assert default_result.user_facing_test_scenario_ids == ("features/sample.feature::extra",)
    assert default_result.summary.total_user_facing_scenarios == 3
    assert default_result.summary.user_facing_in_features == 2
    assert default_result.summary.coverage_percent == 66.67
    assert default_result.summary.threshold_percent == 80
    assert default_result.summary.threshold_met is False

    met = build_migration_audit(config, threshold_percent=66)
    assert met.summary.threshold_percent == 66
    assert met.summary.threshold_met is True

    unmet = build_migration_audit(config, threshold_percent=67)
    assert unmet.summary.threshold_percent == 67
    assert unmet.summary.threshold_met is False


def test_duplicate_registrations_are_counted_and_fail_the_threshold(tmp_path: Path) -> None:
    config = _project(tmp_path)
    _write(
        tmp_path / "features" / "dup.feature",
        """
        Feature: Dup
          Scenario: Alpha
            Given a

          Scenario: Beta
            Given b
        """,
    )
    _write(
        tmp_path / "tests" / "test_one.py",
        """
        from pytest_cuke import scenario

        @scenario("features/dup.feature", "Alpha")
        def test_alpha_one(): pass

        @scenario("features/dup.feature", "Alpha")
        def test_alpha_two(): pass

        @scenario("features/dup.feature", "Beta")
        def test_beta_one(): pass
        """,
    )
    _write(
        tmp_path / "tests" / "test_two.py",
        """
        from pytest_cuke import scenario

        @scenario("features/dup.feature", "Beta")
        def test_beta_two(): pass

        @scenario("features/dup.feature", "Beta")
        def test_beta_three(): pass
        """,
    )

    result = build_migration_audit(config)

    assert result.summary.coverage_percent == 100.0
    assert result.summary.total_user_facing_scenarios == 2
    assert result.summary.duplicates_in_tests == 3
    assert result.summary.threshold_met is False
    assert result.duplicate_scenario_ids == (
        "features/dup.feature::alpha",
        "features/dup.feature::beta",
    )
    assert result.to_payload()["duplicateScenarioIds"] == [
        "features/dup.feature::alpha",
        "features/dup.feature::beta",
    ]


def test_empty_inventory_defaults_to_full_coverage(tmp_path: Path) -> None:
    config = _project(tmp_path)

    result = build_migration_audit(config)

    assert result.feature_scenario_ids == ()
    assert result.user_facing_test_scenario_ids == ()
    assert result.duplicate_scenario_ids == ()
    assert result.summary.total_user_facing_scenarios == 0
    assert result.summary.user_facing_in_features == 0
    assert result.summary.coverage_percent == 100.0
    assert result.summary.threshold_met is True
    assert result.summary.duplicates_in_tests == 0


def test_empty_configured_patterns_fall_back_to_default_patterns(tmp_path: Path) -> None:
    config = evolve(_project(tmp_path), feature_patterns=(), test_patterns=())
    _write(
        tmp_path / "features" / "fallback.feature",
        """
        Feature: Fallback
          Scenario: Match
            Given x
        """,
    )
    _write(
        tmp_path / "tests" / "test_fallback.py",
        """
        from pytest_cuke import scenario

        @scenario("features/fallback.feature", "Match")
        def test_match(): pass
        """,
    )

    result = build_migration_audit(config)

    assert result.feature_scenario_ids == ("features/fallback.feature::match",)
    assert result.user_facing_test_scenario_ids == ("features/fallback.feature::match",)
    assert result.summary.coverage_percent == 100.0


def test_relative_roots_and_project_relative_patterns_are_supported(tmp_path: Path) -> None:
    project = tmp_path / "project"
    config = _project(project, features_directory="specs")
    _write(
        project / "specs" / "sub" / "custom.feature",
        """
        Feature: Custom
          Scenario: Inner
            Given x
        """,
    )
    _write(
        project / "checks" / "test_custom.py",
        """
        from pytest_cuke import scenario

        @scenario("specs\\\\sub\\\\custom.feature", "Inner")
        def test_inner(): pass
        """,
    )

    result = build_migration_audit(
        config,
        features_root="specs",
        tests_root="checks",
        feature_patterns=["specs/**/*.feature"],
        test_patterns=[".\\checks\\**\\*.py"],
    )

    assert result.feature_scenario_ids == ("specs/sub/custom.feature::inner",)
    assert result.user_facing_test_scenario_ids == ("specs/sub/custom.feature::inner",)
    assert result.summary.coverage_percent == 100.0


def test_absolute_features_directory_and_symlinked_identity_fallbacks(tmp_path: Path) -> None:
    project = tmp_path / "project"
    external_features = tmp_path / "external_specs"
    outside = tmp_path / "outside"
    config = _project(project, features_directory=str(external_features))
    _write(
        external_features / "a.feature",
        """
        Feature: External
          Scenario: Alpha
            Given a
        """,
    )
    linked_target = _write(
        outside / "linked.feature",
        """
        Feature: Linked
          Scenario: Linked Scenario
            Given b
        """,
    )
    try:
        (external_features / "link.feature").symlink_to(linked_target)
    except OSError:
        pytest.skip("symlinks are unavailable on this filesystem")

    result = build_migration_audit(config)

    assert result.feature_scenario_ids == (
        "a.feature::alpha",
        "linked.feature::linked scenario",
    )
    assert result.user_facing_test_scenario_ids == ()


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("features_missing", r"invalid features root .*missing"),
        ("features_file", r"invalid features root .*expected a directory"),
        ("tests_missing", r"invalid tests root .*missing"),
        ("tests_file", r"invalid tests root .*expected a directory"),
    ],
)
def test_explicit_inventory_roots_must_exist_and_be_directories(
    tmp_path: Path, kind: str, message: str
) -> None:
    config = _project(tmp_path)
    missing = tmp_path / "missing"
    file_path = _write(tmp_path / "not_a_dir.txt", "content\n")
    kwargs: dict[str, Path] = {}
    if kind == "features_missing":
        kwargs["features_root"] = missing
    elif kind == "features_file":
        kwargs["features_root"] = file_path
    elif kind == "tests_missing":
        kwargs["tests_root"] = missing
    else:
        kwargs["tests_root"] = file_path

    with pytest.raises(MigrationAuditError, match=message):
        build_migration_audit(config, **kwargs)


def test_inventory_patterns_reject_absolute_paths_and_invalid_globs(tmp_path: Path) -> None:
    config = _project(tmp_path)
    (tmp_path / "features").mkdir()

    with pytest.raises(MigrationAuditError, match="features inventory pattern must be relative"):
        build_migration_audit(config, feature_patterns=[str(tmp_path / "*.feature")])

    with pytest.raises(MigrationAuditError, match="tests inventory pattern must be relative"):
        build_migration_audit(config, test_patterns=[str(tmp_path / "*.py")])

    with pytest.raises(MigrationAuditError, match=r"invalid features inventory pattern ''"):
        build_migration_audit(config, feature_patterns=[""])


def test_discovery_skips_directories_and_deduplicates_overlapping_patterns(tmp_path: Path) -> None:
    config = _project(tmp_path)
    _write(
        tmp_path / "features" / "a.feature",
        """
        Feature: A
          Scenario: Alpha
            Given x
        """,
    )
    (tmp_path / "features" / "directory.feature").mkdir()

    result = build_migration_audit(
        config,
        feature_patterns=[
            "features/**/*.feature",
            "FEATURES/**/*.feature",
            "**/*.feature",
            "./**/*.feature",
        ],
    )

    assert result.feature_scenario_ids == ("features/a.feature::alpha",)


def test_feature_scan_rejects_unregistered_parser_and_parse_failure(tmp_path: Path) -> None:
    config = _project(tmp_path)
    _write(tmp_path / "features" / "notes.txt", "Feature: Text\n  Scenario: T\n    Given x\n")
    with pytest.raises(
        MigrationAuditError,
        match="no pytest-cuke parser is registered for feature inventory file",
    ):
        build_migration_audit(config, feature_patterns=["**/*.txt"])

    _write(tmp_path / "features" / "broken.feature", "this is not gherkin\n")
    with pytest.raises(MigrationAuditError, match=r"cannot parse feature inventory file .*broken.feature"):
        build_migration_audit(config, feature_patterns=["**/*.feature"])


def test_feature_discovery_resolves_parser_registration_and_skips_blank_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path)
    feature_path = _write(tmp_path / "features" / "a.feature", _DEMO_FEATURE)
    calls: list[tuple[Path, str | None]] = []

    class FakeParser:
        def parse(self, path: Path, uri: str | None = None) -> SimpleNamespace:
            calls.append((path, uri))
            return SimpleNamespace(
                all_scenarios=[
                    SimpleNamespace(name="   "),
                    SimpleNamespace(name="MiXeD  Name"),
                    SimpleNamespace(name="mixed name"),
                ]
            )

    fake = FakeParser()
    monkeypatch.setattr(
        migration_audit_module,
        "default_parser_registry",
        SimpleNamespace(
            get_parser_for_path=lambda path: ParserRegistration.native(fake)
        ),
    )

    result = build_migration_audit(config)

    assert result.feature_scenario_ids == ("features/a.feature::mixed name",)
    assert result.user_facing_test_scenario_ids == ()
    assert calls == [(feature_path.resolve(), feature_path.resolve().as_posix())]


def test_feature_discovery_rejects_non_utf8_and_syntax_errors(tmp_path: Path) -> None:
    config = _project(tmp_path)
    (tmp_path / "features").mkdir()
    bad_utf8 = tmp_path / "tests" / "bad_utf8.py"
    bad_utf8.parent.mkdir()
    bad_utf8.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(MigrationAuditError, match=r"cannot read test inventory file .*bad_utf8.py"):
        build_migration_audit(config)

    bad_utf8.unlink()
    _write(tmp_path / "tests" / "broken.py", "def broken(:\n    pass\n")
    with pytest.raises(
        MigrationAuditError,
        match=r"cannot parse Python test inventory file .*broken\.py:1:",
    ):
        build_migration_audit(config)


@pytest.mark.parametrize(
    ("source", "expected_ids"),
    [
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", "Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_cuke import scenario as sc

            @sc("features/demo.feature", scenario_name="Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_cuke.scenario import scenario as run_scenario

            @run_scenario("features/demo.feature", scenario_name="Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_bdd import scenario

            @scenario("features/demo.feature", "Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            from pytest_bdd.scenario import scenarios

            @scenarios("features/demo.feature")
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            import pytest_cuke

            @pytest_cuke.scenario("features/demo.feature", "Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            import pytest_cuke as cuke

            @cuke.scenario("features/demo.feature", scenario_name="Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            import pytest_bdd.scenario

            @pytest_bdd.scenario("features/demo.feature", "Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            import pytest_bdd.scenario as bdd

            @bdd.scenario("features/demo.feature", scenario_name="Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            import pytest

            @pytest.mark.scenarios("features/demo.feature")
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            import pytest

            @pytest.mark.scenarios("features/demo.feature", scenario_name="Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario(
                feature_name="features/demo.feature",
                scenario_name="Alpha",
            )
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_cuke import scenarios

            @scenarios("features/demo.feature", filter_="Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenarios

            @scenarios("features/demo.feature", scenario_name="Alpha", filter_="Beta")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
    ],
)
def test_registration_import_and_call_forms(
    tmp_path: Path, source: str, expected_ids: list[str]
) -> None:
    config = _source_project(tmp_path, source)

    result = build_migration_audit(config)

    assert result.user_facing_test_scenario_ids == tuple(sorted(expected_ids))
    assert result.duplicate_scenario_ids == ()


@pytest.mark.parametrize(
    ("source", "expected_ids"),
    [
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", scenario_name="Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", filter_="Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_cuke import scenarios

            @scenarios("features/demo.feature")
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature")
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenarios

            @scenarios("features/demo.feature", "Alpha")
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenarios

            @scenarios("features/demo.feature", scenario_name="Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", "")
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", path_value, scenario_name="Beta")
            def test_beta(): pass
            """,
            ["features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", 123, filter_="Alpha")
            def test_alpha(): pass
            """,
            ["features/demo.feature::alpha"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", scenario_name=123)
            def test_all(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario("features/demo.feature", "   ")
            def test_blank(): pass
            """,
            [],
        ),
        (
            """
            from pytest_cuke import scenario

            @scenario(path_value, "Alpha")
            def test_dynamic(): pass
            """,
            [],
        ),
        (
            """
            from pytest_cuke import scenarios

            @scenarios("features/demo.feature", feature_name="features/demo.feature")
            def test_feature_name_ignored_for_scenarios(): pass
            """,
            ["features/demo.feature::alpha", "features/demo.feature::beta"],
        ),
    ],
)
def test_registration_identity_selection_edges(
    tmp_path: Path, source: str, expected_ids: list[str]
) -> None:
    config = _source_project(tmp_path, source)

    result = build_migration_audit(config)

    assert result.user_facing_test_scenario_ids == tuple(sorted(expected_ids))
    assert result.duplicate_scenario_ids == ()


def test_collector_ignores_function_bodies_lambdas_and_unrelated_calls(tmp_path: Path) -> None:
    config = _source_project(
        tmp_path,
        """
        from pytest_cuke import given, scenario
        import pytest
        import other
        from . import local
        from os import path as fs_path

        registry = {}

        @scenario("features/demo.feature", "Alpha")
        def decorated():
            scenario("features/demo.feature", "IgnoredInFunction")

        @scenario("features/demo.feature", "Beta")
        async def async_decorated():
            scenario("features/demo.feature", "IgnoredInAsync")

        factory = lambda: scenario("features/demo.feature", "IgnoredInLambda")

        @other.scenario("features/demo.feature", "IgnoredOther")
        def ignored_other(): pass

        @pytest.mark.skip(reason="not a registration")
        def skipped(): pass

        @unknown.scenario("features/demo.feature", "IgnoredUnknownAttr")
        def ignored_unknown(): pass

        @pytest.mark.scenario("features/demo.feature", "IgnoredMarkScenario")
        def ignored_mark_scenario(): pass

        @notpytest.mark.scenarios("features/demo.feature")
        def ignored_notpytest(): pass

        @pytest.other.scenarios("features/demo.feature")
        def ignored_pytest_other(): pass

        @a.b.scenarios("features/demo.feature")
        def ignored_nested_attr(): pass

        registry["cuke"].scenarios("features/demo.feature")
        """,
    )

    result = build_migration_audit(config)

    assert result.user_facing_test_scenario_ids == (
        "features/demo.feature::alpha",
        "features/demo.feature::beta",
    )
    assert result.duplicate_scenario_ids == ()


def test_collector_visits_class_and_method_decorators_but_not_method_bodies(tmp_path: Path) -> None:
    config = _source_project(
        tmp_path,
        """
        from pytest_cuke import scenario

        @scenario("features/demo.feature", "Alpha")
        class TestGroup:
            @scenario("features/demo.feature", "Beta")
            def test_beta(self):
                scenario("features/demo.feature", "IgnoredInMethod")

            def helper(self):
                scenario("features/demo.feature", "IgnoredInHelper")
        """,
    )

    result = build_migration_audit(config)

    assert result.user_facing_test_scenario_ids == (
        "features/demo.feature::alpha",
        "features/demo.feature::beta",
    )
    assert result.duplicate_scenario_ids == ()


def test_registered_file_enumeration_handles_missing_unparsed_and_invalid_files(tmp_path: Path) -> None:
    project = tmp_path / "project"
    config = _project(project, feature_patterns=["**/good.feature"])
    _write(
        project / "features" / "good.feature",
        """
        Feature: Good
          Scenario: Good
            Given x
        """,
    )
    _write(project / "features" / "broken.feature", "not gherkin\n")
    _write(project / "features" / "config.json", "{}\n")
    _write(
        project / "tests" / "test_registration.py",
        """
        from pytest_cuke import scenario, scenarios

        @scenarios("features/missing.feature")
        def missing(): pass

        @scenarios("features/config.json")
        def unparsed(): pass

        @scenarios("features/broken.feature")
        def invalid(): pass

        @scenario("features/missing.feature", "Ghost")
        def ghost(): pass
        """,
    )

    result = build_migration_audit(config)

    assert result.feature_scenario_ids == ("features/good.feature::good",)
    assert result.user_facing_test_scenario_ids == ("features/missing.feature::ghost",)


def test_registration_path_resolution_supports_absolute_features_relative_and_missing(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    config = _project(project)
    feature = _write(project / "features" / "demo.feature", _DEMO_FEATURE)
    source = f"""
        from pytest_cuke import scenario

        @scenario({json.dumps(str(feature.resolve()))}, "Alpha")
        def absolute(): pass

        @scenario("demo.feature", scenario_name="Beta")
        def features_relative(): pass

        @scenario("features\\\\demo.feature", "Gamma")
        def backslash(): pass

        @scenario("features/missing.feature", "Missing Scenario")
        def missing(): pass
    """
    _write(project / "tests" / "test_registration.py", source)

    result = build_migration_audit(config)

    assert result.feature_scenario_ids == (
        "features/demo.feature::alpha",
        "features/demo.feature::beta",
    )
    assert result.user_facing_test_scenario_ids == (
        "features/demo.feature::alpha",
        "features/demo.feature::beta",
        "features/demo.feature::gamma",
        "features/missing.feature::missing scenario",
    )
    assert result.summary.duplicates_in_tests == 0


def test_registered_file_enumeration_resolves_registration_and_skips_blank_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path)
    _write(tmp_path / "features" / "demo.feature", _DEMO_FEATURE)
    _write(
        tmp_path / "tests" / "test_registration.py",
        """
        from pytest_cuke import scenarios

        @scenarios("features/demo.feature")
        def test_all(): pass
        """,
    )
    calls: list[Path] = []

    class FakeParser:
        def parse(self, path: Path, uri: str | None = None) -> SimpleNamespace:
            calls.append(path)
            return SimpleNamespace(
                all_scenarios=[
                    SimpleNamespace(name=""),
                    SimpleNamespace(name=" Valid   One "),
                    SimpleNamespace(name="Valid Two"),
                ]
            )

    fake = FakeParser()
    monkeypatch.setattr(
        migration_audit_module,
        "default_parser_registry",
        SimpleNamespace(
            get_parser_for_path=lambda path: ParserRegistration.native(fake)
        ),
    )

    result = build_migration_audit(config)

    expected = (
        "features/demo.feature::valid one",
        "features/demo.feature::valid two",
    )
    assert result.feature_scenario_ids == expected
    assert result.user_facing_test_scenario_ids == expected
    assert result.summary.coverage_percent == 100.0
    assert result.summary.duplicates_in_tests == 0
    assert len(calls) == 2


def test_registration_paths_accept_supported_feature_suffixes(tmp_path: Path) -> None:
    config = _source_project(
        tmp_path,
        """
        from pytest_cuke import scenario

        @scenario("features/a.feature", "Feature")
        def feature(): pass

        @scenario("features/a.gherkin", "Gherkin")
        def gherkin(): pass

        @scenario("features/a.feature.md", "Feature Md")
        def feature_md(): pass

        @scenario("features/a.gherkin.md", "Gherkin Md")
        def gherkin_md(): pass

        @scenario("features/a.json", "Json")
        def json_file(): pass

        @scenario("features/a.yaml", "Yaml")
        def yaml_file(): pass

        @scenario("features/a.yml", "Yml")
        def yml_file(): pass

        @scenario("features/a.hjson", "Hjson")
        def hjson_file(): pass

        @scenario("features/a.conf", "Conf")
        def conf_file(): pass

        @scenario("FEATURES\\\\A.FEATURE", "Upper")
        def upper(): pass

        @scenario("not-a-feature", "Ignored")
        def ignored(): pass
        """,
    )

    result = build_migration_audit(config)

    assert result.user_facing_test_scenario_ids == tuple(
        sorted(
            [
                "features/a.feature::feature",
                "features/a.gherkin::gherkin",
                "features/a.feature.md::feature md",
                "features/a.gherkin.md::gherkin md",
                "features/a.json::json",
                "features/a.yaml::yaml",
                "features/a.yml::yml",
                "features/a.hjson::hjson",
                "features/a.conf::conf",
                "features/a.feature::upper",
            ]
        )
    )


@pytest.mark.parametrize("threshold", [True, False, "80", 80.5, -1, 101])
def test_threshold_override_must_be_an_integer_from_zero_to_one_hundred(
    tmp_path: Path, threshold: object
) -> None:
    config = _project(tmp_path)

    with pytest.raises(MigrationAuditError, match="threshold must be an integer from 0 to 100"):
        build_migration_audit(config, threshold_percent=threshold)  # type: ignore[arg-type]
