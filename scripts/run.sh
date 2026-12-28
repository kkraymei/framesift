#!/usr/bin/env bash
set -euo pipefail
frameshift_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "$frameshift_root/.venv/bin/python" ]]; then
    frameshift_python="$frameshift_root/.venv/bin/python"
else
    frameshift_python="${PYTHON:-python3}"
fi
export PYTHONPATH="$frameshift_root/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$frameshift_python" -m frameshift "$@"
