# jaen モデル (Phase 3)

- 構造: tcn、params 181308、seed 20261229
- `jaen-int8.bin` (225354 バイト): CPU 自前推論用 int8 重み
- `jaen.onnx` (728303 バイト): GPU 経路 (ORT DirectML、opset 20) 用
- CRF 遷移は int8 ファイル内の fp32 として含む。Viterbi は CPU 側で解く

## ライセンス

GPL-3.0-or-later。学習データの出典とライセンスは
`docs/jaen/data-ledger.md` を参照 (CC BY-SA 4.0 由来辞書を含むため
表示と継承を満たす形で GPL 側に寄せて配布する)。
