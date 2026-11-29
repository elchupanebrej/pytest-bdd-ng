#!/usr/bin/env python3
"""Probe the four StructBDD Mimetype Examples mappings (#435).

Run it with the venv that installs the final wheel:

    <venv>/bin/python scripts/parity_mimetype_examples_probe.py

Every line is the observed ``filename mimetype`` pair for one Examples row in
``11 Mimetype/02 Edge cases.feature.md``. A mismatch exits non-zero.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_cuke.plugin import pytest_cuke_get_mimetype

CASES = {
    "example.bdd.hjson": "application/x.struct_bdd+hjson",
    "example.bdd.json5": "application/x.struct_bdd+json5",
    "example.bdd.toml": "application/x.struct_bdd+toml",
    "example.bdd.hocon": "application/x.struct_bdd+hocon",
}


def main() -> int:
    config = pytest.Config.fromdictargs([], {})
    for name, expected in CASES.items():
        actual = pytest_cuke_get_mimetype(config, Path(name))
        assert actual == expected, f"{name}: {actual!r} != {expected!r}"
        print(name, actual)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
