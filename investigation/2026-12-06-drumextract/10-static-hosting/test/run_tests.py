"""Hosting tests in headless Chromium against python -m http.server (no special headers).

usage: flock ~/work/drumextract/.heavy.lock ~/work/drumextract/.venv/bin/python run_tests.py [--no-hf]
Builds the test site in ~/work/drumextract/data/static-hosting/www, serves it on 127.0.0.1:8780,
writes results.json next to this script and exits non-zero if a check fails.
"""
import json, os, pathlib, re, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
ROOT = pathlib.Path.home() / "work/drumextract/data/static-hosting/www"
LIBS = str(pathlib.Path.home() / "work/drumextract/data/player/syslibs/usr/lib/x86_64-linux-gnu")
PORT = 8780
BASE = f"http://127.0.0.1:{PORT}/drumextract/"
HF_REPO = "Xenova/all-MiniLM-L6-v2"  # public, Apache-2.0; 650 B config.json + 23 MB onnx
HF_REV = "751bff37182d3f1213fa05d7196b954e230abad9"
HF_FILES = {
    "config.json": {"size": 650, "sha256": "7135149f7cffa1a573466c6e4d8423ed73b62fd2332c575bf738a0d033f70df7"},
    "onnx/model_quantized.onnx": {"size": 22972370, "sha256": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1"},
}

results, failures = {}, []


def check(name, cond, detail=None):
    results.setdefault("checks", []).append({"check": name, "ok": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + ("" if detail is None else f"  {json.dumps(detail)[:300]}"))
    if not cond:
        failures.append(name)


def gets(log, path):
    return len(re.findall(r'"GET ' + re.escape(path) + r'[ ?]', log.read_text()))


def open_isolated(ctx, query=""):
    page = ctx.new_page()
    msgs = []
    page.on("console", lambda m: msgs.append(m.text))
    t0 = time.time()
    page.goto(BASE + "index.html" + query)
    try:
        page.wait_for_function("self.crossOriginIsolated === true && window.hostingReady === true", timeout=15000)
    except Exception:
        page.wait_for_function("window.hostingReady === true", timeout=15000)
        page.wait_for_timeout(1500)  # give a pending reload the chance to happen
        page.wait_for_function("window.hostingReady === true", timeout=15000)
    return page, round(time.time() - t0, 2), msgs


def main():
    hf = "--no-hf" not in sys.argv
    subprocess.run([sys.executable, str(HERE / "make_testsite.py"), str(ROOT)], check=True)
    site = ROOT / "drumextract"
    m = json.loads((site / "models/manifest.json").read_text())
    bad = json.loads(json.dumps(m)); bad["files"]["big.bin"]["sha256"] = "0" * 64
    (site / "models/manifest-bad.json").write_text(json.dumps(bad))
    (site / "models-hf").mkdir(exist_ok=True)
    (site / "models-hf/manifest.json").write_text(json.dumps({"version": 1, "files": HF_FILES}))
    log = pathlib.Path.home() / "work/drumextract/data/static-hosting/server.log"
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1", "--directory", str(ROOT)],
                           stderr=open(log, "w"), stdout=subprocess.DEVNULL)
    time.sleep(1)
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(env={**os.environ, "LD_LIBRARY_PATH": LIBS})
            results["chromium"] = b.version

            # A: default (COEP credentialless) via the service worker
            ctx = b.new_context()
            page, secs, msgs = open_isolated(ctx)
            info = page.evaluate("hostingTest.page()")
            results["A_page"] = {**info, "secondsToIsolated": secs, "iso": page.evaluate("hostingTest.iso")}
            check("A crossOriginIsolated after SW reload", info["crossOriginIsolated"] is True and info["controlled"], results["A_page"])
            check("A SharedArrayBuffer available", info["sab"] == "function")
            check("A isolation().threads > 1", results["A_page"]["iso"]["threads"] > 1, results["A_page"]["iso"])
            r_auto = page.evaluate("hostingTest.runWorker({build:'wasm'})")
            r_one = page.evaluate("hostingTest.runWorker({build:'wasm', threads:1})")
            r_gpu = page.evaluate("hostingTest.runWorker({build:'webgpu'})")
            r_exp = page.evaluate("hostingTest.runWorker({build:'wasm', explicitPaths:true})")
            results["A_ort"] = {"wasm_auto": r_auto, "wasm_1thread": r_one, "asyncify_auto": r_gpu, "wasm_explicitPaths": r_exp}
            check("A ORT wasm numThreads>1 in worker", r_auto["numThreads"] > 1 and r_auto["workerIsolated"], r_auto)
            check("A threads faster than 1 thread (>1.3x)", r_one["msPerRun"] / r_auto["msPerRun"] > 1.3,
                  {"1thread_ms": r_one["msPerRun"], "auto_ms": r_auto["msPerRun"]})
            check("A same output 1 vs N threads (sum of Y)", r_one["y0"] != 0 and abs(r_one["y0"] - r_auto["y0"]) <= 1e-4 * abs(r_one["y0"]), [r_one["y0"], r_auto["y0"]])
            check("A asyncify (webgpu) build runs WASM EP threaded", r_gpu["numThreads"] > 1, r_gpu)
            check("A explicit wasmPaths works", "y0" in r_exp)
            pthread_hits = gets(log, "/drumextract/vendor/ort/ort-wasm-simd-threaded.mjs")
            check("A ORT glue/wasm fetched from relative vendor/ort/", pthread_hits >= 1 and gets(log, "/drumextract/vendor/ort/ort-wasm-simd-threaded.wasm") >= 1, pthread_hits)

            # E: cache: first download from network, second from cache, no new GET; works offline
            page.evaluate("hostingTest.mc.clearAll()")
            n0 = gets(log, "/drumextract/models/big.bin")
            d1 = page.evaluate("hostingTest.download('./models/manifest.json', 'big.bin')")
            n1 = gets(log, "/drumextract/models/big.bin")
            page.reload(); page.wait_for_function("self.crossOriginIsolated === true && window.hostingReady === true")
            d2 = page.evaluate("hostingTest.download('./models/manifest.json', 'big.bin')")
            n2 = gets(log, "/drumextract/models/big.bin")
            page.evaluate("hostingTest.mc.loadManifest('./models/manifest.json').then(m => { window._m = m; })")
            ctx.set_offline(True)
            d3 = page.evaluate("""(async () => { const info = {};
              const b = await hostingTest.mc.getModel(window._m, 'big.bin', {info}); return {bytes: b.byteLength, info}; })()
              .catch(e => ({error: String(e)}))""")
            ctx.set_offline(False)
            check("E offline (network off, manifest in memory): model from cache", d3.get("bytes") == 24_000_000, d3)
            results["E_cache"] = {"first": d1, "second": d2, "bigbin_GETs": [n0, n1, n2]}
            check("E first load: network, stored, size shown before", d1["info"]["source"] == "network" and d1["info"]["stored"] and d1["before"]["bytesToDownload"] == 24_000_000, d1["before"])
            check("E progress events with manifest total", d1["ticks"] >= 2 and d1["lastTick"] == [24_000_000, 24_000_000], d1["ticks"])
            check("E second load from cache, zero GETs of big.bin", d2["info"]["source"] == "cache" and n2 == n1 and n1 == n0 + 1, [n0, n1, n2])
            check("E second load status says cached", d2["before"]["bytesToDownload"] == 0)
            # offline: the manifest fetch itself fails offline; the page is expected to keep the manifest (or this shows it)

            # F: integrity failure
            f = page.evaluate("hostingTest.download('./models/manifest-bad.json', 'big.bin').then(() => 'no error', e => String(e))")
            check("F sha256 mismatch rejected", "sha256 mismatch" in f, f)
            # G: eviction
            g = page.evaluate("""(async () => {
              await caches.open('drumextract-models-v0');
              const c = await caches.open('drumextract-models-v1');
              await c.put('http://127.0.0.1:8780/drumextract/models/big.bin?sha256=' + '1'.repeat(64), new Response('old'));
              const m = await hostingTest.mc.loadManifest('./models/manifest.json');
              const r = await hostingTest.mc.evictStale(m);
              r.remaining = (await c.keys()).map(k => k.url.replace(/.*models\\//, ''));
              r.cacheNames = await caches.keys();
              return r; })()""")
            results["G_evict"] = g
            check("G stale entry and old cache name evicted", g["deletedEntries"] == 1 and g["deletedCaches"] == ["drumextract-models-v0"], g)
            st = page.evaluate("hostingTest.mc.storageInfo()")
            results["storage"] = st
            ctx.close()

            # H: quota short (estimate stubbed, Cache.put throws QuotaExceededError)
            ctx = b.new_context()
            ctx.add_init_script("""
              if (self.navigator && navigator.storage) navigator.storage.estimate = async () => ({usage: 5e6, quota: 6e6});
              if (self.Cache) Cache.prototype.put = async function () { throw new DOMException('full', 'QuotaExceededError'); };""")
            page, _, _ = open_isolated(ctx)
            h = page.evaluate("hostingTest.download('./models/manifest.json', 'big.bin')")
            results["H_quota"] = {"before": h["before"], "info": h["info"], "bytes": h["bytes"]}
            check("H quota short: fitsInQuota false shown, model still returned, not stored",
                  h["before"]["fitsInQuota"] is False and h["bytes"] == 24_000_000 and h["info"]["stored"] is False and h["info"]["storeError"] == "QuotaExceededError", results["H_quota"])
            ctx.close()

            # B: COEP require-corp
            ctx = b.new_context()
            page, secs, _ = open_isolated(ctx, "?coep=corp")
            info = page.evaluate("hostingTest.page()")
            r = page.evaluate("hostingTest.runWorker({build:'wasm'})")
            results["B_corp"] = {"page": info, "ort": r}
            check("B require-corp: isolated, ORT threaded", info["crossOriginIsolated"] and r["numThreads"] > 1, r)
            if hf:
                d = page.evaluate(f"hostingTest.download('./models-hf/manifest.json', 'onnx/model_quantized.onnx', 'https://huggingface.co/{HF_REPO}/resolve/{HF_REV}/')")
                results["B_hf"] = d
                check("B HF download under COEP require-corp (CORS via 302 to CDN)", d["bytes"] == 22972370 and d["info"]["source"] == "network", d["info"])
            ctx.close()

            if hf:
                ctx = b.new_context()
                page, _, _ = open_isolated(ctx)
                check("A(HF) page isolated", page.evaluate("self.crossOriginIsolated"))
                d = page.evaluate(f"hostingTest.download('./models-hf/manifest.json', 'config.json', 'https://huggingface.co/{HF_REPO}/resolve/{HF_REV}/')")
                d2 = page.evaluate(f"hostingTest.download('./models-hf/manifest.json', 'onnx/model_quantized.onnx', 'https://huggingface.co/{HF_REPO}/resolve/{HF_REV}/')")
                d3 = page.evaluate(f"hostingTest.download('./models-hf/manifest.json', 'onnx/model_quantized.onnx', 'https://huggingface.co/{HF_REPO}/resolve/{HF_REV}/')")
                results["A_hf"] = {"config": d["info"], "onnx": {**d2["info"], "ms": d2["ms"]}, "onnx_again": d3["info"]}
                check("A HF download under COEP credentialless, sha ok, cached", d["bytes"] == 650 and d2["bytes"] == 22972370 and d3["info"]["source"] == "cache", results["A_hf"])
                ctx.close()

            # R: first-visit reliability, fresh profile each time
            for q in ("", "?coep=corp"):
                runs = []
                for i in range(10):
                    ctx = b.new_context(); page = ctx.new_page(); navs = []
                    page.on("framenavigated", lambda f: navs.append(f.url))
                    t0 = time.time(); page.goto(BASE + "index.html" + q)
                    try:
                        page.wait_for_function("self.crossOriginIsolated === true", timeout=8000); ok = True
                    except Exception:
                        ok = False
                    runs.append({"ok": ok, "s": round(time.time() - t0, 2), "navigations": len(navs)})
                    ctx.close()
                results["R_first_visit" + (q or "_credentialless")] = runs
                check(f"R first visit isolated 10/10 {q or 'credentialless'}", all(r["ok"] for r in runs),
                      {"ok": sum(r["ok"] for r in runs), "max_s": max(r["s"] for r in runs), "navigations": sorted({r["navigations"] for r in runs})})

            # C: ?nocoi -> no SW, single thread
            ctx = b.new_context()
            page, _, _ = open_isolated(ctx, "?nocoi")
            info = page.evaluate("hostingTest.page()")
            iso = page.evaluate("hostingTest.iso")
            r = page.evaluate("hostingTest.runWorker({build:'wasm'})")
            results["C_nocoi"] = {"page": info, "iso": iso, "ort": r}
            check("C ?nocoi: not isolated, threads 1, ORT runs", not info["crossOriginIsolated"] and iso["threads"] == 1 and r["numThreads"] == 1 and "y0" in r, results["C_nocoi"])
            # ?nocoi on a browser that already has the SW: unregisters it
            ctx.close()
            ctx = b.new_context()
            page, _, _ = open_isolated(ctx)
            page.goto(BASE + "index.html?nocoi")
            page.wait_for_timeout(2500)
            page.wait_for_function("window.hostingReady === true")
            info = page.evaluate("hostingTest.page()")
            nregs = page.evaluate("navigator.serviceWorker.getRegistrations().then(r => r.length)")
            results["C_nocoi_after_sw"] = {**info, "registrations": nregs}
            check("C ?nocoi after SW installed: unregistered, not isolated", not info["crossOriginIsolated"] and nregs == 0, results["C_nocoi_after_sw"])
            ctx.close()

            # D: service workers blocked (stand-in for private mode / disabled SW)
            ctx = b.new_context(service_workers="block")
            page, _, _ = open_isolated(ctx)
            info = page.evaluate("hostingTest.page()")
            iso = page.evaluate("hostingTest.iso")
            r = page.evaluate("hostingTest.runWorker({build:'wasm'})")
            results["D_blocked"] = {"page": info, "iso": iso, "ort": r}
            check("D SW blocked: not isolated, threads 1, ORT runs", not info["crossOriginIsolated"] and iso["threads"] == 1 and r["numThreads"] == 1 and "y0" in r, results["D_blocked"])
            ctx.close()
            b.close()
    finally:
        srv.terminate()
    results["failures"] = failures
    (HERE / "results.json").write_text(json.dumps(results, indent=1))
    print(f"{len(results['checks']) - len(failures)}/{len(results['checks'])} checks pass")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
