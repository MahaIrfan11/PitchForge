#!/usr/bin/env bash
# Create the virtualenv and install everything. Safe to re-run.
#
#   ./setup.sh          # dev install (tests included)
#   ./setup.sh --prod   # runtime dependencies only
#
# The venv lives in backend/.venv and is gitignored — it is machine-specific
# and should never be committed. Re-run this after pulling dependency changes.

set -euo pipefail
cd "$(dirname "$0")"

VENV=".venv"
REQS="requirements-dev.txt"
[[ "${1:-}" == "--prod" ]] && REQS="requirements.txt"

# --- Python version gate ---------------------------------------------------
PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "error: $PY not found. Install Python 3.11+ or set PYTHON=/path/to/python3" >&2
    exit 1
fi

"$PY" - <<'EOF' || exit 1
import sys
if sys.version_info < (3, 11):
    v = ".".join(map(str, sys.version_info[:3]))
    sys.exit(
        f"error: Python 3.11+ required (the code uses `X | None` syntax), found {v}.\n"
        f"       On macOS: brew install python@3.12, then PYTHON=python3.12 ./setup.sh"
    )
EOF

# --- venv ------------------------------------------------------------------
if [[ ! -d "$VENV" ]]; then
    echo "creating virtualenv in backend/$VENV"
    "$PY" -m venv "$VENV"
else
    echo "reusing existing virtualenv in backend/$VENV"
fi

# shellcheck disable=SC1091
source "$VENV/bin/activate"

python -m pip install --quiet --upgrade pip
echo "installing from $REQS"
python -m pip install --quiet -r "$REQS"

# Editable install so `python -m pitchforge` and the `pitchforge` command work
# from anywhere, and so tests import the package rather than the source tree.
python -m pip install --quiet -e .

echo
echo "done. activate it with:"
echo
echo "    source backend/$VENV/bin/activate"
echo
if [[ "$REQS" == "requirements-dev.txt" ]]; then
    echo "then:  make test   |   make demo   |   make serve"
else
    echo "then:  make serve"
fi
