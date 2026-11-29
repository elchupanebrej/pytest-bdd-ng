# Final-wheel consumer acceptance receipt (2026-11-29)

Ticket: `elchupanebrej/pytest-bdd-ng#436`. This receipt retains the consumer acceptance for the
final wheel that `docs/parity/ledger.json` names. The acceptance was executed on 2026-11-29.

## Artifact under test

- Wheel: `pytest_cuke-2.3.1-py3-none-any.whl`
- SHA-256: `5a55f5300bed1c759dc6eec9ead8c573b8a122c5c380c0847ed7ba4336c035be`
- Retained at: `/tmp/opencode/final-gaps-wheel-dist/pytest_cuke-2.3.1-py3-none-any.whl`
- Built from: `aa4a5893571a44a940fd739c1334e62e89babf3c` (`parity/final-gaps-proof`)
- Digest value is identical to `ledger.json` `wheel.sha256` and was recomputed with `sha256sum`
  immediately before the acceptance runs.

This is the final wheel named by the ledger. Every consumer environment created during the feature
runs installed this file: each venv's `pytest_cuke-2.3.1.dist-info/direct_url.json` records
`file:///tmp/opencode/final-gaps-wheel-dist/pytest_cuke-2.3.1-py3-none-any.whl`.

## Proof-revision source tree

- Revision: `aa4a5893571a44a940fd739c1334e62e89babf3c`, exported with `git archive` from the
  detached worktree at `C:/tmp/opencode/final-gaps-wheel` (`git status --porcelain` empty) and
  extracted to `/tmp/opencode/final-gaps-wheel`.
- One untracked overlay, `features/compatibility/conftest.py` (SHA-256
  `6b1c9a43c7fffcfd346291b831d56fcc359eaeaaceb5fc17d28079b3263d1557`), is not part of the
  revision. Product e2e fixtures build a fresh wheel from the checkout before installing it; a
  rebuild from the same revision is not byte-identical because wheel entries carry build metadata
  (an exploratory rebuild produced `4e495a3b2dc8b920946b36174d5ef0f46cd422c9ba95e36449c4e73445c46d84`).
  The stock fixtures therefore cannot install the retained artifact. The overlay overrides
  `_pytest_cuke_artifacts` and `_step_generation_consumer_wheel` to return the final wheel and
  asserts its SHA-256 before every use. Its source is reproduced in the appendix.

## Environment

| Component | Value |
| --- | --- |
| OS | Linux 5.15.167.4-microsoft-standard-WSL2 |
| CPython | 3.13.15 (GCC 13.3.0), `/tmp/opencode/parity-409/venv` |
| PyPy | 3.12.15 (PyPy 8.0.1), `/tmp/opencode/parity-409/pypy-venv` |
| pytest | 9.2.0 in both venvs |
| Playwright | 1.65.2 (Chromium) for the browser lane |
| uv | 0.11.23 |
| Node / npx | v26.13.0 / 11.20.0 |
| Allure CLI / commons | 3.20.0 / 2.16.2 |

Both venvs import `pytest_cuke` from site-packages, not from the source tree:

```text
/tmp/opencode/parity-409/venv/lib/python3.13/site-packages/pytest_cuke/__init__.py
/tmp/opencode/parity-409/pypy-venv/lib/pypy3.12/site-packages/pytest_cuke/__init__.py
```

## Exact commands

Every feature run used the same shape:

```console
cd /tmp/opencode/final-gaps-wheel
env -u PYTHONPATH -u PYTEST_ADDOPTS \
  PYTEST_CUKE_FINAL_WHEEL=/tmp/opencode/final-gaps-wheel-dist/pytest_cuke-2.3.1-py3-none-any.whl \
  <venv>/bin/python -m pytest features/compatibility/<feature>.feature -q -p no:cacheprovider \
  --basetemp=/tmp/opencode/final-wheel-436/basetemp-<feature>
```

`<venv>` is the CPython venv except for the two PyPy features. The environment variable is read by
the acceptance overlay; `--basetemp` keeps each run's consumer venvs for inspection.

## Feature results

| Feature | Runtime | Exit | Result | Run window (UTC+02:00) |
| --- | --- | ---: | --- | --- |
| `features/compatibility/tutorial-example-acceptance.feature` | CPython 3.13.15 | 0 | 1 passed | 2026-11-29 03:11:56–03:12:15 |
| `features/compatibility/pypy-runtime-acceptance.feature` | PyPy 3.12.15 | 0 | 1 passed | 2026-11-29 03:07:52–03:08:48 |
| `features/compatibility/pypy-core-without-pydantic.feature` | PyPy 3.12.15 | 0 | 5 passed | 2026-11-29 03:08:48–03:10:24 |
| `features/compatibility/optional-struct-bdd-extra.feature` | CPython 3.13.15 | 0 | 2 passed | 2026-11-29 02:55:49–02:57:38 |
| `features/compatibility/runtime-compatibility-regressions.feature` | CPython 3.13.15 | 0 | 2 passed | 2026-11-29 03:12:15–03:12:46 |
| `features/compatibility/compatibility-matrix-migration-audit.feature` | CPython 3.13.15 | 0 | 9 passed | 2026-11-29 02:57:38–03:05:09 |
| `features/compatibility/browser-report.feature` | CPython 3.13.15, Playwright Chromium | 0 | 1 passed | 2026-11-29 03:10:24–03:11:09 |

The browser lane rendered the report with `npx --yes allure@3.20.0` and inspected it in headless
Chromium; Chromium was available, so the scenario executed rather than skipped.

## Example projects

Seven independent projects were run with the installed final wheel. Each project ran from its own
directory with:

```console
cd examples/<project>
env -u PYTHONPATH -u PYTEST_ADDOPTS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  /tmp/opencode/parity-409/venv/bin/python -m pytest -q -p pytest_cuke.plugin \
  -c pyproject.toml --rootdir=.
```

`examples/tutorial` additionally selected `tests features` (its `testpaths` cover both groups).

| Project | Exit | Passed |
| --- | ---: | ---: |
| `examples/custom-parser-adapter` | 0 | 1 |
| `examples/external-examples` | 0 | 2 |
| `examples/run-aware-hooks` | 0 | 3 |
| `examples/semantic-heading-validation` | 0 | 1 |
| `examples/struct-bdd-formats` | 0 | 8 |
| `examples/tolerant-steps` | 0 | 1 |
| `examples/tutorial` | 0 | 1 |
| **Total** | **0** | **17** |

Run window: 2026-11-29 02:09:26–02:10:24 (UTC+02:00).

## Artifact-pin evidence

For every feature that creates consumer environments, the retained basetemp contains the venv's
`direct_url.json`:

```json
{"url":"file:///tmp/opencode/final-gaps-wheel-dist/pytest_cuke-2.3.1-py3-none-any.whl","archive_info":{}}
```

No `pytest-cuke-artifacts*` build directory exists in any acceptance basetemp, so no consumer
installed a source-tree rebuild. The overlay fails if the named wheel's digest drifts from
`5a55f5300bed1c759dc6eec9ead8c573b8a122c5c380c0847ed7ba4336c035be`.

## Statement

The acceptance above ran on the final wheel `pytest_cuke-2.3.1-py3-none-any.whl` with SHA-256
`5a55f5300bed1c759dc6eec9ead8c573b8a122c5c380c0847ed7ba4336c035be`, built from
`aa4a5893571a44a940fd739c1334e62e89babf3c`, as named by the parity ledger. It did not run on an
earlier build and did not install a source-tree rebuild.

## Appendix: acceptance overlay source

```python
"""Ticket #436 acceptance overlay: pin the retained final wheel as the artifact.

The product e2e fixtures build a fresh wheel from the checkout. For the
final-wheel receipt the consumer projects must install the wheel the ledger
names, so this untracked overlay (not part of revision aa4a5893) overrides the
artifact fixtures. `PYTEST_CUKE_FINAL_WHEEL` names the wheel; the digest is
asserted against the ledger value so a drifted artifact fails loudly.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

LEDGER_WHEEL_SHA256 = "5a55f5300bed1c759dc6eec9ead8c573b8a122c5c380c0847ed7ba4336c035be"


def _final_wheel() -> Path:
    wheel = Path(os.environ["PYTEST_CUKE_FINAL_WHEEL"]).resolve()
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert digest == LEDGER_WHEEL_SHA256, f"{wheel} is not the ledger wheel: {digest}"
    return wheel


def pytest_report_header(config: pytest.Config) -> list[str]:
    wheel = _final_wheel()
    return [f"final wheel pin: {wheel} sha256={LEDGER_WHEEL_SHA256}"]


@pytest.fixture(scope="session")
def _pytest_cuke_artifacts() -> dict:
    wheel = _final_wheel()
    return {
        "paths": {"wheel": wheel, "sdist": wheel},
        "sha256": {"wheel": LEDGER_WHEEL_SHA256, "sdist": LEDGER_WHEEL_SHA256},
    }


@pytest.fixture(scope="session")
def _step_generation_consumer_wheel(tmp_path_factory: pytest.TempPathFactory) -> dict:
    wheel = _final_wheel()
    uv_executable = shutil.which("uv")
    assert uv_executable, "the installed step-generation contract requires uv"
    environment_path = tmp_path_factory.mktemp("pytest-cuke-step-generation-venv")
    create_environment = subprocess.run(
        [uv_executable, "venv", "--python", sys.executable, str(environment_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert create_environment.returncode == 0, create_environment.stderr
    binary_dir = environment_path / ("Scripts" if os.name == "nt" else "bin")
    python_path = binary_dir / ("python.exe" if os.name == "nt" else "python")
    install = subprocess.run(
        [uv_executable, "pip", "install", "--python", str(python_path), str(wheel)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert install.returncode == 0, install.stderr
    return {"environment_path": environment_path, "wheel": wheel}
```
