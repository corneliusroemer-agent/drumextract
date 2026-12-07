#!/usr/bin/env bash
# htdemucs two-stem separation of every manifest mix on MPS (torch 2.15 venv), default settings.
# Usage: separate_all.sh [id ...]   (no args: all 87 tracks)
# Output: data/stems_mac/htdemucs/<id>/{drums,no_drums}.wav ; timing in data/stems_mac/timing.txt
set -euo pipefail
ROOT="${DRUMEXTRACT_GPU_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
PY=$ROOT/.venv-new/bin/python
IN=$ROOT/tmp/sepin
OUT=$ROOT/data/stems_mac
rm -rf "$IN"; mkdir -p "$IN" "$OUT"
"$PY" -I - "$ROOT" "$IN" "$@" <<'EOF'
import json, os, sys
root, dst, ids = sys.argv[1], sys.argv[2], set(sys.argv[3:])
for m in json.load(open(f"{root}/data/eval/manifest.json")):
    if ids and m["id"] not in ids:
        continue
    src = m["mix"].replace("/home/agent/work/drumextract/data/", f"{root}/data/")
    os.symlink(src, f"{dst}/{m['id']}.wav")
EOF
n=$(ls "$IN" | wc -l | tr -d ' ')
secs=$("$PY" -I - "$IN" <<'EOF'
import sys, os, soundfile as sf
d = sys.argv[1]
print(sum(sf.info(os.path.join(d, f)).duration for f in os.listdir(d)))
EOF
)
t0=$(gdate +%s.%N)
OMP_NUM_THREADS=8 nice -n 10 "$PY" -I -m demucs -n htdemucs --two-stems drums -d mps \
  -o "$OUT" --filename '{track}/{stem}.{ext}' "$IN"/*.wav > "$ROOT/tmp/separate.log" 2>&1
t1=$(gdate +%s.%N)
"$PY" -I -c "import sys; n,s,a,b=int(sys.argv[1]),float(sys.argv[2]),float(sys.argv[3]),float(sys.argv[4]); w=b-a; print(f'tracks={n} audio_min={s/60:.2f} wall_s={w:.1f} wall_s_per_audio_min={w/(s/60):.2f}')" \
  "$n" "$secs" "$t0" "$t1" | tee -a "$OUT/timing.txt"
