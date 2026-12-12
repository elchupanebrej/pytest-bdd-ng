from __future__ import annotations

from pathlib import Path

import pytest

from pytest_cuke.test_groups.feature_tags import find_misplaced_test_group_tags

REPO_ROOT = Path(__file__).resolve().parents[3]


def _violations(tmp_path: Path, content: str, name: str = "sample.feature") -> list[str]:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return [str(violation) for violation in find_misplaced_test_group_tags(path)]


def test_group_tag_above_feature_passes(tmp_path: Path) -> None:
    assert _violations(tmp_path, "@integration\nFeature: Example\n") == []


@pytest.mark.parametrize(
    "declaration",
    ["Scenario: Example", "Scenario Outline: Example", "Background:", "Rule:", "Examples:"],
)
def test_group_tag_above_non_feature_declaration_fails(tmp_path: Path, declaration: str) -> None:
    violations = _violations(tmp_path, f"@integration\n{declaration}\n")

    assert len(violations) == 1
    assert "sample.feature:1" in violations[0]
    assert "@integration" in violations[0]


@pytest.mark.parametrize("lane_tag", ["external", "slow", "typecheck", "doc_gen"])
def test_lane_tags_above_scenario_pass(tmp_path: Path, lane_tag: str) -> None:
    assert _violations(tmp_path, f"@{lane_tag}\nScenario: Example\n") == []


def test_mixed_tag_line_reports_only_the_group_tag(tmp_path: Path) -> None:
    violations = _violations(tmp_path, "@slow @integration\nScenario: Example\n")

    assert len(violations) == 1
    assert "@integration" in violations[0]


def test_stacked_tag_lines_above_feature_pass(tmp_path: Path) -> None:
    assert _violations(tmp_path, "@unit\n@slow\nFeature: Example\n") == []


def test_markdown_feature_heading_passes_and_scenario_heading_fails(tmp_path: Path) -> None:
    assert _violations(tmp_path, "@e2e\n# Feature: Example\n", name="sample.feature.md") == []

    violations = _violations(
        tmp_path,
        "# Feature: Example\n@e2e\n### Scenario: Example\n",
        name="sample.feature.md",
    )

    assert len(violations) == 1
    assert "sample.feature.md:2" in violations[0]


def test_group_tag_with_trailing_comment_above_scenario_fails(tmp_path: Path) -> None:
    violations = _violations(tmp_path, "@e2e # @unit\nScenario: Example\n")

    assert len(violations) == 1
    assert "@e2e" in violations[0]
    assert "@unit" not in violations[0]


def test_group_tag_with_trailing_comment_above_feature_passes(tmp_path: Path) -> None:
    assert _violations(tmp_path, "@e2e # comment\nFeature: Example\n") == []
    assert _violations(tmp_path, "@slow # @e2e\nScenario: Example\n") == []


def test_feature_comment_in_plain_feature_does_not_legitimize_scenario(tmp_path: Path) -> None:
    violations = _violations(tmp_path, "@e2e\n# Feature: Example\nScenario: Example\n")

    assert len(violations) == 1
    assert "@e2e" in violations[0]


def test_feature_heading_in_markdown_feature_still_passes(tmp_path: Path) -> None:
    assert _violations(tmp_path, "@e2e\n# Feature: Example\n", name="sample.feature.md") == []


def test_current_feature_files_have_no_misplaced_group_tags() -> None:
    features_root = REPO_ROOT / "features"
    paths = sorted(features_root.rglob("*.feature")) + sorted(features_root.rglob("*.feature.md"))
    assert paths, "expected feature files under features/"

    violations = [str(violation) for path in paths for violation in find_misplaced_test_group_tags(path)]

    assert violations == []
