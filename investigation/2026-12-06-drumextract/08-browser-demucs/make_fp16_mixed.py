"""Mixed-precision fp16 variant for WebGPU experiments (not used by default).
fp16 everywhere except Conv/ConvTranspose and normalisation-type ops (fp16 Conv hurts drums/bass,
fp16 ReduceMean/Pow/Sqrt NaNs on WebGPU per monteslu/htdemucs-web-onnx).
Usage: uv run --no-project --with onnxconverter-common --with onnx==1.23.2 python make_fp16_mixed.py IN.onnx OUT.onnx
"""
import sys
import onnx
from onnxconverter_common import float16

BLOCK = ["Conv", "ConvTranspose", "ReduceMean", "ReduceSum", "ReduceProd", "Pow", "Sqrt", "Div", "Sub",
         "InstanceNormalization", "LayerNormalization", "Softmax", "Erf", "Cast", "Range", "Sin", "Cos",
         "ConstantOfShape", "ScatterND", "Where", "Equal", "Mod", "Expand", "Tile"]
m = onnx.load(sys.argv[1])
m = float16.convert_float_to_float16(m, keep_io_types=True, op_block_list=BLOCK)
onnx.save(m, sys.argv[2])
print("wrote", sys.argv[2])
