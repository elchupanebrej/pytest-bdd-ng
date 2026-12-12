#!/usr/bin/env bash
# Install this repo's pre-commit hook into the shared git dir (.git/hooks),
# so the first `git commit` in a fresh clone runs the hooks.
#
# Idempotent: re-running converges to the same hook (pre-commit install
# rewrites it). pre-commit itself is installed when missing: uv tool first
# (no repo dependency added), then pip --user as a fallback.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .pre-commit-config.yaml ]]; then
  echo "error: .pre-commit-config.yaml not found in $(pwd)" >&2
  exit 1
fi

if ! command -v pre-commit >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    # Tolerate "already installed": uv tools live in ~/.local/bin, which may
    # simply be missing from PATH.
    uv tool install pre-commit || true
    export PATH="$HOME/.local/bin:$PATH"
  fi
fi

if ! command -v pre-commit >/dev/null 2>&1; then
  python3 -m pip install --user pre-commit
  export PATH="$HOME/.local/bin:$PATH"
fi

pre-commit install
echo "pre-commit hook installed. Run 'make check' before pushing."
