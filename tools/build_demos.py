"""Precompute the static site's demo tracks with the Python pipeline.

    .venv/bin/python tools/build_demos.py [slug ...]

Inputs:  data/demos/src/<slug>.<ext> + <slug>.meta.json (title, artist, license, url, page; optional, for the song picker:
         tags, short labels like ["Funk", "16th notes"], and blurb, one line about the groove)
Work:    data/demos/build/<slug>/ (a job dir: Demucs, ADTOF, beat_this, like the app)
Output:  site/demos/<slug>/{drums,no_drums,original}.ogg (Opus), hits.json, analysis.json, grids.json,
         preview.json + preview-{drums,no_drums}.ogg (two bars, tools/build_previews.py)
         site/demos/index.json (list with attribution)
Only redistributable (CC BY / CC0) tracks belong in data/demos/src.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from drumextract import export, pipeline  # noqa: E402
from drumextract.audio import ffmpeg_exe  # noqa: E402
from drumextract.jobs import Job  # noqa: E402
sys.path.insert(0, str(ROOT / "tools"))
import build_previews  # noqa: E402

SRC, BUILD, OUT = ROOT / "data/demos/src", ROOT / "data/demos/build", ROOT / "site/demos"
BITRATE = "96k"
ORDER = ["delay-rock", "c-funk", "surf-shimmy", "acid-jazz", "everyone"]


def build(slug: str, prev: dict) -> dict:
    meta = json.loads((SRC / f"{slug}.meta.json").read_text())
    audio = next(p for p in SRC.glob(f"{slug}.*") if not p.name.endswith(".json"))
    jd = BUILD / slug
    job = Job(jd)
    if not (jd / "job.json").exists() or job.meta().get("status") != "done":
        jd.mkdir(parents=True, exist_ok=True)
        up = jd / f"upload{audio.suffix}"
        if not up.exists():
            up.write_bytes(audio.read_bytes())
        (jd / "job.json").write_text(json.dumps({"id": slug, "name": audio.name, "upload": up.name, "status": "running",
                                                 "created": time.time(), "timings": {}}))
        t0 = time.time()
        pipeline.run(job, lambda stage, frac: print(f"\r{slug}: {stage} {frac:.0%}   ", end="", flush=True))
        job.update(status="done", elapsed=round(time.time() - t0, 1))
        print()
    od = OUT / slug
    od.mkdir(parents=True, exist_ok=True)
    for name in ("drums", "no_drums", "original"):
        dst = od / f"{name}.ogg"
        if not dst.exists():
            subprocess.run([ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", str(jd / f"{name}.wav"),
                            "-c:a", "libopus", "-b:a", BITRATE, str(dst)], check=True)
    analysis = job.read("analysis.json")
    hits = job.read("hits_auto.json")
    (od / "hits.json").write_text(json.dumps(hits, separators=(",", ":")))
    (od / "analysis.json").write_text(json.dumps(analysis, separators=(",", ":")))
    # default grid cells per resolution, until the JS grid port can compute overrides in the browser
    grids = {str(r): export.grid_from(analysis, {"resolution": r}) for r in export.RESOLUTIONS}
    (od / "grids.json").write_text(json.dumps(grids, separators=(",", ":")))
    m = job.meta()
    entry = {**{k: meta[k] for k in ("slug", "title", "artist", "license", "license_url", "page")},
             "name": meta["title"].rsplit(".", 1)[0].replace(" (ISRC", " ·(ISRC").split(" ·(")[0],
             "duration": round(m["duration"], 2), "transcriber": m.get("transcriber"), "beats": analysis["beat_tracker"],
             "bpm": analysis["bpm"], "hits": len(hits),
             "bytes": sum(p.stat().st_size for p in od.iterdir())}
    # picker text: from the meta file, else kept from the current index.json
    for k in ("tags", "blurb"):
        if k in meta:
            entry[k] = meta[k]
        elif k in prev:
            entry[k] = prev[k]
    build_previews.build(slug)
    print(slug, entry["duration"], "s,", entry["hits"], "hits,", entry["bpm"], "BPM,", round(entry["bytes"] / 1e6, 1), "MB")
    return entry


def main(argv):
    slugs = argv or [s for s in ORDER if (SRC / f"{s}.meta.json").exists()]
    index_p = OUT / "index.json"
    index = {e["slug"]: e for e in json.loads(index_p.read_text())} if index_p.exists() else {}
    for s in slugs:
        index[s] = build(s, index.get(s, {}))
    OUT.mkdir(parents=True, exist_ok=True)
    entries = [index[s] for s in ORDER if s in index]
    index_p.write_text(json.dumps(entries, indent=1))
    lines = ["# Demo music: licences and attribution", "",
             "These tracks are redistributed under their Creative Commons licences. The files here are derived works "
             "(Demucs drum / rest-of-song stems, Opus re-encodes, automatic transcriptions) made by DrumExtract; the "
             "original works are unchanged in `original.ogg` apart from re-encoding.", "",
             "| Track | Artist | Licence | Source |", "|---|---|---|---|"]
    for e in entries:
        lines.append(f"| {e['name']} | {e['artist']} | [{e['license']}]({e['license_url']}) | [Wikimedia Commons]({e['page']}) |")
    lines += ["", "Kevin MacLeod tracks: \"<title>\" Kevin MacLeod (incompetech.com), licensed under Creative Commons: "
              "By Attribution 3.0, http://creativecommons.org/licenses/by/3.0/", ""]
    (OUT / "LICENSES.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])
