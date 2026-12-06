"""Convert ENST-Drums public (Zenodo 21506051) minus-one sequences into data/eval/manifest.json items.

For each of the 64 minus-one sequences (3 drummers): drums = wet_mix (stereo, 44.1 kHz),
mix = wet_mix + accompaniment summed at 0 dB each (then scaled to -1 dBFS peak only if it would clip).
Lane mapping from ENST annotation labels (Gillet & Richard 2006):
  BD: bd | SD: sd, sd-, rs, cs | HH: chh, ohh | TT: lt, mt, lmt, lft, mtr, ltr
  CY: rc*, cr*, ch*, spl*, c1, c4 | dropped: cb (cowbell), sweep, sticks
"""
import json, re
from pathlib import Path
import numpy as np
import soundfile as sf

HOME = Path.home() / 'work/drumextract'
SRC = HOME / 'data/eval-harness/enst/enst_drums_public'
OUT = HOME / 'data/eval'


def lane(lab):
    if lab == 'bd': return 'BD'
    if lab in ('sd', 'sd-', 'rs', 'cs'): return 'SD'
    if lab in ('chh', 'ohh'): return 'HH'
    if lab in ('lt', 'mt', 'lmt', 'lft', 'mtr', 'ltr'): return 'TT'
    if re.fullmatch(r'(rc|cr|ch|spl|c)\d*', lab): return 'CY'
    if lab in ('cb', 'sweep', 'sticks'): return None
    raise KeyError(lab)


(OUT / 'audio/enst').mkdir(parents=True, exist_ok=True); (OUT / 'ref/enst').mkdir(parents=True, exist_ok=True)
items = []
for d in (1, 2, 3):
    root = SRC / f'drummer_{d}'
    for acc in sorted((root / 'audio/accompaniment').glob('*minus-one*.wav')):
        name = acc.stem
        wet, ann = root / 'audio/wet_mix' / acc.name, root / 'annotation' / f'{name}.txt'
        dr, sr1 = sf.read(str(wet), always_2d=True); ac, sr2 = sf.read(str(acc), always_2d=True)
        assert sr1 == sr2 == 44100
        n = min(len(dr), len(ac)); assert abs(len(dr) - len(ac)) < 44100, (name, len(dr), len(ac))
        mix = dr[:n] + ac[:n]
        peak = np.abs(mix).max()
        if peak > 0.999: mix *= 0.891 / peak
        num, rest = name.split('_', 1)
        iid = f'enst_d{d}_{num}_' + rest.replace('MIDI-minus-one', 'midi').replace('minus-one_', '').replace("'", '')
        mp, dp = OUT / f'audio/enst/{iid}_mix.wav', OUT / f'audio/enst/{iid}_drums.wav'
        sf.write(str(mp), mix, 44100, subtype='PCM_16'); sf.write(str(dp), dr[:n], 44100, subtype='PCM_16')
        ref = {k: [] for k in ('BD', 'SD', 'HH', 'TT', 'CY')}
        for line in ann.read_text().splitlines():
            if line.strip():
                t, lab = line.split()[:2]
                ln = lane(lab)
                if ln: ref[ln].append(round(float(t), 6))
        for v in ref.values(): v.sort()
        rp = OUT / f'ref/enst/{iid}.json'; rp.write_text(json.dumps(ref))
        items.append({'id': iid, 'mix': str(mp), 'drums': str(dp), 'ref': str(rp),
                      'source': 'ENST-Drums public, minus-one + accompaniment (doi:10.5281/zenodo.21506051)',
                      'license': 'CC BY-NC-ND 4.0 (research use only)', 'duration': round(n / 44100, 3),
                      'mix_note': 'wet_mix + accompaniment at 0 dB' + (f', scaled {0.891/peak:.3f}' if peak > 0.999 else '')})

p = OUT / 'manifest.json'
old = json.loads(p.read_text()) if p.exists() else []
keep = [i for i in old if not i['id'].startswith('enst_')]
prev = {i['id']: i for i in old}
for it in items:
    it.update({k: v for k, v in prev.get(it['id'], {}).items() if k.startswith('demucs_')})
p.with_suffix('.tmp').write_text(json.dumps(keep + items, indent=1)); p.with_suffix('.tmp').replace(p)
print(len(items), 'ENST items', round(sum(i['duration'] for i in items)), 's; manifest has', len(keep) + len(items))
