"""Run the browser benchmarks in headless Chromium.

  bench_run.py decode          decode time + memory for the 5-min WAV, codec size/decode/offset
  bench_run.py drift <which>   which in: media1 media075 buffer075 (3 min each); writes results/drift_<which>.json
Serves bench/ with rangeserver.py on 127.0.0.1:8772 and stops it afterwards.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
RES.mkdir(exist_ok=True)
PORT = 8772
MARK = "--bench05-marker"
LIBS = str(Path.home() / "work/drumextract/data/player/syslibs/usr/lib/x86_64-linux-gnu")  # see report: no apt
ENV = {**os.environ, "LD_LIBRARY_PATH": LIBS}
ARGS = ["--autoplay-policy=no-user-gesture-required", "--js-flags=--expose-gc", MARK]


def tree_rss_mb():
    """RSS sum of the browser process carrying MARK and all descendants."""
    procs = {}
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            stat = (p / "stat").read_text()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            cmd = (p / "cmdline").read_bytes()
            rss = 0
            for line in (p / "status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1])
            procs[int(p.name)] = (ppid, cmd, rss)
        except (OSError, IndexError, ValueError):
            continue
    roots = [pid for pid, (_, cmd, _) in procs.items() if MARK.encode() in cmd]
    seen, stack = set(), list(roots)
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        stack += [c for c, (pp, _, _) in procs.items() if pp == pid]
    return sum(procs[p][2] for p in seen) / 1024


def with_page(fn):
    srv = subprocess.Popen([sys.executable, str(HERE / "rangeserver.py"), str(HERE / "bench"), str(PORT)])
    time.sleep(0.5)
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(args=ARGS, env=ENV)
            page = b.new_page()
            page.goto(f"http://127.0.0.1:{PORT}/bench.html")
            out = fn(page)
            b.close()
            return out
    finally:
        srv.terminate()
        srv.wait()


def decode(page):
    out = {"init": page.evaluate("bench.init()")}
    ev = page.evaluate
    time.sleep(1)
    m0 = tree_rss_mb()
    f = ev("bench.fetchOnly('media/song_300s.wav')")
    time.sleep(1)
    m1 = tree_rss_mb()
    ev("bench.dropHeld()")
    time.sleep(1)
    m1b = tree_rss_mb()
    d = ev("bench.decode('media/song_300s.wav', true)")
    ev("window.gc && (gc(), gc())")
    time.sleep(1)
    m2 = tree_rss_mb()
    ev("bench.dropHeld()")
    time.sleep(1)
    m3 = tree_rss_mb()
    out["memory_MB"] = {"baseline": m0, "after_fetch_53MB_held": m1, "after_drop": m1b,
                        "after_decode_buffer_held": m2, "after_buffer_dropped": m3,
                        "decode_delta": m2 - m1b, "pcm_expected": d["pcmMB"]}
    out["fetch_wav"] = f
    runs = {}
    for ext in ["wav", "flac", "opus", "mp3"]:
        rs = [ev(f"bench.decode('media/song_300s.{ext}', false)") for _ in range(5)]
        runs[ext] = {"bytes": rs[0]["bytes"], "decodeMs": [round(r["decodeMs"]) for r in rs],
                     "duration": rs[0]["duration"], "sampleRate": rs[0]["sampleRate"],
                     "marker_offset_ms": round((rs[0]["markerSec"] - 1.0) * 1000, 3)}
    out["codecs"] = runs
    out["peaks"] = ev("bench.peaksMs('media/song_300s.wav')")
    # same at a 44.1 kHz context (no resampling on decode)
    out["init44"] = ev("bench.init(44100)")
    out["wav_at_44100"] = [round(ev("bench.decode('media/song_300s.wav', false)")["decodeMs"]) for _ in range(5)]
    out["init48"] = ev("bench.init(48000)")  # typical hardware rate: decode resamples 44.1k -> 48k
    d48 = [ev("bench.decode('media/song_300s.wav', false)") for _ in range(5)]
    out["wav_at_48000"] = [round(x["decodeMs"]) for x in d48]
    out["wav_at_48000_pcmMB"] = d48[0]["pcmMB"]
    return out


def analyse_clicks(r, n=3):
    sr = r["sampleRate"]
    ch = [np.array([f for c, f in r["clicks"] if c == k], float) for k in range(n)]
    # pairwise offset: for each click in ch0, nearest click in ch k
    pair = {}
    for k in range(1, n):
        if len(ch[k]) == 0 or len(ch[0]) == 0:
            continue
        idx = np.clip(np.searchsorted(ch[k], ch[0]), 1, len(ch[k]) - 1)
        near = np.where(np.abs(ch[k][idx] - ch[0]) < np.abs(ch[k][idx - 1] - ch[0]), ch[k][idx], ch[k][idx - 1])
        d = (near - ch[0]) / sr * 1000
        d = d[np.abs(d) < 250]
        pair[f"ch{k}-ch0_ms"] = {"first10": np.round(d[:10], 3).tolist(), "last10": np.round(d[-10:], 3).tolist(),
                                 "min": float(d.min()), "max": float(d.max()), "n": int(len(d))}
    # element clock vs ctx clock: residual of ch0 clicks against ideal spacing 0.5/rate s
    x = ch[0]
    if r.get("seekLog"):  # clock residual only over the continuous-play phase
        x = x[x < r["seekLog"][0]["ctxSeek"] * sr]
    resid = None
    if len(x) > 3:
        period = 0.5 / r["rate"] * sr
        k = np.round((x - x[0]) / period)
        res = (x - x[0] - k * period) / sr * 1000
        slope = np.polyfit((x - x[0]) / sr, res, 1)[0]
        resid = {"first_ms": float(res[0]), "last_ms": float(res[-1]), "min_ms": float(res.min()),
                 "max_ms": float(res.max()), "slope_ms_per_min": float(slope * 60), "n": int(len(res)),
                 "span_s": float((x[-1] - x[0]) / sr)}
    return {"pairwise": pair, "ch0_vs_ctx": resid, "nclicks": [int(len(c)) for c in ch]}


SECS = int(sys.argv[3]) if len(sys.argv) > 3 else 180
SEEKS = 5 if SECS >= 60 else 1


def drift(page, which):
    page.evaluate("bench.init()")
    url = "media/clicks_200s.wav"
    if which == "media1":
        r = page.evaluate(f"bench.driftMedia({{url:'{url}', rate:1, seconds:{SECS}, seeks:{SEEKS}}})")
    elif which == "media1_throttled":  # slow link: 4 Mbit/s, 20 ms RTT < 3 x 1.41 Mbit/s WAV streams
        cdp = page.context.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 20,
                 "downloadThroughput": 500_000, "uploadThroughput": 500_000})
        r = page.evaluate(f"bench.driftMedia({{url:'{url}', rate:1, seconds:{SECS}, seekTo:[150, 20, 170, 40]}})")
    elif which == "media075":
        r = page.evaluate(f"bench.driftMedia({{url:'{url}', rate:0.75, seconds:{SECS}, seeks:{SEEKS}}})")
    else:
        r = page.evaluate(f"bench.driftBuffer({{url:'{url}', rate:0.75, seconds:{SECS}}})")
    a = analyse_clicks(r)
    if "samples" in r:
        s = r["samples"]
        el = np.array([x["el"] for x in s])
        c = np.array([x["ctx"] for x in s])
        a["currentTime_spread_ms"] = {"max": float((el.max(1) - el.min(1)).max() * 1000),
                                      "median": float(np.median(el.max(1) - el.min(1)) * 1000)}
        # element currentTime vs ctx-predicted position (slope of el0 against ctx), ms over the run
        pred = (c - c[0]) * r["rate"] + el[0, 0]
        a["el0_minus_ctxpred_ms"] = {"first": float((el[0, 0] - pred[0]) * 1000), "last": float((el[-1, 0] - pred[-1]) * 1000),
                                     "min": float((el[:, 0] - pred).min() * 1000), "max": float((el[:, 0] - pred).max() * 1000)}
        # pairwise offsets after each seek (clicks within the 8 s after seek)
        sr = r["sampleRate"]
        ch = [np.array([f for cc, f in r["clicks"] if cc == k], float) / sr for k in range(3)]
        after = []
        for sk in r["seekLog"]:
            w0, w1 = sk["ctxSeeked"], sk["ctxSeeked"] + 7.5
            c0 = ch[0][(ch[0] > w0) & (ch[0] < w1)]
            offs = []
            for k in (1, 2):
                ck = ch[k][(ch[k] > w0 - 0.3) & (ch[k] < w1 + 0.3)]
                if len(c0) and len(ck):
                    offs.append(float(np.median([ck[np.argmin(np.abs(ck - t))] - t for t in c0]) * 1000))
            after.append({"seek_to": sk["pos"], "seek_latency_ms": (sk["ctxSeeked"] - sk["ctxSeek"]) * 1000, "offsets_ms": offs})
        a["after_seek"] = after
    r["analysis"] = a
    return r


if __name__ == "__main__":
    mode = sys.argv[1]
    load = os.getloadavg()
    if mode == "decode":
        out = with_page(decode)
        out["loadavg"] = load
        (RES / "decode.json").write_text(json.dumps(out, indent=1))
        print(json.dumps(out, indent=1))
    else:
        which = sys.argv[2]
        out = with_page(lambda p: drift(p, which))
        out["loadavg_start"] = load
        out["loadavg_end"] = os.getloadavg()
        (RES / f"drift_{which}{'' if SECS == 180 else '_' + str(SECS)}.json").write_text(json.dumps(out))
        print(json.dumps(out["analysis"], indent=1))
