"""Speed and memory of one tracker on a 5-minute track (10 GTZAN rock clips concatenated).
Run once per method in a fresh process:  bench_long.py <method>
Prints JSON: load/model-init seconds, inference seconds (2nd call, warm), RTF, peak RSS (MB)."""
import json
import os
import resource
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
DATA = Path.home() / "work/drumextract/data/03-beat-tracking"
sys.path.insert(0, str(HERE))


def five_minutes():
    p = DATA / "long_5min.wav"
    if not p.exists():
        ys = [sf.read(DATA / f"gtzan/genres/rock/rock.{i:05d}.wav", dtype="float32")[0][: 30 * 22050]
              for i in range(10)]
        sf.write(p, np.concatenate(ys), 22050)
    return p


def main():
    m = sys.argv[1]
    import torch
    torch.set_num_threads(int(os.environ.get("OMP_NUM_THREADS", 4)))
    import trackers
    y, sr = sf.read(five_minutes(), dtype="float32")
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    t0 = time.perf_counter()
    b, d = trackers.track(m, y, sr)
    first = time.perf_counter() - t0
    t0 = time.perf_counter()
    b, d = trackers.track(m, y, sr)
    warm = time.perf_counter() - t0
    dur = len(y) / sr
    print(json.dumps({"method": m, "dur_s": dur, "first_call_s": round(first, 2), "warm_s": round(warm, 2),
                      "rtf": round(warm / dur, 4), "rss_before_mb": round(rss0),
                      "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
                      "n_beats": len(b), "n_downbeats": len(d), "threads": torch.get_num_threads()}))


if __name__ == "__main__":
    main()
