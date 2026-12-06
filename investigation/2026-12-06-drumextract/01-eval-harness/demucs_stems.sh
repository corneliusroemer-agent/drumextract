#!/bin/bash
# Usage: demucs_stems.sh ID [ID...]   -> data/eval/stems/htdemucs/<id>/{drums,no_drums}.wav (htdemucs two-stem, CPU, under the heavy lock)
set -euo pipefail
R=~/work/drumextract; OUT=$R/data/eval/stems/htdemucs
export OMP_NUM_THREADS=4
for id in "$@"; do
  mix=$R/data/eval/audio/mdb/${id}_mix.wav
  [ -f "$OUT/$id/drums.wav" ] && { echo "$id exists"; continue; }
  t0=$(date +%s)
  flock $R/.heavy.lock $R/.venv/bin/python -m demucs -n htdemucs --two-stems drums -d cpu -j 1 \
     -o "$OUT/_tmp" --filename "{track}/{stem}.{ext}" "$mix"
  mkdir -p "$OUT/$id"; mv "$OUT/_tmp/htdemucs/${id}_mix/"*.wav "$OUT/$id/"
  echo "$id wall_s(incl. lock wait)=$(( $(date +%s) - t0 ))"
done
rm -rf "$OUT/_tmp"
