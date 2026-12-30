# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""スパイク用ダミーTCNの重みと ONNX を生成する (設計 §12.1)。

設計 §11.4 と同形 (埋め込み96x64、射影64->96、TCNチャネル96・カーネル3・
dilation 1/2/4/8/16/32 の6層・残差+LayerNorm+GELU、出力96x4)。
重みは固定 seed の正規分布 (ランダム重みで遅延・サイズ・演算子配置を測る。
精度評価には使わない)。weights.bin は CPU 自前相当実装 (Program.cs) が
読み、dummy.onnx は同じ重みを埋め込むので logit 一致を比べられる。
opset 20 (DirectML EP の対応上限)。

使い方: tools/jaen/.venv/bin/python tools/jaen/spike/make_dummy.py
"""

import os
import struct

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

HERE = os.path.dirname(os.path.abspath(__file__))
rng = np.random.default_rng(20261229)


def weight(*shape, scale=None):
    scale = scale or (1.0 / np.sqrt(shape[-1] if len(shape) > 1 else shape[0]))
    return (rng.standard_normal(shape) * scale).astype(np.float32)


weights = {
    "embedding": weight(96, 64, scale=0.1),
    "kind_embedding": weight(6, 64, scale=0.1),
    "proj_w": weight(64, 96),
    "proj_b": weight(96, scale=0.01),
    "head_w": weight(96, 4),
    "head_b": weight(4, scale=0.01),
}
for i, dilation in enumerate((1, 2, 4, 8, 16, 32)):
    weights[f"conv{i}_w"] = weight(96, 96, 3)
    weights[f"conv{i}_b"] = weight(96, scale=0.01)
    weights[f"norm{i}_w"] = np.ones(96, dtype=np.float32)
    weights[f"norm{i}_b"] = np.zeros(96, dtype=np.float32)

# weights.bin: 名前順に float32 を並べる (順序は Program.cs と一致させる)
order = ["embedding", "kind_embedding", "proj_w", "proj_b"]
for i in range(6):
    order += [f"conv{i}_w", f"conv{i}_b", f"norm{i}_w", f"norm{i}_b"]
order += ["head_w", "head_b"]
with open(os.path.join(HERE, "weights.bin"), "wb") as fh:
    for name in order:
        fh.write(weights[name].astype("<f4").tobytes())

# ONNX グラフ
initializers = [numpy_helper.from_array(weights[name], name)
                for name in order]
nodes = [
    helper.make_node("Gather", ["embedding", "ids"], ["char_emb"], axis=0),
    helper.make_node("Gather", ["kind_embedding", "kinds"], ["kind_emb"],
                     axis=0),
    helper.make_node("Add", ["char_emb", "kind_emb"], ["emb0"]),
    helper.make_node("Add", ["emb0", "ctx"], ["emb"]),
    helper.make_node("MatMul", ["emb", "proj_w"], ["proj0"]),
    helper.make_node("Add", ["proj0", "proj_b"], ["x0"]),
]
current = "x0"
for i, dilation in enumerate((1, 2, 4, 8, 16, 32)):
    nodes += [
        helper.make_node("Transpose", [current], [f"t{i}"], perm=[0, 2, 1]),
        helper.make_node("Conv", [f"t{i}", f"conv{i}_w", f"conv{i}_b"],
                         [f"c{i}"], kernel_shape=[3],
                         dilations=[dilation], pads=[dilation, dilation]),
        helper.make_node("Transpose", [f"c{i}"], [f"u{i}"], perm=[0, 2, 1]),
        helper.make_node("LayerNormalization",
                         [f"u{i}", f"norm{i}_w", f"norm{i}_b"], [f"n{i}"],
                         axis=-1, epsilon=1e-5),
        helper.make_node("Gelu", [f"n{i}"], [f"g{i}"], approximate="tanh"),
        helper.make_node("Add", [current, f"g{i}"], [f"x{i + 1}"]),
    ]
    current = f"x{i + 1}"
nodes.append(helper.make_node("MatMul", [current, "head_w"], ["head0"]))
nodes.append(helper.make_node("Add", ["head0", "head_b"], ["logits"]))

graph = helper.make_graph(
    nodes, "jaen-dummy-tcn",
    inputs=[
        helper.make_tensor_value_info("ids", TensorProto.INT64, [1, "L"]),
        helper.make_tensor_value_info("kinds", TensorProto.INT64, [1, "L"]),
        helper.make_tensor_value_info("ctx", TensorProto.FLOAT, [1, 1, 64]),
    ],
    outputs=[helper.make_tensor_value_info("logits", TensorProto.FLOAT,
                                           [1, "L", 4])],
    initializer=initializers,
)
model = helper.make_model(graph, producer_name="jaen-spike",
                          opset_imports=[helper.make_opsetid("", 20)])
model.ir_version = 8
onnx.checker.check_model(model)
onnx.save(model, os.path.join(HERE, "dummy.onnx"))
total = sum(w.size for w in weights.values())
print(f"params {total}, weights.bin {os.path.getsize(os.path.join(HERE, 'weights.bin'))} bytes, "
      f"dummy.onnx {os.path.getsize(os.path.join(HERE, 'dummy.onnx'))} bytes")
