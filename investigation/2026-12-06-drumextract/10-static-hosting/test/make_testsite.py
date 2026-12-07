"""Build the local test site that mimics https://<user>.github.io/<repo>/ under /drumextract/.

usage: .venv/bin/python make_testsite.py OUTROOT
Creates OUTROOT/drumextract/{index.html,worker.js,coi/*,modelcache.js,vendor/ort/*,models/*}.
ORT files and models are copied (not linked) so the tree is what would go into docs/.
"""
import json, os, pathlib, shutil, subprocess, sys

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

HERE = pathlib.Path(__file__).resolve().parent
W = HERE.parent
ORT = pathlib.Path.home() / "work/drumextract/data/npm/node_modules/onnxruntime-web/dist"
ORT_FILES = [  # minimal sets, see report section 4
    "ort.wasm.min.mjs", "ort-wasm-simd-threaded.mjs", "ort-wasm-simd-threaded.wasm",
    "ort.webgpu.min.mjs", "ort-wasm-simd-threaded.asyncify.mjs", "ort-wasm-simd-threaded.asyncify.wasm",
]


def matmul_model(path, n=1024, depth=6):
    """X[256,n] -> depth x (MatMul W_i, Relu) -> Y. ~4 MB per layer; enough work to see threads."""
    rng = np.random.default_rng(0)
    nodes, inits, cur = [], [], "X"
    for i in range(depth):
        w = (rng.standard_normal((n, n)) / np.sqrt(n)).astype(np.float32)
        inits.append(numpy_helper.from_array(w, f"W{i}"))
        nodes.append(helper.make_node("MatMul", [cur, f"W{i}"], [f"m{i}"]))
        nodes.append(helper.make_node("Relu", [f"m{i}"], [f"r{i}"] if i < depth - 1 else ["Y"]))
        cur = f"r{i}"
    g = helper.make_graph(nodes, "mm", [helper.make_tensor_value_info("X", TensorProto.FLOAT, [256, n])],
                          [helper.make_tensor_value_info("Y", TensorProto.FLOAT, [256, n])], inits)
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)])
    m.ir_version = 8
    onnx.save(m, path)


def main():
    root = pathlib.Path(sys.argv[1])
    site = root / "drumextract"
    if site.exists():
        shutil.rmtree(site)
    (site / "vendor/ort").mkdir(parents=True)
    (site / "models").mkdir(parents=True)
    for f in ("coi-serviceworker.js", "coi-config.js", "isolation.js"):
        shutil.copy(W / "coi" / f, site / f)  # SW next to index.html so its scope is /drumextract/
    shutil.copy(W / "modelcache.js", site / "modelcache.js")
    for f in ("index.html", "worker.js"):
        shutil.copy(HERE / f, site / f)
    for f in ORT_FILES:
        shutil.copy(ORT / f, site / "vendor/ort" / f)
    matmul_model(site / "models/matmul.onnx")
    # incompressible 24 MB payload to watch progress and the cache
    (site / "models/big.bin").write_bytes(np.random.default_rng(1).integers(0, 256, 24_000_000, dtype=np.uint8).tobytes())
    subprocess.run([sys.executable, str(W / "make_manifest.py"), str(site / "models")], check=True)
    print(site)


if __name__ == "__main__":
    main()
