from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest

from pytest_cuke.compatibility.matrix import (
    DEFAULT_EXECUTION_TARGETS,
    DEFAULT_FEATURE_PATTERNS,
    DEFAULT_TEST_PATTERNS,
    DEFAULT_TOX_ENV_TEMPLATE,
    CompatibilityConfig,
    CompatibilityConfigurationError,
    ToxTarget,
    _expand_tox_expression,
    build_matrix,
    classify_pair,
    entry_payload,
    expanded_tox_env_names,
    load_compatibility_config,
    normalize_pytest_factor,
    normalize_python_factor,
    pair_entry,
)

pytestmark = pytest.mark.unit


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(text), encoding="utf-8")
    return path


def _config(tmp_path: Path, **overrides: object) -> CompatibilityConfig:
    values: dict[str, object] = {
        "config_path": tmp_path / "pyproject.toml",
        "project_root": tmp_path,
        "features_directory": "features",
        "python_factors": ("311",),
        "pytest_factors": ("80",),
        "execution_targets": ("lin", "mac"),
        "tox_env_template": DEFAULT_TOX_ENV_TEMPLATE,
        "tox_targets": (),
        "feature_patterns": ("**/*.feature",),
        "test_patterns": ("**/*.py",),
        "threshold_percent": 80,
        "compatibility_source": "pytest-metadata",
    }
    values.update(overrides)
    return CompatibilityConfig(**values)


def test_load_explicit_toml_config_normalizes_every_setting(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "custom.toml",
        """
        [tool.pytest.ini_options]
        cuke_features_dir = " specs "

        [tool.pytest-cuke.compatibility]
        python-factors = ["3.12", "3.11", "3.11", " 3.10 "]
        pytest-factors = ["latest", "8.4.2", "80", "8.0.0"]
        execution-targets = ["WIN", "lin", "mac", "win"]
        tox-env-template = "py{python}-pytest{pytest}-{target}"
        compatibility-source = "  custom-source  "

        [tool.pytest-cuke.migration-audit]
        feature-patterns = ["**\\\\*.feature", "./features/**/*.gherkin", "features/**/*.feature"]
        test-registration-patterns = ["tests/**/*.py", "tests/**/*.py"]
        threshold-percent = 90
        """,
    )

    config = load_compatibility_config(path)

    assert config.config_path == path.resolve()
    assert config.project_root == tmp_path.resolve()
    assert config.features_directory == "specs"
    assert config.python_factors == ("310", "311", "312")
    assert config.pytest_factors == ("80", "842", "latest")
    assert config.execution_targets == ("lin", "mac", "win")
    assert config.tox_env_template == "py{python}-pytest{pytest}-{target}"
    assert config.tox_targets == ()
    assert config.feature_patterns == (
        "**/*.feature",
        "./features/**/*.gherkin",
        "features/**/*.feature",
    )
    assert config.test_patterns == ("tests/**/*.py",)
    assert config.threshold_percent == 90
    assert config.compatibility_source == "custom-source"


def test_toml_defaults_fill_audit_matrix_and_target_settings(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11"]
        pytest-factors = ["8.0"]
        """,
    )

    config = load_compatibility_config(path)

    assert config.features_directory == "features"
    assert config.python_factors == ("311",)
    assert config.pytest_factors == ("80",)
    assert config.execution_targets == DEFAULT_EXECUTION_TARGETS
    assert config.tox_env_template == DEFAULT_TOX_ENV_TEMPLATE
    assert config.feature_patterns == tuple(sorted(set(DEFAULT_FEATURE_PATTERNS)))
    assert config.test_patterns == DEFAULT_TEST_PATTERNS
    assert config.threshold_percent == 80
    assert config.compatibility_source == "pytest-metadata"


def test_toml_without_compatibility_table_requires_matrix_or_allows_audit_only(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.migration-audit]
        threshold-percent = 55
        """,
    )

    with pytest.raises(CompatibilityConfigurationError, match=r"add \[tool\.pytest-cuke\.compatibility\]"):
        load_compatibility_config(path)

    config = load_compatibility_config(path, require_matrix=False)
    assert config.python_factors == ()
    assert config.pytest_factors == ()
    assert config.threshold_percent == 55
    assert config.feature_patterns == tuple(sorted(set(DEFAULT_FEATURE_PATTERNS)))
    assert config.test_patterns == DEFAULT_TEST_PATTERNS


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            """
            [tool]
            pytest-cuke = "broken"
            """,
            r"\[tool\.pytest-cuke\] must be a table",
        ),
        (
            """
            tool = "broken"
            """,
            r"add \[tool\.pytest-cuke\.compatibility\]",
        ),
        (
            """
            [tool.pytest-cuke]
            compatibility = "broken"
            """,
            r"add \[tool\.pytest-cuke\.compatibility\]",
        ),
        (
            """
            [tool.pytest-cuke]
            compatibility = { python-factors = ["3.11"], pytest-factors = ["8.0"] }
            migration-audit = "broken"
            """,
            r"\[tool\.pytest-cuke\.migration-audit\] must be a table",
        ),
        (
            """
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.11"]
            """,
            r"needs non-empty python-factors and pytest-factors",
        ),
        (
            """
            [tool.pytest-cuke.compatibility]
            python-factors = []
            pytest-factors = ["8.0"]
            """,
            r"python-factors must be a non-empty array of versions",
        ),
        (
            """
            [tool.pytest-cuke.compatibility]
            python-factors = [3.11]
            pytest-factors = ["8.0"]
            """,
            r"each python-factors item must be a string",
        ),
        (
            """
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.banana"]
            pytest-factors = ["8.0"]
            """,
            r"invalid python-factors item '3\.banana'",
        ),
        (
            """
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.11"]
            pytest-factors = ["eight"]
            """,
            r"invalid pytest-factors item 'eight'",
        ),
    ],
)
def test_toml_rejects_invalid_structure_and_factor_lists(
    tmp_path: Path, body: str, message: str
) -> None:
    path = _write(tmp_path / "pyproject.toml", body)

    with pytest.raises(CompatibilityConfigurationError, match=message):
        load_compatibility_config(path)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ('execution-targets = "lin"', r"execution-targets must be a non-empty array"),
        ('execution-targets = ["  "]', r"execution-targets cannot be empty"),
        (
            'execution-targets = ["solaris", "LIN"]',
            r"unsupported execution target\(s\) solaris; use lin, mac, or win",
        ),
        ("tox-env-template = 5", r"tox-env-template must be a string"),
        (
            'tox-env-template = "{python}-{pytest}"',
            r"tox-env-template must include \{target or platform\} placeholder\(s\)",
        ),
        (
            'tox-env-template = "{python}-{platform}"',
            r"tox-env-template must include \{pytest\} placeholder\(s\)",
        ),
        (
            'tox-env-template = "{python}-{pytest}-{platform}-{bad"',
            r"invalid tox-env-template",
        ),
        ('feature-patterns = "*.feature"', r"feature-patterns must be a non-empty array"),
        ("feature-patterns = [1]", r"feature-patterns entries must be strings"),
        ('feature-patterns = ["  "]', r"feature-patterns cannot be empty"),
        (
            'feature-patterns = ["@ROOT@/*.feature"]',
            r"feature-patterns patterns must be relative to their root",
        ),
        (
            'test-registration-patterns = ["@ROOT@/tests/*.py"]',
            r"test-registration-patterns patterns must be relative to their root",
        ),
        ("threshold-percent = true", r"threshold-percent must be an integer from 0 to 100"),
        ('threshold-percent = "80"', r"threshold-percent must be an integer from 0 to 100"),
        ("threshold-percent = -1", r"threshold-percent must be an integer from 0 to 100"),
        ("threshold-percent = 101", r"threshold-percent must be an integer from 0 to 100"),
        ('compatibility-source = ""', r"compatibility-source must be a non-empty string"),
        ("compatibility-source = 1", r"compatibility-source must be a non-empty string"),
    ],
)
def test_toml_rejects_invalid_option_values(tmp_path: Path, extra: str, message: str) -> None:
    extra = extra.replace("@ROOT@", tmp_path.as_posix())
    if extra.startswith(("feature-patterns", "test-registration-patterns", "threshold-percent")):
        body = f"""
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11"]
        pytest-factors = ["8.0"]

        [tool.pytest-cuke.migration-audit]
        {extra}
        """
    else:
        body = f"""
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11"]
        pytest-factors = ["8.0"]
        {extra}
        """
    path = _write(tmp_path / "pyproject.toml", body)

    with pytest.raises(CompatibilityConfigurationError, match=message):
        load_compatibility_config(path)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            """
            [tool]
            pytest = "broken"
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.11"]
            pytest-factors = ["8.0"]
            """,
            r"\[tool\.pytest\] must be a table",
        ),
        (
            """
            [tool.pytest]
            ini_options = "broken"
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.11"]
            pytest-factors = ["8.0"]
            """,
            r"\[tool\.pytest\.ini_options\] must be a table",
        ),
        (
            """
            [tool.pytest.ini_options]
            cuke_features_dir = "   "
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.11"]
            pytest-factors = ["8.0"]
            """,
            r"cuke_features_dir must be a non-empty string",
        ),
        (
            """
            [tool.pytest.ini_options]
            cuke_features_dir = 3
            [tool.pytest-cuke.compatibility]
            python-factors = ["3.11"]
            pytest-factors = ["8.0"]
            """,
            r"cuke_features_dir must be a non-empty string",
        ),
    ],
)
def test_toml_rejects_invalid_features_directory_configuration(
    tmp_path: Path, body: str, message: str
) -> None:
    path = _write(tmp_path / "pyproject.toml", body)

    with pytest.raises(CompatibilityConfigurationError, match=message):
        load_compatibility_config(path)


def test_load_config_reports_invalid_toml_unsupported_suffix_and_missing_file(tmp_path: Path) -> None:
    invalid_toml = _write(tmp_path / "pyproject.toml", "not = [valid")
    with pytest.raises(CompatibilityConfigurationError, match="invalid TOML configuration"):
        load_compatibility_config(invalid_toml)

    yaml_path = _write(tmp_path / "config.yaml", "tool: {}\n")
    with pytest.raises(CompatibilityConfigurationError, match=r"unsupported configuration format '\.yaml'"):
        load_compatibility_config(yaml_path)

    missing = tmp_path / "missing.toml"
    with pytest.raises(CompatibilityConfigurationError, match="configuration file does not exist"):
        load_compatibility_config(missing)


def test_load_config_reports_unreadable_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11"]
        pytest-factors = ["8.0"]
        """,
    )

    def deny_read(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", deny_read)
    with pytest.raises(CompatibilityConfigurationError, match=r"cannot read configuration.*denied"):
        load_compatibility_config(path)


def test_load_config_finds_pyproject_upward_or_reports_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    nested = project / "src" / "package"
    nested.mkdir(parents=True)
    path = _write(
        project / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11"]
        pytest-factors = ["8.0"]
        """,
    )

    monkeypatch.chdir(nested)
    assert load_compatibility_config().config_path == path.resolve()

    monkeypatch.setattr(Path, "cwd", classmethod(lambda cls: Path("/no/pyproject/here")))
    with pytest.raises(CompatibilityConfigurationError, match=r"no active pyproject.toml found"):
        load_compatibility_config()


def test_toml_config_reads_tox_targets_when_template_is_disabled(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11", "3.12", "3.13"]
        pytest-factors = ["8.0", "8.2", "8.3", "latest"]
        tox-env-template = ""
        """,
    )
    _write(
        tmp_path / "tox.ini",
        """
        [tox]
        envlist =
            py311-pytest80-linux
            py312-pytestlatest-macos
            pypy312-pytestlatest
            py313-pytest82-windows
            py313-pytest83-windows
            docs
            py{311,312-pytest80-lin
        """,
    )

    config = load_compatibility_config(tmp_path / "pyproject.toml")

    assert config.tox_env_template is None
    assert [(target.name, target.python_factor, target.pytest_factor, target.execution_target) for target in config.tox_targets] == [
        ("py311-pytest80-linux", "311", "80", "lin"),
        ("py312-pytestlatest-macos", "312", "latest", "mac"),
        ("py313-pytest82-windows", "313", "82", "win"),
        ("py313-pytest83-windows", "313", "83", "win"),
        ("pypy312-pytestlatest", "312", "latest", None),
    ]


def test_toml_config_ignores_absent_or_invalid_tox_ini(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        """
        [tool.pytest-cuke.compatibility]
        python-factors = ["3.11"]
        pytest-factors = ["8.0"]
        tox-env-template = ""
        """,
    )
    config = load_compatibility_config(tmp_path / "pyproject.toml")
    assert config.tox_targets == ()

    _write(
        tmp_path / "tox.ini",
        """
        [tox]
        env_list = py311-pytest80-lin
        [tox]
        env_list = py312-pytest84-lin
        """,
    )
    config = load_compatibility_config(tmp_path / "pyproject.toml")
    assert config.tox_targets == ()


def test_load_ini_config_defaults_and_derived_targets(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "tox.ini",
        """
        [tox]
        env_list = py311-pytest80-lin, py312-pytestlatest
        """,
    )

    config = load_compatibility_config(path)

    assert config.config_path == path.resolve()
    assert config.project_root == tmp_path.resolve()
    assert config.features_directory == "features"
    assert config.python_factors == ("311", "312")
    assert config.pytest_factors == ("80", "latest")
    assert config.execution_targets == ("lin",)
    assert config.tox_env_template is None
    assert [(target.name, target.python_factor, target.pytest_factor, target.execution_target) for target in config.tox_targets] == [
        ("py311-pytest80-lin", "311", "80", "lin"),
        ("py312-pytestlatest", "312", "latest", None),
    ]
    assert config.feature_patterns == tuple(sorted(set(DEFAULT_FEATURE_PATTERNS)))
    assert config.test_patterns == DEFAULT_TEST_PATTERNS
    assert config.threshold_percent == 80
    assert config.compatibility_source == "tox-ini-factors"


def test_load_ini_config_reads_configured_sections_and_envlist_fallback(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "tox.ini",
        """
        [tox]
        envlist =
            py311-pytest80-linux
            py313-pytest82-macos
            py313-pytest83-macos

        [pytest-cuke-compatibility]
        execution_targets = win, lin
        compatibility_source =  ini-source\x20

        [pytest-cuke-migration-audit]
        feature_patterns =
            features/**/*.feature
            specs/**/*.gherkin
        test_registration_patterns = tests/**/*.py, checks/**/*.py
        threshold_percent = 95

        [tool:pytest]
        cuke_features_dir = legacy-features
        """,
    )

    config = load_compatibility_config(path)

    assert config.python_factors == ("311", "313")
    assert config.pytest_factors == ("80", "82", "83")
    assert config.execution_targets == ("lin", "win")
    assert config.compatibility_source == "ini-source"
    assert config.feature_patterns == ("features/**/*.feature", "specs/**/*.gherkin")
    assert config.test_patterns == ("checks/**/*.py", "tests/**/*.py")
    assert config.threshold_percent == 95
    assert config.features_directory == "legacy-features"
    assert [target.name for target in config.tox_targets] == [
        "py311-pytest80-linux",
        "py313-pytest82-macos",
        "py313-pytest83-macos",
    ]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            """
            [tox
            env_list = py311-pytest80-lin
            """,
            r"invalid INI configuration",
        ),
        (
            """
            [pytest]
            addopts = -q
            """,
            r"expected a \[tox\] section with env_list",
        ),
        (
            """
            [tox]
            env_list =\x20\x20\x20
            """,
            r"\[tox\] env_list is empty",
        ),
        (
            """
            [tox]
            env_list = docs, lint
            """,
            r"\[tox\] env_list must contain pyNNN and pytestNNN/latest factors",
        ),
        (
            """
            [tox]
            env_list = py311-pytest80-lin
            [pytest-cuke-migration-audit]
            threshold_percent = high
            """,
            r"threshold_percent must be an integer from 0 to 100",
        ),
        (
            """
            [tox]
            env_list = py311-pytest80-lin
            [pytest-cuke-migration-audit]
            threshold_percent = 101
            """,
            r"threshold-percent must be an integer from 0 to 100",
        ),
        (
            """
            [tox]
            env_list = py311-pytest80-lin
            [pytest-cuke-compatibility]
            compatibility_source =\x20\x20\x20
            """,
            r"compatibility_source cannot be empty",
        ),
        (
            """
            [tox]
            env_list = py311-pytest80-lin
            [pytest]
            cuke_features_dir =\x20\x20\x20
            """,
            r"cuke_features_dir cannot be empty",
        ),
        (
            """
            [tox]
            env_list = py{311,312-pytest80-lin
            """,
            r"malformed factor expression",
        ),
    ],
)
def test_ini_config_reports_invalid_configuration(tmp_path: Path, body: str, message: str) -> None:
    path = _write(tmp_path / "tox.ini", body)

    with pytest.raises(CompatibilityConfigurationError, match=message):
        load_compatibility_config(path)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("py311-pytest80-lin", ("py311-pytest80-lin",)),
        ("py{311,312}-pytest{80,84}-{lin,mac}", (
            "py311-pytest80-lin",
            "py311-pytest80-mac",
            "py311-pytest84-lin",
            "py311-pytest84-mac",
            "py312-pytest80-lin",
            "py312-pytest80-mac",
            "py312-pytest84-lin",
            "py312-pytest84-mac",
        )),
    ],
)
def test_expand_tox_expression_recursively_expands_choices(
    tmp_path: Path, expression: str, expected: tuple[str, ...]
) -> None:
    assert _expand_tox_expression(expression, tmp_path / "tox.ini") == expected


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("py311-pytest80-lin}", "unmatched closing brace"),
        ("py{311,312-pytest80-lin", "malformed factor expression"),
        ("py{{311,312}}-pytest80-lin", "malformed factor expression"),
        ("py{}-pytest80-lin", "empty tox factor"),
        ("py{311,}-pytest80-lin", "empty tox factor"),
    ],
)
def test_expand_tox_expression_rejects_malformed_expressions(
    tmp_path: Path, expression: str, message: str
) -> None:
    with pytest.raises(CompatibilityConfigurationError, match=message):
        _expand_tox_expression(expression, tmp_path / "tox.ini")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("3.10", "310"),
        ("3.9", "39"),
        ("3.12.1", "312"),
        ("py310", "310"),
        ("310", "310"),
        (" 39 ", "39"),
        ("4.11", "411"),
    ],
)
def test_normalize_python_factor_accepts_dotted_and_compact_versions(value: str, expected: str) -> None:
    assert normalize_python_factor(value) == expected


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "expected a Python version"),
        ("three", "expected a Python version"),
        ("py3.10", "expected a Python version"),
        ("3100", "expected a Python version"),
        ("10.0", "only supports one-digit Python major versions"),
        ("3.100", "only supports one-digit Python major versions"),
    ],
)
def test_normalize_python_factor_rejects_invalid_values(value: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        normalize_python_factor(value)


def test_normalize_python_factor_rejects_factor_parse_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pytest_cuke.compatibility.matrix._parse_python_factor", lambda value: None)
    with pytest.raises(ValueError, match="unsupported Python factor"):
        normalize_python_factor("3.10")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("latest", "latest"),
        ("LATEST", "latest"),
        ("8.0", "80"),
        ("6.2.5", "625"),
        ("9", "9"),
        ("pytest80", "80"),
        ("8.0.0", "80"),
        (" 9.1.1 ", "911"),
    ],
)
def test_normalize_pytest_factor_accepts_dotted_patch_and_latest(value: str, expected: str) -> None:
    assert normalize_pytest_factor(value) == expected


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "expected a pytest version"),
        ("eight", "expected a pytest version"),
        ("pytest8.0", "expected a pytest version"),
        ("10.0", "only supports single-digit version components"),
        ("8.10", "only supports single-digit version components"),
        ("8.0.10", "only supports single-digit version components"),
    ],
)
def test_normalize_pytest_factor_rejects_invalid_values(value: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        normalize_pytest_factor(value)


def test_normalize_pytest_factor_rejects_factor_parse_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pytest_cuke.compatibility.matrix._parse_pytest_factor", lambda value: None)
    with pytest.raises(ValueError, match="unsupported pytest factor"):
        normalize_pytest_factor("8.0")


@pytest.mark.parametrize(
    ("python_factor", "pytest_factor", "expected"),
    [
        ("3.11", "8.0", (True, True, "compatible")),
        ("311", "latest", (True, True, "compatible")),
        ("3.10", "8.0", (True, False, "eol_python")),
        ("3.8", "8.4", (False, False, "eol_python")),
        ("3.11", "7.4", (False, False, "eol_pytest")),
        ("3.14", "8.4", (True, True, "compatible")),
        ("3.14", "8.4.1", (False, False, "eol_pytest")),
        ("3.15", "9.0", (False, False, "eol_pytest")),
        ("3.15", "9.1.1", (True, True, "compatible")),
        ("3.13", "8.1", (False, True, "python_not_supported_by_pytest")),
        ("3.11", "8.5", (False, False, "pytest_unavailable")),
        ("not-a-version", "8.0", (False, False, "python_unavailable")),
        ("3.11", "not-a-version", (False, False, "pytest_unavailable")),
    ],
)
def test_classify_pair_reports_upstream_and_project_support(
    python_factor: str, pytest_factor: str, expected: tuple[bool, bool, str]
) -> None:
    assert classify_pair(python_factor, pytest_factor) == expected


def test_build_matrix_classifies_product_and_assigns_policy_tox_name(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        python_factors=("310", "311"),
        pytest_factors=("80", "latest"),
        execution_targets=("lin", "mac"),
        compatibility_source="custom-source",
    )

    entries = build_matrix(config)

    assert [
        (
            entry.python_version,
            entry.pytest_version,
            entry.is_compatible,
            entry.is_supported,
            entry.reason_code,
            entry.tox_env_name,
        )
        for entry in entries
    ] == [
        ("3.10", "8.0", True, False, "eol_python", None),
        ("3.10", "latest", True, False, "eol_python", None),
        ("3.11", "8.0", True, True, "compatible", "py311-pytest80-coverage-lin"),
        ("3.11", "latest", True, True, "compatible", "py311-pytestlatest-coverage-lin"),
    ]
    assert all(entry.execution_targets == ("lin", "mac") for entry in entries)
    assert all(entry.compatibility_source == "custom-source" for entry in entries)


def test_build_matrix_uses_configured_tox_targets_when_no_template(tmp_path: Path) -> None:
    targets = (
        ToxTarget("py311-pytest80-mac", "311", "80", "mac"),
        ToxTarget("py311-pytest80-lin", "311", "80", "lin"),
        ToxTarget("py310-pytest80-lin", "310", "80", "lin"),
    )
    config = _config(
        tmp_path,
        python_factors=("310", "311"),
        pytest_factors=("80",),
        tox_env_template=None,
        tox_targets=targets,
    )

    entries = build_matrix(config)

    assert [(entry.python_version, entry.tox_env_name) for entry in entries] == [
        ("3.10", None),
        ("3.11", "py311-pytest80-mac"),
    ]


def test_expanded_tox_env_names_formats_template_only_for_accepted_pairs(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        python_factors=("310", "311", "312"),
        pytest_factors=("80", "84", "85"),
        execution_targets=("lin", "mac"),
        tox_env_template="py{python}-pytest{pytest}-{target}",
    )

    assert expanded_tox_env_names(config) == [
        "py311-pytest80-lin",
        "py311-pytest80-mac",
        "py311-pytest84-lin",
        "py311-pytest84-mac",
        "py312-pytest80-lin",
        "py312-pytest80-mac",
        "py312-pytest84-lin",
        "py312-pytest84-mac",
    ]


def test_expanded_tox_env_names_filters_configured_tox_targets(tmp_path: Path) -> None:
    targets = (
        ToxTarget("py311-pytest80-mac", "311", "80", "mac"),
        ToxTarget("py311-pytest80-lin", "311", "80", "lin"),
        ToxTarget("py311-pytest84-win", "311", "84", "win"),
        ToxTarget("py310-pytest80-lin", "310", "80", "lin"),
        ToxTarget("py311-pytest70-lin", "311", "70", "lin"),
    )
    config = _config(
        tmp_path,
        python_factors=("310", "311"),
        pytest_factors=("70", "80", "84"),
        tox_env_template=None,
        tox_targets=targets,
    )

    assert expanded_tox_env_names(config) == [
        "py311-pytest80-lin",
        "py311-pytest80-mac",
        "py311-pytest84-win",
    ]


def test_entry_payload_uses_stable_public_keys(tmp_path: Path) -> None:
    entry = pair_entry(_config(tmp_path), "3.11", "8.0")

    assert entry_payload(entry) == {
        "pythonVersion": "3.11",
        "pytestVersion": "8.0",
        "isCompatible": True,
        "isSupported": True,
        "reasonCode": "compatible",
        "executionTargets": ["lin", "mac"],
        "compatibilitySource": "pytest-metadata",
        "toxEnvName": "py311-pytest80-coverage-lin",
    }


def test_pair_entry_classifies_pairs_outside_the_grid(tmp_path: Path) -> None:
    config = _config(tmp_path, tox_env_template="py{python}-pytest{pytest}-{platform}")

    accepted = pair_entry(config, "3.12", "8.4")
    assert accepted.python_version == "3.12"
    assert accepted.pytest_version == "8.4"
    assert (accepted.is_compatible, accepted.is_supported, accepted.reason_code) == (
        True,
        True,
        "compatible",
    )
    assert accepted.tox_env_name == "py312-pytest84-lin"

    invalid_python = pair_entry(config, "bogus", "8.0")
    assert invalid_python.python_version == "bogus"
    assert invalid_python.pytest_version == "8.0"
    assert (invalid_python.is_compatible, invalid_python.is_supported, invalid_python.reason_code) == (
        False,
        False,
        "python_unavailable",
    )
    assert invalid_python.tox_env_name is None

    invalid_pytest = pair_entry(config, "3.11", "bogus")
    assert invalid_pytest.python_version == "3.11"
    assert invalid_pytest.pytest_version == "bogus"
    assert (invalid_pytest.is_compatible, invalid_pytest.is_supported, invalid_pytest.reason_code) == (
        False,
        False,
        "pytest_unavailable",
    )
    assert invalid_pytest.tox_env_name is None

    unsupported = pair_entry(config, "3.10", "8.0")
    assert unsupported.python_version == "3.10"
    assert (unsupported.is_compatible, unsupported.is_supported, unsupported.reason_code) == (
        True,
        False,
        "eol_python",
    )
    assert unsupported.tox_env_name is None


def test_pair_entry_uses_configured_tox_targets_when_no_template(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        python_factors=("311",),
        pytest_factors=("80",),
        tox_env_template=None,
        tox_targets=(
            ToxTarget("py311-pytest80-lin", "311", "80", "lin"),
            ToxTarget("py311-pytest80-mac", "311", "80", "mac"),
        ),
        execution_targets=("lin",),
    )

    accepted = pair_entry(config, "311", "80")
    assert accepted.tox_env_name == "py311-pytest80-lin"

    unmatched = pair_entry(config, "3.12", "8.4")
    assert unmatched.tox_env_name is None
