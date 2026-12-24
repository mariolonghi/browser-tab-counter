#!/bin/bash
# Create .venv with exactly the locked, hash-checked dependencies.
#
#   ./packaging/install_deps.sh [python3.13]
#
# setuptools goes first, from its own lock, and build isolation is off: rumps is
# published as source only, and pip would otherwise fetch an unpinned setuptools
# to build it — running code nobody pinned.
set -euo pipefail
cd "$(dirname "$0")/.."
"${1:-python3}" -m venv .venv
./.venv/bin/pip install --quiet --disable-pip-version-check --require-hashes -r requirements-build.txt
./.venv/bin/pip install --quiet --disable-pip-version-check --require-hashes \
    --no-build-isolation -r requirements.txt
