# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""学習済み jaen を int8 重み + ONNX (opset 20) に書き出す (Phase 3)。

- model/jaen-int8.bin: conv/linear 重みを per-channel symmetric int8、
  埋め込み・norm・bias・CRF は fp32。先頭に JSON ヘッダ長 + ヘッダ。
- model/jaen.onnx: GPU 経路 (ORT DirectML) 用。fp32 重み、opset 20。
  入力 ids/kinds/context/flags、出力はタグ logit (CRF は CPU 側)。
- model/README.md: ライセンス表示と出典台帳への参照。

使い方: tools/jaen/.venv/bin/python tools/jaen/export.py --arch tcn
"""

import argparse
import json
import os
import struct
import sys

import numpy as np
import torch
from torch import nn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from model import ARCHITECTURES  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def export_int8(model, path):
    entries = []
    payload = bytearray()
    for name, param in model.named_parameters():
        array = param.detach().numpy().astype(np.float32)
        quantize = array.ndim >= 2 and "weight" in name and not any(
            key in name for key in ("embedding", "norm", "crf"))
        if quantize:
            flat = array.reshape(array.shape[0], -1)
            scale = (np.abs(flat).max(axis=1, keepdims=True) / 127)
            scale = np.maximum(scale, 1e-12).astype(np.float32)
            quantized = np.round(flat / scale).clip(-127, 127).astype(np.int8)
            entries.append({"name": name, "shape": list(array.shape),
                            "dtype": "int8", "offset": len(payload),
                            "scales": scale.flatten().tolist()})
            payload += quantized.tobytes()
        else:
            entries.append({"name": name, "shape": list(array.shape),
                            "dtype": "float32", "offset": len(payload)})
            payload += array.astype("<f4").tobytes()
    header = json.dumps({"format": "jaen-int8-v1", "entries": entries},
                        separators=(",", ":")).encode()
    with open(path, "wb") as fh:
        fh.write(struct.pack("<I", len(header)))
        fh.write(header)
        fh.write(payload)
    return os.path.getsize(path)


def export_onnx(model, path):
    """TCN のみ対応 (最終構造が TCN の場合)。"""
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    sd = {k: v.detach().numpy() for k, v in model.state_dict().items()}
    weights = {
        "embedding": sd["embedding.weight"],
        "kind_embedding": sd["kind_embedding.weight"],
        "context_embedding": sd["context_embedding.weight"],
        "flag_embedding": sd["flag_embedding.weight"],
        "proj_w": sd["proj.weight"].T.copy(),
        "proj_b": sd["proj.bias"],
        "head_w": sd["head.weight"].T.copy(),
        "head_b": sd["head.bias"],
    }
    for i in range(6):
        weights[f"conv{i}_w"] = sd[f"convs.{i}.weight"]
        weights[f"conv{i}_b"] = sd[f"convs.{i}.bias"]
        weights[f"norm{i}_w"] = sd[f"norms.{i}.weight"]
        weights[f"norm{i}_b"] = sd[f"norms.{i}.bias"]
    initializers = [numpy_helper.from_array(w, name)
                    for name, w in weights.items()]
    initializers.append(helper.make_tensor(
        "unsqueeze_axes", TensorProto.INT64, [1], [1]))
    nodes = [
        helper.make_node("Gather", ["embedding", "ids"], ["char_emb"], axis=0),
        helper.make_node("Gather", ["kind_embedding", "kinds"], ["kind_emb"],
                         axis=0),
        helper.make_node("Gather", ["context_embedding", "context"],
                         ["ctx0"], axis=0),
        # flags (1,2) x flag_embedding (2,64) -> (1,64) -> (1,1,64)
        helper.make_node("MatMul", ["flags", "flag_embedding"], ["ctx1"]),
        helper.make_node("Add", ["ctx0", "ctx1"], ["ctx2"]),
        helper.make_node("Unsqueeze", ["ctx2", "unsqueeze_axes"], ["ctx"]),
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
            helper.make_node("Gelu", [f"n{i}"], [f"g{i}"],
                             approximate="tanh"),
            helper.make_node("Add", [current, f"g{i}"], [f"x{i + 1}"]),
        ]
        current = f"x{i + 1}"
    nodes += [
        helper.make_node("MatMul", [current, "head_w"], ["head0"]),
        helper.make_node("Add", ["head0", "head_b"], ["logits"]),
    ]
    graph = helper.make_graph(
        nodes, "jaen",
        inputs=[
            helper.make_tensor_value_info("ids", TensorProto.INT64, [1, "L"]),
            helper.make_tensor_value_info("kinds", TensorProto.INT64,
                                          [1, "L"]),
            helper.make_tensor_value_info("context", TensorProto.INT64, [1]),
            helper.make_tensor_value_info("flags", TensorProto.FLOAT, [1, 2]),
        ],
        outputs=[helper.make_tensor_value_info("logits", TensorProto.FLOAT,
                                               [1, "L", 4])],
        initializer=initializers,
    )
    onnx_model = helper.make_model(
        graph, producer_name="jaen",
        opset_imports=[helper.make_opsetid("", 20)])
    onnx_model.ir_version = 8
    onnx.checker.check_model(onnx_model)
    onnx.save(onnx_model, path)
    return os.path.getsize(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", choices=sorted(ARCHITECTURES),
                        default="tcn")
    args = parser.parse_args()
    checkpoint = torch.load(
        os.path.join(HERE, "checkpoints", args.arch + ".pt"),
        map_location="cpu", weights_only=True)
    if checkpoint.get("dict_features", "none") != "none":
        raise SystemExit(
            "辞書マッチ特徴つきモデルの書き出しは未対応です "
            "(推論側の特徴抽出設計が決まってから対応します)")
    model = ARCHITECTURES[args.arch]()
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()

    out_dir = os.path.join(HERE, "model")
    os.makedirs(out_dir, exist_ok=True)
    int8_bytes = export_int8(model, os.path.join(out_dir, "jaen-int8.bin"))
    onnx_bytes = export_onnx(model, os.path.join(out_dir, "jaen.onnx")) \
        if args.arch == "tcn" else None
    params = sum(p.numel() for p in model.parameters())
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8") as fh:
        fh.write(f"""# jaen モデル (Phase 3)

- 構造: {args.arch}、params {params}、seed {checkpoint['seed']}
- `jaen-int8.bin` ({int8_bytes} バイト): CPU 自前推論用 int8 重み
- `jaen.onnx` ({onnx_bytes} バイト): GPU 経路 (ORT DirectML、opset 20) 用
- CRF 遷移は int8 ファイル内の fp32 として含む。Viterbi は CPU 側で解く

## ライセンス

GPL-3.0-or-later。学習データの出典とライセンスは
`docs/jaen/data-ledger.md` を参照 (CC BY-SA 4.0 由来辞書を含むため
表示と継承を満たす形で GPL 側に寄せて配布する)。
""")
    print(json.dumps({"arch": args.arch, "params": params,
                      "int8_bytes": int8_bytes, "onnx_bytes": onnx_bytes}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
