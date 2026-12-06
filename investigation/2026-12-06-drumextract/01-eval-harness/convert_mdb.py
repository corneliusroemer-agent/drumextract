"""Convert MDB Drums (CarlSouthall/MDBDrums) into data/eval: audio copies + ref JSONs + manifest entries.

Usage: python convert_mdb.py [--src DIR] [--out DIR]
Lane mapping is from the 21-class *subclass* annotations (MDB paper, Southall et al. 2017).
"""
import argparse, json, shutil, subprocess
from pathlib import Path
import soundfile as sf

HOME = Path.home() / 'work/drumextract'
SUB2LANE = {
    'KD': 'BD',
    'SD': 'SD', 'SDB': 'SD', 'SDD': 'SD', 'SDF': 'SD', 'SDG': 'SD', 'SDNS': 'SD', 'SST': 'SD',
    'CHH': 'HH', 'OHH': 'HH', 'PHH': 'HH',
    'HFT': 'TT', 'HIT': 'TT', 'MHT': 'TT', 'LFT': 'TT',
    'CHC': 'CY', 'CRC': 'CY', 'RDB': 'CY', 'RDC': 'CY', 'SPC': 'CY',
    'TMB': None,  # tambourine: not a kit lane, dropped
}
LICENSE = 'CC BY-NC-SA 4.0'
SOURCE = 'MDBDrums (github.com/CarlSouthall/MDBDrums @ b29e2d6)'


def to_wav44(src: Path, dst: Path):
    info = sf.info(str(src))
    if info.samplerate == 44100 and info.format == 'WAV':
        shutil.copyfile(src, dst)
    else:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(src), '-ar', '44100', str(dst)], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=str(HOME / 'data/eval-harness/MDBDrums/MDB Drums'))
    ap.add_argument('--out', default=str(HOME / 'data/eval'))
    a = ap.parse_args()
    src, out = Path(a.src), Path(a.out)
    (out / 'audio/mdb').mkdir(parents=True, exist_ok=True)
    (out / 'ref/mdb').mkdir(parents=True, exist_ok=True)
    items = []
    for ann in sorted((src / 'annotations/subclass').glob('*_subclass.txt')):
        name = ann.name[:-len('_subclass.txt')]
        iid = 'mdb_' + name.replace('MusicDelta_', '')
        ref = {k: [] for k in ('BD', 'SD', 'HH', 'TT', 'CY')}
        for line in ann.read_text().splitlines():
            if not line.strip():
                continue
            t, lab = line.split()[:2]
            lane = SUB2LANE[lab]  # KeyError on unknown labels on purpose
            if lane:
                ref[lane].append(round(float(t), 6))
        for v in ref.values():
            v.sort()
        mix, drums = out / f'audio/mdb/{iid}_mix.wav', out / f'audio/mdb/{iid}_drums.wav'
        to_wav44(src / f'audio/full_mix/{name}_MIX.wav', mix)
        to_wav44(src / f'audio/drum_only/{name}_Drum.wav', drums)
        rp = out / f'ref/mdb/{iid}.json'
        rp.write_text(json.dumps(ref))
        items.append({'id': iid, 'mix': str(mix), 'drums': str(drums), 'ref': str(rp),
                      'source': SOURCE, 'license': LICENSE,
                      'duration': round(sf.info(str(mix)).duration, 3)})
    return items


if __name__ == '__main__':
    items = main()
    out = HOME / 'data/eval/manifest.json'
    old = json.loads(out.read_text()) if out.exists() else []
    keep = [i for i in old if not i['id'].startswith('mdb_')]
    prev = {i['id']: i for i in old}
    for it in items:
        it.update({k: v for k, v in prev.get(it['id'], {}).items() if k.startswith('demucs_')})
    tmp = out.with_suffix('.tmp')
    tmp.write_text(json.dumps(keep + items, indent=1))
    tmp.replace(out)
    print(f'{len(items)} MDB items; manifest has {len(keep) + len(items)}')
