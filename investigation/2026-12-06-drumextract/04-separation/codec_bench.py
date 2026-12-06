"""Stem transcoding for streaming: ffmpeg encode time + size, and Chromium decodeAudioData time.

    codec_bench.py <stem.wav> <workdir>

Encodes the stem to each format, serves the dir on 127.0.0.1, and in headless Chromium
(playwright) times fetch() + decodeAudioData() 3x per file, at a 48 kHz AudioContext.
Writes results/codec_bench.json.
"""
import functools
import os
import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

FORMATS = {
    "wav16": ["-c:a", "pcm_s16le"],
    "flac": ["-c:a", "flac"],
    "opus96": ["-c:a", "libopus", "-b:a", "96k"],
    "opus128": ["-c:a", "libopus", "-b:a", "128k"],
    "aac160": ["-c:a", "aac", "-b:a", "160k"],
    "mp3_192": ["-c:a", "libmp3lame", "-b:a", "192k"],
    "mp3_v2": ["-c:a", "libmp3lame", "-q:a", "2"],
}
# no apt: topic 05 unpacked libnspr4/libnss3 etc. here
LIBS = str(Path.home() / "work/drumextract/data/player/syslibs/usr/lib/x86_64-linux-gnu")
EXT = {"wav16": "wav", "flac": "flac", "opus96": "webm", "opus128": "webm", "aac160": "m4a",
       "mp3_192": "mp3", "mp3_v2": "mp3"}

JS = """async (url) => {
  const ctx = new (window.OfflineAudioContext)(2, 48000, 48000);
  const res = [];
  for (let i = 0; i < 3; i++) {
    const t0 = performance.now();
    const buf = await (await fetch(url, {cache: 'no-store'})).arrayBuffer();
    const t1 = performance.now();
    try {
      const ab = await ctx.decodeAudioData(buf);
      const t2 = performance.now();
      res.push({fetch_ms: t1 - t0, decode_ms: t2 - t1, dur: ab.duration, sr: ab.sampleRate});
    } catch (e) { res.push({error: String(e)}); break; }
  }
  return res;
}"""


def main():
    src, wd = Path(sys.argv[1]), Path(sys.argv[2])
    wd.mkdir(parents=True, exist_ok=True)
    enc = {}
    for name, args in FORMATS.items():
        out = wd / f"stem_{name}.{EXT[name]}"
        t0 = time.perf_counter()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *args, str(out)], check=True)
        enc[name] = {"file": out.name, "encode_s": round(time.perf_counter() - t0, 2),
                     "size_mb": round(out.stat().st_size / 1e6, 2)}
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(wd))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    with sync_playwright() as p:
        b = p.chromium.launch(env={**os.environ, "LD_LIBRARY_PATH": LIBS})
        page = b.new_page()
        page.goto(base)
        for name, e in enc.items():
            r = page.evaluate(JS, base + e["file"])
            e["browser"] = r
            ok = [x for x in r if "decode_ms" in x]
            e["decode_ms_median"] = sorted(x["decode_ms"] for x in ok)[len(ok) // 2] if ok else None
            print(name, e["size_mb"], "MB enc", e["encode_s"], "s decode", e["decode_ms_median"], "ms",
                  r[0].get("error", ""), flush=True)
        b.close()
    srv.shutdown()
    (Path(__file__).resolve().parent / "results/codec_bench.json").write_text(json.dumps(enc, indent=1))


if __name__ == "__main__":
    main()
