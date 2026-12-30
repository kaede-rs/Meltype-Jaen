# jaen モデル

pad バグ修正前 (2026-12-30 以前) の重みと数値は無効。`jaen-int8.bin` と
`jaen.onnx` は削除済みで、修正後のモデルで取り直してから置く。
修正前の checkpoint は `tools/jaen/checkpoints/invalid-pre-pad-fix/`
(gitignore) に退避してあるが、評価・配布には使わない。

## ライセンス

GPL-3.0-or-later。学習データの出典とライセンスは
`docs/jaen/data-ledger.md` を参照 (CC BY-SA 4.0 由来辞書を含むため
表示と継承を満たす形で GPL 側に寄せて配布する)。
