#!/usr/bin/env bash
# Installs everything into content-intelligence/.venv. Touches nothing outside this folder.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONUTF8=1
REQ=requirements.lock
if command -v uv >/dev/null; then
  [ -d .venv ] || uv venv --python ">=3.11" .venv
  PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
  uv pip install --python "$PY" -r "$REQ" tzdata || uv pip install --python "$PY" -r requirements.txt
else
  B=$(command -v python3 || command -v python)
  "$B" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or newer is required"; exit 1; }
  [ -d .venv ] || "$B" -m venv .venv
  PY=.venv/bin/python; [ -x "$PY" ] || PY=.venv/Scripts/python.exe
  "$PY" -m pip install -q -r "$REQ" tzdata || "$PY" -m pip install -q -r requirements.txt
fi
[ -f data/research.db ] || { S=$(ls data/seed/*.db.gz 2>/dev/null | tail -1 || true); [ -n "$S" ] && "$PY" -m engine restore "$S" || true; }
"$PY" -m engine init
echo "Ready. Next: ./ci daily   then   ./ci dashboard"
