"""Two-bar previews of the demo songs, for the home page's hero player and the song picker.

    .venv/bin/python tools/build_previews.py [slug ...]

Reads  site/demos/<slug>/{drums,no_drums}.ogg, hits.json, grids.json (written by tools/build_demos.py)
Writes site/demos/<slug>/preview.json and preview-drums.ogg, preview-no_drums.ogg: two bars of the song, cut on the bar
lines of the default 1/16 grid. preview.json holds the cut ({a, b} in song seconds, the grid's bar numbers and bar1, the
grid bar shown as bar 1) and the cells and
hits inside it, with times relative to a. The audio runs 0.3 s past b; the page loops [0, b - a].

The two bars: the busiest pair (hits, then lanes used) between 25 % and 70 % of the song, the part where a groove is
most likely established, skipping the intro and outro.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from drumextract.audio import ffmpeg_exe  # noqa: E402

DEMOS = ROOT / "site/demos"
BARS, TAIL, BITRATE = 2, 0.3, "96k"


def choose(cells, hits, duration):
    bars = sorted({c["bar"] for c in cells})
    start = {b: min(c["t"] for c in cells if c["bar"] == b) for b in bars}
    best = None
    for i in range(len(bars) - BARS):
        b0, b_end = bars[i], bars[i + BARS]
        a, b = start[b0], start[b_end]
        if not (0.25 * duration <= a and b <= 0.7 * duration):
            continue
        hs = [h for h in hits if a <= h["t"] < b]
        score = (len(hs), len({h["lane"] for h in hs}))
        if best is None or score > best[0]:
            best = (score, b0, bars[i + BARS - 1], a, b)
    if best is None:   # short song: the first two complete bars
        b0 = bars[1] if len(bars) > BARS + 1 else bars[0]
        i = bars.index(b0)
        best = (None, b0, bars[i + BARS - 1], start[b0], start[bars[i + BARS]])
    return best[1:]


def build(slug: str) -> dict:
    d = DEMOS / slug
    cells = json.loads((d / "grids.json").read_text())["16"]["cells"]
    hits = json.loads((d / "hits.json").read_text())
    duration = max(c["t"] for c in cells)
    b0, b1, a, b = choose(cells, hits, duration)
    bar1 = next((c["bar"] for c in cells if c["beat"] == 0 and c["sub"] == 0), cells[0]["bar"])   # displayed as bar 1
    out = {
        "a": round(a, 4), "b": round(b, 4), "bars": [b0, b1], "bar1": bar1,
        "cells": [{"t": round(c["t"] - a, 4), "bar": c["bar"], "beat": c["beat"], "sub": c["sub"]} for c in cells if a <= c["t"] < b],
        "hits": [{"t": round(h["t"] - a, 4), "lane": h["lane"], "vel": h.get("vel", 100)} for h in hits if a <= h["t"] < b],
    }
    (d / "preview.json").write_text(json.dumps(out, separators=(",", ":")))
    for stem in ("drums", "no_drums"):
        subprocess.run([ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-ss", f"{a:.4f}", "-t", f"{b - a + TAIL:.4f}",
                        "-i", str(d / f"{stem}.ogg"), "-c:a", "libopus", "-b:a", BITRATE, str(d / f"preview-{stem}.ogg")], check=True)
    print(f"{slug}: bars {b0}-{b1}, {a:.2f}-{b:.2f} s, {len(out['hits'])} hits")
    return out


def main(argv):
    slugs = argv or [e["slug"] for e in json.loads((DEMOS / "index.json").read_text())]
    for s in slugs:
        build(s)


if __name__ == "__main__":
    main(sys.argv[1:])
