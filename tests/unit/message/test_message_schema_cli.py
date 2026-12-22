from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytest_cuke import message_schema_cli, message_schema_sync


def _release() -> message_schema_sync.UpstreamRelease:
    return message_schema_sync.UPSTREAM_RELEASES["34.2.0"]


def test_schema_parser_accepts_path_check_and_source_dir() -> None:
    parser = argparse.ArgumentParser()
    message_schema_cli.configure_message_schema_parser(parser)

    defaults = parser.parse_args(["--schema-path", "schemas"])
    assert defaults.schema_path == Path("schemas")
    assert defaults.check is False
    assert defaults.source_dir is None

    configured = parser.parse_args(
        ["--schema-path", "schemas", "--check", "--source-dir", "checkout"]
    )
    assert configured.check is True
    assert configured.source_dir == Path("checkout")


def test_schema_command_reports_up_to_date_and_passes_options(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Path, bool, Path | None]] = []

    def fake_sync(schema_path: Path, *, check: bool, source_dir: Path | None) -> message_schema_sync.SchemaSyncResult:
        calls.append((schema_path, check, source_dir))
        return message_schema_sync.SchemaSyncResult("34.2.0", _release(), message_schema_sync.SchemaDrift(), False)

    monkeypatch.setattr(message_schema_cli, "sync_message_schemas", fake_sync)
    arguments = SimpleNamespace(schema_path=Path("schemas"), check=True, source_dir=Path("checkout"))

    exit_code = message_schema_cli.run_message_schema_command(arguments)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert calls == [(Path("schemas"), True, Path("checkout"))]
    assert "cucumber-messages==34.2.0 maps to v34.2.1" in captured.out
    assert "Cucumber Messages schemas are up to date." in captured.out
    assert captured.err == ""


def test_schema_command_check_reports_all_drift_and_returns_one(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drift = message_schema_sync.SchemaDrift(
        changed=("Changed.schema.json",),
        missing=("Missing.schema.json",),
        extra=("Extra.schema.json",),
    )
    monkeypatch.setattr(
        message_schema_cli,
        "sync_message_schemas",
        lambda *args, **kwargs: message_schema_sync.SchemaSyncResult("34.2.0", _release(), drift, False),
    )

    exit_code = message_schema_cli.run_message_schema_command(
        SimpleNamespace(schema_path=Path("schemas"), check=True, source_dir=None)
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "changed:\n  Changed.schema.json" in captured.out
    assert "missing:\n  Missing.schema.json" in captured.out
    assert "extra:\n  Extra.schema.json" in captured.out
    assert "schema drift detected; run `cuke sync messages schemas` to update the schema directory" in captured.out
    assert "synchronized schema directory" not in captured.out


def test_schema_command_writes_drift_and_returns_zero(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drift = message_schema_sync.SchemaDrift(changed=("Changed.schema.json",))
    monkeypatch.setattr(
        message_schema_cli,
        "sync_message_schemas",
        lambda *args, **kwargs: message_schema_sync.SchemaSyncResult("34.2.0", _release(), drift, True),
    )

    exit_code = message_schema_cli.run_message_schema_command(
        SimpleNamespace(schema_path=Path("out/schemas"), check=False, source_dir=None)
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "changed:\n  Changed.schema.json" in captured.out
    assert f"synchronized schema directory: {Path('out/schemas')}" in captured.out
    assert "drift detected" not in captured.out


def test_schema_command_returns_two_and_prints_error_to_stderr(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_sync(*args: object, **kwargs: object) -> message_schema_sync.SchemaSyncResult:
        raise message_schema_sync.SchemaSyncError("upstream tag unavailable")

    monkeypatch.setattr(message_schema_cli, "sync_message_schemas", failing_sync)

    exit_code = message_schema_cli.run_message_schema_command(
        SimpleNamespace(schema_path=Path("schemas"), check=False, source_dir=None)
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert captured.err.strip() == "cuke sync messages schemas: error: upstream tag unavailable"
