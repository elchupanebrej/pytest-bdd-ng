# Mimetype Examples probe receipt (#435)

Ticket: `elchupanebrej/pytest-bdd-ng#435`. This receipt retains the probe that
re-observed the four StructBDD Mimetype Examples rows of the reference
declaration `11 Mimetype/02 Edge cases.feature.md:4`
(`StructBDD extension resolves correctly`) on the final wheel the ledger names.

## Artifact under test

- Wheel: `pytest_cuke-2.3.1-py3-none-any.whl`
- SHA-256: `5a55f5300bed1c759dc6eec9ead8c573b8a122c5c380c0847ed7ba4336c035be`
- Built from: `aa4a5893571a44a940fd739c1334e62e89babf3c` (`parity/final-gaps-proof`)
- Probe: `<product>/scripts/parity_mimetype_examples_probe.py`

## Exact command

Run from `<tmp>` with the CPython venv that installs the final wheel:

```console
<venv>/bin/python <product>/scripts/parity_mimetype_examples_probe.py
```

The probe imports `pytest_cuke.plugin.pytest_cuke_get_mimetype` from the
installed wheel, asserts the expected MIME for each extension, and prints the
observed `filename mimetype` pair. A mismatch exits non-zero.

## Output

```text
example.bdd.hjson application/x.struct_bdd+hjson
example.bdd.json5 application/x.struct_bdd+json5
example.bdd.toml application/x.struct_bdd+toml
example.bdd.hocon application/x.struct_bdd+hocon
```

## Row mappings

| Row | Examples values | Observed |
| ---: | --- | --- |
| 1 | `.bdd.hjson` -> `application/x.struct_bdd+hjson` | `example.bdd.hjson application/x.struct_bdd+hjson` |
| 2 | `.bdd.json5` -> `application/x.struct_bdd+json5` | `example.bdd.json5 application/x.struct_bdd+json5` |
| 3 | `.bdd.toml` -> `application/x.struct_bdd+toml` | `example.bdd.toml application/x.struct_bdd+toml` |
| 4 | `.bdd.hocon` -> `application/x.struct_bdd+hocon` | `example.bdd.hocon application/x.struct_bdd+hocon` |

## Statement

The four reference Examples rows resolve to the expected MIME through the
public `pytest_cuke_get_mimetype` hook on the final wheel. The remaining three
Examples rows (Debug MCP `setup`, `call`, `teardown`) are proven by the
`debug-mcp-py314-linux` CI cell of proof run 46046187337 attempt 2.
