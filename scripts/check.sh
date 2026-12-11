#!/usr/bin/env bash
# Local checks: byte-compile the skill, validate the interaction models, run the unit tests.
# Uses a virtualenv outside the repository and never contacts a media server or Amazon.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${ASKNAVIDROME_VENV:-${XDG_CACHE_HOME:-$HOME/.cache}/asknavidrome-venv}"
REQUIREMENTS="$ROOT/skill/requirements-docker.txt"
# oscrypto 1.3.0 cannot parse some OpenSSL 3 version strings; same workaround as the docs workflow.
OSCRYPTO_FIX='git+https://github.com/wbond/oscrypto.git@d5f3437'
PYTHON="${PYTHON:-python3}"

cd "$ROOT"

if [ ! -x "$VENV/bin/python" ]; then
    echo "==> Creating virtualenv in $VENV"
    "$PYTHON" -m venv "$VENV"
fi

stamp="$({ cat "$REQUIREMENTS"; echo "$OSCRYPTO_FIX"; "$VENV/bin/python" --version; } | sha256sum | cut -d' ' -f1)"
if [ "$(cat "$VENV/.requirements-stamp" 2>/dev/null)" != "$stamp" ]; then
    echo "==> Installing $REQUIREMENTS"
    "$VENV/bin/pip" install --quiet --upgrade pip
    "$VENV/bin/pip" install --quiet -r "$REQUIREMENTS"
    "$VENV/bin/pip" install --quiet --force-reinstall --no-deps "$OSCRYPTO_FIX"
    echo "$stamp" > "$VENV/.requirements-stamp"
fi

# Keep bytecode out of the repository
export PYTHONPYCACHEPREFIX="$VENV/pycache"

echo "==> Byte-compiling skill/ and tests/"
"$VENV/bin/python" -m compileall -q skill tests

echo "==> Validating interaction models"
shopt -s nullglob
models=(models/*.json)
if [ "${#models[@]}" -eq 0 ]; then
    echo "No interaction models found in models/" >&2
    exit 1
fi
for model in "${models[@]}"; do
    "$VENV/bin/python" -m json.tool "$model" > /dev/null || { echo "Invalid JSON: $model" >&2; exit 1; }
done

echo "==> Running unit tests"
"$VENV/bin/python" -W ignore::SyntaxWarning -m unittest discover -s tests -t . "$@"

echo "==> All checks passed"
