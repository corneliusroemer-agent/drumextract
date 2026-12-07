"""Run demucs-worker.js in Chromium (Playwright) on one clip; print timing, peak RSS, write stems.

Usage:
  python run_bench.py --clip X.f32 [--model htdemucs_2s_w16.onnx] [--backend wasm] [--threads N]
                      [--coi] [--save NAME] [--port 8770] [--headed] [--channel chrome] [--webgpu]
--coi serves COOP/COEP (crossOriginIsolated -> WASM threads); without it ORT-web runs 1 thread.
Assembles a served root under data/08-browser-demucs/www (symlinks) on first use.
On a box with missing Chromium libs set DE_SYSLIBS to a dir prepended to LD_LIBRARY_PATH.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
REPO = Path(os.environ.get("DE_REPO", Path.home() / "work/drumextract"))
DATA = Path(os.environ.get("DE_DATA", REPO / "data/08-browser-demucs"))
ORT_DIST = Path(os.environ.get("DE_ORT_DIST", REPO / "data/npm/node_modules/onnxruntime-web/dist"))


def link(dst, src):
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    dst.symlink_to(src)


def setup_root():
    www = DATA / "www"
    for d in ("clips", "models"):
        (www / d).mkdir(parents=True, exist_ok=True)
    link(www / "bench.html", HERE / "bench.html")
    link(www / "demucs-worker.js", WORK / "demucs-worker.js")
    link(www / "demucs-dsp.js", WORK / "demucs-dsp.js")
    link(www / "ort", ORT_DIST)
    return www


def descendants(pid):
    kids = {}
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
                kids.setdefault(ppid, []).append(int(p.name))
            except Exception:
                pass
    out, stack = [], [pid]
    while stack:
        q = stack.pop()
        for c in kids.get(q, []):
            out.append(c)
            stack.append(c)
    return out


def rss_mb(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except Exception:
        pass
    return 0.0


def is_chrome(pid):
    try:
        return "chrom" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="ignore").lower()
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clip", required=True)
    ap.add_argument("--model", default=str(DATA / "htdemucs_2s_w16.onnx"))
    ap.add_argument("--backend", default="wasm")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--coi", action="store_true")
    ap.add_argument("--save", default="")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--channel", default=None, help="e.g. chrome to use installed Google Chrome")
    ap.add_argument("--webgpu", action="store_true", help="pass WebGPU-enabling flags")
    ap.add_argument("--timeout", type=float, default=3600)
    a = ap.parse_args()

    www = setup_root()
    clip, model = Path(a.clip).resolve(), Path(a.model).resolve()
    link(www / "clips" / clip.name, clip)
    link(www / "models" / model.name, model)
    srv = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(www), str(a.port)] + (["--coi"] if a.coi else []))
    time.sleep(0.8)
    from playwright.sync_api import sync_playwright
    env = dict(os.environ)
    if os.environ.get("DE_SYSLIBS"):
        env["LD_LIBRARY_PATH"] = os.environ["DE_SYSLIBS"] + ":" + env.get("LD_LIBRARY_PATH", "")
    args = ["--enable-unsafe-webgpu", "--enable-features=Vulkan,WebGPU"] if a.webgpu else []
    peak = {"sum": 0.0, "max": 0.0}
    stop = threading.Event()

    def sampler():
        me = os.getpid()
        while not stop.is_set():
            pids = [p for p in descendants(me) if is_chrome(p)]
            rs = [rss_mb(p) for p in pids]
            if rs:
                peak["sum"] = max(peak["sum"], sum(rs))
                peak["max"] = max(peak["max"], max(rs))
            time.sleep(0.25)

    try:
        with sync_playwright() as p:
            br = p.chromium.launch(headless=not a.headed, channel=a.channel, args=args, env=env)
            pg = br.new_page()
            pg.on("console", lambda m: print("  [console]", m.text[:300]) if "progress" not in m.text else None)
            th = threading.Thread(target=sampler, daemon=True)
            th.start()
            url = (f"http://127.0.0.1:{a.port}/bench.html?clip=clips/{clip.name}&model=models/{model.name}"
                   f"&backend={a.backend}&threads={a.threads}&save={a.save}")
            t0 = time.time()
            pg.goto(url)
            pg.wait_for_function("window.__result !== null", timeout=a.timeout * 1000, polling=500)
            res = pg.evaluate("window.__result")
            wall = time.time() - t0
            br.close()
    finally:
        stop.set()
        srv.terminate()
    if "error" in res:
        print(json.dumps(res))
        sys.exit(1)
    sep_s = (res["ms"] - res["msModel"]) / 1000
    res.update(wall_s=round(wall, 1), model_load_s=round(res["msModel"] / 1000, 2), separate_s=round(sep_s, 1),
               s_per_audio_min=round(sep_s / res["seconds"] * 60, 1),
               peak_rss_chrome_sum_mb=round(peak["sum"]), peak_rss_chrome_max_proc_mb=round(peak["max"]),
               clip=clip.name, model=model.name, coi_served=a.coi)
    print("RESULT " + json.dumps(res))


if __name__ == "__main__":
    main()
