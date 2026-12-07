"""Derive smaller variants from the fp32 export.

  w16:  fp16 *storage* of every float initializer, each followed by Cast->float32. The htdemucs
        checkpoint itself is stored in fp16, so this is lossless w.r.t. the released weights.
  fp16: full fp16 compute (onnxconverter-common, keep_io_types=True), for WebGPU experiments.
        Needs onnxconverter-common (run via `uv run --with onnxconverter-common`).

Usage: python make_variants.py IN.onnx OUTDIR [w16] [fp16]
"""
import sys
from pathlib import Path

import numpy as np
import onnx
from onnx import helper, numpy_helper, TensorProto


def w16(model):
    g = model.graph
    new_inits, casts, kept = [], [], []
    for t in g.initializer:
        if t.data_type == TensorProto.FLOAT and np.prod(t.dims) >= 16:
            a = numpy_helper.to_array(t)
            a16 = a.astype(np.float16)
            if not np.array_equal(a16.astype(np.float32), a):  # folded constants (pos. embeddings...): keep fp32
                kept.append((t.name, a.nbytes))
                new_inits.append(t)
                continue
            n16 = t.name + "__fp16"
            new_inits.append(numpy_helper.from_array(a16, n16))
            casts.append(helper.make_node("Cast", [n16], [t.name], to=TensorProto.FLOAT, name=n16 + "_cast"))
        else:
            new_inits.append(t)
    del g.initializer[:]
    g.initializer.extend(new_inits)
    nodes = list(g.node)
    del g.node[:]
    g.node.extend(casts + nodes)
    print('kept fp32 (not fp16-exact):', len(kept), sum(b for _, b in kept), 'bytes', kept[:5])
    return model


def fp16(model):
    from onnxconverter_common import float16
    return float16.convert_float_to_float16(model, keep_io_types=True, disable_shape_infer=False)


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    which = sys.argv[3:] or ["w16"]
    for w in which:
        m = onnx.load(str(src))
        m = {"w16": w16, "fp16": fp16}[w](m)
        dst = out / (src.stem + f"_{w}.onnx")
        onnx.save(m, str(dst))
        onnx.checker.check_model(str(dst))
        print("wrote", dst, dst.stat().st_size)


if __name__ == "__main__":
    main()
