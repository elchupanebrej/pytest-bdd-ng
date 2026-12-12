from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

TEST_GROUP_TAGS = frozenset({"unit", "integration", "contract", "e2e"})

_DECLARATION_KINDS = ("Feature", "Scenario Outline", "Scenario", "Background", "Rule", "Examples")
_TAG_LINE = re.compile(r"@[A-Za-z0-9_.\-]+(?:\s+@[A-Za-z0-9_.\-]+)*")


@dataclass(frozen=True, slots=True)
class MisplacedTestGroupTag:
    """One Test Group tag found somewhere other than above ``Feature:``."""

    path: Path
    line: int
    tag: str
    declaration: str | None

    def __str__(self) -> str:
        found = f"above {self.declaration}:" if self.declaration else "with no following Feature: declaration"
        return (
            f"{self.path}:{self.line}: Test Group tag @{self.tag} is only allowed "
            f"on a tag line immediately above Feature:, not {found}"
        )


def find_misplaced_test_group_tags(path: Path) -> tuple[MisplacedTestGroupTag, ...]:
    """Return group tags in ``path`` whose next declaration is not ``Feature:``.

    A tag line's declaration is the next declaration keyword after skipping
    blank lines, other tag lines, and comment lines. Lines that merely start
    with ``#`` (Markdown headings) have the heading markers stripped before
    the keyword check, so ``# Feature:`` counts as a Feature declaration.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    violations: list[MisplacedTestGroupTag] = []
    for index, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not _TAG_LINE.fullmatch(stripped):
            continue
        group_tags = [token[1:] for token in stripped.split() if token[1:] in TEST_GROUP_TAGS]
        if not group_tags:
            continue
        declaration = _next_declaration_kind(lines, index)
        if declaration == "Feature":
            continue
        violations.extend(
            MisplacedTestGroupTag(path=path, line=index + 1, tag=tag, declaration=declaration) for tag in group_tags
        )
    return tuple(violations)


def _next_declaration_kind(lines: list[str], index: int) -> str | None:
    for later in lines[index + 1 :]:
        stripped = later.strip()
        if not stripped or _TAG_LINE.fullmatch(stripped):
            continue
        kind = _declaration_kind(stripped)
        if kind is not None:
            return kind
        if stripped.startswith("#"):
            continue
        return None
    return None


def _declaration_kind(stripped: str) -> str | None:
    text = stripped.lstrip("#").strip()
    return next((kind for kind in _DECLARATION_KINDS if text.startswith(f"{kind}:")), None)
