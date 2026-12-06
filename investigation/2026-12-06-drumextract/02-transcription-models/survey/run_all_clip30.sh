#!/bin/bash
# Run each survey wrapper on the 30 s test stem under the shared heavy lock.
# Usage: run_all_clip30.sh [model ...]   (default: all). Logs: preds/<model>/clip30.log
S=$(dirname "$(readlink -f "$0")")
WAV=~/work/drumextract/data/baseline/stems/htdemucs/clip30/drums.wav
export OMP_NUM_THREADS=4
for m in ${@:-dettato egmd omnizart yourmt3 vogl}; do
  mkdir -p $S/preds/$m
  flock ~/work/drumextract/.heavy.lock python3 -c "
import subprocess,time,json,sys
t=time.time(); r=subprocess.run(['python3','$S/run_$m.py','$WAV','$S/preds/$m/clip30.json'],stderr=subprocess.PIPE,text=True)
w=time.time()-t
open('$S/preds/$m/clip30.log','w').write(r.stderr+json.dumps({'wall_s_process':round(w,2),'rc':r.returncode})+'\n')"
  echo "== $m"; tail -2 $S/preds/$m/clip30.log
done
