# jaen GPU スパイク（設計 §12.1）

配布増分（ORT+DirectML native DLL 約35MB級）の承認判断材料を実測する。
Phase 3 と並行し Phase 4 より前に、ユーザーの Windows 機で実行する。

## 中身

- `make_dummy.py` — ダミーTCN（設計 §11.4 と同形、ランダム重み seed
  固定）の `weights.bin` と `dummy.onnx`（opset 20）を生成する
- `Program.cs` / `JaenSpike.csproj` — CPU 自前相当（素朴な fp32 実装。
  製品は int8 自前実装予定で、この数値は上限側の目安）と
  ONNX Runtime DirectML EP の GPU を比べるベンチ
- `run-spike.ps1` — 同梱 exe があればそれを実行し、無ければ
  `dotnet publish` してから実行する。publish 出力の実サイズから
  配布増分（onnxruntime.dll + onnxruntime_providers_shared.dll +
  DirectML.dll）を測り、`jaen-spike-result.json` に追記する

## 測るもの

- 系列長 16/32/64/128 別 p50/p95/max（warmup 50回・計測1000回、
  CRF Viterbi 込み end-to-end。batch=1）
- GPU 初期化時間、常駐メモリ（working set）増分
- 演算子の EP 配置（ORT プロファイルから provider 別件数。
  CPU EP へ落ちた演算子があればその事実が結果になる）
- CPU/GPU の logit 最大絶対差と argmax 一致率（グラフ等価性の確認）
- 配布増分の実サイズ（publish 出力のファイル一覧付き）

DirectML が使えない場合はエラー内容を結果 JSON に残す（それ自体が
代替判断の材料）。

## 実機での実行

同梱 zip を展開して、次を1つのコードブロックで実行する
（管理者権限不要）:

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\jaen-spike\run-spike.ps1"
```

結果の `jaen-spike-result.json` と、GPU 型番・ドライバ・電源状態
（AC/バッテリー）を添えて返してほしい。Zenzai 等の競合プロセスが
動いていない状態で測ること。

## VM での確認済み範囲

- `dummy.onnx` は ONNX Runtime CPU EP で実行できる（グラフ等価性と
  CPU 側の目安。数値は台帳に記録）
- win-x64 自己完結 publish が通り、native DLL の実サイズは
  onnxruntime.dll 17,328,152 バイト + DirectML.dll 18,527,776 バイト
  （+ providers_shared 22,040 バイト）= 約35.9MB
- GPU 実測（DirectML 初期化・遅延・常駐・演算子配置）は実機待ちで未検証
