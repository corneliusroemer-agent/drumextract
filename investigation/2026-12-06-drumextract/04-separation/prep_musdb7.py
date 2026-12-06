"""Decode the MUSDB18 7 s test excerpts (Zenodo 3270814, MUSDB18-7-STEMS.zip) to wav.

Each .stem.mp4 has 5 AAC streams: 0 mix, 1 drums, 2 bass, 3 other, 4 vocals.
Output: data/separation/musdb7/<idx>/{mix,drums,bass,other,vocals}.wav + index.json
"""
import json
import re
import subprocess
import sys
from pathlib import Path

SRC = Path.home() / "work/drumextract/data/separation/musdb7_dl/test"
DST = Path.home() / "work/drumextract/data/separation/musdb7"
NAMES = ["mix", "drums", "bass", "other", "vocals"]

DST.mkdir(parents=True, exist_ok=True)
index = []
for i, f in enumerate(sorted(SRC.glob("*.stem.mp4"))):
    tid = f"t{i:02d}"
    od = DST / tid
    od.mkdir(exist_ok=True)
    for k, n in enumerate(NAMES):
        out = od / f"{n}.wav"
        if not out.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-map", f"0:{k}",
                            "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le", str(out)], check=True)
    index.append({"id": tid, "name": f.name.replace(".stem.mp4", ""), "dir": str(od)})
(DST / "index.json").write_text(json.dumps(index, indent=1))
print(len(index), "tracks ->", DST)
