"""Convert IDMT-SMT-Drums V2 (Zenodo 7544164) drum loops into data/eval/manifest_drumsonly.json.

Drum-only loops (no music mix): items have "mix": null, "drums": <loop wav>. Refs carry only BD/SD/HH
(the dataset contains only kick, snare, hi-hat). Labels: KD->BD, SD->SD, HH->HH.
Usage: python convert_idmt.py [--src DIR]   (DIR = extracted zip)
"""
import argparse, json, shutil
import xml.etree.ElementTree as ET
from pathlib import Path
import soundfile as sf

HOME = Path.home() / 'work/drumextract'
MAP = {'KD': 'BD', 'SD': 'SD', 'HH': 'HH'}

ap = argparse.ArgumentParser()
ap.add_argument('--src', default=str(HOME / 'data/eval-harness/idmt/x'))
a = ap.parse_args()
src, out = Path(a.src), HOME / 'data/eval'
(out / 'audio/idmt').mkdir(parents=True, exist_ok=True); (out / 'ref/idmt').mkdir(parents=True, exist_ok=True)
items = []
for x in sorted((src / 'annotation_xml').glob('*#MIX.xml')):
    name = x.name[:-len('#MIX.xml')]
    wav = src / 'audio' / f'{name}#MIX.wav'
    if not wav.exists():
        print('no audio for', name); continue
    ref = {'BD': [], 'SD': [], 'HH': []}
    for ev in ET.parse(x).getroot().iter('event'):
        ref[MAP[ev.findtext('instrument').strip()]].append(round(float(ev.findtext('onsetSec')), 6))
    for v in ref.values(): v.sort()
    iid = 'idmt_' + name
    dst = out / f'audio/idmt/{iid}.wav'
    info = sf.info(str(wav)); assert info.samplerate == 44100, (wav, info.samplerate)
    shutil.copyfile(wav, dst)
    rp = out / f'ref/idmt/{iid}.json'; rp.write_text(json.dumps(ref))
    items.append({'id': iid, 'mix': None, 'drums': str(dst), 'ref': str(rp),
                  'source': 'IDMT-SMT-Drums V2 (doi:10.5281/zenodo.7544164)', 'license': 'CC BY-NC-ND 4.0',
                  'subset': name.split('_')[0], 'duration': round(info.duration, 3)})
p = out / 'manifest_drumsonly.json'
p.with_suffix('.tmp').write_text(json.dumps(items, indent=1)); p.with_suffix('.tmp').replace(p)
print(len(items), 'IDMT items', sum(i['duration'] for i in items), 's')
