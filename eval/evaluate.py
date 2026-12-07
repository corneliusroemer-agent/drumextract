"""Per-lane onset F-measure (mir_eval) for DrumExtract.

Import:  from evaluate import evaluate
         evaluate(pred, ref, window=0.05) -> {lane: {"f","p","r","n_ref","n_est"}}
CLI:     python evaluate.py --preds DIR [--manifest PATH] [--ids a,b | --prefix mdb_] [--window 0.05] [--json OUT] [--quiet]
         DIR holds <id>.json files ({"BD": [t, ...], ...}, seconds). Prints micro totals
         (TP/FP/FN summed over tracks), macro mean over BD/SD/HH (and over all five lanes
         when TT/CY are present in refs), and a per-track table.

Conventions:
- Lanes BD SD HH TT CY. A lane is scored for a track when the ref JSON has the key (even if empty).
  A predicted lane missing from the pred dict counts as zero estimates (all misses).
- Lane with n_ref == 0 and n_est == 0: f/p/r = nan (excluded from means), not 1.0.
- Matching is mir_eval.onset.f_measure (maximum bipartite matching, +-window s).
"""
import argparse, json, math, sys
from pathlib import Path
import numpy as np
import mir_eval

LANES = ('BD', 'SD', 'HH', 'TT', 'CY')
CORE = ('BD', 'SD', 'HH')
MANIFEST = Path(__file__).resolve().parent.parent / 'data/eval/manifest.json'


def _prf(tp, n_ref, n_est):
    p = tp / n_est if n_est else (math.nan if not n_ref else 0.0)
    r = tp / n_ref if n_ref else math.nan
    if n_ref == 0 and n_est == 0:
        return math.nan, math.nan, math.nan
    f = 2 * tp / (n_ref + n_est)
    return f, (p if n_est else 0.0), (r if n_ref else 0.0)


def evaluate(pred: dict, ref: dict, window: float = 0.05) -> dict:
    out = {}
    for lane in LANES:
        if lane not in ref:
            continue
        r = np.unique(np.asarray(ref[lane], float))
        e = np.unique(np.asarray(pred.get(lane, []), float))
        tp = len(mir_eval.util.match_events(r, e, window)) if len(r) and len(e) else 0
        f, p, rc = _prf(tp, len(r), len(e))
        if len(r) and len(e):  # cross-check against mir_eval's own f_measure
            assert abs(mir_eval.onset.f_measure(r, e, window=window)[0] - f) < 1e-9
        out[lane] = {'f': f, 'p': p, 'r': rc, 'n_ref': int(len(r)), 'n_est': int(len(e)), 'tp': int(tp)}
    return out


def aggregate(per_track: dict) -> dict:
    """per_track: {id: evaluate() result}. Returns micro per lane + macro means."""
    micro = {}
    for lane in LANES:
        rows = [res[lane] for res in per_track.values() if lane in res]
        if not rows:
            continue
        tp = sum(x['tp'] for x in rows); nr = sum(x['n_ref'] for x in rows); ne = sum(x['n_est'] for x in rows)
        f, p, r = _prf(tp, nr, ne)
        micro[lane] = {'f': f, 'p': p, 'r': r, 'n_ref': nr, 'n_est': ne, 'tp': tp}
    def mean(lanes):
        v = [micro[l]['f'] for l in lanes if l in micro and not math.isnan(micro[l]['f'])]
        return sum(v) / len(v) if v else math.nan
    out = {'micro': micro, 'macro_BD_SD_HH': mean(CORE)}
    if any(l in micro for l in ('TT', 'CY')):
        out['macro_all'] = mean(LANES)
    return out


def _fmt(x):
    return '  -  ' if x is None or (isinstance(x, float) and math.isnan(x)) else f'{x:.3f}'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--preds', required=True)
    ap.add_argument('--manifest', default=str(MANIFEST))
    ap.add_argument('--window', type=float, default=0.05)
    ap.add_argument('--ids', help='comma-separated subset of ids')
    ap.add_argument('--prefix', help='only ids starting with this (e.g. mdb_, enst_, idmt_)')
    ap.add_argument('--json', help='write full results JSON here')
    ap.add_argument('--quiet', action='store_true', help='skip the per-track table')
    a = ap.parse_args(argv)
    manifest = json.loads(Path(a.manifest).read_text())
    if a.ids:
        want = set(a.ids.split(','))
        manifest = [m for m in manifest if m['id'] in want]
    if a.prefix:
        manifest = [m for m in manifest if m['id'].startswith(a.prefix)]
    preds = Path(a.preds)
    per_track, missing = {}, []
    for m in manifest:
        pf = preds / f"{m['id']}.json"
        if not pf.exists():
            missing.append(m['id']); continue
        per_track[m['id']] = evaluate(json.loads(pf.read_text()), json.loads(Path(m['ref']).read_text()), a.window)
    if not per_track:
        sys.exit(f'no prediction files for manifest ids in {preds}')
    agg = aggregate(per_track)
    lanes = list(agg['micro'])
    print(f'preds: {preds}  tracks: {len(per_track)}  window: {a.window*1000:.0f} ms'
          + (f'  (missing preds: {len(missing)})' if missing else ''))
    print('\nMicro (TP/FP/FN summed over tracks)')
    print(f"{'lane':5} {'F':>6} {'P':>6} {'R':>6} {'n_ref':>6} {'n_est':>6}")
    for l in lanes:
        x = agg['micro'][l]
        print(f"{l:5} {_fmt(x['f']):>6} {_fmt(x['p']):>6} {_fmt(x['r']):>6} {x['n_ref']:6d} {x['n_est']:6d}")
    print(f"macro F (BD/SD/HH): {_fmt(agg['macro_BD_SD_HH'])}"
          + (f"   macro F (all lanes): {_fmt(agg['macro_all'])}" if 'macro_all' in agg else ''))
    if not a.quiet:
        print('\nPer track F' + ''.join(f'{l:>7}' for l in lanes) + f"{'macro3':>8}")
        for tid, res in per_track.items():
            core = [res[l]['f'] for l in CORE if l in res and not math.isnan(res[l]['f'])]
            m3 = sum(core) / len(core) if core else math.nan
            print(f'{tid:22}' + ''.join(f"{_fmt(res[l]['f']) if l in res else '  -  ':>7}" for l in lanes) + f'{_fmt(m3):>8}')
    if a.json:
        Path(a.json).write_text(json.dumps({'preds': str(preds), 'window': a.window, 'missing': missing,
                                            **agg, 'per_track': per_track}, indent=1, default=float))
    return agg


if __name__ == '__main__':
    main()
