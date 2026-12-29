# Meltype-Jaen Phase0調査C: Web先行例・推論技術

> 注（2026-12-29）: 本書は実行承認前のテキスト閲覧調査。ベースライン実測・GPU方針（GPUがあればGPU、fallbackは失敗時のみ）の正は phase0-report.md §0/§5 と phase1-design.md §11。本文中の「未実測」「CPU一択」等の旧前提はその範囲で上書きされている。

調査日: 2026-12-29。clone内コードは未参照。URLは検索結果のFull URLsからverbatimコピー。
jaenの前提: 打鍵列（ローマ字混在、空白なし想定）→文字ごと日/英タグ、≤1M params、ローカル推論。

## 結論先出し

- 「ローマ字打鍵列を日英に分ける」製品として直接の先行例はMeltype本家のみ確認。ただし本家はIME全体（判定+かな漢字変換+辞書+学習+アプリ別挙動）で、jaenは判定だけを≤1Mの文字タグ付けモデルに切り出す点が違う。
- 研究ではTypeAny（言語判定してIMEへ振り分け）と、ローマ字→かな変換時の外国語検出（辞書照合）が近い。code-switching言語同定はほぼ単語単位で、空白なし文字単位は空白地帯。
- 推論は、≤1M・系列長〜数十文字なら自前C#（TCN/GRU+CRF）が配布・遅延・NativeAOTの全部で最有力。ONNX Runtimeはnative lib数MB〜十数MB級が重く、llama.cppは生成LM用でタグ付けには過剰かつアーキテクチャ追加が要る。GPU（DirectML/CUDA/offload）はこの規模では転送・起動オーバーヘッドが支配的で、CPU一択が現実的（推定、要実測）。

## 1. 先行例

### Meltype本家
- 何をするか: ローマ字で打つだけで英単語は英字のまま、日本語はかな・漢字になる。誤判定は半角/全角キーで切替でき、直した語を覚える。自動判定OFFや英字主入力モードもある。コード/ターミナル等アプリ別挙動も持つ。
  - https://github.com/yksr-melt/Meltype/blob/main/docs/USAGE.md
- jaenとの違い: 本家はIME全体で、判定はその一部。判定内部方式（スコア/辞書/ラティス等）は今回clone未参照のため未確認。jaenは判定だけを独立した≤1M文字タグ付けモデルとして切り出し、IME側の変換・辞書・学習とは分離する想定が差分。

### TypeAny（Ehara & Tanaka-Ishii）
- 何をするか: 打鍵列の言語を検出し、適切なIMEへ自動で振り分けるフロントエンド。3言語で言語検出精度96.7%、言語切替の操作回数を93%以上削減と報告。
  - https://aclanthology.org/I08-1058.pdf
- jaenとの違い: 言語断片ごとにIMEを切り替える方式で、空白なし混在列への文字ごとタグ付けではない。多言語一般が対象で、日英ローマ字の境界問題に特化していない。

### ローマ字→かな変換の外国語検出（Kasahara et al., 2011）
- 何をするか: 日本語学習者のローマ字文をかなに直す際、母語の単語が混ざる問題に対し、英単語辞書等との照合で外国語を検出して変換せず残し、綴り誤りも訂正する。従来IM比で変換精度約10ポイント向上と報告。
  - https://aclanthology.org/W11-3506.pdf
- jaenとの違い: オフライン編集支援・単語単位・辞書照合中心。リアルタイム打鍵、空白なし混在、文字単位タグ、学習モデル化はいずれも対象外。ただし「英単語辞書照合が効く」知見は特徴量/後処理の参考になる。

### code-switching言語同定（CRF系）
- LILI: 単語長+文字1〜5gram言語モデル+単語unigramを特徴量にCRFで単語ごとに言語分類。言語ペアにより加重F値85〜98.9%。
  - https://aclanthology.org/C16-1115.pdf
- CMU: 線形鎖CRF、文字n-gram・接頭辞/接尾辞・大文字化等が特徴量。3言語ペアでトークン精度94.6〜95.2%。
  - https://aclanthology.org/W14-3909.pdf
- MSR India: 語彙・文脈・文字n-gram・特殊文字特徴のCRFで単語ラベル付け、精度80〜95%。
  - https://aclanthology.org/W14-3908.pdf
- jaenとの違い: いずれも空白で切れた単語/トークン単位が前提。jaenは空白なし打鍵列の文字単位で、境界自体を推定する必要がある。ただし「文字n-gram+CRFの遷移制約」はjaenの定石としてそのまま転用できる（§4）。

### Mozc / Google日本語入力
- 何をするか: Google日本語入力由来のOSS IME。ローマ字/かな入力をかな漢字変換する変換エンジンが中核。
  - https://github.com/google/mozc
- jaenとの違い: モード（日本語入力/英数）前提の変換エンジンで、ローマ字打鍵列の日英自動判定を一次情報で確認できなかった（未確認）。Meltype本家が変換段にMozcを使う位置づけであり、jaenはその前段の判定に相当する。

### azooKey / Zenzai
- §2参照。かな→漢字のニューラル変換で、入力は既にかな。ローマ字の日英判定はしない点がjaenと違う。

### SKK
- 何をするか: 形態素解析をせず、変換したい語の頭と送り仮名の頭をShift（大文字）でユーザーが指定する。境界指定を人間に任せて解析ミスを消す設計。
  - https://ja.wikipedia.org/wiki/SKK
  - https://ddskk.readthedocs.io/_/downloads/ja/latest/pdf/
- jaenとの違い: 正反対。SKKは境界を人間が明示し、jaenは境界をモデルが推定して人間の切替操作を消す。

### ATOK（Shift+英字で一時英語）
- 何をするか: ローマ字入力中にShift+A〜Zで自動的に英語入力モードへ切り替え、確定か再度Shiftで戻る設定がある。
  - https://atok.com/other/support/howtouse/mac/mn/pgs/mn_tool_ev_ip_29.htm
- jaenとの違い: 大文字始まりという人間の合図が前提。小文字始まりの英単語（github等）や空白なし混在は扱えない。jaenは合図なしで判定する。

### 未確認
- Microsoft IME / Google日本語入力 / ATOKに「小文字ローマ字列の日英自動判定」があるかは、一次情報で確認できなかった（未確認）。
- 中国語ピンインIMEの英中混在入力は今回未調査（未確認）。日英とは境界条件が違うため参考程度。

## 2. Zenz / azooKey

- Zenzai概要: 90MパラメタGPT-2ベースのニューラルかな漢字変換。京大の文字レベル日本語GPT-2を基盤に、MeCab+ipadic-NEologdで読みを推定した500万文で転移学習（Mac miniで3日）。入力形式は私用領域文字で区切った「読み→表記」生成で、損失は出力部のみ。全処理ローカル。
  - https://zenn.dev/azookey/articles/ea15bacf81521e
- 推論方式: 学習モデルをGGUF化しllama.cpp（本家で動かず部分修正したフォーク）で実行。古典変換（2-gram+Viterbi）をドラフトとする投機的デコーディングで、通常はGPT-2推論1回で検証完了。逐次入力では推論上限1回/打鍵+前回制約の引き継ぎで約40ms/操作（M2 Pro Mac mini、v1時点）。量子化はQ8_0まで精度劣化なしと判断。
  - 同上URL
- 現行規模: azooKey-Desktopはzenz-v3.1-small-gguf（Q5_K_M、数十MB級）をsubmodule+Git LFSで同梱。
  - https://github.com/azooKey/azooKey-Desktop
- 最新xsmall: zenz-v3.5-xsmallは総31,195,520パラメタ、幅256・8層デコーダー+HC4+Engram+GQA+一部MoE、最大256トークン。Q8_0 GGUF、M2 Pro CPU 2スレッドで1トークン0.295ms、16トークン1.900ms（KVキャッシュ準備後forward実測）。実行にはfork版llama.cppが必要。
  - https://huggingface.co/Miwa-Keita/zenz-v3.5-xsmall-gguf
- v3.2世代のファイルサイズ（二次情報、kanariaの調査issue）: v3.2-small Q5_K_M 73.9MB、v3.2-xsmall Q5_K_M 21.0MB、gpt2アーキテクチャで既存llama.cppフォークで読める。
  - https://github.com/nasa9084/kanaria/issues/116
- jaenへの含意: Zenz系は最小でも約31Mパラメタ・GGUF 21MB級で、jaenの≤1Mとは1桁以上違う。かな漢字変換という生成タスクゆえの規模であり、日英2値タグ付けにこの規模・生成方式は不要。学ぶべきは「ローカル完結」「古典手法をドラフト/制約に使う」「逐次入力では推論回数を絞り前回結果を引き継ぐ」という運用設計。

## 3. 推論組み込み比較

### ONNX Runtime（.NET）
- C#バインディングあり。CPUはMicrosoft.ML.OnnxRuntime、CUDAはMicrosoft.ML.OnnxRuntime.Gpu、DirectMLはMicrosoft.ML.OnnxRuntime.DirectMLをNuGetで入れる。
  - https://onnxruntime.ai/docs/get-started/with-csharp.html
  - https://onnxruntime.ai/docs/install/
  - https://www.nuget.org/packages/microsoft.ml.onnxruntime
- EP方式: 同じAPIでCPU/GPU等のExecution Providerを差し替える。DirectML EPはDX12 GPUをベンダー非依存に使うが、現在sustained engineering（保守モード）で、新規Windows開発はWinML推奨と明記。C#ではAppendExecutionProvider_DML(0)で有効化。
  - https://onnxruntime.ai/docs/execution-providers/
  - https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html
- 配布サイズ: フルビルドのnative libは大きい。公式モバイル資料の例（1.18.0）ではlibonnxruntime.so未圧縮16〜18MB、カスタム/最小ビルドで約4MB。Windows win-x64の正確なサイズは今回未確認。
  - https://onnxruntime.ai/docs/tutorials/mobile/
  - https://onnxruntime.ai/docs/build/custom.html
- NativeAOT可否: 公式に「ORT .NETバインディングがNativeAOT対応」と明記した一次情報は確認できなかった（未確認）。NativeAOT自体は動的ロード・実行時コード生成不可、トリミング必須という制約があり、P/Invokeでnative libを同梱する形自体は可能でも、警告解消と実機publish検証が要る。
  - https://learn.microsoft.com/hi-in/dotnet/core/deploying/native-aot/
- jaen評価: モデル≤1M（fp32で4MB、int8で1MB）に対してランタイムが支配的。GPU EPは系列長数十・batch1では起動/転送が勝つ見込み（推定）。利点は学習側（PyTorch等）からONNX exportでそのまま持ち込める開発速度と、演算子の正確さ。プロトタイプ段では最速、配布段では重い。

### llama.cpp（GGUF）
- C/C++製LLM推論、依存なし。CPU（AVX/AVX2/AVX512/AMX、NEON等）、CUDA、Metal、Vulkan、SYCL等のバックエンド、CPU+GPUハイブリッド推論（VRAMに収まらない分をCPU）に対応。GGUFは重み+メタデータを1ファイルに持つ形式で、1.5〜8bit量子化あり。
  - https://github.com/ggml-org/llama.cpp?utm_source=nexaiz&utm_medium=affiliate&utm_campaign=llama-cpp&utm_content=directory&subid=nexaiz_directory
- jaen評価: 生成LM（デコーダー、KVキャッシュ、サンプリング）前提のエンジンで、文字タグ付け（エンコーダー的・全位置同時出力）には構造が合わない。独自アーキテクチャを足すならZenzのようにフォーク保守が要る。GPU offloadも層単位の仕組みで、≤1Mモデルでは無意味。採用理由は「既にMeltype側でllama-server/Zenzaiが動いている場合の相乗り」だけだが、タグ付けを生成でやるのは遅延・安定性で不利。非推奨。

### 自前実装（C#）
- 必要な演算は行列積・畳み込み・活性化・softmax・Viterbi程度で、Span+SIMD前提のTensorPrimitives等の標準APIがある。
  - https://learn.microsoft.com/en-au/dotnet/api/system.numerics.tensors.tensorprimitives?view=net-8.0-pp
- 現実性（推定）:
  - TCN/1D-CNN: 実装が最も単純（畳み込み+残差+正規化）。全位置並列、因果/非因果どちらも可。数百行級。
  - BiGRU: 逐次ループだが系列長が短いので問題なし。ゲート計算の実装ミスに注意、PyTorchとの数値一致テスト必須。
  - 小型Transformerエンコーダー: attention+LayerNorm+FFNで部品が多いが、d≤128・2〜3層なら十分書ける。位置埋め込みの扱いが追加論点。
  - CRF（線形鎖）: 遷移行列+Viterbiで数十行。タグ数が2〜4なら自明。
- 利点: 配布は重みファイルのみ（int8で≤1MB）、NativeAOTと無条件に相性が良い、起動即時、GPU不要、依存ゼロ。欠点: 学習側との数値一致・量子化の検証を自前で持つ。演算子を絞れば（Conv/GRU/Linear/ReLU/GELU程度）検証範囲は小さい。
- 結論: jaen規模では自前C#が本命。ONNXは学習・検証の参照実装として併用し、最終配布は自前、が現実的な二段構え。

## 4. 小型系列ラベリングの定石

- 古典定石はBiLSTM-CNN-CRF: 文字CNNで形態的特徴、BiLSTMで文脈、CRFでタグ遷移制約。Ma & Hovy系の再現研究では文字埋め込み30次元、CNNフィルタ30・kernel3、BiLSTM隠れ200（各方向100）でCoNLL-2003 NER F1約91%。ただし単語単位タスクの構成で、jaenは文字そのものが入力単位になる分、一段シンプルにできる。
  - https://arxiv.org/pdf/1808.08450
- TCN: dilated convolutionで受容野が深さに対して指数的に広がり、少パラメータで長文脈を取れる。系列モデリングでLSTMに勝つ/並ぶという評価が定石化している。kernel5・dilation 1,2,4,8,16,32なら受容野は約250文字級で、打鍵列には十分すぎる。
  - https://ar5iv.labs.arxiv.org/html/1803.01271
- パラメータ目安（自前試算、語彙約64文字・埋め込み64次元前提）:
  - TCN: d=64、kernel5、6層 → 1層あたり5×64×64≈20k、計約125k+埋め込み・出力層で約150k。
  - BiGRU: 入力64・隠れ128・双方向 → 約150k。
  - Transformer: d=96、3層、FFN256 → 1層約85k、計約260k。
  - いずれも≤1Mに余裕で収まり、幅/層を倍にしても上限内。ボトルネックはパラメータでなく学習データと境界の曖昧さ。
- 遅延目安（推定、要実測）: 300kパラメタ×系列64文字≈19M MAC/回。CPU SIMDなら計算自体はサブms〜数ms級で、実際は呼び出し・確保のオーバーヘッドが支配的。打鍵ごとに全系列再計算しても体感遅延（〜10ms）には収まる見込み。GPUはこの規模では転送が勝ち不利。
- CRFの要否: 2値タグでも遷移制約（短い日英の交互を罰する）は境界の安定化に効く見込み。Viterbiは自明なコストなので入れる価値あり。タグ設計は単純2値より、B-/I-付き4値の方が境界学習が安定する可能性（未検証、要実験）。
- 特徴量の足し方: 文字そのものに加え、ローマ字として読めるか（母音位置・子音連続）、大文字/数字/記号種別、英単語辞書の接頭辞一致などを埋め込みに足すと、小モデルでも効く見込み（code-switching研究の文字n-gram+辞書特徴の知見と整合）。

## 未確認まとめ

- Meltype本家の判定内部方式（clone未参照のため）。
- Microsoft IME/Google日本語入力/ATOKの小文字ローマ字日英自動判定の有無（一次情報なし）。
- ONNX Runtime .NETのNativeAOT公式対応可否、win-x64 native libの正確な配布サイズ。
- 上記遅延・GPU不利は推定で、実測未実施。
