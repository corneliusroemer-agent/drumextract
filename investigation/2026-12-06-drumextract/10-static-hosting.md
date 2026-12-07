# 10 — Static hosting on GitHub Pages (short; full notes in `10-static-hosting/DETAILS.md`)

## Works and measured (Chromium 159 headless, plain `python -m http.server` on 127.0.0.1:8780, site under a `/drumextract/` sub-path; `test/run_tests.py`: 26/26 checks pass, `test/results.json`)
- **Isolation without headers:** coi-serviceworker 0.1.7 (MIT, commit 7b1d2a0) **plus a fix**. Upstream reloads before the service worker is active, and 4/26 fresh first visits stayed non-isolated. Fix: `doReload` waits for `serviceWorker.ready`. With the fix, 20/20 first visits were isolated after one reload, within 0.24–0.39 s, in both credentialless and require-corp modes.
- **ORT-web 1.31.1 in a module worker:** `numThreads=2` takes 66 ms/run vs 124 ms single-threaded, with identical output. `?nocoi` and blocked service workers both give `numThreads=1` and still run. `wasmPaths` can stay unset: files resolve next to the imported `ort.*.mjs` under the sub-path.
- **Model cache:** progress is counted against the manifest size, then sha256 is checked, then the file goes to the Cache API. On the second load there are 0 GETs (server log), and it also works offline. A bad sha is rejected. Stale versions and old caches are evicted. When quota is short the model still runs, it just isn't stored.
- **Hugging Face hosting:** works under both COEP modes. CORS is ACAO echo, then 302, then the CDN sends `*`. `X-Linked-Etag` equals the sha256. A 23 MB file loaded in 0.65 s and came from the cache on the next load.
- **GitHub Pages, measured with curl on public sites:** `max-age=600`, `ACAO *`, `.wasm` served as application/wasm. Pages **gzips .onnx/.wasm**, so `Content-Length` is the compressed size; progress therefore uses the manifest sizes. Limits: 100 MiB per file, 1 GB site, 100 GB/month soft bandwidth, no Git LFS.

## Open
- **Blocker for "Actions disabled":** branch-based Pages is deployed by a GitHub-managed Actions run, so with Actions off the site stays 404. PUBLISHING.md says to disable Actions before the first push, then re-enable them restricted to GitHub-owned actions. Not verified, because no repo was created.
- Not tested: WebGPU EP (no GPU here), Safari and Firefox (credentialless support taken from MDN data only), Pages gzip on files near 100 MB.
- Decisions for the user: models in `docs/models/` vs an HF repo pinned to a commit (80 MB Demucs ≈ 1,200 downloads/month on the Pages budget). Choose the ORT set: asyncify (`ort.webgpu.min.mjs`) or JSEP (`ort.min.mjs`), plus the plain WASM set; about 44 MB on disk, 11 MB gzipped.

## Files (`10-static-hosting/`)
| File | Status |
|---|---|
| `coi/coi-serviceworker.js` (upstream verbatim) + `coi/coi-config.js` (race fix, `?nocoi`, `?coep=corp`) + `coi/isolation.js` (`{isolated, threads, reason}`, `waitForIsolation`) | tested |
| `modelcache.js` (manifest, status/size before the first run, progress, sha256, Cache API, eviction, quota, persist) | tested |
| `make_manifest.py` (sizes + sha256, `--hf` check) | used by the tests |
| `device.js` (mobile / WebGPU / deviceMemory → full / warn / demos) | written, not run |
| `PUBLISHING.md`, `THIRD_PARTY.md` | drafts |
| `test/` (make_testsite.py, index.html, worker.js, run_tests.py, results.json) | 26/26 |
