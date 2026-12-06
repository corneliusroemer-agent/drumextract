#!/bin/bash
# Separate the GTZAN stem subset with htdemucs --two-stems drums, in batches of 8 under the shared heavy lock.
set -e
D=~/work/drumextract/data/03-beat-tracking
W=$(dirname "$(readlink -f "$0")")
export OMP_NUM_THREADS=4
mapfile -t ids < "$W/stem_set.txt"
for ((i=0; i<${#ids[@]}; i+=8)); do
  files=()
  for id in "${ids[@]:i:8}"; do
    g=${id%%.*}
    [ -f "$D/stems/htdemucs/$id/drums.wav" ] || files+=("$D/gtzan/genres/$g/$id.wav")
  done
  [ ${#files[@]} -eq 0 ] && continue
  start=$(date +%s)
  flock ~/work/drumextract/.heavy.lock ~/work/drumextract/.venv/bin/python -m demucs -n htdemucs --two-stems drums -d cpu -j 1 -o "$D/stems" "${files[@]}"
  echo "batch $i: ${#files[@]} files, $(( $(date +%s)-start )) s incl. lock wait"
done
