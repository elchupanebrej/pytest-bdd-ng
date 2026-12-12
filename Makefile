# create virtual environment
PATH := .env/bin:$(PATH)

.env:
	virtualenv .env

# install all needed for development
develop: .env
	.env/bin/pip install -e .[full]

coverage: develop
	coverage run --source=pytest_cuke .env/bin/pytest tests
	coverage report -m

docs: .env
	.env/bin/pip install -e .[docs]
	.env/bin/sphinx-build -b html -W --keep-going docs docs/_build/html

test: develop
	tox

# Fast local gate (#421): pre-commit hooks on changed files plus their
# suspect-zone tests (scripts/suspect-zones.sh). Never the full suite and
# no coverage run; see docs/contributing.rst for the settled decisions.
# The pytest PATH prefix is absolute: the relative .env/bin entry at the top
# of this file makes sys.executable relative, breaking tests that spawn it
# from a temporary working directory.
.PHONY: check
check:
	@base=$$(git merge-base HEAD origin/parity/ledger 2>/dev/null || git merge-base HEAD origin/default 2>/dev/null || git merge-base HEAD origin/main 2>/dev/null || git rev-parse HEAD); \
	changed=$$( { git diff --name-only "$$base"...HEAD; git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u ); \
	if [ -z "$$changed" ]; then echo "make check: no changed files, nothing to check"; exit 0; fi; \
	existing=$$(printf '%s\n' "$$changed" | while IFS= read -r f; do [ -f "$$f" ] && printf '%s\n' "$$f"; done); \
	if [ -n "$$existing" ]; then \
		command -v pre-commit >/dev/null 2>&1 || { echo "make check: pre-commit not found; run ./scripts/bootstrap-dev.sh"; exit 1; }; \
		printf '%s\n' "$$existing" | xargs pre-commit run --files || exit 1; \
	fi; \
	zones_raw=$$(printf '%s\n' "$$changed" | scripts/suspect-zones.sh) || { echo "make check: suspect-zones lookup failed" >&2; exit 1; }; \
	if printf '%s\n' "$$zones_raw" | grep -qx FULL; then \
		echo "make check: shared config changed (FULL); no full-suite fallback here, run 'make test' for the full suite"; \
	fi; \
	zones=$$(printf '%s\n' "$$zones_raw" | grep -vx FULL || true); \
	if [ -z "$$zones" ]; then echo "make check: no suspect-zone tests to run"; exit 0; fi; \
	echo "make check: running suspect-zone tests: $$zones"; \
	PATH="$(CURDIR)/.env/bin:$$PATH" python3 -m pytest $$zones -q

coveralls: coverage
	coveralls

# clean the development environment
clean:
	-rm -rf .env
