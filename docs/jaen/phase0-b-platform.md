# Meltype-Jaen Phase0 調査B: プラットフォーム / 評価 / 辞書

> 注（2026-12-29）: 本書は実行承認前のテキスト閲覧調査。ベースライン実測・GPU方針（GPUがあればGPU、fallbackは失敗時のみ）の正は phase0-report.md §0/§5 と phase1-design.md §11。本文中の「未実測」「CPU一択」等の旧前提はその範囲で上書きされている。

調査方法: `~/workspace/meltype-jaen` のテキスト閲覧のみ（コード実行・ビルド・git 操作なし）。行番号は目安。推測は「推測」と明記。

## 1. Zenzai 連携（llama-server）

対象: `src/Meltype.Core/Conversion/Engines/ZenzaiConverter.cs`（クラス `ZenzaiConverter`、冒頭 summary L17-24 目安）。

- 方式: azooKey の zenz モデルを別プロセスの llama.cpp `llama-server` で動かし、読み（ひらがな→カタカナ化）を zenz v3 形式（U+EE02 文脈 U+EE00 読み U+EE01、`Prompt` L185 目安）で `/completion` に POST。生成は貪欲（`temperature=0, top_k=1, n_predict=96, cache_prompt=true, stream=true`、`CompleteAsync` L215 目安）。文脈なし時は中立文脈 `"。"`（`NeutralContext` L40 目安）。読み上限 80 文字（`MaxReading` L31 目安）、超えたら null で辞書エンジンにフォールバック。
- **起動引数（`ServerArguments` L92-105 目安）**: `-m <model> --host 127.0.0.1 --port 0 --no-slots --no-webui -c 512 --parallel 1 --cache-ram 0 --override-kv tokenizer.ggml.pre=str:gpt-2 -ngl 0`。**`-ngl 0` を確認: GPU オフロードなし＝CPU のみ計算**（docstring にも明記）。ポートは 0 で OS/サーバーに選ばせ、stdout/stderr の `listening on http://127.0.0.1:<port>` 行から読む（`ListeningEndpoint` L430 目安）— 空きポート競合回避のため。
- CPU 使用の抑制（`Start` L350-365 目安）: スレッド数 `-t min(ProcessorCount, 4)`（環境変数 `LLAMA_ARG_THREADS` があればそちら優先で `-t` を付けない）、`--poll 0`（ビジーループ停止）、`KMP_BLOCKTIME=5`（OpenMP の計算後スピン短縮、既存値優先）。理由はコメント通り: Windows 版 llama.cpp は既定で全物理コア使用＋計算後 ~200ms CPU を使い続けるため、ライブ変換（打鍵ごと）では常時負荷になる。
- プロセス管理:
  - 起動はバックグラウンド（`WarmUp`/`EnsureStarting` → `Task.Run(Start)`）。準備前は待たず null を返し辞書変換に任せる。起動タイムアウト 30 秒（`StartTimeoutMs` L30 目安、200ms 間隔で listening 行を待つ）。
  - API キーは起動ごとに乱数 32 バイト生成し環境変数 `LLAMA_API_KEY` で渡す（引数に入れない＝他ユーザーから見えない）。HTTP は Bearer 認証付き、接続は要求ごとに閉じる（`ConnectionClose=true`、ストリーム応答後の接続再利用バグ回避）。
  - 残存防止が二重: (a) Windows は Job Object に入れて親終了時に OS が一緒に終了（`BindToThisProcess`/`WindowsProcessJob`）。(b) PID ファイル記録 `<data>/zenzai-servers/<pid>.pid`（`ServerRecords`/`RecordServer` L455 目安、所有者 Meltype の PID+起動時刻も記録し、PID 再利用対策に名前+起動時刻照合）。次回起動時に所有者が死んだ残存サーバーだけ終了（`EndStaleServers`）。Linux は `/proc/<pid>/stat` の starttime で照合（`StartStamp`）。
  - `Dispose` でプロセスツリーごと Kill＋PID ファイル削除。起動途中 Dispose の競合は `_disposed` フラグで起動スレッド側が後始末、`WaitForStart`（最大 5 秒）で終了時待ち。
- タイムアウト/キャンセル（`AnswerAsync` L145-180 目安）:
  - 呼び出し側が渡す `late`（期限）と `cancel`（不要になった）を linked token で HTTP に伝播。ストリーム受信なのでキャンセルで推論も実際に止まる（コメントに実測値: 非ストリーム ~900ms 待ち vs ストリーム ~27ms）。
  - 期限切れ（遅い）は「休止」扱い: 5 秒間 Zenzai を使わず Mozc/辞書に任せる（`Pause` L60 目安、`IsResting`）。ただし `cancel` 起因は遅さに数えない。
  - 失敗カウント: 応答なし等で `_failures++`、3 回で諦める（`IsAvailable`/`GaveUp`）。期限切れが 1 分続いた場合も諦めてサーバー再作成対象（`GiveUpAfter` L72 目安、issue #2270）。成功でリセット。`ZenzaiHolder`（同フォルダ）が作り直しを担う模様（未読、推測）。
  - 呼び出し側の予算: `EngineConverter.DefaultBudget = 400ms`（`src/Meltype.Core/Conversion/Engines/EngineConverter.cs` L26 目安）。変換全体で予算共有、超過時は辞書の答えを採用。長文は 72 文字チャンク分割（`ZenzaiChunkLimit`）。
- 答えの検証: `IsPlausible`（読みと答えの対応チェック）と `Clean`（EOS 以降・制御文字・私用領域等の除去/棄却）を通らない答えは使わない。文節分割・確定は `EngineConverter` 側。
- モデル/サーバーの場所はコンストラクタ引数（`serverPath`, `modelPath`, `serverRecords`）。既に動いているサーバーへ接続するコンストラクタ（endpoint 指定、テスト/SelfCheck 用）もある。ファイルが無ければ `IsInstalled=false` で無効化されるだけ（必須依存ではない）。

## 2. DevTools の評価コマンド仕様

対象: `src/Meltype.Core.DevTools/Program.cs`（`Main` の switch）。冒頭コメント通り「OS に依存しない Meltype.Core の調査・計測 CLI。どの OS でも動く」。共通: 先頭に `--judge-only` を付けると変換エンジンなし（日英判定のみ）で打つ。打鍵系コマンドは同梱辞書（Meltype.Engine、`meltype.dic`）で変換する（`Henkan` クラス、`Repro.cs` 後半）。Zenzai は環境変数 `MELTYPE_ZENZAI_SERVER` と `MELTYPE_ZENZAI_MODEL` の両方があるときだけ有効（`Henkan` コンストラクタ、`Repro.cs` L330 目安）。学習は無効化された状態で打つ（`Private=true`、前の例の影響を受けない）。

### --eval
- 実体: `Quality.Run()` → `Quality.Print()`（`src/Meltype.Core.DevTools/Quality.cs`）。
- 何を測るか: ハードコードされた例集のカテゴリー別正解率＋外れた例一覧。内訳（目視件数感）: 打鍵例 `Typing` 約 230 件（日本語/曖昧な語/英語/混在/短い語/記号・数字/綴り/大文字。打つキー→Enter 確定結果、文脈 `Before` 付きあり。**テスト用エンジンはかなのまま返すので漢字変換の精度は測らない**＝日英判定・ローマ字処理の品質）、コード行分類 `CodeLines` 約 70 件、入力欄種類 `Focuses` 16 件、文章ファイル判定 `Titles` 5 件、絵文字候補 16 件、もしかして（誤変換訂正）19 件。合計約 360 件。
- 必要な辞書/環境: 組み込み辞書リソースのみ（`CandidateDictionary.Load(null)` 等）。`meltype.dic` も Zenzai も不要（推測: 判定器の既定辞書はアセンブリ埋め込み）。Linux 可（Program.cs 冒頭「どの OS でも動く」）。
- 基準値は `Meltype.Core.Tests` の `QualityTests` が担保（Quality.cs 冒頭コメント）。

### --accuracy
- 実体: `Checks.Accuracy(output, others)`（`Repro.cs` 内 `Checks` クラス L215 目安）。`--accuracy 出力ファイル [相手の版の結果.json …]`。
- 何を測るか: PR チェック「精度の比較」用に、例ごとの結果 JSON を出す（main と PR の結果を外部で比較する前提。単体では合否判定しない）。
  - `kind=quality`: 上記 `Quality.Run()` の全例（ok/detail 付き）。
  - `kind=word`: 期待値なし（ok=null）の「見え方」一覧。`Impact.Words`（`Impact.cs`）が生成: よく使う語の読み（`dictionaries/special/readings.generated.txt` 埋め込みリソース）をローマ字化したもの＋よく使う英単語（`english-words.generated.txt`）＋日本語文中に英単語を入れた合成入力（97 語おき抽出×2 フレーム）。コメント曰く約 5 万語。判定のみ（漢字化しない、Mozc で打つと遅いため）。相手の版の結果ファイルに含まれる word 例も取り込んで同じ土俵で比較可能にする。
- 必要な辞書/環境: 埋め込み辞書のみ。Linux 可（推測: CI の core.yml で実行される前提、Checks コメント参照）。

### --perf（と --zenzai-perf / --perf-compare）
- 実体: `Performance.Measure`（`Performance.cs`）、仕様書 `src/Meltype.Core.DevTools/PERFORMANCE.md`。
- 何を測るか: 固定例文を Meltype キーボードで打ち、1 キー遅延・Space 変換遅延（p50/p95/p99）、段階別時間（変換エンジン呼び出し vs その他）、候補数、変換キャッシュ再利用（cold/warm 交互）、メモリ（マネージドヒープ・ピーク WS・1 キーあたり確保量）を JSON 出力。精度は測らない。OS のフック/TSF/描画は含まない（Core 内のみ）。
- 引数: `--perf 出力ファイル [例文ファイル] [回数=5]`。既定例文 `data/perf-cases.txt`（60 行、英単語混じり文の打鍵列）。`-c Release` 必須（結果 meta に記録）。同梱辞書 `meltype.dic`（環境変数 `MELTYPE_DIC`）が必要。`--judge-only --perf` は判定のみで比較不可。結果 JSON には commit/branch/OS/arch/.NET 版等 meta 付き（git 情報取得あり＝git がある環境前提、無くても動くかは未確認）。
- `--perf-compare 前.json 後.json`: 項目別 前/後/倍率の Markdown 表。
- `--zenzai-perf [読みファイル] [回数=5]`: Zenzai が長い読みを 1 回で変換する時間（読みごと p50/p95、1 文字あたり）。既定 `data/zenzai-perf-cases.txt`。PERFORMANCE.md に「Zenzai を使える Linux で測る」と明記。毎回キャッシュ破棄、打鍵区切り待ち＋推論＋検証込み。
- Linux 可否: 可（PERFORMANCE.md の手順は bash 前提。NativeAOT 版とは時間が一致しない旨の注意あり）。

### --mixed-context
- 実体: `MixedContext.Measure`（`MixedContext.cs`）。`--mixed-context [例ファイル]`、既定 `data/mixed-context-cases.tsv`（相対パスなのでリポジトリルートから実行前提）。
- 何を測るか: 「英単語が決め手になる変換」の評価セットを種類別正解率の Markdown 表で出す。3 指標: A=Mozc（同梱辞書）のみで Enter 確定が期待と一致、B=Zenzai 併用（環境変数で有効化時のみ。Zenzai が答えなかった例があれば例外で止める＝汚染防止）、C=Mozc で Space 変換時、文節ごとに期待表記が候補 10 位以内（`CandidateLimit=10`、候補並べ替えで届く上限）。
- 必要な辞書/環境: A/C は `meltype.dic`、B は追加で llama-server＋zenz GGUF（`MELTYPE_ZENZAI_*`）。予算は DevTools 側で 30 秒（`Henkan.Budget`、bot runner が CPU のみのためアプリの 400ms より長く待つ）。Linux 可（推測: Zenzai 有効化も含め OS 非依存コード）。

## 3. 評価データの場所・形式と学習混入禁止対象

| データ | 場所 | 形式・件数感 |
|---|---|---|
| 品質例 | `src/Meltype.Core.DevTools/Quality.cs` 内 `Typing`/`CodeLines`/`Focuses`/`Titles`＋絵文字・もしかして配列 | C# リテラル。合計約 360 件（目視） |
| 精度比較 word 例 | 生成物（`Impact.cs` が `readings.generated.txt`＋`english-words.generated.txt` から生成） | 約 5 万語（コメント記載）。期待値なし |
| 混在文脈評価 | `src/Meltype.Core.DevTools/data/mixed-context-cases.tsv` | TSV: `打つキー<Tab>期待確定結果<Tab>種類[<Tab>別表記…]`。約 163 行（目視集計: 技術 36/ゲーム 33/日常 37/対照:英語なし 25/対照:英語は無関係 25/表記ゆれ 7） |
| 性能例文 | `src/Meltype.Core.DevTools/data/perf-cases.txt` | 1 行 1 打鍵列、60 件（先頭コメント行あり） |
| Zenzai 性能 | `src/Meltype.Core.DevTools/data/zenzai-perf-cases.txt` | 読みの列（未読、PERFORMANCE.md 記載のみ） |
| 変換ケース TSV | `Typing/ConversionCases/` 配下（`Checks.Verify` コメント言及。場所は `src/Meltype.Core.Tests` 配下と推測、未確認） | 打つキー/読み→期待。`ConversionCaseTests` が実行 |

**学習混入禁止対象（これらを学習データ・辞書チューニングの直接入力にすると評価が無効になる）:**
- `Quality.cs` の全例（Typing/CodeLines/Focuses/Titles/絵文字/もしかして）— --eval と --accuracy quality の正解そのもの。
- `data/mixed-context-cases.tsv` 全行（期待結果・別表記含む）— --mixed-context の正解。
- `data/perf-cases.txt` / `data/zenzai-perf-cases.txt` — 精度評価ではないが、性能最適化の過適合回避のため学習・特殊ケース化は禁止対象とするのが安全（推測・提案）。
- `Typing/ConversionCases/` の TSV（存在確認は未了だが Verify の対象）— テスト正解。
- 注意: --accuracy の word 例は辞書（readings/english-words）から生成されるため、辞書自体の学習利用とは切り分けが必要。word 例の「見え方」を正解として学習すると比較が壊れる（推測）。

## 4. IME 登録・アプリ名・設定保存先（現行値と分離時に変える箇所）

### Windows IME（TSF TIP）登録
- `packaging/meltype-ime.ps1` L15 目安: `$MeltypeImeTip = '0411:{417D801B-A9BD-4C26-BD16-356A825A6998}{21F643F4-72D5-4946-BF70-0A126AB52D05}'`。すなわち言語 0411（日本語）、CLSID `{417D801B-A9BD-4C26-BD16-356A825A6998}`、プロファイル GUID `{21F643F4-72D5-4946-BF70-0A126AB52D05}`。
- 登録先レジストリ: `HKLM\SOFTWARE\Microsoft\CTF\TIP\{417D…}` と `HKLM\SOFTWARE\Classes\CLSID\{417D…}\InprocServer32`（64/32bit 両ビュー、`Test-MeltypeImeRegistered`/`Test-MeltypeImeServer`）。言語リスト追加は `input.dll` の `InstallLayoutOrTip`（`Invoke-InstallLayoutOrTip`）。既定入力方式 override もこの TIP 文字列で判定。
- DLL 配置: `%ProgramFiles%\Meltype\tip\<arch>\MeltypeTip.dll`（stub）＋ `impl\<sha256>\MeltypeTipImpl.dll`、`Register-Tip.ps1`（実体は `native/tip/Register-Tip.ps1`、未読）。アーキテクチャは x64+x86（ARM64 Windows では arm64(ARM64X)+x86）。
- `packaging/setup-ime.ps1`: 薄い入口（`-Source`/`-Uninstall`/`-Explain`）。ログは `%TEMP%\Meltype-setup-ime.log`。昇格は登録処理のみ UAC、言語リストは通常権限。アンインストール時に旧記録 `HKCU:\Software\Meltype` を削除。
- 本体側照合: `src/Meltype.Windows/Tip/TipBuild.cs` — 同梱 `tip` フォルダの impl SHA-256 と照合し別ビルド impl と通信しない。
- **分離時に変える箇所（推測含む）**: 新 CLSID＋新プロファイル GUID の発行（`meltype-ime.ps1` の `$MeltypeImeTip` と GUID 参照箇所、`native/tip/` の `Globals.h`/`Dll.cpp`/`Register-Tip.ps1`/`MeltypeTip.rc` 等に定義があるはず＝未読のため要確認）、`Program Files\Meltype` フォルダ名、`MeltypeTip.dll`/`MeltypeTipImpl.dll` 名、表示名「Meltype」（言語リスト・確認ダイアログ文言）、`HKCU\Software\Meltype`。

### アプリ名・識別子
- 製品名 Meltype、本体 `Meltype.exe`、設定アプリ `MeltypeSettings.exe`（THIRD-PARTY-NOTICES.md 記載）、辞書 `meltype.dic`、ポータブルマーカー `Meltype.portable`（`src/Meltype.Core/Config/AppPaths.cs` L11 目安）。
- `src/Meltype.Core/Config/ProjectInfo.cs`: `SourceUrl = https://github.com/meltype/Meltype`、連絡先メール、版数取得。`src/Meltype.Windows/AppInfo.cs` は版数のみ（アプリ名定数は無し）。
- 環境変数: `MELTYPE_DATA_DIR`（データ保存先上書き）、`MELTYPE_DIC`、`MELTYPE_ZENZAI_SERVER`、`MELTYPE_ZENZAI_MODEL`。
- **分離時**: exe 名・辞書名・環境変数接頭辞・URL・ポータブルマーカー名・名前空間 `Meltype.*`（全プロジェクト、影響大）。

### 設定・学習データ保存先
- `AppPaths.DataDirectory`（`AppPaths.cs` L17-37 目安）: `MELTYPE_DATA_DIR` 上書き > ポータブル版は exe 隣の `data\` > 通常版は `%LOCALAPPDATA%\Meltype`（Linux では `~/.local/share/Meltype` 相当、LocalApplicationData）。旧名 AutoIME からの移行処理あり（`MigrateFromOldName`）。
- データフォルダ内: `config.json`（設定）、`state.json`、`userdict.txt`（ユーザー辞書）、`meltype.log`、`crash.log`（以上 AppPaths）。学習データは `src/Meltype.Core/Ime/LearningData.cs`: `conversions.json`（変換選択）、`languages.json`（日英判定学習）、`phrases.txt`（予測）、`translations.json`、`utility-formats.json`、旧 `fieldmodes.json`。Zenzai の PID 記録は `<data>/zenzai-servers/`。ユーザー辞書用 `dictionaries/` サブフォルダもデータフォルダ内（LearningData.OpenStandalone 言及）。
- **分離時**: データフォルダ名 `Meltype`（最重要: 同居時に設定・学習が混ざる）、ログファイル名、旧名移行処理の削除/変更、`zenzai-servers` フォルダ名（PID 記録の衝突回避。ただし所有者照合があるため実害は小さい、推測）。

## 5. 辞書一覧とライセンス要約

本体ライセンス: `LICENSE` 冒頭は GNU GPL v3（ファイル内 SPDX 表記は `GPL-3.0-or-later`、Copyright 2026 Meltype Contributors）。以下 THIRD-PARTY-NOTICES.md の要点のみ。

### 目録（ファイル数感、目視）
- `dictionaries/words/` 約 100 ファイル: 分野別語彙（general/business/games/ai/linux 等の手作り）＋ `*.generated.txt`（abbreviations/academic/countries/it/laws/loanwords/medical/person-names/propernouns/railways/stations）＋ `wikipedia-*.txt` 約 25 ファイル（作品・配信者名）。
- `dictionaries/special/` 37 ファイル: 判定・候補用の特殊辞書（readings/english-words/translations/meanings/katakana 系/emoji 系/counters/names/kanji-parts/stock-codes/exchange-rates/chemical 系/input-layouts/romaji-azik、english-* 系の判定補助、cheap-zenzai-clone/zenzai-guesses-wrong 等）。
- `dictionaries/engine/` 14 ファイル: 変換エンジン用（english 系、loanwords、modern、propernouns、units、aliases、`weights.txt.br`＝重みバイナリ）。

### ライセンス区分と学習データ利用の可否感（法的助言ではない、推測含む）
- **GPL-3.0-or-later（本体と同条件で使える）**: `dictionaries/` の手作り辞書の大半（NOTICES「そのほかの辞書」）、`vrchat.txt`。学習に使う場合、派生物（モデル/データセット配布時）の GPL 義務に注意。
- **CC BY-SA 4.0（表示＋継承が必要、注意）**: JMdict 由来（translations/readings/readings-rare/katakana/loanwords/abbreviations/katakana-spellings/kanji-parts。EDRDG）、Wikipedia 由来（`wikipedia-*.txt`、`voice-synthesis.txt` の一部、`wikipedia-qualifications.txt`）、Wiktionary 由来（meanings）、IDiME（it.generated）、NBDC 科学技術用語（academic.generated）、zenz モデル自体（zenz-v3.2-small、CC BY-SA 4.0）。学習データに混ぜると継承条件が波及しうるため、データセットのライセンス設計で分離・明記が必要。
- **GPL-2.0-or-later（Meltype では GPL-3.0-or-later で使用）**: SKK 辞書由来（stations/propernouns/person-names/names.generated、Mozc-UT の skk-jisyo）。
- **表示のみで比較的緩い**: SCOWL 由来 english-words（許諾文＋部分的に PD）、Unicode CLDR 由来（emoji-cldr、countries。Unicode-3.0）、ECB 為替レート（出典明記）、EDINET 証券コード・e-Gov 法令（公共データ利用規約＝CC BY 4.0 互換）、JMED-DICT-mini 医療（CC BY 4.0）、benizara 由来配列（input-layouts 一部・romaji-azik、MIT）、CMUdict（生成時照合のみ、BSD 系）。
- **変換辞書 meltype.dic の中身（同梱物、リポジトリ外生成）**: Mozc 辞書（BSD-3-Clause＋IPAdic/ICOT/沖縄辞書条件）＋ Mozc-UT 6 辞書（人名/地名/SudachiDict/NEologd は Apache-2.0 系、edict2 は CC BY-SA 4.0、skk-jisyo は GPL-2.0-or-later）。counters.generated も Mozc/IPAdic 由来。学習に meltype.dic 由来データを直接使う場合はこの混在条件がそのまま付く。
- **その他同梱**: llama.cpp MIT、.NET MIT、Avalonia 等 MIT、Zen Maru Gothic OFL 1.1、VC ランタイム再頒布可。化学物質リストは PubChem（NIH 条件）＋Wikidata CC0。
- 商標注意: 固有名詞辞書の製品名・会社名は各社商標（NOTICES 明記）。

### 学習データに使うなら（提案・推測）
- 安全側: 手作り GPL 辞書＋SCOWL/CLDR/CC BY 系（表示を付ければ継承なし）。
- 要設計: CC BY-SA 群（JMdict/Wikipedia/Wiktionary/zenz）と GPL 群は、学習データセット／モデルの配布ライセンスを GPL-3.0-or-later または CC BY-SA 互換に寄せる前提で使う。CC BY-SA 4.0 は GPLv3 と互換（NOTICES にも記載）だが、逆方向（GPL→CC BY-SA）は不可のため、混在させるなら GPL 側に寄せるのが無難。
- 評価データ（§3）はライセンス以前に混入禁止。
