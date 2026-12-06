#!/bin/bash
# Full evaluation (stage: mix | stems | bench | all); each step holds the shared heavy lock only for its own duration.
set -e
cd "$(dirname "$(readlink -f "$0")")"
PY=~/work/drumextract/data/03-beat-tracking/venv/bin/python
L="flock $HOME/work/drumextract/.heavy.lock"
export OMP_NUM_THREADS=4
# librosa and madmom are light numpy code: run them outside the heavy lock with one thread
LIGHT="env OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1"
log=results/run_all.log
mkdir -p results
stage=${1:-all}
if [[ $stage == all || $stage == mix ]]; then
# 1. full mix, 120 GTZAN clips
for m in librosa madmom; do $LIGHT $PY eval_beats.py --set mix_set.txt --cond mix --methods $m | tee -a $log; done &
for m in bt_final0 bt_small0; do $L $PY eval_beats.py --set mix_set.txt --cond mix --methods $m | tee -a $log; done
wait
$LIGHT $PY mdb_gridfit.py librosa,madmom,bt_final0 | tee results/mdb_gridfit.log
fi
if [[ $stage == all || $stage == stems ]]; then
# 2. stem subset (32 clips): mix vs drum stem vs drums+no_drums vs no_drums
for c in mix drums sum nodrums; do
  $LIGHT $PY eval_beats.py --set stem_set.txt --cond $c --methods librosa,madmom,madmom_beat | tee -a $log &
  $L $PY eval_beats.py --set stem_set.txt --cond $c --methods bt_final0,bt_small0,bt_final0_dbn | tee -a $log
  wait
done
# 3. no-downbeat fallback: beats + kick/snare phase heuristic
for c in mix drums; do $LIGHT $PY eval_beats.py --set stem_set.txt --cond $c --methods librosa+kp | tee -a $log; $L $PY eval_beats.py --set stem_set.txt --cond $c --methods bt_final0+kp | tee -a $log; done
fi
if [[ $stage == all || $stage == bench ]]; then
# 4. speed / memory on 5 minutes
for m in librosa bt_small0 bt_final0 bt_final0_dbn madmom madmom_beat; do $L $PY bench_long.py $m | tee -a results/bench_long.jsonl; done
fi
