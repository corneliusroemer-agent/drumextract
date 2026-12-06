"""Run the v0.2 classifier (v02-original/engine.py::analyze) on every manifest item.

Usage: python run_v02.py --input {drums,mix,demucs_drums} --out DIR [--manifest PATH] [--ids a,b]
Writes DIR/<id>.json = {"BD": [...], "SD": [...], "HH": [...]} and DIR/_timing.json.
Items lacking the chosen input (null / missing field) are skipped.
"""
import argparse, json, sys, time
from pathlib import Path

ROOT = Path.home() / 'work/drumextract'
sys.path.insert(0, str(ROOT / 'v02-original'))
import engine  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', choices=['drums', 'mix', 'demucs_drums'], required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--manifest', default=str(ROOT / 'data/eval/manifest.json'))
    ap.add_argument('--ids')
    a = ap.parse_args()
    items = json.loads(Path(a.manifest).read_text())
    if a.ids:
        items = [i for i in items if i['id'] in set(a.ids.split(','))]
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    timing = {}
    for it in items:
        src = it.get(a.input)
        if not src:
            continue
        t0 = time.perf_counter()
        hits, bpm, first = engine.analyze(Path(src))
        timing[it['id']] = round(time.perf_counter() - t0, 3)
        pred = {'BD': [], 'SD': [], 'HH': []}
        for h in hits:
            pred.setdefault(h.lane, []).append(h.time)
        (out / f"{it['id']}.json").write_text(json.dumps(pred))
        print(it['id'], timing[it['id']], 's', {k: len(v) for k, v in pred.items()}, flush=True)
    (out / '_timing.json').write_text(json.dumps(timing, indent=1))


if __name__ == '__main__':
    main()
