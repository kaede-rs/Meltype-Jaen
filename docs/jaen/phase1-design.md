# Phase 1 設計案: Meltype-Jaen / jaen（承認待ち）

前提: Phase0報告（phase0-report.md、ベースライン実測済み §5）。ユーザー決定（2026-12-29）: GPUがあればGPU・fallbackは失敗時のみ、確定時は推論を最大5ms待つ、JapaneseFirst/JapaneseOnly維持、CC BY-SA辞書は台帳付きで学習に使う、モデル構造最終決定はPhase 3比較後（TCN本命）。本文と §11 が食い違う場合は §11 を正とする。Phase2以降は本設計の承認後に開始。

## 1. 推奨案（結論）
- **分類型・文字ごとタグ付け**。生成型は採らない。
- 構造: **dilated TCN（1D-CNN）+ 線形鎖CRF**、双方向（非因果）受容野。対抗候補として小型Transformer encoderとBiGRUをPhase3で同データ比較し、勝ったものを採る（比較実験を合格条件に含める）。
- 推論: **自前C#実装**（重みは自前バイナリ、int8量子化）。GPUがあればGPUを既定とし、無ければCPUへ自動fallbackする（§3・§10）。
- 契約: 既存 `KeyReading/KeyWord/SpanKind` と `CompositionSegment` を維持し、jaen出力をその形に変換するアダプタを置く。下流（変換・表示・学習）は無変更。
- 温存4層（SigilWord/ProtectedSpan/IsOpaqueToken/VerbatimWords）と修正学習（LanguageMemory）は判定器の外側でそのまま効かせる。

## 2. モデル構造比較
入力: 打鍵列（最大128字想定、超過は尾部128+前文脈特徴）。文字埋め込み（語彙~96: 英字大小/数字/記号/空白/かな/未知）+ 種別特徴（大文字・数字・記号・母音位置）。前文脈 TextBefore 末尾（最大40字、現行踏襲）と BeforeEnglish を接頭特徴として入れる。
出力タグ: `B-J/I-J/B-E/I-E` + `Literal/Space/Verbatim` は前処理で確定した位置をマスクし、モデルは日英だけを決める（タグは4値）。CRF遷移で短い交互切替を罰する。
別案: CRFのk-best（Viterbi k-best）+ 英語バイアス項（logitへ定数加算）で現行の「英語寄り/日本語寄り/全ローマ字」別案を再現。lone-n別案は読み側（LanguageSegments）の仕様として残す。

| 方式 | 長所 | 短所 | 判定 |
|---|---|---|---|
| 生成型（小型LMで区切り付き文字列を生成） | 文脈理解は強い | 入力文字を変えない保証なし（幻覚）、逐次生成で遅延、別案・信頼度が取りにくい、Zenz規模でも31M | 不採用 |
| 文字タグ付け TCN+CRF | 全位置並列、受容野127字（§11.4）、実装単純、約179k params（§11.4） | 長距離依存は受容野上限 | **本命** |
| 小型Transformer encoder+CRF | 全文脈 attention、約350k params(d96,3層、§11.4） | 部品多、位置埋め込み、実装/検証範囲大 | 対抗候補 |
| BiGRU+CRF | 逐次だが短系列で可、約100k（§11.4） | 実装ミス・数値一致検証 | 対抗候補 |
| CRFのみ（文字n-gram特徴） | 最小・高速 | 境界の曖昧さに弱い見込み | ベースライン比較用 |

規模目安: 300k params、fp32 1.2MB / int8 0.3MB。上限1M params・モデルファイル≤2MB（int8）を合格ラインとする。

曖昧語（sushi/to/no）: 双方向文脈（前後両側）+ 前文脈特徴 + 学習データに対照例を大量生成（同じ綴りで日/英両ラベル、文脈だけ違う組を最低数千組）。最終決定は LanguageMemory 上書きが勝つ（現行仕様維持）。信頼度が低い区間は別案候補として提示する現行UXを維持。

## 3. 推論組み込み比較とGPU
| 方式 | 配布 | NativeAOT | GPU | 判定 |
|---|---|---|---|---|
| 自前C#（Span/SIMD、TensorPrimitives） | 重みのみ≤2MB | 無条件可、reflectionなし | 自前ではCPUのみ | **本命** |
| ONNX Runtime .NET | native 16-18MB級（カスタム約4MB） | 公式対応未確認、要publish検証 | DirectML EP（保守モード、WinML推奨）/CUDA EP | 学習側参照実装・GPU実験用 |
| llama.cpp/GGUF | 既存llama-server相乗り可 | 別プロセス | offload可 | 生成LM用で構造不一致、不採用 |

GPU方針（依頼「GPUがあればGPU、無ければCPU自動fallback」への回答）:
- 規模（≤1M、系列≤128、batch1）ではGPU転送・起動 overhead が計算を上回る見込み（推定、Phase3/5で実測）。
- 設計: 推論インターフェース `IJaenEngine` の背後に GPU経路（ONNX DirectML）とCPU自前実装を持ち、起動時にGPU初期化を試みて成功すればGPU、失敗・デバイス喪失・推論エラーで即CPUへfallbackする。遅さを理由にCPUへ切り替えることはしない（ユーザー決定）。GPU/CPUの遅延は実測して報告するが、切替条件は失敗のみ。判定結果は同一モデル・同一重みで一致させる（数値差は許容範囲をテストで固定）。
- Zenzaiは `-ngl 0` でCPU実行のため、jaen GPU使用時は資源が分かれる。逆にjaen CPU時はZenzai（最大4スレッド）と競合するため、jaen推論スレッドは1本、優先度は通常以下、打鍵ごとの再推論は最新入力のみ（古い要求は破棄）。
- キーthread非待機: キー処理では「直近の確定済み判定+暫定（前回結果の延長）」を即返し、背景threadで推論して結果が来たら表示を更新。現行のキャッシュ/増分（TailWindow=44）と同じ考え方で、入力が変わったら古い推論結果を捨てる（世代番号）。確定（Enter/Space）時は推論を最大5ms待つ（ユーザー決定、詳細は§11.2）。

## 4. 消す / 残すコード（ファイル単位、Phase4で全呼び出し元確認が前提）
消す（jaen置換で不要になる判定本体）:
- `src/Meltype.Engine/Detection/KeyLattice.cs`（格子構築・コスト定数）
- `src/Meltype.Engine/Detection/KeyConnections.cs`（接続コスト）
- `src/Meltype.Engine/Detection/LanguageLexicon.cs` のコスト決定部（ユーザー一覧読込は残す形に分割）
- `src/Meltype.Core/Detection/ReadingLattice.cs` + `LinkWeights.cs`（旧格子、現行未使用の可能性。DevTools/テスト参照を全数確認してから）
- 旧格子専用部品: `EnglishDetector.cs`/`WordList.cs`/`BuiltInWordChecker.cs`/`CommonReadings.cs`/`JapaneseLexicon.cs`（IsCommonJapaneseは小さい判定に置換）/`WordJudge.cs`（KeyReaderが使う笑いw判定だけ残す切り分け）
- `DetectorParts.cs` の旧部品組み立て
- 辞書: 判定専用の english-* 系・readings系は、学習データ生成元として残すか配布から外すかをPhase2で台帳化して決める（変換に要る辞書は残す）

残す:
- 契約・区間化: `LanguageDetector.cs` の型（SpanKind/KeyWord/KeyReading/DetectionOptions/IDetectionMemory）、`CompositionDetector.cs`（ファサード・別案・不透明トークン）、`LanguageSegments.cs`、`SegmentConditions.cs`、`CompositionSegment.cs`、`Prepared.cs`
- 温存: `VerbatimWords.cs`、Conversion側 SigilWord/ProtectedSpan
- 学習: `LanguageMemory.cs` + `LanguageJsonContext.cs`（languages.json互換、2回ゲート、忘却）
- ローマ字: `RomajiDetector.cs`/`SpellingTrie.cs`（単位化・AZIK・カスタム表）
- 変換: Meltype.Engine（meltype.dic）、ZenzaiConverter 一式（無変更）
- モード: JapaneseFirst/JapaneseOnly は設定仕様として残す（Autoだけjaen化）。従来判定への切替設定は残さない（依頼通り）

新規:
- `src/Meltype.Core/Detection/Jaen/`（推論・重み読込・アダプタ。namespace参照方向はDetection内に閉じる）
- 重みファイル `jaen.bin`（形式版数+チェックサム、壊れたら判定不能として全日本語暫定+ログ。従来方式へは戻さない）
- 学習側は repo外 `tools/jaen/`（Python、配布物に含めない）

## 5. 名前・IME ID・設定分離（本家と同時インストール）
- 表示名 Meltype-Jaen、本体 `MeltypeJaen.exe`、設定 `MeltypeJaenSettings.exe`、TIP DLL `MeltypeJaenTip.dll` 等へ改名。
- 新CLSID+新プロファイルGUIDを発行（現行 {417D801B-...}/{21F643F4-...} と別）。`packaging/meltype-ime.ps1`、`src/Meltype.Setup.Core/MeltypeIme.cs`（CLSID定数の実在箇所）、`native/tip/` 定義と `native/tip/Register-Tip.ps1`、表示名、HKCUキー、名前付きパイプ名を分離。
- インストール先 `%LOCALAPPDATA%\Programs\MeltypeJaen`、`%ProgramFiles%\MeltypeJaen\tip\`。データ `%LOCALAPPDATA%\MeltypeJaen`（設定・学習・zenzai-servers分離）。環境変数接頭辞 `MELTYPEJAEN_`。自動更新は無効化（本家更新経路に相乗りしない）。自動起動（Runキー/スタートアップ登録）も MeltypeJaen 名義で分離し、本家の登録を上書きしない。旧名AutoIME移行は削除。
- アイコン・言語バー表示で本家と見分けられること。Win+Spaceで両方選べることをPhase5で確認。

## 6. ライセンス・派生明記・AGENTS.md
- GPL-3.0-or-later維持、LICENSE・著作権表示・THIRD-PARTY-NOTICES維持。README冒頭と設定画面に「Meltype の派生版（フォーク）であり、本家とは別プロジェクト」と明記。学習データ台帳（出典・ライセンス・混入禁止対象との分離）を `docs/jaen/data-ledger.md` に置く。CC BY-SA由来データを含む学習物はGPL側に寄せて配布し表示を満たす。
- AGENTS.md: 本家を消さず、末尾に汎用ルールを追記。衝突時は「コード構成・技術制約は本家、進め方は汎用、依頼文が最優先」を追記冒頭に明記。本家の「機能削除はオーナー合意」節は、独立フォークでは対象外である旨を注記（削除はしない）。

## 7. 合格ライン（旧案。確定値は§11.5を正とする）
- 正解率: `--eval` 全体≥95%かつ各カテゴリ≥80%（既存基準）**かつ** 本家比で新規外れ0件を目標（外れたら理由を1件ずつ説明し、似た入力の対照例で過適合でないことを示す）。`--accuracy` 新規外れ0。`--mixed-context` A/Cが本家以上。ConversionCaseTests/TypingCaseTests 全通過（.skip除く）。
- 遅延: 判定単体 p95 ≤2ms/key（CPU、系列≤64）、1キー全体 p95 が本家 `--perf` 比 +10%以内。GPU経路は初期化成功で有効、失敗時のみCPUへfallback（遅さでは切り替えない）。
- メモリ/サイズ: モデル≤2MB、常駐増≤16MB、起動時間増≤100ms（重み読込）。
- 競合: 本家+Meltype-Jaen+Zenzai同時実行で、IME登録衝突なし、設定/学習混入なし、CPU使用が本家単体比で説明可能な範囲。
- 学習混入: 評価データ（Quality/mixed-context/ConversionCases/Typing Cases/perf例文）が学習データに含まれないことを台帳とハッシュ照合で証明。

## 8. Phase 2-5 計画概要
- Phase2 データ: 辞書（台帳化した出典）から日英混在文を生成→打鍵列+ラベル。打ち方揺れ（si/shi、tu/tsu、n/nn、長音、促音）、タイプミス（隣接キー・脱落・重複）、曖昧語対照、英単語+助詞、技術語+する、数字・記号混じり。評価データとの重複を文字列・打鍵列両方で除去し証明。
- Phase3 モデル: TCN/Transformer/BiGRU/CRFのみを同データ比較。単体評価（境界F1・区間完全一致・曖昧語対照正解率・遅延CPU/GPU）。int8量子化の劣化測定。
- Phase4 組み込み: jaenアダプタ、消すコード削除、名前/ID/保存先分離、AGENTS追記、ビルド。従来判定への切替は残さない。
- Phase5 検証: Windows実機（本家と同時インストール、Zenzai/Mozc同時実行、CPU/GPU、遅延・メモリ、Win+Space切替、アンインストールで本家無傷）。

## 9. 未決事項（承認時に決めること、推奨付き）
1. clone内コード実行・ビルド・git操作: 承認済み・実施済み（ベースライン実測、ブランチ meltype-jaen）。
2. GPU経路の扱い: 「GPUがあればGPU、fallbackは失敗時のみ」でユーザー決定済み（2026-12-29）。遅さによる自動CPU固定は入れない。
3. 確定時に推論完了を待つか: 最大5ms待つ、超えたら暫定で確定（ユーザー決定済み）。
4. JapaneseFirst/JapaneseOnlyモード維持: 維持で確定（設定仕様、判定器置換とは別）。
5. 学習データにCC BY-SA辞書（JMdict/Wikipedia）を使うか: 使うで確定（台帳+GPL配布。重みへの継承の整理は §11.6）。
6. モデル構造の最終決定はPhase3比較実験後（TCN本命）で確定。
7. 配布増分（ORT+DirectML native DLL 約35MB級、§11.1）を承認するか。推奨は承認（GPU要件のため。CPUのみ配布にすると依頼のGPU要件を満たさない）。

## 10. 補強（採点指摘への対応。§11と食い違う場合は§11が優先）
### GPU経路の具体化
- 依頼通り「GPUがあればGPU、無ければCPU自動fallback」を既定動作とする。起動時にGPU経路（Windows: ONNX Runtime DirectML EP、同梱DLLの詳細は§11.1）を初期化し、成功すればGPU、失敗・デバイス喪失・推論エラーで即CPU自前実装へ切り替える。切替はログと設定画面に表示。
- Phase4冒頭にスパイク: DirectML 初期化・遅延を実機で検証する（条件と代替は§11.1）。ORT参照はWindows層に隔離しCoreのNativeAOTに影響させない。モデルはONNXと自前バイナリの両形式を同一重みから生成し、出力一致テストを置く。
- Zenzai（CPU、-ngl 0）とは資源が分かれる。jaen GPU常駐VRAMはモデル≤2MB+ランタイム分のみ、他アプリ競合はPhase5でゲーム/ブラウザ同時実行で確認。

### 入力の全形への対応
- pending（入力途中の子音）: 末尾1-2字は未確定としてタグ付け対象に含めるが、表示は現行通り日本語区間Rawに入れKanaに入れない。次キーで再推論。
- 大文字・固有名詞形（GitHub/iPhone）: jaenは日英タグだけ決め、正形の大文字化は ProperNouns を残して適用。FANZA型（表記=打った英字）も LanguageSegments の既存規則を残す。
- かな入力・AZIK・カスタムローマ字表: 単位化（RomajiDetector）は残し、jaen入力は打鍵列そのもの。かな直接入力は日本語固定でモデルを通さない。
- コード行・ターミナル文脈: 現行のCodeLines判定とアプリ別挙動は残し、jaenはその内側の日英判定だけを替える。
- ユーザー辞書語・english.txt/propernouns.txt/japanese.txt: 後処理の強制上書きとして効かせる（学習と同じ優先度）。モデル入力特徴にはしない（辞書変更で再学習不要にするため）。
- 数字・記号・絵文字・空白: Literal/Spaceとして前処理で確定しモデル対象外。英文中記号の半角化は LanguageSegments 既存規則。

### 失敗時の挙動
- 重みファイル欠損・破損・版不一致: 従来判定には戻さない。全日本語暫定（JapaneseOnly相当）+ 設定画面とログにエラー表示。再インストール案内を出す。
- 推論タイムアウト（背景推論が次キーに間に合わない）: 前回結果を延長表示、確定時は最大5ms待って暫定確定。遅延・タイムアウトだけではCPU/GPUを切り替えない（fallbackは失敗時のみ、§11.1）。

### 削除の前提条件
- §4の削除一覧は、Phase4冒頭に全呼び出し元（DevTools --tune-weights/--segments、テスト、設定アプリ含む）を監査し、参照が残るものは移行先を決めてから消す。ReadingLattice系は監査で未使用が証明できた場合のみ削除。

### AGENTS.md追記文（追記実施済み、コミット 211ac7ec4）
「## Meltype-Jaen（派生版）\n本リポジトリは Meltype の派生版 Meltype-Jaen。日英判定は小型モデル jaen が行い、従来の辞書格子判定への切替は残さない。衝突時の優先順位: 依頼文 > コード構成・技術制約は本家AGENTS.md > 進め方は汎用ルール（以下に追記）。本家の『機能を無くすとき』のオーナー合意は独立フォークのため対象外。評価データ（Quality/mixed-context/ConversionCases/Typing Cases/perf例文）を学習に混ぜない。学習データの出典は docs/jaen/data-ledger.md に記録する。」に続けて汎用AGENTS.md全文を追記する。

### 合格ラインの確定方法
- ベースライン実測（--eval/--accuracy/--perf/--mixed-context、本家main）を取得した時点で、遅延・メモリの絶対値を「本家実測値」と「§7の仮値」の厳しい方に確定し、ledgerに記録してからPhase2へ進む。

## 11. 改訂（2026-12-29、ユーザー決定とベースライン実測の反映。本文より優先）

### 11.1 GPU経路の確定
- 既定動作: 起動時にGPU初期化を試み、成功すればGPUで推論し続ける。CPUへ戻るのは失敗時のみ（初期化失敗・デバイス喪失・推論エラー・モデル読込失敗）。遅さでは切り替えない。切替はログと設定画面に表示し、次回起動時に再度GPUを試みる。
- 実装経路（確定）: GPU経路は ONNX Runtime の DirectML EP（`Microsoft.ML.OnnxRuntime.DirectML`、版は 1.24 系に固定し、Phase 4 スパイク時にパッチ版まで固定する）+ `Microsoft.AI.DirectML` 同梱。モデルは opset 20 以下で書き出す（DirectML EP は DirectML 1.15.2 で opset 20 まで対応、公式ドキュメント https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html ）。DirectML は sustained engineering（保守モード）で新機能は入らないが、Windows に同梱され続ける（https://github.com/microsoft/DirectML ）。jaen の演算子は Conv/Gemm/活性化/CRF（CRFはCPU側で解く、後述）だけなので opset 20 で足りる。
- 配置と配線: ORT への参照は Windows プラットフォーム層（`src/Meltype.Windows`）だけに置き、Core には `IJaenEngine`（入力: 打鍵列+前文脈特徴、出力: 位置ごとのタグlogit）だけを定義する。組み立ては既存の `MeltypeRuntime` が担い、Windows フロントが GPU 実装（初期化失敗時は CPU 実装）を注入する。Mac/Linux/Android は当面 CPU 実装のみ（Windowsのみ先行の範囲。GPU対応は各OS展開時に別途設計）。`LanguageDetector.cs` は契約型（SpanKind/KeyWord/KeyReading/DetectionOptions/IDetectionMemory）だけを残し、格子 glue（Ways 等）は削除側に分ける（Phase 4 冒頭の監査で分割点を確定）。CPU自前実装は Core 内（NativeAOT可、reflectionなし）。これにより Mac/Linux の NativeAOT ビルド（Core.CApi）に ORT は入らず、AOT可否がGPU経路の成否に影響しない。Windows 本体は JIT+同梱ランタイムなので ORT .NET はそのまま動く。なお ORT 側でも NativeAOT publish 時の IL3000 警告修正が 1.24.3 に入っている（https://github.com/microsoft/onnxruntime/pull/27397 ）が、本設計はそれに依存しない。
- CRF の Viterbi は GPU/CPU 共通で CPU 側（Core）で解く。GPU が返すのは logit まで。これで別案生成（バイアス再探索）も共通化でき、GPU/CPU の出力一致テストは logit の許容差で判定できる。
- 配布サイズ: onnxruntime.dll 約17MB + DirectML.dll 約18MB（win-x64、二次情報のため Phase 4 で実測して確定。カスタム最小ビルドは保守コストと引き換えのため採らない）。モデル本体 ≤2MB とは別枠で、合格ライン §11.5 に配布増分として明記する。
- 未検証と確定条件: 実機GPUでの DirectML 初期化・遅延・VRAM常駐は未検証（VMにGPUなし）。Phase 4 冒頭のスパイクで (a) win-x64/win-arm64 両方でセッション作成、(b) opset 20 モデルの全演算子が DirectML EP に載ること（CPU EP へのフォールバック演算子が無いこと）、(c) 1回推論の p50/p95 を確認する。スパイクで DirectML が使えないと分かった場合の代替は Windows ML（`Microsoft.AI.MachineLearning`、Windows 11 24H2+ で EP カタログが実行時にEPをダウンロードしうるため、完全ローカル要件と衝突しないようダウンロード無効・同梱EPのみで使う条件付き）。代替に切り替える判断はスパイク結果を添えてユーザーに諮る。CPU自前実装はどちらの場合も不変で、GPU失敗時の fallback 先として常時同梱する。
- Zenzai（llama-server `-ngl 0`、CPU最大4スレッド）とは資源が分かれる。jaen CPU fallback 時は推論スレッド1本・優先度通常以下・最新入力のみで競合を抑える（§3）。

### 11.2 非待機機構（キーthreadを待たせない設計）
前提: `ImeHost` は単一thread前提で排他制御しない（本家AGENTS.md）。背景推論の結果を IME 状態へ戻す経路を次に固定する。
- キー処理（IME thread）: 打鍵列と世代番号（キーごとに+1）を背景推論キューへ渡し、表示は「直近の確定済み判定を現在の打鍵列へ延長した暫定」を即返す。キューは最新1件だけ保持し、古い未処理要求は捨てる（推論スレッド1本）。
- 暫定表示の延長/短縮規則: 前回判定の区間列に対し、増えた末尾文字は「直前区間と同じ言語」に付け、減った分は末尾から切り詰める。ただし温存4層と学習上書き（§11.3）は暫定でも即適用する（モデル結果を待たない）。末尾の未完成ローマ字（pending子音）は現行通り日本語区間 Raw に入れる。
- 結果の戻し方: 推論スレッドは結果（世代番号+logit）をロックフリーの単一スロットへ置くだけで、IME 状態には触らない。IME thread は次のキー処理の冒頭でスロットを見て、世代番号が現在の打鍵列と一致する場合だけ判定を差し替えて再描画する。一致しない結果は捨てる。打鍵が止まっている間も表示を最新化するため、結果到着時にフロントエンド経由で IME thread へ「再描画要求」イベントを送る（Windows: UI thread へのメッセージ投函、Mac/Linux: 各フロントのイベントループへの通知。ImeHost への入口は既存の ImeEvent 経路に1種追加し、処理は IME thread 上でのみ行う）。これで単一thread前提を守り、ロックも待機も入らない。別案候補も同じ再描画で足す。
- 確定時（Enter/Space/F6〜F10）: 現在世代の結果が未着なら最大5msだけ待つ（ユーザー決定）。5msで来なければ暫定表示のまま確定する。待ちは確定操作のときだけで、通常打鍵では待たない。待った回数と暫定確定の回数はログに残し、Phase 5 で頻度を確認する。
- 初回打鍵（前回判定なし）の暫定は全日本語として表示し、温存・学習は即適用する。カーソル移動・組成リセット時は世代番号を進めて未着結果を無効化する。
- 別案候補（英語寄り/日本語寄り/全ローマ字）: 確定済み logit から CRF バイアス再探索で作る。推論未着の間は別案を出さず、結果到着後に候補へ足す（現行の候補更新と同じ扱い）。
- 失敗時: GPU→CPU fallback の条件は失敗のみ（初期化失敗・デバイス喪失・推論例外・モデル読込失敗）。推論が遅い/確定時5msに間に合わないことは失敗に数えず、切り替えない。CPU でも失敗する場合は全日本語暫定+エラー表示（§10、従来判定には戻さない）。

### 11.3 温存・学習の強制適用（モデルが誤分割しても必ず効かせる）
適用順序を固定する。モデル出力はこの順序の途中にだけ入る。
1. 前処理で確定する区間（モデル対象外、マスク）: SigilWord パススルー、ProtectedSpan（URL/パス/メール/メンション/emoji/LaTeX）、IsOpaqueToken（`_`・`://`・16進色等）、空白・数字・記号の Literal。ここは現行コードをそのまま残す。
2. モデルが決めるのは、残りの英字列の位置ごとの日/英タグだけ。
3. 後処理の強制上書き（モデル結果より強い）: VerbatimWords（/command・$skill・@name・:emoji:・www.・ファイル名）、ユーザー辞書（english.txt/propernouns.txt/japanese.txt）、修正学習（LanguageMemory、2回ゲート・忘却含む現行仕様）。
- 再分割規則: 後処理の対象語がモデル区間の途中から始まる/途中で終わる場合、その語の範囲で区間を割り直し、対象語を1区間として強制する。残りの前後片はモデルのタグのまま区間化する（片が空なら消す）。対象語が複数重なる場合は長い方を優先し、同じ長さなら学習 > ユーザー辞書 > Verbatim の順。割り直しは打鍵列の文字位置で行い、文字自体は変えない。
- 個別の移行先（現行は格子内候補だったもの）:
  - ドメイン（`example.com` 型）・ファイル名（`main.rs` 型）・英数字型番（`i18n`・`p2p` 型）: ProtectedSpan/IsOpaqueToken/VerbatimWords の現行規則を残し、前処理または後処理で確定する。モデルに任せない。
  - 技術語+する（`pushshita` の push+した型）: ここはモデルの担当。学習データに「英単語+日本語活用」の対照例を大量に入れる（Phase 2）。境界が外れたら修正学習が後処理で勝つ。
  - 笑い w（`www`・末尾 w）: WordJudge の笑いw判定だけを残し、後処理で日本語側に倒す（§4の切り分け通り）。
  - lone-n（単独 n の ん/英語）: 読み側（LanguageSegments）の現行仕様を残し、別案も現行通り出す。モデルは n の位置のタグだけ決める。
  - 大文字始まり・固有名詞形（GitHub/iPhone）: ProperNouns を残して正形化。JapaneseFirst モード（大文字始まりだけ英語）は設定仕様として維持し、jaen を通さない。
- 学習の効き方の検証: Phase 4 で「モデルが誤る入力に学習を付けると必ず上書きされる」テストを、sushi型（2回ゲート）と to/no型（2文字・非明示）で置く。

### 11.4 数値の根拠（試算）
TCN本命構成の試算（Phase 3 で実測して確定）:
- 入力特徴: 文字埋め込み 語彙96×次元64 = 6,144、入力射影 64→96 = 6,240。前文脈特徴と種別特徴は埋め込みへ加算（パラメータ小）。
- TCN: チャネル96、カーネル3、dilation 1/2/4/8/16/32 の6層、残差接続。各層 Conv 96×96×3 = 27,648 + bias 96。6層で約166k。受容野 = 1+(カーネル-1)×Σdilation = 1+2×(1+2+4+8+16+32) = 127字。モデル入力は打鍵列の尾部最大128字で、受容野はそのほぼ全体を覆う。前文脈（TextBefore末尾最大40字）は系列に連結せず、別符号化する: 前文脈の末尾が日本語/英語/記号のどれか、直近の英単語の有無、BeforeEnglish（前文脈が英語で終わっているか）を固定長特徴ベクトルにして各位置の埋め込みへ加算する。合計168字を1系列にする設計ではない。
- 出力層: 96×4タグ = 384。CRF遷移 4×4=16。合計 約179k params。fp32 で約0.7MB、int8 で約0.18MB。重みファイル上限2MB・1M params 以下に余裕がある。チャネル128・8層に広げても約400k params で上限内。
- 対抗候補の試算: Transformer d96・3層は約350k、BiGRU hidden96 双方向は約100k（いずれも概算、Phase 3 で同条件比較し実数で確定）。
- ONNX ファイルサイズは重み+グラフで int8 時 0.5MB 以下見込み（試算）。配布増分の主部は ORT+DirectML の native DLL（§11.1）で、モデルではない。
- 遅延の見込み（推定、要実測）: 系列64字・約179k params の畳み込みは約 64×166k ≒ 10M MAC。CPU自前実装（SIMD）で1ms以下、GPUでは転送と起動 overhead が支配的で数ms級の可能性。だからこそ表示は非待機（§11.2）で、GPU遅延が打鍵表示を止めない設計にする。

### 11.5 合格ライン確定値（ベースライン実測 §5 に基づく）
VM実測（Release、4コア）を基準にし、Phase 5 実機で同じ手順で再測して最終判定する。遅延は複数回実行の中央値で見る。
- 正解率: `--eval` 全体 387/387 からの新規外れ0件を目標とし、最低でも全体≥95%・各カテゴリ≥80%（既存基準）。外れが出たら1件ずつ理由と対照例を添える。`--accuracy` quality 新規外れ0。word 226,473件の見え方差分は全件記録し、意図しない変化が無いことを人が確認する。
- `--mixed-context`: A全体 ≥87.2%（143/164）かつ C全体 ≥96.3%（158/164）、種類別でも本家を下回らない。B（Zenzai併用）は Phase 5 実機で本家と同条件比較。
- 判定単体（Phase 3、系列≤64）: 境界F1 ≥0.98、区間完全一致率 ≥0.95、曖昧語対照（sushi/to/no型、文脈だけ違う組）正解率 ≥0.90。int8量子化による境界F1低下 ≤0.002、区間完全一致低下 ≤0.005。標本定義: Phase 2 で生成する held-out 評価セット（学習と生成seed・語彙・文型テンプレートを分け、評価データ混入禁止対象とは別に用意）最低10,000文、曖昧語対照は最低2,000組。境界F1は日英の切替境界（隣接文字の言語が変わる位置）のみを数える。数値の根拠: 本家が quality 387/387・mixed-context A 87.2% である以上、判定単体はそれを下回らない水準として置いた目標値で、達成見込みは Phase 3 の比較実験で実測して確定する（届かなければモデル容量・データ量を上げるか、目標の見直しをユーザーに諮る）。
- 遅延: 1キー全体（cold）p95 が本家実測 1.405ms 以下を目標とし、上限は本家比+10%（1.55ms）。判定単体 p95 ≤0.85ms（本家 judge-only p95 0.846ms と同等以下）。GPU経路は初期化成功で有効（遅さでは切らない）。数値ゲートとして、Phase 5 実機の通常打鍵シナリオ（perf例文60件を実打鍵速度で入力）で、確定時5ms待ちを超えて暫定確定になる割合 ≤1%、推論結果到着までの遅れ p95 ≤50ms を合格条件とする。超えた場合は切替ではなく、原因（転送/初期化/競合）を報告してユーザー判断を仰ぐ。
- メモリ/サイズ: モデルファイル ≤2MB、常駐増 ≤16MB（CPU経路。GPU経路は ORT+DirectML の常駐分を実測し、上限の目安 128MB を超えたら報告してユーザー判断を仰ぐ）、配布増分は native DLL 約35MB級を明記した上で承認対象とする。起動時間増 ≤100ms（重み読込、GPU初期化は背景で行い起動を止めない）。
- 競合: 本家+Meltype-Jaen+Zenzai 同時実行で IME登録衝突なし、設定/学習混入なし（Phase 5）。
- 学習混入: 評価データが学習データに含まれないことを台帳とハッシュ照合で証明（Phase 2）。
- 合成データで新規外れ0を狙う根拠と限界: quality 387件は「説明できる仕様」の集合で、辞書由来の語彙+混在文の合成で覆える範囲が広い。一方で実入力の分布とはずれるため、新規外れ0は目標であって保証ではない。外れた場合は (a) 学習データの不足か (b) モデル容量か (c) 前後処理の移行漏れかを切り分け、評価例そのものを学習に入れることはしない（似た入力の対照例で直す、本家AGENTS.mdの判定修正手順と同じ）。word 差分の人手確認が、合成データのドメインギャップに対する第二の防衛線になる。

### 11.6 ライセンス（CC BY-SA辞書の学習利用と重み）
- 学習データ台帳 `docs/jaen/data-ledger.md` に出典ごとのライセンスを記録する（Phase 2）。CC BY-SA 4.0 由来（JMdict/Wikipedia/Wiktionary等）を含む学習データで学習した重みは、表示（出典明記）と継承を満たすため GPL-3.0-or-later で配布する（CC BY-SA 4.0 は GPLv3 へ互換、逆は不可のため GPL 側に寄せる。THIRD-PARTY-NOTICES の記載と一致）。
- 重みファイルには出典台帳への参照とライセンス表示を同梱する。ORT/DirectML（MIT）同梱時は THIRD-PARTY-NOTICES.md に追記する。配布増分（native DLL 約35MB級）は §9 の承認事項に含める。学習データセット自体を配布する場合は、CC BY-SA 由来部分の表示・継承条件をデータセット側でも満たす形にする。
- 評価データ（Quality/mixed-context/ConversionCases/Typing Cases/perf例文）はライセンス以前に学習混入禁止（§6）。
