#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV="${HOME}/.local/share/privvision/venv"
BIN="${HOME}/.local/bin"

if ! command -v tesseract >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y tesseract-ocr
fi

PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
      PYTHON_BIN="$(command -v "$candidate")"
      break
    fi
  done
fi
if [[ -z "$PYTHON_BIN" ]]; then
  echo "Python 3.11 or newer is required. Install it or set PYTHON_BIN to its executable." >&2
  exit 1
fi

if ! "$PYTHON_BIN" -c 'import ensurepip' >/dev/null 2>&1; then
  PYTHON_VERSION="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  sudo apt-get update
  sudo apt-get install -y "python${PYTHON_VERSION}-venv"
fi

"$PYTHON_BIN" -m venv "$VENV"
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install -e "$ROOT"
"$PYTHON_BIN" "$ROOT/extension/package.py"
mkdir -p "$BIN"
ln -sf "$VENV/bin/privvision-engine" "$BIN/privvision-engine"

echo "PrivVision Engine is installed."
echo "Start it with: $BIN/privvision-engine start"
echo "If needed, add $BIN to PATH: export PATH=\"\$HOME/.local/bin:\$PATH\""
echo "Face detection is not included in this build."
