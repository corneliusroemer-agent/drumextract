"""Time Demucs CLI variants: wall time + peak RSS of the child, under the global heavy lock.

Usage: bench_cli.py <input.wav> <label> -- <demucs args...>
Appends one JSON line to 04-separation/results/cli_bench.jsonl.
The lock is taken before the clock starts, so waiting for other agents is not counted.
"""
import fcntl
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path.home() / "work/drumextract"
PY = ROOT / ".venv/bin/python"
LOCK = ROOT / ".heavy.lock"
OUT = Path(__file__).resolve().parent / "results/cli_bench.jsonl"


def dir_size(p: Path) -> dict:
    return {str(f.relative_to(p)): f.stat().st_size for f in sorted(p.rglob("*")) if f.is_file()}


def main():
    inp, label = sys.argv[1], sys.argv[2]
    args = sys.argv[sys.argv.index("--") + 1:]
    outdir = ROOT / "data/separation/cli_out" / label
    subprocess.run(["rm", "-rf", str(outdir)])
    env = dict(os.environ, OMP_NUM_THREADS="4", MKL_NUM_THREADS="4")
    cmd = [str(PY), "-m", "demucs", "-d", "cpu", "-o", str(outdir), *args, inp]
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        load0 = os.getloadavg()[0]
        t0 = time.perf_counter()
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        wall = time.perf_counter() - t0
        load1 = os.getloadavg()[0]
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    rss_mb = ru.ru_maxrss / 1024
    rec = {"label": label, "input": inp, "args": args, "wall_s": round(wall, 2),
           "cpu_s": round(ru.ru_utime + ru.ru_stime, 1),
           "peak_rss_mb": round(rss_mb), "rc": r.returncode, "load_before": load0,
           "load_after": load1, "files": dir_size(outdir) if outdir.exists() else {},
           "stderr_tail": r.stderr[-300:] if r.returncode else ""}
    OUT.parent.mkdir(exist_ok=True)
    with open(OUT, "a") as f:
        f.write(json.dumps(rec) + "\n")
    print(json.dumps({k: rec[k] for k in ("label", "wall_s", "cpu_s", "peak_rss_mb", "rc", "load_before")}))


if __name__ == "__main__":
    main()
