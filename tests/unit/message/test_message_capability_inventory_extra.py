from __future__ import annotations

import json
from pathlib import Path

import pytest

from pytest_cuke.model.message_capability import MessageCapability
from pytest_cuke.model.message_capability_inventory import (
    build_capability_inventory,
    capabilities_from_json,
    capability_inventory_to_dict,
    normalize_capability_id,
    normalize_field_name,
    sync_capability_inventory,
)


def _write_schema_dir(root: Path, schemas: dict[str, object | bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, payload in schemas.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, bytes):
            path.write_bytes(payload)
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
    return root


def _envelope(properties: object) -> dict[str, object]:
    return {"type": "object", "properties": properties}


def _capability(capability_id: str, **overrides: object) -> MessageCapability:
    values: dict[str, object] = {
        "capability_id": capability_id,
        "baseline_release": "28.0.0",
        "name": "Name",
        "description": "Description",
        "category": "core",
        "affects": frozenset({"emitted_envelope_payload"}),
        "source_reference": "Envelope.json#/properties/x",
    }
    values.update(overrides)
    return MessageCapability(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [None, 123, "", "   "])
def test_normalize_capability_id_requires_non_empty_string(value: object) -> None:
    with pytest.raises(ValueError, match="capability id must be a non-empty string"):
        normalize_capability_id(value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["attachment..body", "attachment. .body", ".attachment"])
def test_normalize_capability_id_rejects_empty_segments(value: str) -> None:
    with pytest.raises(ValueError, match="empty path segment"):
        normalize_capability_id(value)


def test_normalize_field_name_splits_acronyms_and_separators() -> None:
    assert normalize_field_name("HTTPResponse") == "http_response"
    assert normalize_field_name("already_snake") == "already_snake"
    assert normalize_field_name("weird--name") == "weird_name"


def test_build_capability_inventory_rejects_empty_baseline_and_invalid_schema_roots(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="baseline release must be a non-empty name"):
        build_capability_inventory(tmp_path / "missing", baseline_release="  ")

    with pytest.raises(ValueError, match="schema directory does not exist or is not a directory"):
        build_capability_inventory(tmp_path / "missing", baseline_release="28.0.0")

    file_path = tmp_path / "file"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="schema directory does not exist or is not a directory"):
        build_capability_inventory(file_path, baseline_release="28.0.0")

    real = _write_schema_dir(tmp_path / "real", {"Envelope.json": _envelope({})})
    link = tmp_path / "linked"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="schema directory does not exist or is not a directory"):
        build_capability_inventory(link, baseline_release="28.0.0")

    inner = _write_schema_dir(tmp_path / "inner", {"Envelope.json": _envelope({})})
    (inner / "other.json").symlink_to(real / "Envelope.json")
    with pytest.raises(ValueError, match="schema directory contains a symbolic link"):
        build_capability_inventory(inner, baseline_release="28.0.0")


def test_build_capability_inventory_rejects_invalid_schema_files(tmp_path: Path) -> None:
    duplicate = _write_schema_dir(
        tmp_path / "duplicate",
        {
            "Envelope.json": _envelope({}),
            "Other.json": {"type": "object"},
            "Other.schema.json": {"type": "object"},
        },
    )
    with pytest.raises(ValueError, match=r"duplicate normalized schema name 'Other.json'"):
        build_capability_inventory(duplicate, baseline_release="28.0.0")

    for name, payload, pattern in (
        ("bad-json", b"not json", "cannot read schema"),
        ("bad-utf8", b"\xff\xfe", "cannot read schema"),
        ("array", [1, 2], "schema file must contain a JSON object"),
        ("invalid-schema", {"type": 5}, "invalid JSON Schema"),
    ):
        root = _write_schema_dir(
            tmp_path / name,
            {"Envelope.json": payload},
        )
        with pytest.raises(ValueError, match=pattern):
            build_capability_inventory(root, baseline_release="28.0.0")

    no_envelope = _write_schema_dir(tmp_path / "no-envelope", {"Other.json": {"type": "object"}})
    with pytest.raises(ValueError, match=r"missing Envelope.schema.json or Envelope.json"):
        build_capability_inventory(no_envelope, baseline_release="28.0.0")

    no_properties = _write_schema_dir(tmp_path / "no-properties", {"Envelope.json": {"type": "object"}})
    with pytest.raises(ValueError, match="Envelope schema must define a properties object"):
        build_capability_inventory(no_properties, baseline_release="28.0.0")

    empty_property_name = _write_schema_dir(
        tmp_path / "empty-property-name",
        {
            "Envelope.json": _envelope(
                {"testRunStarted": {"type": "object", "properties": {"": {"type": "string"}}}}
            )
        },
    )
    with pytest.raises(ValueError, match="schema property names must be non-empty strings"):
        build_capability_inventory(empty_property_name, baseline_release="28.0.0")


def test_build_capability_inventory_reports_schema_read_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _write_schema_dir(tmp_path / "schemas", {"Envelope.json": _envelope({})})
    original_read_text = Path.read_text

    def failing_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "Envelope.json":
            raise OSError("permission denied")
        return original_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", failing_read_text)
    with pytest.raises(ValueError, match="cannot read schema"):
        build_capability_inventory(root, baseline_release="28.0.0")


def test_inventory_resolves_relative_references_pointers_and_self_cycles(tmp_path: Path) -> None:
    root = _write_schema_dir(
        tmp_path / "schemas",
        {
            "Envelope.json": _envelope(
                {
                    "testRunStarted": {"$ref": "./Payload.schema.json#/properties/a~1b"},
                    "meta": {
                        "$ref": "Payload.json",
                    },
                }
            ),
            "Payload.json": {
                "type": "object",
                "properties": {
                    "a/b": {
                        "type": "object",
                        "properties": {
                            "inner": {"type": "string", "description": "  Escaped pointer field  "}
                        },
                    },
                    "nested": {"$ref": "Payload.json"},
                },
            },
        },
    )

    capabilities = build_capability_inventory(root, baseline_release="28.0.0")
    by_id = {capability.capability_id: capability for capability in capabilities}

    assert "test_run_started.inner" in by_id
    assert by_id["test_run_started.inner"].description == "Escaped pointer field"
    assert (
        by_id["test_run_started.inner"].source_reference
        == "Payload.json#/properties/a~1b/properties/inner"
    )
    assert "meta.a_b" in by_id
    assert "meta.nested" in by_id


def test_inventory_reports_unresolvable_and_forbidden_references(tmp_path: Path) -> None:
    base = _write_schema_dir(tmp_path / "payload", {"Payload.json": {"type": "object", "properties": {}}})

    def build(ref: str) -> tuple[MessageCapability, ...]:
        root = _write_schema_dir(
            tmp_path / f"case-{abs(hash(ref))}",
            {
                "Envelope.json": _envelope({"testRunStarted": {"$ref": ref}}),
                "Payload.json": {"type": "object", "properties": {}},
            },
        )
        return build_capability_inventory(root, baseline_release="28.0.0")

    for reference in ("https://example.com/Payload.json", "http:Payload.json", "/Payload.json"):
        with pytest.raises(ValueError, match="remote or absolute schema reference is not allowed"):
            build(reference)

    with pytest.raises(ValueError, match="cannot be resolved"):
        build("Missing.json")
    with pytest.raises(ValueError, match="unsupported JSON Schema reference fragment"):
        build("Payload.json#bad")
    with pytest.raises(ValueError, match="cannot be resolved"):
        build("Payload.json#/properties/missing")
    assert base.exists()


def test_inventory_walks_boolean_schemas_items_and_composition_keywords(tmp_path: Path) -> None:
    root = _write_schema_dir(
        tmp_path / "schemas",
        {
            "Envelope.json": _envelope(
                {
                    "testRunStarted": {
                        "type": "object",
                        "properties": {
                            "flag": True,
                            "listField": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {"name": {"type": "string"}},
                                },
                            },
                        },
                        "allOf": [
                            {"properties": {"alpha": {"type": "string"}}},
                        ],
                        "anyOf": [
                            {"properties": {"beta": {"type": "string"}}},
                        ],
                        "oneOf": [
                            {"properties": {"gamma": {"type": "string"}}},
                        ],
                    },
                }
            ),
        },
    )

    capabilities = build_capability_inventory(root, baseline_release="28.0.0")
    by_id = {capability.capability_id: capability for capability in capabilities}

    assert "test_run_started.flag" in by_id
    assert by_id["test_run_started.flag"].description == (
        "Cucumber Messages 28.0.0 field test_run_started.flag."
    )
    assert "test_run_started.list_field.name" in by_id
    assert "test_run_started.alpha" in by_id
    assert "test_run_started.beta" in by_id
    assert "test_run_started.gamma" in by_id


def test_inventory_categorizes_payload_kinds_and_escapes_source_pointers(tmp_path: Path) -> None:
    payload_kinds = {
        "attachment": "attachment",
        "parameterType": "parameter",
        "undefinedParameterType": "parameter",
        "meta": "metadata",
        "hook": "hook",
        "testRunHookStarted": "hook",
        "testRunStarted": "lifecycle",
        "testCaseStarted": "lifecycle",
        "testStepStarted": "lifecycle",
        "suggestion": "core",
    }
    root = _write_schema_dir(
        tmp_path / "schemas",
        {
            "Envelope.json": _envelope(
                {
                    kind: {
                        "type": "object",
                        "properties": {
                            "field": {"type": "string", "description": "   "},
                            "weird/name~x": {"type": "string", "description": "  Custom  "},
                        },
                    }
                    for kind in payload_kinds
                }
            ),
        },
    )

    capabilities = build_capability_inventory(root, baseline_release="28.0.0")
    by_id = {capability.capability_id: capability for capability in capabilities}

    for raw_kind, expected_category in payload_kinds.items():
        normalized_kind = normalize_field_name(raw_kind)
        field_id = f"{normalized_kind}.field"
        assert by_id[field_id].category == expected_category
        assert by_id[field_id].description == f"Cucumber Messages 28.0.0 field {field_id}."
        weird_id = f"{normalized_kind}.weird_name_x"
        assert by_id[weird_id].description == "Custom"

    weird = by_id["test_run_started.weird_name_x"]
    assert weird.source_reference == "Envelope.json#/properties/weird~1name~0x"


def test_sync_capability_inventory_reports_empty_baseline_conflicts_and_merges_duplicates() -> None:
    with pytest.raises(ValueError, match="baseline release must be a non-empty name"):
        sync_capability_inventory(" ", ())

    conflicting_categories = (
        _capability("attachment.body", category="core"),
        _capability("attachment.body", category="lifecycle", source_reference="z.json"),
    )
    with pytest.raises(ValueError, match="conflicting categories"):
        sync_capability_inventory("28.0.0", conflicting_categories)

    conflicting_relevance = (
        _capability("attachment.body", explicit_relevance="relevant"),
        _capability("attachment.body", explicit_relevance="out_of_scope", source_reference="z.json"),
    )
    with pytest.raises(ValueError, match="conflicting relevance classifications"):
        sync_capability_inventory("28.0.0", conflicting_relevance)

    merged = sync_capability_inventory(
        "28.0.0",
        (
            _capability(
                "attachment.Body",
                affects=frozenset({"status_mapping"}),
                source_reference="b.json#/x",
            ),
            _capability(
                "attachment.body",
                affects=frozenset({"emitted_envelope_payload"}),
                source_reference="a.json#/x",
                explicit_relevance="relevant",
            ),
        ),
    )
    assert len(merged) == 1
    assert merged[0].capability_id == "attachment.body"
    assert merged[0].source_reference == "a.json#/x"
    assert merged[0].affects == frozenset({"emitted_envelope_payload", "status_mapping"})
    assert merged[0].explicit_relevance == "relevant"


def test_capabilities_from_json_validates_structure_and_versions() -> None:
    invalid_payloads = [
        ([], "must be an object with a 'capabilities' array"),
        ({"baseline_release": "28.0.0"}, "must be an object with a 'capabilities' array"),
        ({"capabilities": []}, "is missing baseline_release"),
        ({"baseline_release": "  ", "capabilities": []}, "is missing baseline_release"),
        (
            {"baseline_release": "28.0.0", "capabilities": [], "inventory_version": 2},
            "unsupported capability inventory version: 2",
        ),
        (
            {"baseline_release": "28.0.0", "capabilities": [], "inventory_version": True},
            "unsupported capability inventory version: True",
        ),
        (
            {"baseline_release": "28.0.0", "capabilities": ["bad"]},
            "capability 1 must be a JSON object",
        ),
        (
            {"baseline_release": "28.0.0", "capabilities": [{}]},
            "capability 1 is missing string capability_id",
        ),
        (
            {
                "baseline_release": "28.0.0",
                "capabilities": [{"capability_id": "attachment.body", "baseline_release": "27.0.0"}],
            },
            "has a different baseline_release",
        ),
        (
            {
                "baseline_release": "28.0.0",
                "capabilities": [{"capability_id": "attachment.body", "category": "bogus"}],
            },
            "has unknown category 'bogus'",
        ),
        (
            {
                "baseline_release": "28.0.0",
                "capabilities": [{"capability_id": "attachment.body", "affects": "x"}],
            },
            "affects must be an array of strings",
        ),
        (
            {
                "baseline_release": "28.0.0",
                "capabilities": [{"capability_id": "attachment.body", "affects": [1]}],
            },
            "affects must be an array of strings",
        ),
        (
            {
                "baseline_release": "28.0.0",
                "capabilities": [{"capability_id": "attachment.body", "relevance": "maybe"}],
            },
            "has invalid relevance 'maybe'",
        ),
        (
            {
                "baseline_release": "28.0.0",
                "capabilities": [{"capability_id": "attachment.body", "name": 123}],
            },
            "has non-string metadata",
        ),
    ]
    for payload, pattern in invalid_payloads:
        with pytest.raises(ValueError, match=pattern):
            capabilities_from_json(payload)


def test_capabilities_from_json_applies_defaults_and_explicit_relevance() -> None:
    capabilities = capabilities_from_json(
        {
            "baseline_release": "28.0.0",
            "capabilities": [
                {"capability_id": "attachment.Body"},
                {"capability_id": "suggestion.x", "relevance": "relevant"},
                {"capability_id": "test_run_started.y", "explicit_relevance": "out_of_scope"},
                {
                    "capability_id": "meta.z",
                    "relevance": "relevant",
                    "explicit_relevance": "out_of_scope",
                },
            ],
        }
    )
    by_id = {capability.capability_id: capability for capability in capabilities}

    default = by_id["attachment.body"]
    assert default.category == "core"
    assert default.affects == frozenset({"emitted_envelope_payload"})
    assert default.baseline_release == "28.0.0"
    assert default.name == "attachment.Body"
    assert default.description == ""
    assert default.source_reference == ""
    assert default.explicit_relevance is None

    assert by_id["suggestion.x"].explicit_relevance == "relevant"
    assert by_id["test_run_started.y"].explicit_relevance == "out_of_scope"
    assert by_id["meta.z"].explicit_relevance == "out_of_scope"


def test_capability_inventory_to_dict_serializes_explicit_relevance_and_summary() -> None:
    payload = capability_inventory_to_dict(
        (
            _capability("attachment.body", explicit_relevance="out_of_scope"),
            _capability("attachment.body_two", affects=frozenset({"status_mapping"})),
        ),
        baseline_release="28.0.0",
    )

    assert payload["inventory_version"] == 1
    assert payload["summary"] == {"total": 2, "relevant": 1, "out_of_scope": 1}
    records = payload["capabilities"]
    assert isinstance(records, list)
    explicit = next(record for record in records if record["capability_id"] == "attachment.body")
    implicit = next(record for record in records if record["capability_id"] == "attachment.body_two")
    assert explicit["explicit_relevance"] == "out_of_scope"
    assert explicit["relevance"] == "out_of_scope"
    assert "explicit_relevance" not in implicit
    assert implicit["relevance"] == "relevant"
    assert json.loads(json.dumps(payload)) == payload


def test_inventory_deduplicates_payload_kinds_that_normalize_to_the_same_name(tmp_path: Path) -> None:
    root = _write_schema_dir(
        tmp_path / "schemas",
        {
            "Envelope.json": _envelope(
                {
                    "testRunStarted": {
                        "type": "object",
                        "properties": {"id": {"type": "string", "description": "camel"}},
                    },
                    "test_run_started": {
                        "type": "object",
                        "properties": {"id": {"type": "string", "description": "snake"}},
                    },
                }
            ),
        },
    )

    capabilities = build_capability_inventory(root, baseline_release="28.0.0")

    assert [capability.capability_id for capability in capabilities] == ["test_run_started.id"]
    assert capabilities[0].description == "camel"
    assert capabilities[0].source_reference == "Envelope.json#/properties/id"
