"""SDR / max abs diff of browser stems vs Python reference stems (interleaved stereo float32 .f32).

Usage: python compare_sdr.py REF_PREFIX TEST_PREFIX [label]
"""
import json
import sys

import numpy as np


def sdr(ref, est):
    ref, est = ref.astype(np.float64), est.astype(np.float64)
    return 10 * np.log10(np.sum(ref ** 2) / max(np.sum((ref - est) ** 2), 1e-30))


def main():
    rp, tp = sys.argv[1], sys.argv[2]
    out = {"label": sys.argv[3] if len(sys.argv) > 3 else tp}
    for stem in ("drums", "no_drums"):
        r = np.fromfile(f"{rp}_{stem}.f32", np.float32)
        t = np.fromfile(f"{tp}_{stem}.f32", np.float32)
        assert r.shape == t.shape, (r.shape, t.shape)
        out[stem] = {"sdr_db": round(sdr(r, t), 1), "max_abs_diff": float(f"{np.abs(r - t).max():.3g}"),
                     "ref_peak": round(float(np.abs(r).max()), 3)}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
