from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture
def scripts(monkeypatch: pytest.MonkeyPatch):
    panflute = types.ModuleType("panflute")

    class Header:
        def __init__(self, *content: object, level: int) -> None:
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
        bdd_module = importlib.import_module("pytest_cuke.script.bdd_tree_to_rst")
        drift_module = importlib.import_module("pytest_cuke.script.docs_drift")
        yield drift_module, bdd_module
    finally:
        for name in module_names:
            sys.modules.pop(name, None)
        for name, saved_module in saved.items():
            if saved_module is not None:
                sys.modules[name] = saved_module


def test_normalize_trailing_whitespace_strips_spaces_and_tabs_in_rst_files(
    tmp_path: Path, scripts
) -> None:
    drift_module, _ = scripts
    docs = tmp_path / "docs"
    (docs / "nested").mkdir(parents=True)
    (docs / "a.rst").write_text(
        "line one   \nline two\t \nkeep  inner\nno newline   ",
        encoding="utf-8",
    )
    (docs / "nested" / "b.rst").write_text("a \t\nb\n", encoding="utf-8")
    (docs / "keep.txt").write_text("keep  \n", encoding="utf-8")

    drift_module.normalize_trailing_whitespace(docs)

    assert (docs / "a.rst").read_text(encoding="utf-8") == (
        "line one\nline two\nkeep  inner\nno newline"
    )
    assert (docs / "nested" / "b.rst").read_text(encoding="utf-8") == "a\nb\n"
    assert (docs / "keep.txt").read_text(encoding="utf-8") == "keep  \n"

    empty = tmp_path / "empty"
    empty.mkdir()
    drift_module.normalize_trailing_whitespace(empty)
    assert list(empty.iterdir()) == []


def test_drift_reports_missing_extra_and_changed_pages_in_stable_order(
    tmp_path: Path, scripts
) -> None:
    drift_module, _ = scripts
    committed = tmp_path / "committed"
    generated = tmp_path / "generated"
    committed.mkdir()
    generated.mkdir()
    (committed / "z_only_committed.rst").write_text("committed\n", encoding="utf-8")
    (committed / "a_only_committed.rst").write_text("committed\n", encoding="utf-8")
    (committed / "nested").mkdir()
    (committed / "nested" / "only_committed.rst").write_text(
        "committed\n", encoding="utf-8"
    )
    (committed / "same.rst").write_text("same\n", encoding="utf-8")
    (generated / "same.rst").write_text("same\n", encoding="utf-8")
    (committed / "different.rst").write_text("old\n", encoding="utf-8")
    (generated / "different.rst").write_text("new\n", encoding="utf-8")
    (generated / "z_only_generated.rst").write_text("generated\n", encoding="utf-8")
    (generated / "b_only_generated.rst").write_text("generated\n", encoding="utf-8")
    (committed / "ignored.txt").write_text("ignored\n", encoding="utf-8")
    (generated / "ignored.txt").write_text("ignored\n", encoding="utf-8")

    assert drift_module.drift(committed, generated) == [
        "checked in but not generated: a_only_committed.rst",
        "checked in but not generated: nested/only_committed.rst",
        "checked in but not generated: z_only_committed.rst",
        "generated but not checked in: b_only_generated.rst",
        "generated but not checked in: z_only_generated.rst",
        "generated page differs from its source: different.rst",
    ]

    same_a = tmp_path / "same_a"
    same_b = tmp_path / "same_b"
    same_a.mkdir()
    same_b.mkdir()
    (same_a / "same.rst").write_text("identical\n", encoding="utf-8")
    (same_b / "same.rst").write_text("identical\n", encoding="utf-8")
    assert drift_module.drift(same_a, same_b) == []


def test_check_resolves_inputs_generates_then_normalizes_and_diffs(
    tmp_path: Path, scripts, monkeypatch: pytest.MonkeyPatch
) -> None:
    drift_module, _ = scripts
    features = tmp_path / "features"
    features.mkdir()
    docs = tmp_path / "docs" / "features"
    docs.mkdir(parents=True)
    (docs / "page.rst").write_text("line one\nline two\n", encoding="utf-8")
    calls: list[tuple[Path, Path, Path]] = []

    def fake_convert(features_arg: Path, docs_arg: Path, output_path: Path) -> None:
        calls.append((features_arg, docs_arg, output_path))
        assert output_path.is_dir()
        (output_path / "page.rst").write_text(
            "line one   \nline two\t\n", encoding="utf-8"
        )

    monkeypatch.setattr(drift_module, "convert", fake_convert)

    assert drift_module.check(features, docs) == []
    assert len(calls) == 1
    features_arg, docs_arg, output_path = calls[0]
    assert features_arg == features.resolve()
    assert docs_arg == docs.resolve()
    assert output_path != docs
    assert not output_path.exists()

    (docs / "stale.rst").write_text("stale\n", encoding="utf-8")
    assert drift_module.check(features, docs) == [
        "checked in but not generated: stale.rst"
    ]


def test_main_usage_success_and_drift_output(
    capsys: pytest.CaptureFixture[str], scripts, monkeypatch: pytest.MonkeyPatch
) -> None:
    drift_module, _ = scripts

    assert drift_module.main(["docs_drift.py"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "usage: docs_drift.py <features_dir> <docs_features_dir>\n"

    assert drift_module.main(["docs_drift.py", "a", "b", "c"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "usage: docs_drift.py <features_dir> <docs_features_dir>\n"

    calls: list[tuple[Path, Path]] = []

    def clean_check(features: Path, docs: Path) -> list[str]:
        calls.append((features, docs))
        return []

    monkeypatch.setattr(drift_module, "check", clean_check)
    assert drift_module.main(["docs_drift.py", "features", "docs/features"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "docs/features matches a fresh generation from features\n"
    )
    assert captured.err == ""
    assert calls == [(Path("features"), Path("docs/features"))]

    monkeypatch.setattr(
        drift_module,
        "check",
        lambda features, docs: ["problem one", "problem two"],
    )
    assert drift_module.main(["docs_drift.py", "features", "docs/features"]) == 1
    captured = capsys.readouterr()
    assert captured.out == (
        "Generated feature pages drift from their sources:\n"
        "  problem one\n"
        "  problem two\n"
        "\n"
        "Regenerate with: python src/pytest_cuke/script/bdd_tree_to_rst.py features docs/features\n"
    )
    assert captured.err == ""


def test_module_entry_point_exits_with_main_status(
    capsys: pytest.CaptureFixture[str], scripts, monkeypatch: pytest.MonkeyPatch
) -> None:
    drift_module, _ = scripts
    source_path = Path(drift_module.__file__)
    monkeypatch.setattr(sys, "argv", ["docs_drift.py"])
    namespace = {"__name__": "__main__", "__file__": str(source_path)}

    with pytest.raises(SystemExit) as exc_info:
        exec(
            compile(source_path.read_text(encoding="utf-8"), str(source_path), "exec"),
            namespace,
        )

    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "usage: docs_drift.py <features_dir> <docs_features_dir>\n"
