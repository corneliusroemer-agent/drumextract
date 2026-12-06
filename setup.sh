#!/usr/bin/env bash
# One-time setup on Debian/Ubuntu without sudo: Python env (uv), ffmpeg, ADTOF weights, model warm-up.
# Optional: ./setup.sh --browser  also installs headless Chromium (+ missing system libs) for tests/e2e_smoke.py
set -euo pipefail
cd "$(dirname "$0")"
command -v uv >/dev/null || { echo "install uv first: https://docs.astral.sh/uv/"; exit 1; }
uv sync
mkdir -p ~/.local/bin data
command -v ffmpeg >/dev/null || ln -sf "$(.venv/bin/python -c 'import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())')" ~/.local/bin/ffmpeg
# ADTOF-pytorch (Frame_RNN weights, CC BY-NC-SA 4.0 upstream: non-commercial use only), pinned commit
if [ ! -d data/ADTOF-pytorch ]; then
  git clone -q https://github.com/xavriley/ADTOF-pytorch.git data/ADTOF-pytorch
  git -C data/ADTOF-pytorch checkout -q 85c192e78f716ea0b111cc8a5ee4a8f6a3a4f8a9
fi
# Download Demucs htdemucs (80 MB) and beat_this final0 (77 MB) weights now rather than in the first job
.venv/bin/python -c "
from demucs.pretrained import get_model; get_model('htdemucs')
from beat_this.inference import File2Beats; File2Beats(checkpoint_path='final0', device='cpu')
from drumextract.transcribe import _load; _load(); print('models ready')"
if [ "${1:-}" = "--browser" ]; then
  .venv/bin/playwright install chromium
  # Debian 13 without root: unpack the shared libraries headless Chromium needs (see investigation 05)
  mkdir -p data/player/syslibs/debs && cd data/player/syslibs/debs
  apt-get download libasound2t64 libatk-bridge2.0-0t64 libatk1.0-0t64 libatspi2.0-0t64 libnspr4 libnss3 libxdamage1 libxkbcommon0
  for d in *.deb; do dpkg-deb -x "$d" ..; done
fi
echo "setup done; start with ./run.sh"
