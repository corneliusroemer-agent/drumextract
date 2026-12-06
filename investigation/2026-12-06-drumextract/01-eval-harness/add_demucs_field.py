"""Set "demucs_drums" (and "demucs_no_drums") on manifest items whose stems exist in
data/eval/stems/htdemucs/<id>/{drums,no_drums}.wav. Idempotent; safe to rerun after adding stems."""
import json
from pathlib import Path
E = Path.home() / 'work/drumextract/data/eval'
p = E / 'manifest.json'
m = json.loads(p.read_text())
n = 0
for it in m:
    d = E / 'stems/htdemucs' / it['id']
    if (d / 'drums.wav').exists():
        it['demucs_drums'] = str(d / 'drums.wav')
        if (d / 'no_drums.wav').exists():
            it['demucs_no_drums'] = str(d / 'no_drums.wav')
        n += 1
p.with_suffix('.tmp').write_text(json.dumps(m, indent=1)); p.with_suffix('.tmp').replace(p)
print(n, 'items with demucs_drums:', [i['id'] for i in m if 'demucs_drums' in i])
