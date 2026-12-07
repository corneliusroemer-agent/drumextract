#!/bin/bash
# All heavy 09 steps, each under the shared heavy lock. Logs to data/09-browser-adtof/run_all.log.
set -x
cd ~/work/drumextract/investigation/2026-12-06-drumextract/09-browser-adtof
PY=~/work/drumextract/.venv/bin/python; L=~/work/drumextract/.heavy.lock; D=~/work/drumextract/data/09-browser-adtof
export OMP_NUM_THREADS=4
IDS=mdb_80sRock,mdb_Disco,mdb_Punk,enst_d1_108_rock-60s_sticks,enst_d2_136_midi_disco-108_sticks,enst_d3_131_funk_sticks
flock $L $PY -W ignore py_reference.py adtof $IDS
flock $L $PY run_browser.py $D/js_t1
flock $L $PY run_browser.py --coi --threads 4 $D/js_t4
flock $L $PY -W ignore export_beat_this_onnx.py
flock $L $PY -W ignore py_reference.py beats delay-rock,c-funk,acid-jazz
flock $L $PY -W ignore py_reference.py melspec delay-rock
