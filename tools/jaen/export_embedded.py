# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""チェックポイントを C# 推論用の埋め込み形式へ書き出す。

出力:
  jaen.bin       magic "JAEN1\\0\\0\\0" + テンソルごとに int32 要素数 + float32 LE
  jaen-vocab.gz  1 行目が英語語数、続けて英語語彙（ソート済み）、日本語綴り（ソート済み）

使い方:
  .venv/bin/python export_embedded.py checkpoints/tcn-final-j-best.pt \
      ../../src/Meltype.Engine/Detection/Jaen
"""

import gzip
import struct
import sys
from pathlib import Path

import torch

from dict_features import DictFeatures
from diagnose import load_checkpoint

ORDER = [
    "embedding.weight",
    "kind_embedding.weight",
    "context_embedding.weight",
    "flag_embedding.weight",
    "dict_proj.weight",
    "dict_proj.bias",
    "proj.weight",
    "proj.bias",
]
for i in range(6):
    ORDER += [
        f"convs.{i}.weight",
        f"convs.{i}.bias",
        f"norms.{i}.weight",
        f"norms.{i}.bias",
    ]
ORDER += ["head.weight", "head.bias", "crf.start", "crf.end", "crf.trans"]


def main() -> None:
    checkpoint = sys.argv[1]
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    model, _extractor, meta = load_checkpoint(checkpoint)
    state = model.state_dict()
    missing = [name for name in ORDER if name not in state]
    if missing:
        raise SystemExit(f"missing tensors: {missing}")
    extra = [name for name in state if name not in ORDER]
    if extra:
        print(f"warning: not exported: {extra}")

    blob = bytearray(b"JAEN1\0\0\0")
    for name in ORDER:
        flat = state[name].detach().cpu().float().numpy().ravel()
        blob += struct.pack("<i", flat.size)
        blob += flat.astype("<f4").tobytes()
    (out_dir / "jaen.bin").write_bytes(bytes(blob))

    features = DictFeatures("full")
    english = sorted(features.english_words)
    japanese = sorted(features.japanese_words)
    text = "\n".join([str(len(english)), *english, *japanese]) + "\n"
    with gzip.open(out_dir / "jaen-vocab.gz", "wb", compresslevel=9) as f:
        f.write(text.encode("utf-8"))
    print(
        f"arch={meta.get('arch')} jaen.bin={len(blob)}B "
        f"english={len(english)} japanese={len(japanese)}"
    )


if __name__ == "__main__":
    main()
