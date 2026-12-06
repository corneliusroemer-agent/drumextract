#!/bin/sh
# ~13 min: the four drift runs back to back (results/drift_*.json, log in results/drift_all.log)
cd "$(dirname "$0")"
for w in media1 media075 buffer075; do ~/work/drumextract/.venv/bin/python bench_run.py drift $w; done
~/work/drumextract/.venv/bin/python bench_run.py drift media1_throttled 60
