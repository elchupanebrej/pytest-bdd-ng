from __future__ import annotations

import io
import json
import os
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from pytest_cuke import message_schema_sync


class _Response(io.BytesIO):
    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _schema_dir(root: Path, files: dict[str, bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return root


def _tar_gz(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in entries:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def _release() -> message_schema_sync.UpstreamRelease:
    return message_schema_sync.UPSTREAM_RELEASES["34.2.0"]


def _json_response(payload: object) -> _Response:
    return _Response(json.dumps(payload).encode())


def test_resolve_upstream_release_uses_installed_distribution_and_reports_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(message_schema_sync, "version", lambda name: "34.2.0")
    binding, release = message_schema_sync.resolve_upstream_release()
    assert binding == "34.2.0"
    assert release.tag == "v34.2.1"

    def missing(_name: str) -> str:
        raise message_schema_sync.PackageNotFoundError("cucumber-messages")

    monkeypatch.setattr(message_schema_sync, "version", missing)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="cannot determine the installed"):
        message_schema_sync.resolve_upstream_release()


def test_sync_checks_then_writes_and_reports_each_drift_kind(tmp_path: Path) -> None:
    source = _schema_dir(
        tmp_path / "source",
        {
            "Envelope.schema.json": b'{"type":"object"}',
            "Event.schema.json": b'{"type":"string"}',
        },
    )
    (source / "empty-subdirectory").mkdir()
    destination = tmp_path / "schemas"

    check = message_schema_sync.sync_message_schemas(destination, check=True, source_dir=source)
    assert check.wrote_files is False
    assert check.drift.missing == ("Envelope.schema.json", "Event.schema.json")
    assert not destination.exists()

    first = message_schema_sync.sync_message_schemas(destination, source_dir=source)
    assert first.wrote_files is True
    assert first.drift.missing == ("Envelope.schema.json", "Event.schema.json")
    assert (destination / "Envelope.schema.json").read_bytes() == b'{"type":"object"}'

    clean = message_schema_sync.sync_message_schemas(destination, source_dir=source)
    assert clean.wrote_files is False
    assert clean.drift.is_clean

    (destination / "Event.schema.json").write_bytes(b'{"type":"number"}')
    (destination / "Extra.schema.json").write_bytes(b'{"type":"integer"}')
    drift = message_schema_sync.sync_message_schemas(destination, check=True, source_dir=source)
    assert drift.wrote_files is False
    assert drift.drift.changed == ("Event.schema.json",)
    assert drift.drift.extra == ("Extra.schema.json",)
    assert (destination / "Event.schema.json").read_bytes() == b'{"type":"number"}'

    synced = message_schema_sync.sync_message_schemas(destination, source_dir=source)
    assert synced.wrote_files is True
    assert synced.drift.changed == ("Event.schema.json",)
    assert not (destination / "Extra.schema.json").exists()
    assert (destination / "Event.schema.json").read_bytes() == b'{"type":"string"}'


def test_sync_rewrites_legacy_schema_file_names_even_when_content_matches(tmp_path: Path) -> None:
    source = _schema_dir(tmp_path / "source", {"Envelope.schema.json": b'{"type":"object"}'})
    destination = _schema_dir(tmp_path / "schemas", {"Envelope.json": b'{"type":"object"}'})

    result = message_schema_sync.sync_message_schemas(destination, source_dir=source)

    assert result.drift.is_clean
    assert result.wrote_files is True
    assert (destination / "Envelope.schema.json").exists()
    assert not (destination / "Envelope.json").exists()


def test_local_schema_source_prefers_nested_sources_and_accepts_all_layouts(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    _schema_dir(
        checkout,
        {
            "jsonschema/src/Envelope.schema.json": b'{"type":"nested-src"}',
            "jsonschema/Envelope.schema.json": b'{"type":"nested-json"}',
            "Envelope.schema.json": b'{"type":"root"}',
        },
    )
    assert message_schema_sync._read_local_schemas(checkout) == {
        "Envelope.schema.json": b'{"type":"nested-src"}'
    }

    json_only = tmp_path / "json-only"
    _schema_dir(json_only, {"jsonschema/Envelope.json": b'{"type":"json"}', "jsonschema/notes.txt": b"text"})
    assert message_schema_sync._read_local_schemas(json_only) == {"Envelope.schema.json": b'{"type":"json"}'}

    root_only = tmp_path / "root-only"
    _schema_dir(root_only, {"Envelope.schema.json": b'{"type":"root"}'})
    assert message_schema_sync._read_local_schemas(root_only) == {"Envelope.schema.json": b'{"type":"root"}'}


def test_local_schema_source_reports_missing_directory_and_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(message_schema_sync.SchemaSyncError, match="does not exist or is not a directory"):
        message_schema_sync._read_local_schemas(tmp_path / "missing")

    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "readme.txt").write_text("no schemas", encoding="utf-8")
    with pytest.raises(message_schema_sync.SchemaSyncError, match="contains no JSON schemas"):
        message_schema_sync._read_local_schemas(empty)


def test_directory_schema_reader_rejects_missing_symlink_and_non_directory_paths(tmp_path: Path) -> None:
    with pytest.raises(message_schema_sync.SchemaSyncError, match="schema directory does not exist"):
        message_schema_sync._read_directory_schemas(tmp_path / "missing")
    assert message_schema_sync._read_directory_schemas(tmp_path / "missing", missing_ok=True) == {}

    file_path = tmp_path / "not-a-dir"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(message_schema_sync.SchemaSyncError, match="must be a real directory"):
        message_schema_sync._read_directory_schemas(file_path)

    real_dir = _schema_dir(tmp_path / "real", {"Envelope.schema.json": b'{"type":"object"}'})
    link = tmp_path / "linked-dir"
    link.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="must be a real directory"):
        message_schema_sync._read_directory_schemas(link)

    inner_link = tmp_path / "inner"
    inner_link.mkdir()
    (inner_link / "Envelope.schema.json").symlink_to(real_dir / "Envelope.schema.json")
    with pytest.raises(message_schema_sync.SchemaSyncError, match="contains a symbolic link"):
        message_schema_sync._read_directory_schemas(inner_link)


def test_directory_schema_reader_rejects_duplicate_names_and_unsupported_content(tmp_path: Path) -> None:
    duplicate = _schema_dir(
        tmp_path / "duplicate",
        {"A.json": b'{"type":"object"}', "A.schema.json": b'{"type":"object"}'},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="normalize to the same name"):
        message_schema_sync._read_directory_schemas(duplicate, require_envelope=False)

    for name, content, pattern in (
        ("bad-json", b"not json", "not valid UTF-8 JSON"),
        ("bad-utf8", b"\xff\xfe", "not valid UTF-8 JSON"),
        ("array", b"[1,2]", "must contain a JSON object"),
    ):
        directory = _schema_dir(tmp_path / name, {"Envelope.schema.json": content})
        with pytest.raises(message_schema_sync.SchemaSyncError, match=pattern):
            message_schema_sync._read_directory_schemas(directory)

    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "ignored.txt").write_text("x", encoding="utf-8")
    with pytest.raises(message_schema_sync.SchemaSyncError, match=r"contains no .json or .schema.json files"):
        message_schema_sync._read_directory_schemas(empty)
    assert message_schema_sync._read_directory_schemas(empty, missing_ok=True) == {}

    no_envelope = _schema_dir(tmp_path / "no-envelope", {"Other.schema.json": b'{"type":"object"}'})
    with pytest.raises(message_schema_sync.SchemaSyncError, match="missing the required Envelope schema"):
        message_schema_sync._read_directory_schemas(no_envelope)
    assert message_schema_sync._read_directory_schemas(no_envelope, require_envelope=False) == {
        "Other.schema.json": b'{"type":"object"}'
    }


def test_directory_schema_reader_reports_read_errors_and_oversized_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = _schema_dir(tmp_path / "schemas", {"Envelope.schema.json": b'{"type":"object"}'})
    original_open = Path.open

    def failing_open(self: Path, *args: object, **kwargs: object) -> object:
        if self.name == "Envelope.schema.json":
            raise OSError("permission denied")
        return original_open(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", failing_open)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="cannot read schema file"):
        message_schema_sync._read_directory_schemas(directory)
    monkeypatch.undo()

    with pytest.raises(message_schema_sync.SchemaSyncError, match=r"exceeds the .* byte size limit"):
        message_schema_sync._validate_schema_content("Envelope.schema.json", b" " * (message_schema_sync.MAX_SCHEMA_BYTES + 1))


def test_directory_schema_reader_reads_normalized_content(
    tmp_path: Path,
) -> None:
    directory = _schema_dir(tmp_path / "schemas", {"Envelope.json": b'{"type":"object"}'})
    assert message_schema_sync._read_directory_schemas(directory) == {
        "Envelope.schema.json": b'{"type":"object"}'
    }


def test_fetch_release_schemas_downloads_validates_tag_and_extracts_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    release = _release()
    verified: list[message_schema_sync.UpstreamRelease] = []
    monkeypatch.setattr(message_schema_sync, "_verify_upstream_tag", verified.append)
    payload = _tar_gz(
        [
            ("messages-abc/jsonschema/src/Envelope.schema.json", b'{"type":"object"}'),
            ("messages-abc/jsonschema/src/Other.json", b'{"type":"string"}'),
        ]
    )
    requested: list[str] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
        requested.append(request.full_url)
        return _Response(payload)

    monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", fake_urlopen)

    schemas = message_schema_sync._fetch_release_schemas(release)

    assert verified == [release]
    assert schemas == {
        "Envelope.schema.json": b'{"type":"object"}',
        "Other.schema.json": b'{"type":"string"}',
    }
    assert requested == [
        f"https://codeload.github.com/cucumber/messages/tar.gz/{release.commit}"
    ]


def test_fetch_release_schemas_reports_download_size_and_archive_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = _release()
    original_max_archive = message_schema_sync.MAX_ARCHIVE_BYTES
    monkeypatch.setattr(message_schema_sync, "_verify_upstream_tag", lambda _release: None)

    def failing_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", failing_urlopen)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not download pinned"):
        message_schema_sync._fetch_release_schemas(release)

    monkeypatch.setattr(message_schema_sync, "MAX_ARCHIVE_BYTES", 5)
    monkeypatch.setattr(
        message_schema_sync.urllib.request, "urlopen", lambda request, timeout: _Response(b"0123456789")
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="exceeds the size limit"):
        message_schema_sync._fetch_release_schemas(release)

    monkeypatch.setattr(message_schema_sync, "MAX_ARCHIVE_BYTES", original_max_archive)
    monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", lambda request, timeout: _Response(b"not-gzip"))
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not read pinned schema archive"):
        message_schema_sync._fetch_release_schemas(release)


def test_upstream_tag_verification_rejects_invalid_references_and_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = _release()
    commit_sha = "a" * 40

    def run(responses: list[object]) -> None:
        iterator = iter(responses)

        def fake_urlopen(request: urllib.request.Request, timeout: float) -> _Response:
            item = next(iterator)
            if isinstance(item, bytes):
                return _Response(item)
            return _json_response(item)

        monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", fake_urlopen)
        message_schema_sync._verify_upstream_tag(release)

    with pytest.raises(message_schema_sync.SchemaSyncError, match="invalid Git reference"):
        run([[]])
    with pytest.raises(message_schema_sync.SchemaSyncError, match="invalid Git object identifier"):
        run([{"object": {"type": "commit", "sha": "not-a-sha"}}])
    with pytest.raises(message_schema_sync.SchemaSyncError, match="unsupported Git object type: 'blob'"):
        run([{"object": {"type": "blob", "sha": commit_sha}}])
    with pytest.raises(message_schema_sync.SchemaSyncError, match="now resolves to"):
        run([{"object": {"type": "commit", "sha": "b" * 40}}])
    with pytest.raises(message_schema_sync.SchemaSyncError, match="exceeds the supported annotated-tag depth"):
        run(
            [
                {"object": {"type": "tag", "sha": "c" * 40}},
                {"object": {"type": "tag", "sha": "d" * 40}},
                {"object": {"type": "tag", "sha": "e" * 40}},
                {"object": {"type": "tag", "sha": "f" * 40}},
                {"object": {"type": "tag", "sha": "1" * 40}},
            ]
        )


def test_github_json_fetch_reports_http_network_size_and_json_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = _release()
    url = "https://api.github.com/repos/cucumber/messages/git/ref/tags/v34.2.1"
    original_max_response = message_schema_sync.MAX_GITHUB_RESPONSE_BYTES

    def http_error(code: int) -> _Response:
        raise urllib.error.HTTPError(url, code, "Server Error", {}, None)

    monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", lambda request, timeout: http_error(500))
    with pytest.raises(message_schema_sync.SchemaSyncError, match=r"\(HTTP 500\): Server Error"):
        message_schema_sync._fetch_github_json(url, release)

    def network_error(request: urllib.request.Request, timeout: float) -> _Response:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", network_error)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not verify upstream tag"):
        message_schema_sync._fetch_github_json(url, release)

    monkeypatch.setattr(message_schema_sync, "MAX_GITHUB_RESPONSE_BYTES", 5)
    monkeypatch.setattr(
        message_schema_sync.urllib.request, "urlopen", lambda request, timeout: _Response(b'{"a":1}')
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="oversized response"):
        message_schema_sync._fetch_github_json(url, release)

    monkeypatch.setattr(message_schema_sync, "MAX_GITHUB_RESPONSE_BYTES", original_max_response)
    monkeypatch.setattr(message_schema_sync.urllib.request, "urlopen", lambda request, timeout: _Response(b"not-json"))
    with pytest.raises(message_schema_sync.SchemaSyncError, match="invalid JSON"):
        message_schema_sync._fetch_github_json(url, release)


class _FakeMember:
    def __init__(self, name: str, size: int, *, file: bool = True) -> None:
        self.name = name
        self.size = size
        self._file = file

    def isfile(self) -> bool:
        return self._file


class _FakeArchive:
    def __init__(self, members: list[_FakeMember], contents: dict[str, bytes | None]) -> None:
        self._members = members
        self._contents = contents

    def getmembers(self) -> list[_FakeMember]:
        return self._members

    def extractfile(self, member: _FakeMember) -> io.BytesIO | None:
        content = self._contents[member.name]
        return None if content is None else io.BytesIO(content)


def test_archive_extraction_handles_nested_selection_and_rejects_bad_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = _release()
    nested_only = _FakeArchive(
        [
            _FakeMember("root/jsonschema/src", 0, file=False),
            _FakeMember("root/jsonschema", 0),
            _FakeMember("root/jsonschema/README.md", 3),
            _FakeMember("root/jsonschema/src/Envelope.schema.json", 17),
        ],
        {
            "root/jsonschema/README.md": b"hey",
            "root/jsonschema/src/Envelope.schema.json": b'{"type":"object"}',
        },
    )
    assert message_schema_sync._schemas_from_archive(nested_only, release) == {
        "Envelope.schema.json": b'{"type":"object"}'
    }

    direct_when_nested_lacks_envelope = _FakeArchive(
        [
            _FakeMember("root/jsonschema/src/Other.schema.json", 17),
            _FakeMember("root/jsonschema/Envelope.schema.json", 17),
        ],
        {
            "root/jsonschema/src/Other.schema.json": b'{"type":"object"}',
            "root/jsonschema/Envelope.schema.json": b'{"type":"object"}',
        },
    )
    assert message_schema_sync._schemas_from_archive(direct_when_nested_lacks_envelope, release) == {
        "Envelope.schema.json": b'{"type":"object"}'
    }

    no_schemas = _FakeArchive([_FakeMember("root/README.md", 3)], {"root/README.md": b"hey"})
    with pytest.raises(message_schema_sync.SchemaSyncError, match="archive contains no JSON schemas"):
        message_schema_sync._schemas_from_archive(no_schemas, release)

    missing_envelope = _FakeArchive(
        [_FakeMember("root/jsonschema/Other.schema.json", 17)],
        {"root/jsonschema/Other.schema.json": b'{"type":"object"}'},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match=r"archive is missing Envelope.json"):
        message_schema_sync._schemas_from_archive(missing_envelope, release)

    duplicate = _FakeArchive(
        [
            _FakeMember("root/jsonschema/src/A.json", 17),
            _FakeMember("root/jsonschema/src/A.schema.json", 17),
        ],
        {
            "root/jsonschema/src/A.json": b'{"type":"object"}',
            "root/jsonschema/src/A.schema.json": b'{"type":"object"}',
        },
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="duplicate normalized schema"):
        message_schema_sync._schemas_from_archive(duplicate, release)

    unreadable = _FakeArchive(
        [_FakeMember("root/jsonschema/src/Envelope.schema.json", 17)],
        {"root/jsonschema/src/Envelope.schema.json": None},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not read schema file"):
        message_schema_sync._schemas_from_archive(unreadable, release)

    truncated = _FakeArchive(
        [_FakeMember("root/jsonschema/src/Envelope.schema.json", 100)],
        {"root/jsonschema/src/Envelope.schema.json": b'{"type":"object"}'},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="was truncated"):
        message_schema_sync._schemas_from_archive(truncated, release)

    monkeypatch.setattr(message_schema_sync, "MAX_SCHEMA_BYTES", 5)
    oversized = _FakeArchive(
        [_FakeMember("root/jsonschema/src/Envelope.schema.json", 17)],
        {"root/jsonschema/src/Envelope.schema.json": b'{"type":"object"}'},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match=r"in v34.2.1 exceeds the size limit"):
        message_schema_sync._schemas_from_archive(oversized, release)


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "/absolute/Envelope.schema.json",
        "root/jsonschema/../Envelope.schema.json",
        "root/jsonschema/Envelope.schema.json:stream",
    ],
)
def test_archive_extraction_rejects_unsafe_paths(unsafe_name: str) -> None:
    release = _release()
    archive = _FakeArchive(
        [_FakeMember(unsafe_name, 17)],
        {unsafe_name: b'{"type":"object"}'},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="unsafe path"):
        message_schema_sync._schemas_from_archive(archive, release)


def test_archive_extraction_validates_json_content() -> None:
    release = _release()
    archive = _FakeArchive(
        [_FakeMember("root/jsonschema/src/Envelope.schema.json", 9)],
        {"root/jsonschema/src/Envelope.schema.json": b"not-json!"},
    )
    with pytest.raises(message_schema_sync.SchemaSyncError, match="not valid UTF-8 JSON"):
        message_schema_sync._schemas_from_archive(archive, release)


def test_replace_schema_tree_rejects_invalid_destinations_and_names(tmp_path: Path) -> None:
    real = _schema_dir(tmp_path / "real", {"Envelope.schema.json": b'{"type":"object"}'})
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="must not be a symbolic link"):
        message_schema_sync._replace_schema_tree(link, {})

    file_path = tmp_path / "file"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(message_schema_sync.SchemaSyncError, match="is not a directory"):
        message_schema_sync._replace_schema_tree(file_path, {})

    with pytest.raises(message_schema_sync.SchemaSyncError, match="filesystem root"):
        message_schema_sync._replace_schema_tree(Path("/"), {})

    for unsafe_name in ("../evil.schema.json", "/absolute.schema.json", "win\\path.schema.json", "drive:name.json"):
        with pytest.raises(message_schema_sync.SchemaSyncError, match="refusing to write schema outside"):
            message_schema_sync._replace_schema_tree(tmp_path / "schemas", {unsafe_name: b"{}"})


def test_replace_schema_tree_reports_staging_errors_and_cleans_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "schemas"

    def failing_mkdtemp(*args: object, **kwargs: object) -> str:
        raise OSError("no temporary directory")

    monkeypatch.setattr(message_schema_sync.tempfile, "mkdtemp", failing_mkdtemp)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="cannot prepare schema staging directory"):
        message_schema_sync._replace_schema_tree(destination, {"Envelope.schema.json": b"{}"})
    monkeypatch.undo()

    def failing_write(self: Path, data: bytes) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_bytes", failing_write)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not stage synchronized schemas"):
        message_schema_sync._replace_schema_tree(destination, {"Envelope.schema.json": b"{}"})
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_replace_schema_tree_restores_previous_tree_when_install_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = _schema_dir(tmp_path / "schemas", {"Old.schema.json": b"old"})
    real_replace = os.replace

    def flaky_replace(source: object, target: object) -> None:
        if ".stage-" in Path(source).name:  # type: ignore[arg-type]
            raise OSError("install refused")
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(message_schema_sync.os, "replace", flaky_replace)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not install synchronized schemas"):
        message_schema_sync._replace_schema_tree(
            destination,
            {"Envelope.schema.json": b'{"type":"object"}'},
        )

    assert (destination / "Old.schema.json").read_bytes() == b"old"
    assert not any(".stage-" in path.name or ".backup-" in path.name for path in tmp_path.iterdir())


def test_replace_schema_tree_preserves_backup_when_restore_also_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = _schema_dir(tmp_path / "schemas", {"Old.schema.json": b"old"})
    real_replace = os.replace

    def double_failure_replace(source: object, target: object) -> None:
        name = Path(source).name  # type: ignore[arg-type]
        if ".stage-" in name or ".backup-" in name:
            raise OSError("replace refused")
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(message_schema_sync.os, "replace", double_failure_replace)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="previous schema tree remains at"):
        message_schema_sync._replace_schema_tree(
            destination,
            {"Envelope.schema.json": b'{"type":"object"}'},
        )

    backups = [path for path in tmp_path.iterdir() if ".backup-" in path.name]
    assert len(backups) == 1
    assert (backups[0] / "Old.schema.json").read_bytes() == b"old"
    assert not destination.exists()
    assert not any(".stage-" in path.name for path in tmp_path.iterdir())


def test_replace_schema_tree_reports_install_failure_without_existing_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "schemas"
    real_replace = os.replace

    def failing_replace(source: object, target: object) -> None:
        if ".stage-" in Path(source).name:  # type: ignore[arg-type]
            raise OSError("install refused")
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(message_schema_sync.os, "replace", failing_replace)
    with pytest.raises(message_schema_sync.SchemaSyncError, match="could not install synchronized schemas"):
        message_schema_sync._replace_schema_tree(
            destination,
            {"Envelope.schema.json": b'{"type":"object"}'},
        )

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []
