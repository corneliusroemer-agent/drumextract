# 10 — Static hosting on GitHub Pages: isolation, model hosting, caching, publishing

## Answer

- **Cross-origin isolation works on a header-less server with coi-serviceworker 0.1.7 (MIT), but only with a fix.** As published, its first-visit reload races the service worker's activation in Chromium. In 4 of 26 fresh-profile first visits (Chromium 159 headless) the page stayed non-isolated with no further reload. A one-line `doReload` override in `coi-config.js` waits for `navigator.serviceWorker.ready`. With it, 20/20 first visits (10 credentialless, 10 require-corp) were isolated after exactly one reload, within 0.24–0.39 s. In the isolated page, onnxruntime-web 1.31.1 runs with `numThreads=2` in a module worker: 66 ms/run vs 124 ms single-threaded, 1.87x on 4 vCPUs, identical output. With `?nocoi` or with service workers blocked, it falls back to `numThreads=1` and still runs.
- **Hugging Face works as a model host under both COEP modes.** `huggingface.co/.../resolve/` echoes the Origin in `Access-Control-Allow-Origin` and 302s large files to `us.aws.cdn.hf.co` (or `cas-bridge`), which sends `ACAO: *`. Neither hop sends CORP, and none is needed because `fetch()` uses CORS mode. Tested in the browser: a 23 MB ONNX file downloaded in 0.65 s under credentialless and require-corp, the sha256 matched, and the file came from the cache on the next load. The `X-Linked-Etag` on the first hop is the file's sha256, verified against the bytes.
- **GitHub Pages measured on public sites:** `cache-control: max-age=600`, `ACAO: *`, `.wasm` served as `application/wasm`, `.onnx` as `application/octet-stream`. Both are gzip-compressed on the fly, never brotli. As a result `Content-Length` is the compressed size (mobilenetv2 .onnx: 12,941,511 bytes on the wire vs 13,963,115 real), so download progress must use sizes from a manifest. Ranges are supported (206). There are no custom headers and no LFS.
- **Recommendation:** use one `models/manifest.json` that lists size and sha256 for every model, plus `config.json` `{modelBase, fileBases}`. Ship the small models in `docs/models/`. Launch with the big Demucs file **either** same-origin, which is simplest, needs no third party and is fine below about 1,000–2,000 processing visitors a month, **or** from a user-created HF repo pinned to a commit. HF is better for a Show HN spike: 100 GB/month of Pages bandwidth is roughly 1,200 downloads of an 80 MB model. The user decides (open decision 5 in PUBLISHING.md).
- **Publishing blocker:** a branch-built Pages site is deployed by a GitHub-managed Actions run. With Actions disabled the build never runs and the site stays 404, with no error anywhere. GitHub's docs say "Your GitHub Pages site will always be deployed with a GitHub Actions workflow run". An earlier session (skill note `github-gotchas`) observed the 404 and no build. PUBLISHING.md therefore says: disable Actions before the first push, then re-enable them restricted to GitHub-owned actions only, with a read-only token, for the Pages build. That restricted setting was not verified, because no repo was created.

## Deliverables (workdir `10-static-hosting/`)

| File | What |
|---|---|
| `coi/coi-serviceworker.js` | upstream v0.1.7 verbatim (commit 7b1d2a0, sha256 e97bbac6…), MIT, licence in `coi/coi-serviceworker.LICENSE` |
| `coi/coi-config.js` | classic script loaded **before** the SW script: race fix (`doReload` after `serviceWorker.ready`), `?nocoi` (no register + unregister an existing SW), `?coep=corp`, `?coilog` |
| `coi/isolation.js` | ES module, page or worker: `isolation({maxThreads}) → {isolated, threads, cores, reason}` (threads = ORT default `min(4, ceil(cores/2))` when isolated, else 1), `waitForIsolation(ms)` to avoid starting downloads before the first-visit reload (upstream issue #14) |
| `modelcache.js` | manifest loader, `status()` (size to download, cached flags, quota), `getModel()` (streamed fetch with progress into one preallocated buffer → SHA-256 → Cache API `drumextract-models-v1`, key = URL + `?sha256=`), `evictStale()`, `storageInfo()`, `requestPersist()`, `formatBytes()` |
| `make_manifest.py` | writes `models/manifest.json`; warns at >50 MiB / >100 MiB; `--hf user/repo@rev` checks HF `X-Linked-Size`/`X-Linked-Etag` against local files |
| `device.js` | `deviceInfo()` → `{mobile, webgpu, adapter, memoryGB, cores, isolated, threads, advice: "full"|"warn"|"demos"}` (imports `./coi/isolation.js`; adjust path) |
| `PUBLISHING.md`, `THIRD_PARTY.md` | drafts for the repo root / `site/` |
| `test/` | `make_testsite.py`, `index.html`, `worker.js`, `run_tests.py`, `results.json`, `run.log` |

HTML integration (SW must be a separate same-origin file next to `index.html`, so its scope is `/<repo>/`):

```html
<script src="coi-config.js"></script>
<script src="coi-serviceworker.js"></script>
```

## Method

```sh
cd ~/work/drumextract/investigation/2026-12-06-drumextract/10-static-hosting/test
OMP_NUM_THREADS=4 flock ~/work/drumextract/.heavy.lock ~/work/drumextract/.venv/bin/python run_tests.py   # [--no-hf]
```

This builds `data/static-hosting/www/drumextract/`, a sub-path like `<user>.github.io/<repo>/`, with the coi files, `modelcache.js`, `vendor/ort/` (the wasm and asyncify sets), a 6-layer 1024² MatMul ONNX (24 MB) and a 24 MB random `big.bin`. It serves the tree with plain `python -m http.server 8780 --bind 127.0.0.1` (no special headers) and drives Chromium 159 headless through Playwright. Requests are counted in the http.server log. The server is stopped at the end.

## Results (26/26 checks pass, `test/results.json`)

| Scenario | Result |
|---|---|
| A: first visit, default (COEP credentialless) | isolated, SAB, controlled, 0.24 s to isolation, 1 reload |
| R: 10 fresh profiles × {credentialless, require-corp}, with fix | 10/10 + 10/10, max 0.39 s, always 2 navigations |
| Same, upstream without the fix (scratch runs) | 10/12 isolated in one loop, plus 2 more failures in single runs (4/26 overall); a failing page shows `controller` set or unset but `crossOriginIsolated=false`, and no reload follows |
| ORT wasm build, module worker, auto threads | numThreads 2, 66.4 ms/run (MatMul chain), session create 453 ms |
| ORT wasm build, numThreads 1 | 124 ms/run, same output sum 11532.840023435361 |
| ORT asyncify (webgpu) build, WASM EP | numThreads 2, 77.7 ms/run (WebGPU EP not testable: no GPU) |
| `wasmPaths` unset vs explicit `new URL("./vendor/ort/", import.meta.url)` | both work; unset resolves next to the imported `ort.*.mjs` |
| B: `?coep=corp` | isolated, ORT 2 threads |
| C: `?nocoi` fresh | not isolated, threads 1, ORT runs; `?nocoi` after the SW was installed unregisters it (0 registrations) and the page is not isolated |
| D: service workers blocked (private-mode stand-in) | not isolated, threads 1, ORT runs |
| E: cache | first load network 24,000,000 B with 3–4 progress events against the manifest total, `bytesToDownload` shown before; reload → from cache, **big.bin GETs in server log stay at 1**; network switched off (`context.set_offline`) → still from cache |
| F: wrong sha256 in manifest | rejected (`sha256 mismatch`), nothing cached |
| G: eviction | stale `?sha256=111…` entry and old cache `drumextract-models-v0` deleted, current entry kept |
| H: quota short (estimate stubbed to 1 MB free, `Cache.put` throws QuotaExceededError) | `fitsInQuota:false` reported before download; model still returned, `stored:false, storeError:"QuotaExceededError"` |
| HF from the isolated page | config.json 650 B + model_quantized.onnx 22,972,370 B, sha256 ok, 0.65 s, cached on second call; also under require-corp |
| Storage on this box (headless) | quota 10.7 GB, `persisted:false` |

Caveat: threading speed-ups were measured on a shared 4-vCPU box. One require-corp run gave 140 ms with 2 threads, so treat single timings as noisy. The thread count and the output equality are the robust checks.

## 1. coi-serviceworker

- Source: https://github.com/gzuidhof/coi-serviceworker, commit 7b1d2a092d0d2dd2b7270b6f12f13605de26f214 (2023-12-09), npm 0.1.7, MIT. It has had no release since then; 6 open issues.
- How it works: the same file is the page script and the SW. The page registers it with the script's own URL, so the scope is the script's directory. On GitHub Pages that is `/<repo>/`; the SW cannot cover the whole `<user>.github.io` origin, nor does it need to. Once it controls the page, it re-wraps every response with `COOP: same-origin` and `COEP: credentialless` (or `require-corp` plus `CORP: cross-origin`). The first visit costs one reload; Safari can need a second ("coepdegrade") because it lacks credentialless.
- Requires a secure context: https, or `localhost`/`127.0.0.1` for testing. It must be same-origin (no CDN) and a separate file, not bundled.
- Browser support (MDN browser-compat-data, main, fetched 2026-12-07): COEP require-corp Chrome 83, Firefox 79, Safari 15.2 (iOS 15.2). **credentialless** Chrome 96, Firefox 119 desktop, **not in Safari or Firefox Android**; the script degrades to require-corp there. `crossOriginIsolated` Chrome 87, Firefox 72. Firefox private mode has no service workers (upstream logs it), so the page falls back to 1 thread, as test D shows.
- What breaks under COEP: cross-origin `no-cors` subresources without CORP (images or scripts from other sites; under credentialless they load without cookies) and cross-origin iframes. `fetch()` in CORS mode, our only cross-origin request (HF models), is unaffected. Pages itself sends `ACAO: *`. HF sends no CORP, which only matters for `no-cors` loads such as `<img>`/`<script>`. Do not load models that way.
- Known issues: #14, "flash of non-COI code" on the first load. Use `waitForIsolation()` before starting heavy downloads, or start them only on a user click. #31, "first run OK, second fails, Chromium only", is consistent with the race we measured; our `doReload` fix addresses it.
- All requests in scope, model downloads included, are streamed through the SW. That added no measurable cost: the 23 MB HF file took 0.65 s.

## 2. Model hosting

| | GitHub Pages (`docs/models/`) | Hugging Face model repo |
|---|---|---|
| Per file | **100 MiB hard limit** on push, warning above 50 MiB ([about large files](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github)); Git LFS is not served by Pages | LFS/Xet, no practical limit |
| Site / repo | 1 GB published site, 1 GB recommended repo, every committed model version stays in the history | – |
| Bandwidth | soft limit 100 GB/month, 10 builds/hour, 429 on rate limit ([Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)) | "resolvers" rate limit, header `ratelimit-policy: "fixed window";"resolvers";q=3000;w=300` (3000 resolves per 5 min, measured with curl), CDN for the bytes |
| CORS | `access-control-allow-origin: *` | hop 1 echoes Origin (`vary: Origin`), hop 2 CDN `*`; preflight with `Range` allowed |
| Caching | `cache-control: max-age=600`, weak ETag | hop 1 `cache-control: no-store` (302), CDN response has no cache-control; immutable per commit URL |
| Compression | gzip on the fly for .onnx/.wasm/.mjs/.html (no brotli); `Content-Length` = compressed | none (`application/octet-stream`, exact length) |
| Range | 206 | 206 |
| Integrity metadata | none | `X-Linked-Size`, `X-Linked-Etag` = sha256 (verified), `X-Repo-Commit` |
| Privacy | same origin, no third party | visitor IP goes to HF; the audio still never leaves the browser |

Measured with: `curl -sS -o /dev/null -D - -H 'Origin: https://example.github.io' [-H 'Range: bytes=0-99'] -L https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/main/{config.json,onnx/model_quantized.onnx}` and `curl -D - https://microsoft.github.io/onnxruntime-web-demo/mobilenetv2-7.onnx`, `https://rhashimoto.github.io/wa-sqlite/dist/wa-sqlite.{wasm,mjs}`. Pages compressed a 14 MB .onnx. Whether it also compresses near-100 MB files is not known, and it does not matter with manifest sizes. GitHub release assets are not an option: they send no CORS (skill note `github-gotchas`).

Config shape (`docs/config.json`), consumed as `loadManifest("models/manifest.json", cfg)`:

```json
{ "modelBase": "models/",
  "fileBases": { "htdemucs_2s_fp16.onnx": "https://huggingface.co/<user>/<repo>/resolve/<commit>/" } }
```

Pin HF URLs to a commit, not `main`, because the manifest sha256 must match. The cache key includes the sha256, so switching the host does not invalidate the cache unless the bytes change.

## 3. Loader (`modelcache.js`)

- First run: `status(m)` gives `bytesToDownload`, per-file `cached`, and `fitsInQuota` (from `navigator.storage.estimate()`, with 10 % headroom) for the "Download 45 MB of models?" line. `getModel` streams into a `Uint8Array(manifest.size)`, so there is no second copy. Progress is reported every ≥100 ms against the manifest size, never `Content-Length` (Pages gzip). It aborts if the stream exceeds the size, then hashes with SHA-256 through SubtleCrypto and stores the file as a `Response` in `drumextract-models-v1`.
- The fetch uses `cache: "no-store"`, so the browser's HTTP cache does not keep a second copy of 80 MB. `credentials: "omit"` lets the HF CDN's `*` apply.
- Cache hits check the byte length; full re-hashing is opt-in (`verifyCached`).
- Quota short or `Cache.put` failing: the model is still returned and used for this session, with `stored:false` and the error name. The UI should then say "will download again next visit".
- Call `requestPersist()` after the first successful run from a click. Chrome grants or denies silently; Firefox prompts. Supported from Chrome 55, Firefox 57, Safari 15.2. `estimate()` needs Safari 17+.
- Origin sharing: all of a user's project sites share `<user>.github.io` storage and quota. Hence the `drumextract-models-` prefix, and `evictStale` only touches caches with that prefix.
- Safari evicts script-writable storage after 7 days without a visit (ITP), so returning Safari visitors may download again.

## 4. ORT-web 1.31.1 files

`dist/` holds three runtime families: plain WASM, JSEP (the WebGPU/WebNN EPs written in JS) and asyncify (the native C++ WebGPU EP); JSPI is experimental. Each family is one `.mjs` loader, one emscripten glue `.mjs` and one `.wasm`. All are SIMD and threaded: the same binary runs single-threaded when not isolated (test C/D). There are no separate non-threaded builds in 1.31.

| Import entry | Glue + wasm it loads | Raw | gzip (what Pages sends) |
|---|---|---|---|
| `ort.wasm.min.mjs` (WASM EP only) | `ort-wasm-simd-threaded.mjs` + `.wasm` | 0.05 + 0.02 + 14.85 MB | 17 + 9 + 3,800 kB |
| `ort.webgpu.min.mjs` (WebGPU native EP + WASM EP) | `ort-wasm-simd-threaded.asyncify.mjs` + `.asyncify.wasm` | 0.07 + 0.05 + 28.75 MB | 22 + 19 + 7,103 kB |
| `ort.min.mjs` (JSEP: WebGPU + WebNN + WASM) | `ort-wasm-simd-threaded.jsep.mjs` + `.jsep.wasm` | 0.37 + 0.05 + 29.52 MB | 99 + 16 + 6,878 kB |

The `*.bundle.min.mjs` variants inline the glue but still fetch the `.wasm` through `new URL(..., import.meta.url)`. They save one request and nothing else.

**Minimal `docs/vendor/ort/`.** This box has no GPU, so whether `ort.webgpu` (asyncify) or `ort.min` (JSEP) is faster for htdemucs is topic 08's call. Copy one WebGPU-capable set plus the plain WASM set, about 44 MB on disk and 11 MB on the wire:

```
ort.webgpu.min.mjs  ort-wasm-simd-threaded.asyncify.mjs  ort-wasm-simd-threaded.asyncify.wasm   # or the three JSEP files
ort.wasm.min.mjs    ort-wasm-simd-threaded.mjs           ort-wasm-simd-threaded.wasm            # WASM-only workers (ADTOF, beats, no-WebGPU fallback)
```

If 08 runs everything in one worker with one build, drop the plain set: the asyncify build ran the WASM EP threaded here at 77.7 ms vs 66.4 ms for the plain build. That gap is within this box's noise, but the plain build is half the download.

- **Paths:** leave `ort.env.wasm.wasmPaths` unset. ORT resolves the glue and `.wasm` next to the imported `ort.*.mjs` via `import.meta.url`, which is correct under `/<repo>/` with no configuration (verified, the server log shows the files fetched from `/drumextract/vendor/ort/`). If you set it, use `new URL("./vendor/ort/", import.meta.url).href`, never a leading `/`.
- **Workers:** a module worker (`new Worker(new URL("./worker.js", import.meta.url), {type: "module"})`) can `import("./vendor/ort/ort.wasm.min.mjs")` relative to the worker's URL (verified). ORT's own pthread workers are spawned from the glue `.mjs`, which is same-origin and gets COEP from the SW. Do not set `ort.env.wasm.proxy` when already in a worker.
- **Licence:** onnxruntime-web is MIT (package.json).

## 5. Mobile and memory

- WebGPU (MDN BCD): Chrome desktop 113 on macOS/Windows/ChromeOS, Linux only from 144 (Intel Gen12+); Chrome Android 121; Safari and iOS Safari 26; Firefox 141 Windows only, partial. Always try `navigator.gpu.requestAdapter()`: `navigator.gpu` can exist with no adapter. Reject `isFallbackAdapter` (software).
- iOS Safari has no fixed per-tab limit: tabs are killed under memory pressure. Reports put the reliable WebAssembly ceiling at about 300 MB on 4–6 GB iPhones ([WebKit 269777](https://bugs.webkit.org/show_bug.cgi?id=269777)). [WebKit 304810](https://bugs.webkit.org/show_bug.cgi?id=304810) (Safari 26.2) reports perpetual memory growth affecting ONNX Runtime models (links onnxruntime#26827). htdemucs on a 3-min song needs model 80 MB + audio 63 MB + 4 output sources ~250 MB + activations, which is beyond that. → **Mobile: demos only.**
- Detection (`device.js`): `navigator.userAgentData.mobile`, or a UA regex plus `Macintosh && maxTouchPoints>1` for iPadOS; `navigator.gpu` + adapter; `navigator.deviceMemory` (Chromium only, bucketed and capped, null in Safari/Firefox); `hardwareConcurrency` (Safari 15.4+); `isolation()`. Advice: `mobile → "demos"`; desktop without WebGPU and `deviceMemory < 4` → "warn"; else "full". Long-track memory warnings belong to 08, which knows the real peak.

## 6. Publishing docs

`10-static-hosting/PUBLISHING.md` (open decisions at the top; create repo → disable Actions before the first push → push → enable Pages from `main` `/docs` → re-enable Actions restricted to GitHub-owned actions so the managed Pages build runs → check URL) and `10-static-hosting/THIRD_PARTY.md`. Licences checked from the GitHub API and LICENSE files:

- Demucs: MIT.
- beat_this: MIT.
- coi-serviceworker: MIT.
- sevagh/demucs.onnx and free-music-demixer: MIT.
- onnxruntime-web: MIT.
- MZehren/ADTOF: the whole repo is CC BY-NC-SA 4.0. Its README says "The content of this repository is licensed under…", and the LICENSE file is the CC text.
- xavriley/ADTOF-pytorch: no licence file.
- madmom: source BSD-style, models CC BY-NC-SA. We only re-implement code.
- Demo tracks (from `data/demos/src/*.meta.json`): Kevin MacLeod CC BY 3.0, Loyalty Freak Music CC0.

ShareAlike means the converted ADTOF ONNX file must be published as CC BY-NC-SA 4.0. Keep JS ported from ADTOF's code in its own clearly marked file.

## Not done / not verified

- WebGPU EP (no GPU here); Safari and Firefox behaviour of the SW was not run (no browsers here). Their support is from MDN BCD.
- Whether Pages' managed build runs with Actions restricted to GitHub-owned actions: no repo created, by instruction.
- Pages gzip behaviour for files near 100 MB; Pages behaviour under a real HN spike.
- Real `navigator.storage.persist()` prompts; Firefox private-mode Cache API (handled by try/catch, untested).
