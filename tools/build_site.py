"""Assemble the static GitHub Pages site: site/ + shared player code -> docs/.

    .venv/bin/python tools/build_site.py          # then: cd docs && python -m http.server 8766 --bind 127.0.0.1
    .venv/bin/python tools/build_site.py --out tmp/build   # a local build elsewhere (previews, tests), docs/ untouched

docs/ is generated: edit site/ (and drumextract/static/player.js, app.css, vendor/, which the app shares) instead.

Binary inputs that are not in site/ (both untracked, under webwork/ by default):
  DRUMEXTRACT_MODELS   dir with htdemucs_2s_w16.onnx + adtof_frame_rnn.onnx -> docs/models/ (+ manifest.json)
  DRUMEXTRACT_ORT      onnxruntime-web 1.31.1 dist/ -> docs/vendor/ort/ (WebGPU bundle; its WASM EP is the CPU fallback)
"""
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE, DOCS, APP = ROOT / "site", ROOT / "docs", ROOT / "drumextract/static"
if "--out" in sys.argv:
    DOCS = Path(sys.argv[sys.argv.index("--out") + 1]).resolve()
SHARED = ["player.js", "notation.js", "app.css"]   # one copy of the player for both front ends
MODELS = Path(os.environ.get("DRUMEXTRACT_MODELS", ROOT / "webwork/models"))
ORT = Path(os.environ.get("DRUMEXTRACT_ORT", ROOT / "webwork/npm/node_modules/onnxruntime-web/dist"))
MODEL_FILES = ["htdemucs_2s_w16.onnx", "adtof_frame_rnn.onnx"]
ORT_FILES = ["ort.webgpu.min.mjs", "ort-wasm-simd-threaded.asyncify.mjs", "ort-wasm-simd-threaded.asyncify.wasm"]


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def copy_binaries():
    (DOCS / "models").mkdir(exist_ok=True)
    files = {}
    for name in MODEL_FILES:
        src = MODELS / name
        shutil.copy2(src, DOCS / "models" / name)
        files[name] = {"size": src.stat().st_size, "sha256": sha256(src)}
    (DOCS / "models/manifest.json").write_text(json.dumps({"version": 1, "files": files}, indent=1) + "\n")
    (DOCS / "vendor/ort").mkdir(parents=True, exist_ok=True)
    for name in ORT_FILES:
        shutil.copy2(ORT / name, DOCS / "vendor/ort" / name)


NO_VERSION = {"coi-serviceworker.js"}   # a new URL would register a second service worker and reload again


def version_assets():
    """Append ?v=<hash of all site code> to every relative .js/.css reference in the HTML and in the
    modules' imports. Pages serves everything with max-age=600 and no way to change it: a fresh
    index.html then always loads one matching set of modules instead of mixing in cached old ones."""
    code = sorted(p for p in DOCS.rglob("*") if p.suffix in (".js", ".css", ".html") and "vendor" not in p.parts)
    h = hashlib.sha256()
    for p in code:
        h.update(p.relative_to(DOCS).as_posix().encode()); h.update(p.read_bytes())
    v = h.hexdigest()[:10]
    html_ref = re.compile(r'((?:src|href)=")((?!https?:|//|#)[^"?]+\.(?:js|css))(")')
    js_ref = re.compile(r"""(['"])(\.{1,2}/[^'"?]+\.js)\1""")
    for p in code:
        t = p.read_text()
        if p.suffix == ".html":
            t2 = html_ref.sub(lambda m: m.group(0) if Path(m.group(2)).name in NO_VERSION else f"{m.group(1)}{m.group(2)}?v={v}{m.group(3)}", t)
        elif p.suffix == ".js":
            t2 = js_ref.sub(lambda m: f"{m.group(1)}{m.group(2)}?v={v}{m.group(1)}", t)
        else:
            continue
        if t2 != t:
            p.write_text(t2)
    return v


def main():
    DOCS.mkdir(exist_ok=True)
    for p in DOCS.iterdir():   # empty in place: a server running inside docs/ keeps working
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    shutil.copytree(SITE, DOCS, ignore=shutil.ignore_patterns("*.tmp", "__pycache__"), dirs_exist_ok=True)
    for name in SHARED:
        shutil.copy2(APP / name, DOCS / name)
    shutil.copytree(APP / "vendor", DOCS / "vendor", dirs_exist_ok=True)   # vendored code the player loads (time-stretcher)
    copy_binaries()
    v = version_assets()
    (DOCS / ".nojekyll").write_text("")   # serve files as-is (no Jekyll processing)
    total = sum(p.stat().st_size for p in DOCS.rglob("*") if p.is_file())
    big = [(p.relative_to(DOCS), p.stat().st_size) for p in DOCS.rglob("*") if p.is_file() and p.stat().st_size > 50e6]
    print(f"{DOCS}: {sum(1 for _ in DOCS.rglob('*'))} entries, {total / 1e6:.1f} MB, asset version {v}")
    for p, s in big:
        print(f"  WARNING {p} is {s / 1e6:.0f} MB (GitHub warns at 50 MB, rejects > 100 MB)")


if __name__ == "__main__":
    main()
