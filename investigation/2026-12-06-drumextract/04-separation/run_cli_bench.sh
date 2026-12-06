#!/bin/bash
# CLI timing matrix on the 30 s clip. Each call takes the heavy lock itself.
set -u
B="$HOME/work/drumextract/.venv/bin/python -I $(dirname "$0")/bench_cli.py"
IN=$HOME/work/drumextract/data/baseline/clip30.wav
$B $IN base_2s_s1        -- -n htdemucs --two-stems drums
$B $IN base_2s_s1_rep    -- -n htdemucs --two-stems drums
$B $IN full4_s1          -- -n htdemucs
$B $IN 2s_s0             -- -n htdemucs --two-stems drums --shifts 0
$B $IN 2s_s2             -- -n htdemucs --two-stems drums --shifts 2
$B $IN 2s_ov010          -- -n htdemucs --two-stems drums --overlap 0.1
$B $IN 2s_ov050          -- -n htdemucs --two-stems drums --overlap 0.5
$B $IN 2s_seg4           -- -n htdemucs --two-stems drums --segment 4
$B $IN 2s_j2             -- -n htdemucs --two-stems drums -j 2
$B $IN 2s_j4             -- -n htdemucs --two-stems drums -j 4
$B $IN 2s_mp3            -- -n htdemucs --two-stems drums --mp3
$B $IN 2s_float32        -- -n htdemucs --two-stems drums --float32
$B $IN ft_2s_s1          -- -n htdemucs_ft --two-stems drums
echo DONE
