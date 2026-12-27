from __future__ import annotations

import errno
import json
import os
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest

import pytest_cuke.allure_conversion as conversion
from allure_stream_support import (
    attachment_env,
    basic_scenario,
    finished_run,
    write_stream,
)
from pytest_cuke.allure_conversion import (
    AllureConversionError,
    _attach_raw_extensions,
    _attach_run_diagnostics,
    _attachment_bytes,
    _json_bytes,
    _make_directories,
    _materialize_unscoped_attachments,
    _nearest_existing_directory,
    _rollback_replacements,
    _safe_relative_output_path,
    _validate_artifacts,
    _validate_exception_traces,
    _validate_output_root,
    _validate_target,
    _write_artifacts_transactionally,
    convert_allure_messages,
)


@pytest.mark.parametrize(
    "source",
    [
        "",
        "a\x00b",
        "a\\b",
        "C:/result.json",
        "/absolute.json",
        ".",
        "./result.json",
        "a/../b",
        "a//b",
        "a/",
    ],
)
def test_safe_relative_output_path_rejects_unsafe_names(source: str) -> None:
    with pytest.raises(AllureConversionError, match="unsafe Allure output path"):
        _safe_relative_output_path(source)


def test_safe_relative_output_path_rejects_bare_attachments_directory() -> None:
    with pytest.raises(AllureConversionError, match="unsafe Allure attachment path"):
        _safe_relative_output_path("attachments")


def test_safe_relative_output_path_accepts_safe_names() -> None:
    assert _safe_relative_output_path("result.json") == PurePosixPath("result.json")
    assert _safe_relative_output_path("attachments/x.attach") == PurePosixPath("attachments/x.attach")


def test_validate_artifacts_rejects_duplicates_non_bytes_and_conflicts() -> None:
    with pytest.raises(AllureConversionError, match="duplicate Allure output path"):
        _validate_artifacts([("a.json", b"1"), ("a.json", b"2")])

    with pytest.raises(AllureConversionError, match="is not bytes"):
        _validate_artifacts([("a.json", "text")])  # type: ignore[list-item]

    with pytest.raises(AllureConversionError, match="conflicting Allure output paths"):
        _validate_artifacts([("a", b"1"), ("a/b", b"2")])

    with pytest.raises(AllureConversionError, match="conflicting Allure output paths"):
        _validate_artifacts([("a/b", b"2"), ("a", b"1")])

    assert _validate_artifacts([("a.json", b"1"), ("attachments/x.attach", b"2")]) == [
        ("a.json", b"1"),
        ("attachments/x.attach", b"2"),
    ]


def test_json_bytes_rejects_unserializable_and_unencodable_values() -> None:
    with pytest.raises(AllureConversionError, match="cannot serialize Allure result"):
        _json_bytes({"value": object()})

    with pytest.raises(AllureConversionError, match="cannot serialize Allure result"):
        _json_bytes({"value": "\ud800"})


def test_attachment_bytes_rejects_unsupported_encoding() -> None:
    attachment = SimpleNamespace(content_encoding="GZIP", body="body", file_name="file.txt")

    with pytest.raises(AllureConversionError, match="unsupported content encoding 'GZIP'"):
        _attachment_bytes(attachment)


def test_write_transactionally_installs_nested_and_replaces_existing(tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    (output / "old.txt").write_bytes(b"keep")
    (output / "replace.txt").write_bytes(b"old")

    _write_artifacts_transactionally(
        output,
        [
            ("replace.txt", b"new"),
            ("attachments/a.attach", b"payload"),
            ("result.json", b"{}\n"),
        ],
    )

    assert (output / "old.txt").read_bytes() == b"keep"
    assert (output / "replace.txt").read_bytes() == b"new"
    assert (output / "attachments/a.attach").read_bytes() == b"payload"
    assert (output / "result.json").read_bytes() == b"{}\n"
    assert list(tmp_path.glob(".allure-stage-*")) == []


def test_write_transactionally_rolls_back_after_install_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out"
    output.mkdir()
    (output / "a.txt").write_bytes(b"old-a")
    (output / "b.txt").write_bytes(b"old-b")
    real_replace = os.replace
    calls: list[tuple[str, str]] = []

    def failing_replace(source: os.PathLike[str] | str, target: os.PathLike[str] | str) -> None:
        calls.append((str(source), str(target)))
        if len(calls) == 4:
            raise OSError("install failure")
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(AllureConversionError, match=r"cannot write Allure results.*install failure"):
        _write_artifacts_transactionally(
            output,
            [("a.txt", b"new-a"), ("b.txt", b"new-b"), ("nested/c.txt", b"new-c")],
        )

    assert (output / "a.txt").read_bytes() == b"old-a"
    assert (output / "b.txt").read_bytes() == b"old-b"
    assert not (output / "nested").exists()
    assert list(tmp_path.glob(".allure-stage-*")) == []


def test_write_transactionally_reports_incomplete_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out"
    output.mkdir()
    (output / "keep.txt").write_bytes(b"old")
    real_replace = os.replace
    calls = 0

    def failing_replace(source: os.PathLike[str] | str, target: os.PathLike[str] | str) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("install failure")
        if calls >= 3:
            raise OSError("restore failure")
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(AllureConversionError, match=r"rollback was incomplete.*restore failure"):
        _write_artifacts_transactionally(output, [("keep.txt", b"new")])


def test_write_transactionally_rejects_unsafe_output_root(tmp_path: Path) -> None:
    file_root = tmp_path / "file-root"
    file_root.write_bytes(b"file")
    with pytest.raises(AllureConversionError, match="component is not a directory"):
        _write_artifacts_transactionally(file_root, [("result.json", b"{}")])

    real_root = tmp_path / "real-root"
    real_root.mkdir()
    link_root = tmp_path / "link-root"
    link_root.symlink_to(real_root)
    with pytest.raises(AllureConversionError, match="must not contain symlinks"):
        _write_artifacts_transactionally(link_root, [("result.json", b"{}")])


def test_validate_output_root_rejects_nul_paths() -> None:
    with pytest.raises(AllureConversionError, match="unsafe Allure output directory"):
        _validate_output_root(Path("/tmp/bad\x00path"))


def test_write_transactionally_rejects_target_symlink_and_directory(tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    target_file = tmp_path / "target.txt"
    target_file.write_bytes(b"target")
    (output / "result.json").symlink_to(target_file)
    with pytest.raises(AllureConversionError, match="target must not be a symlink"):
        _write_artifacts_transactionally(output, [("result.json", b"{}")])

    (output / "result.json").unlink()
    (output / "result.json").mkdir()
    with pytest.raises(AllureConversionError, match="target is not a regular file"):
        _write_artifacts_transactionally(output, [("result.json", b"{}")])


def test_write_transactionally_rejects_unsafe_output_parent(tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    (output / "attachments").write_bytes(b"not a dir")
    with pytest.raises(AllureConversionError, match="unsafe Allure output directory"):
        _write_artifacts_transactionally(output, [("attachments/x.attach", b"payload")])

    real_attachments = tmp_path / "real-attachments"
    real_attachments.mkdir()
    (output / "attachments").unlink()
    (output / "attachments").symlink_to(real_attachments)
    with pytest.raises(AllureConversionError, match="unsafe Allure output directory"):
        _write_artifacts_transactionally(output, [("attachments/x.attach", b"payload")])


def test_validate_target_rejects_paths_escaping_root(tmp_path: Path) -> None:
    with pytest.raises(AllureConversionError, match="escapes the result directory"):
        _validate_target(tmp_path / "outside.json", tmp_path / "root", "outside.json")


def test_make_directories_creates_tree_and_rejects_non_directory_parent(tmp_path: Path) -> None:
    created: list[Path] = []
    _make_directories(tmp_path / "a" / "b" / "c", created)
    assert created == [tmp_path / "a", tmp_path / "a" / "b", tmp_path / "a" / "b" / "c"]

    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"file")
    with pytest.raises(AllureConversionError, match="output parent must be a non-symlink directory"):
        _make_directories(blocker / "new" / "leaf", [])


def test_directory_helpers_handle_missing_and_invalid_parents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"file")
    with pytest.raises(AllureConversionError, match="staging parent must be a non-symlink directory"):
        _nearest_existing_directory(blocker / "nested")

    link = tmp_path / "link"
    real = tmp_path / "real"
    real.mkdir()
    link.symlink_to(real)
    with pytest.raises(AllureConversionError, match="staging parent must be a non-symlink directory"):
        _nearest_existing_directory(link / "nested")

    assert _nearest_existing_directory(tmp_path / "a" / "b") == tmp_path

    with monkeypatch.context() as patch:
        patch.setattr(Path, "exists", lambda self: False)
        with pytest.raises(AllureConversionError, match="cannot find an existing parent directory"):
            _nearest_existing_directory(Path("/some/missing/path"))
        with pytest.raises(AllureConversionError, match="cannot create Allure output directory"):
            _make_directories(Path("/some/missing/path"), [])


def test_rollback_replacements_restores_backup_and_removes_empty_dirs(tmp_path: Path) -> None:
    target = tmp_path / "target.txt"
    target.write_bytes(b"new")
    backup = tmp_path / "backup.txt"
    backup.write_bytes(b"old")
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    non_empty_dir = tmp_path / "non-empty"
    non_empty_dir.mkdir()
    (non_empty_dir / "file.txt").write_bytes(b"x")

    errors = _rollback_replacements(
        [{"target": target, "backup": backup, "installed": True}],
        [non_empty_dir, empty_dir],
    )

    assert errors == []
    assert target.read_bytes() == b"old"
    assert not backup.exists()
    assert not empty_dir.exists()
    assert non_empty_dir.exists()

    fresh_target = tmp_path / "fresh.txt"
    fresh_target.write_bytes(b"installed")
    assert _rollback_replacements(
        [{"target": fresh_target, "backup": None, "installed": True}],
        [],
    ) == []
    assert not fresh_target.exists()


def test_rollback_replacements_collects_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target.txt"
    target.write_bytes(b"new")
    backup = tmp_path / "backup.txt"
    backup.write_bytes(b"old")
    created = tmp_path / "created"
    created.mkdir()

    def failing_replace(source: Any, destination: Any) -> None:
        raise OSError("restore failed")

    real_unlink = Path.unlink

    def failing_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == target:
            raise OSError("unlink failed")
        real_unlink(self, *args, **kwargs)

    def failing_rmdir(self: Path, *args: Any, **kwargs: Any) -> None:
        raise OSError(errno.EACCES, "rmdir denied")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", failing_replace)
        patch.setattr(Path, "unlink", failing_unlink)
        patch.setattr(Path, "rmdir", failing_rmdir)
        errors = _rollback_replacements(
            [{"target": target, "backup": backup, "installed": True}],
            [created],
        )

    messages = [str(error) for error in errors]
    assert "unlink failed" in messages
    assert "restore failed" in messages
    assert any("rmdir denied" in message for message in messages)


def test_public_conversion_reports_unsafe_output_root(tmp_path: Path) -> None:
    source = write_stream(tmp_path / "messages.ndjson", basic_scenario())
    output_file = tmp_path / "output-file"
    output_file.write_bytes(b"file")
    with pytest.raises(AllureConversionError, match="component is not a directory"):
        convert_allure_messages(source, output_file)

    real_output = tmp_path / "real-output"
    real_output.mkdir()
    link_output = tmp_path / "link-output"
    link_output.symlink_to(real_output)
    with pytest.raises(AllureConversionError, match="must not contain symlinks"):
        convert_allure_messages(source, link_output)


def test_unscoped_attachment_errors_without_completed_scenarios() -> None:
    mapped = attachment_env(json.dumps({"testCaseId": "tc1"}), media_type="application/json")
    with pytest.raises(AllureConversionError, match="unmapped testCaseId 'tc1' without a completed scenario"):
        _materialize_unscoped_attachments([mapped], [], [], {})

    unscoped = attachment_env("payload")
    with pytest.raises(AllureConversionError, match="without a completed scenario"):
        _materialize_unscoped_attachments([unscoped], [], [], {})


def test_raw_extensions_and_run_diagnostics_require_completed_scenario() -> None:
    with pytest.raises(AllureConversionError, match="unknown Cucumber messages without a completed scenario"):
        _attach_raw_extensions([], [], [b"{}"])

    with pytest.raises(AllureConversionError, match="run diagnostics without a completed scenario"):
        _attach_run_diagnostics([], [], finished_run(success=False).test_run_finished, None)


def test_exception_trace_validation_rejects_unknown_references() -> None:
    attempts = {
        "a1": {"started": SimpleNamespace(id="a1", test_case_id="tc1")},
    }
    test_cases = {"tc1": SimpleNamespace(test_steps=[SimpleNamespace(id="ts1")])}

    with pytest.raises(AllureConversionError, match="unknown attempt 'ghost'"):
        _validate_exception_traces({("ghost", "ts1"): "trace"}, attempts, test_cases)

    with pytest.raises(AllureConversionError, match="unknown test step 'missing'"):
        _validate_exception_traces({("a1", "missing"): "trace"}, attempts, test_cases)


def test_run_hook_trace_for_unknown_hook_is_rejected() -> None:
    envelopes = list(basic_scenario())
    with pytest.raises(AllureConversionError, match="exception traces refer to unknown hooks"):
        conversion._convert_run_hooks(envelopes, [], {"ghost": "trace"})
