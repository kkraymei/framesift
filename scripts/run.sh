#!/usr/bin/env bash
set -euo pipefail
framesift_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "$framesift_root/.venv/bin/python" ]]; then
    framesift_python="$framesift_root/.venv/bin/python"
else
    framesift_python="${PYTHON:-python3}"
fi
export PYTHONPATH="$framesift_root/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$framesift_python" -m framesift "$@"
