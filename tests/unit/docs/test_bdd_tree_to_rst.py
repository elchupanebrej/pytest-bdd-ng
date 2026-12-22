from __future__ import annotations

import importlib
import sys
import types
from filecmp import dircmp
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture
def bdd(monkeypatch: pytest.MonkeyPatch):
    panflute = types.ModuleType("panflute")

    class Header:
        def __init__(self, *content: Any, level: int) -> None:
            self.content = content
            self.level = level

    panflute.Header = Header  # type: ignore[attr-defined]
    pycmarkgfm = types.ModuleType("pycmarkgfm")
    pycmarkgfm.gfm_to_html = lambda text: text  # type: ignore[attr-defined]
    pypandoc = types.ModuleType("pypandoc")
    pypandoc.convert_text = lambda html, to, format, extra_args: html  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "panflute", panflute)
    monkeypatch.setitem(sys.modules, "pycmarkgfm", pycmarkgfm)
    monkeypatch.setitem(sys.modules, "pypandoc", pypandoc)
    module_names = (
        "pytest_cuke.script.bdd_tree_to_rst",
        "pytest_cuke.script.docs_drift",
    )
    saved = {name: sys.modules.pop(name, None) for name in module_names}
    try:
        module = importlib.import_module("pytest_cuke.script.bdd_tree_to_rst")
        yield module, panflute, pycmarkgfm, pypandoc
    finally:
        for name in module_names:
            sys.modules.pop(name, None)
        for name, saved_module in saved.items():
            if saved_module is not None:
                sys.modules[name] = saved_module


def test_strip_pandoc_heading_targets_removes_only_explicit_target_lines(bdd) -> None:
    module, *_ = bdd
    content = (
        "Intro\n\n"
        ".. _scenario-1:\n\n"
        "Scenario:\n'''''''''\n\n"
        ".. _second_target:\n\n"
        "Next:\n#####\n\n"
        ".. _bad target:\n\n"
        ".. _-leading:\n\n"
        ".. _single:\n"
        "After\n"
    )

    assert module.strip_pandoc_heading_targets(content) == (
        "Intro\n\n"
        "Scenario:\n'''''''''\n\n"
        "Next:\n#####\n\n"
        ".. _bad target:\n\n"
        ".. _-leading:\n\n"
        ".. _single:\n"
        "After\n"
    )


def test_normalize_code_languages_replaces_unsupported_fences_only(bdd) -> None:
    module, *_ = bdd
    content = dedent(
        """\
        .. code:: gherkin

           Feature: x

        .. code:: csv
           a,b

        \t.. code:: tsv
           a\tb

           .. code:: csv
              nested indent

        .. code:: CSV
        .. code:: python
        .. code:: csv extra
        """
    )

    assert module.normalize_code_languages(content) == dedent(
        """\
        .. code:: gherkin

           Feature: x

        .. code:: text
           a,b

        \t.. code:: text
           a\tb

           .. code:: text
              nested indent

        .. code:: CSV
        .. code:: python
        .. code:: csv extra
        """
    )
    assert module.normalize_code_languages("") == ""


def test_diff_folders_detects_top_level_nested_and_identical_trees(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bdd
) -> None:
    module, *_ = bdd
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "same.txt").write_text("left\n", encoding="utf-8")
    (right / "same.txt").write_text("right\n", encoding="utf-8")
    (left / "extra_left.txt").write_text("left only\n", encoding="utf-8")
    (right / "extra_right.txt").write_text("right only\n", encoding="utf-8")

    top_result = module.diff_folders(dircmp(str(left), str(right)))
    assert len(top_result) == 3
    assert sorted(top_result[0]) == ["same.txt"]
    assert sorted(top_result[1]) == ["extra_left.txt"]
    assert sorted(top_result[2]) == ["extra_right.txt"]
    assert capsys.readouterr().out != ""

    nested_left = tmp_path / "nested_left"
    nested_right = tmp_path / "nested_right"
    (nested_left / "sub").mkdir(parents=True)
    (nested_right / "sub").mkdir(parents=True)
    (nested_left / "shared.txt").write_text("same\n", encoding="utf-8")
    (nested_right / "shared.txt").write_text("same\n", encoding="utf-8")
    (nested_left / "sub" / "changed.txt").write_text("old\n", encoding="utf-8")
    (nested_right / "sub" / "changed.txt").write_text("new\n", encoding="utf-8")

    nested_result = module.diff_folders(
        dircmp(str(nested_left), str(nested_right), shallow=False)
    )
    assert nested_result == [[["changed.txt"], [], []]]
    assert capsys.readouterr().out != ""

    identical_left = tmp_path / "identical_left"
    identical_right = tmp_path / "identical_right"
    (identical_left / "sub").mkdir(parents=True)
    (identical_right / "sub").mkdir(parents=True)
    (identical_left / "same.txt").write_text("same\n", encoding="utf-8")
    (identical_right / "same.txt").write_text("same\n", encoding="utf-8")

    assert module.diff_folders(
        dircmp(str(identical_left), str(identical_right), shallow=False)
    ) == []
    assert capsys.readouterr().out == ""


def test_adjust_heading_level_clones_headers_and_passes_other_nodes_through(bdd) -> None:
    module, panflute, *_ = bdd
    header = panflute.Header("Title", "Subtitle", level=2)

    adjusted = module.adjust_heading_level(header, object(), level=1)

    assert isinstance(adjusted, panflute.Header)
    assert adjusted is not header
    assert adjusted.level == 3
    assert adjusted.content == ("Title", "Subtitle")

    other = object()
    assert module.adjust_heading_level(other, object(), level=1) is other


def test_index_underline_scales_and_caps_nesting(bdd) -> None:
    module, *_ = bdd

    assert module.index_underline(1, "abc") == "---"
    assert module.index_underline(2, "abc") == "###"
    assert module.index_underline(5, "abcd") == "####"
    assert module.index_underline(1, "") == ""


def test_convert_builds_index_fragments_and_includes_all_file_kinds(
    tmp_path: Path, bdd
) -> None:
    module, _panflute, pycmarkgfm, pypandoc = bdd
    features = tmp_path / "features"
    output = tmp_path / "docs" / "features"
    temp = tmp_path / "temp"
    temp.mkdir()
    features.mkdir()
    (features / "a.gherkin").write_text("Feature: A\n", encoding="utf-8")
    (features / "b.feature").write_text("Feature: B\n", encoding="utf-8")
    (features / "data.bdd.yaml").write_text("Feature: Data\n", encoding="utf-8")
    guide_text = "# Feature: Guide\n\nBody guide\n"
    markdown_text = "# Feature: Sub\n\nBody sub\n"
    nested_text = "# Feature: Nested\n\nBody nested\n"
    (features / "guide.feature.md").write_text(guide_text, encoding="utf-8")
    (features / "other").mkdir()
    (features / "sub").mkdir()
    (features / "sub" / "c.gherkin").write_text("Feature: C\n", encoding="utf-8")
    (features / "sub" / "markdown2.feature.md").write_text(markdown_text, encoding="utf-8")
    (features / "sub" / "deep").mkdir()
    (features / "sub" / "deep" / "nested.gherkin.md").write_text(nested_text, encoding="utf-8")

    gfm_calls: list[str] = []
    pandoc_calls: list[tuple[str, str, str, list[str]]] = []

    def fake_gfm(text: str) -> str:
        gfm_calls.append(text)
        return f"HTML:{text}"

    def fake_convert(
        html_data: str, to: str, format: str, extra_args: list[str]
    ) -> str:
        pandoc_calls.append((html_data, to, format, extra_args))
        return ".. _scenario-1:\n\nHeading\n=======\n\n.. code:: csv\n\n   a,b\n"

    pycmarkgfm.gfm_to_html = fake_gfm
    pypandoc.convert_text = fake_convert

    module.convert(features.resolve(), output.resolve(), temp)

    index = (temp / "features.rst").read_text(encoding="utf-8")
    assert index.startswith("Features\n========\n\n.. NOTE::")
    assert index.endswith("\n")
    assert not index.endswith("\n\n")
    assert "\nguide\n-----\n\n.. include:: guide.feature.rst\n" in index
    assert "\nmarkdown2\n#########\n\n.. include:: sub/markdown2.feature.rst\n" in index
    assert "\nnested\n######\n\n.. include:: sub/deep/nested.gherkin.rst\n" in index
    assert (
        "\na\n-\n\n.. include:: ../../features/a.gherkin\n   :code: gherkin\n"
        in index
    )
    assert (
        "\nb\n-\n\n.. include:: ../../features/b.feature\n   :code: gherkin\n"
        in index
    )
    assert (
        "\nc\n#\n\n.. include:: ../../features/sub/c.gherkin\n   :code: gherkin\n"
        in index
    )
    assert (
        "\ndata.bdd\n--------\n\n.. include:: ../../features/data.bdd.yaml\n   :code: yaml\n"
        in index
    )
    assert "\nother\n-----\n" in index
    assert "\nsub\n---\n" in index
    assert "\ndeep\n####\n" in index

    expected_fragment = "Heading\n=======\n\n.. code:: text\n\n   a,b\n"
    assert (temp / "guide.feature.rst").read_text(encoding="utf-8") == expected_fragment
    assert (
        temp / "sub" / "markdown2.feature.rst"
    ).read_text(encoding="utf-8") == expected_fragment
    assert (
        temp / "sub" / "deep" / "nested.gherkin.rst"
    ).read_text(encoding="utf-8") == expected_fragment
    assert gfm_calls == [guide_text, markdown_text, nested_text]
    assert pandoc_calls == [
        (
            f"HTML:{guide_text}",
            "rst",
            "html",
            ["--shift-heading-level-by=2"],
        ),
        (
            f"HTML:{markdown_text}",
            "rst",
            "html",
            ["--shift-heading-level-by=3"],
        ),
        (
            f"HTML:{nested_text}",
            "rst",
            "html",
            ["--shift-heading-level-by=3"],
        ),
    ]
