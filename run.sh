#!/usr/bin/env bash
# Start DrumExtract on 127.0.0.1:8765 (override with DRUMEXTRACT_PORT). Run ./setup.sh once first.
set -euo pipefail
cd "$(dirname "$0")"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
exec .venv/bin/python -m drumextract.server
