# Phase 0 調査報告: Meltype 現状と競合

対象: https://github.com/meltype/Meltype main `419986efd`（clone時出力）。詳細: phase0-a-detection.md / phase0-b-platform.md / phase0-c-priorart.md。

## 0. 実測の前提（2026-12-29、ユーザー承認後に実施）
- 対象: main `419986efd`、作業ブランチ `meltype-jaen`。VM: Ubuntu 24.04.5 LTS x64、4 processors、.NET SDK 11.0.101 / runtime 11.0.1、Release ビルド（警告0・エラー0）。
- `meltype.dic` は CI の `.github/actions/build-dictionary` と同じ手順で生成（Mozc commit は `native/mozc/MOZC_COMMIT` 固定、Mozc-UT 6辞書は SHA-256 照合済み）。生成物 70MiB、2,255,135 readings / 3,102,231 entries。生成物はコミットしない。
- 生出力は `docs/jaen/baseline/`（eval.txt / mixed-context.txt / perf.json / perf2.json / perf-judge-only.json）。`--accuracy` の JSON は 46MB のため repo に入れず、SHA-256 `b0ddc56e7d3f2dfa6dc4dc8aecfc7aaa3ce5a45838da09110b62b1492db198ab` と件数だけ記録する（再生成コマンドは §5）。生成した meltype.dic の SHA-256 は `139a63552102713ff512c06451495c999e52b47c0b998e5307a3cd926320e1c8`。
- 未検証: Windows 実機の遅延・メモリ、Zenzai 併用（B列、llama-server+zenz モデル未配置）、GPU。VM の数値は相対比較用で、絶対値は Phase 5 実機で再測する。

## 1. 現行の日英判定
- 経路: `TextSegments.Segments/SegmentAlternatives`（Conversion/TextSegments.cs）→ `CompositionDetector.SegmentAlternatives`（Core/Detection/CompositionDetector.cs:78-110）→ `LanguageDetector.ReadWords(raw, DetectionOptions, IDetectionMemory)`（Engine/Detection/LanguageDetector.cs:105）→ `LanguageSegments.Of(KeyReading)` で `CompositionSegment(IsEnglish,Kana,Raw)` 列。
- 方式: 打鍵列全体を1つの格子にし、日本語辞書語（meltype.dicのコスト+品詞接続）と英語語（カタカナ語/ラテン表記コスト由来、Common5000/Ambiguous6000/Rare6700、500=e倍）を同時分割+判定して最安経路を取る（KeyLattice.cs ~975行、KeyConnections.cs）。前文脈（キャレット前最大40字再読）、英文開始/終了コスト、空白後割引、長文は44キー尾部だけ増分再探索、直近キャッシュあり。
- 別案: k-bestでなく英語±4000/lone-n±4000のバイアス再探索4方向+全ローマ字案（CompositionDetector.cs:22-27,99-115）。jaenも別案生成が要る（設計論点）。
- モード: Auto / JapaneseFirst（大文字始まりだけ英語）/ JapaneseOnly。jaen置換対象は主にAutoの判定。JapaneseFirst/Onlyは設定仕様として残す判断が要る（未決事項）。
- 旧格子 `ReadingLattice.cs`(~1490行)+`LinkWeights.cs` は現行経路で未使用の可能性（呼び出し元未確認、DevTools/テスト要全数確認）。削除候補だが断定しない。
- 曖昧語: 固定表でなくコスト競合+文脈+学習。sushi=Ambiguous英語 vs すし辞書コスト。to/no=助詞低コストが日本語文中で勝ち、英文中ノード+前文脈で英語化。1文字a/iはさらに厳格。

## 2. 温存処理（4層、jaenでも残す）
1. SigilWordパススルー: 行頭/空白後の `/ $ @`+名前は変換ボックスに入れず直接渡す（補完用）。
2. ProtectedSpanScanner: URL/パス/メール/メンション/emoji/LaTeXを保護区間化、別案なし。
3. IsOpaqueToken: `_`/`://`/@/16進色等は全体1英語区間。
4. VerbatimWords（格子内）: /command・$skill・@name・:emoji:・www.・ファイル名等をコスト0 Verbatimノード化。ドメイン/ファイル名/英数字型番/笑いw/lone-n/未完成読み/技術語+するも格子内候補。

## 3. ユーザー修正学習（残す）
- `LanguageMemory`（Core/Detection/LanguageMemory.cs）: `%LOCALAPPDATA%\Meltype\languages.json` に `{word:{English,Used,Count,Explicit}}`、上限3000、遅延保存、他プロセス変更再読込、JSONソース生成（NativeAOT）。
- トリガ: F10/F6等の明示修正、候補選択。逆修正で忘却。よく使う日本語(sushi等)と非明示2文字語(to/no)は英語化に2回必要。
- 反映: `IDetectionMemory.Lookup` を格子が候補ごとに引き、学習側をほぼ強制。jaenはこの上書きを後処理（または入力特徴）で必ず効かせる。
- ユーザー辞書一覧 english.txt/propernouns.txt/japanese.txt と EngineUserWords も判定に効く。

## 4. Zenzai連携・競合（動作面）
- `ZenzaiConverter`: llama-server別プロセス、`-ngl 0`（CPUのみ）、`-t min(cores,4)`、`--poll 0`、port 0、APIキー乱数、Job Object+PIDファイルで残存防止、予算400ms、期限切れ5秒休止、失敗3回で諦め。モデル zenz-v3.2-small Q5_K_M（CC BY-SA 4.0）、llama.cpp MIT。
- 競合論点: jaenがCPU推論ならZenzai（CPU最大4スレッド）と打鍵ごとに競合しうる。jaenはキーthreadで待たせず背景推論+最新結果のみ採用、スレッド数は1（または2上限）、Zenzai予算400msを圧迫しないこと。jaenがGPU推論ならZenzaiとは資源が分かれるが、VRAM常駐・電力・ドライバ初期化・他アプリ（ゲーム等）との競合が増える。MozcはMeltype.Engine（in-process meltype.dic）で別プロセス競合なし。本家との同時インストール競合はIME登録/データフォルダ/名前付きパイプ/自動起動/更新経路の分離で回避（§6）。実機同時実行検証はPhase 5。

## 5. ベースライン実測（2026-12-29、VM、Release、meltype.dic あり）
実行コマンド（`MELTYPE_DIC` に生成した meltype.dic を指定）:
`dotnet run -c Release --project src/Meltype.Core.DevTools -- --eval` / `--accuracy <出力.json>` / `--perf <出力.json>`（2回）/ `--judge-only --perf <出力.json>` / `--mixed-context`

- `--eval`: **387/387（100.0%）**。内訳: 日本語67/67、曖昧な語8/8、英語51/51、混在88/88、記号・数字12/12、短い語9/9、綴り12/12、大文字8/8、コードの行76/76、入力欄の種類16/16、文章ファイル5/5、絵文字16/16、もしかして19/19。文書基準は全体95%以上・各80%以上。漢字精度は測らず判定・ローマ字品質。
- `--accuracy`: quality **387/387**、期待なし word **226,473件**（文書の「約5万語」は現行版では増えている。実測を正とする）。word の見え方は jaen 置換時の差分比較の土台になる（新規外れ判定は quality 側）。
- `--perf`（例文60×5回、1キー cold、n=5600）: 1回目 p50 0.345 / p95 1.405 / p99 2.780 ms、2回目 p50 0.339 / p95 1.346 / p99 2.558 ms。key warm p95 1.019/1.020 ms。変換 cold p95 5.986/5.596 ms、warm p95 4.076/3.950 ms。ピークWS 275.2/270.5 MB、マネージドヒープ終了時 56.8 MB、確保量 62.9 KB/key。
- `--judge-only --perf`（変換エンジンなし、判定のみ）: 1キー cold p50 0.282 / p95 0.846 / p99 1.307 ms、warm p95 0.826 ms。ピークWS 237.1 MB、ヒープ 25.1 MB、確保量 51.8 KB/key。判定+区間化が1キー遅延の主部で、変換エンジン分は p95 で約0.5ms。
- `--mixed-context`（164件、B=Zenzai未配置のため未測）: 技術37件 A 81.1% / C 94.6%、ゲーム33件 A 72.7% / C 97.0%、日常37件 A 94.6% / C 94.6%、対照:英語なし25件 A/C 100%、対照:英語は無関係25件 A 88.0% / C 96.0%、表記ゆれ7件 A/C 100%。A全体は 143/164 = 87.2%、C全体は 158/164 = 96.3%（表からの換算）。
- 注意: VM（4コア共有）は実機より遅い/ぶれる。p99・max は外れ値が大きく（key cold max 40-50ms）、合格判定は p50/p95 と複数回中央値で見る。

## 6. IME登録・名前・保存先（現行値）
- TIP: `0411:{417D801B-A9BD-4C26-BD16-356A825A6998}{21F643F4-72D5-4946-BF70-0A126AB52D05}`（packaging/meltype-ime.ps1）。DLL `%ProgramFiles%\Meltype\tip\<arch>\MeltypeTip.dll`、本体 `%LOCALAPPDATA%\Programs\Meltype`、データ `%LOCALAPPDATA%\Meltype`（config.json/state.json/userdict.txt/languages.json/conversions.json等、AppPaths.cs/LearningData.cs）。環境変数 MELTYPE_DATA_DIR/MELTYPE_DIC/MELTYPE_ZENZAI_*、名前付きパイプ（TipServer）、HKCU\Software\Meltype。
- 分離必須: 新CLSID+新プロファイルGUID、表示名、Program Files/Programs/データフォルダ、exe/DLL名、パイプ名、環境変数接頭辞、自動起動・更新URL、旧名移行処理。

## 7. 辞書とライセンス
- 本体 GPL-3.0-or-later。手作り辞書の大半GPL。CC BY-SA 4.0: JMdict由来（readings/translations/katakana等）、Wikipedia由来、Wiktionary meanings、IDiME、NBDC、zenzモデル。GPL-2.0-or-later: SKK由来。緩い: SCOWL english-words、CLDR（Unicode-3.0）、CC BY（医療/公共データ）、MIT（benizara配列）。meltype.dicはMozc(BSD-3+IPAdic等)+Mozc-UT6辞書（Apache/CC BY-SA/GPL混在）。
- 学習利用方針案: 出典ごとに台帳化。CC BY-SAとGPL混在データで学習するなら配布はGPL-3.0-or-later側に寄せ、表示・継承を満たす。評価データはライセンス以前に混入禁止。
- 学習混入禁止: Quality.cs全例、mixed-context-cases.tsv全行、ConversionCases TSV、perf/zenzai-perf例文（過適合回避）。--accuracy word例の「見え方」を正解として学習しない。

## 8. 先行例・競合（Web、一次URLはphase0-c参照）
- 直接先行例はMeltype本家のみ確認。研究: TypeAny（IME振り分け96.7%）、ローマ字外国語検出（辞書照合・単語単位）、code-switching言語同定（空白前提・単語単位CRF、F値85-98.9%）。空白なし文字単位タグ付けは空白地帯。
- Mozc/Google・SKK・ATOKはモード/人間指定/Shift合図前提で自動判定でない（MS IME等は一次情報なし・未確認）。
- Zenz: 最小でも31.2M（v3.5-xsmall）、GGUF+fork llama.cpp、生成タスク。jaen≤1Mとは1桁以上違い、学ぶのはローカル完結と推論回数制御のみ。
- 推論: 自前C#（TCN/BiGRU+CRF、150-260k params試算）が配布・NativeAOT・遅延で本命。ONNX Runtimeはnative 16-18MB級（カスタム約4MB）、DirectML保守モード、NativeAOT公式対応未確認。llama.cppは生成LM用で構造不一致。GPUはこの規模では転送が勝つ見込み（推定、要実測）。

## 9. 本家AGENTS.md要約（指定パス）
- 方針: 状態マシン/代数的データ型/疎結合/純粋関数/SSOT/fail-fast/Parse don't validate/YAGNI。プラットフォームに任せられるものは管理しない。
- 機能削除・既定変更はオーナー(yksr-melt)合意Issue必須（本依頼は独立フォークのため対象外と依頼文に明記。ただし派生明記と移行先説明は設計に含める）。
- 構成: 判定はCore ImeHost、フロントはImeEvent/ImeOutput。namespace参照方向 Ime→Composition→Conversion→Detection/Learning/Dictionary/Notation/Rewriting→Libraries。Detection等どうしは参照しない。
- 暗黙知: Mac/LinuxはNativeAOT（reflection禁止、JSONソース生成）、キーthreadで待機/I/O禁止、ImeHost単一thread前提、TIP DLLはアプリ権限で動くため外へ抜ける操作を置かない、設定/学習は旧版互換。
- コード: シンプル優先、症状入力形のif追加禁止、同じ機能に複数経路禁止、新規ファイルにGPL-3.0-or-later+Meltype Contributorsヘッダ、コメントは読めない理由を必ず書く。
- 判定修正時: 報告例+偽陽性になりそうな似た入力をテスト追加、ConversionCasesに新TSV、満たせない期待は*.skip.tsv。
- ビルド/テスト: dotnet build Meltype.sln、Core.Tests（Linux可）、DevTools --eval/--repro/--segments、--perf/--accuracy比較手順、mise install必須。

## 10. 評価データ棚卸し（補完）
- Quality.cs（DevTools）387件 + QualityTests.cs基準（全体95%/各80%）。
- mixed-context-cases.tsv 164行（DevTools/data/）。
- Typing/ConversionCases/*.tsv 約110ファイル（.skip.tsv含む、Mozc変換結果まで確認、ConversionCaseTests）。
- Typing/Cases/<テーマ>/*.tsv（判定だけで確定、TypingCaseTests）: 84ファイル、コメント・空行を除く736行（2026-12-29集計）。
- Quality/配下: ImpactTests/InputCoverageTests/KeySequenceFuzzTests。Typing/配下にSegmentationTests/ScoredSegmentationTests/ReportedMisdetectionTests/LanguageLearningTests/ProtectionTests等、判定仕様テスト多数。
- perf-cases.txt 60件、zenzai-perf-cases.txt。
- 上記すべて学習混入禁止（.skip.tsvも含む。skipは「今満たせない理想」であり学習で解いても評価に使うな）。
- 注: phase0-cのMeltype USAGE URLは yksr-melt/Meltype 表記だがclone元は meltype/Meltype。移転/改名の可能性、一次確認は未実施（未確認）。

## 11. ベースライン実測後の扱い
実測完了（§5）。設計の合格ライン絶対値は phase1-design §11 でこの実測に基づいて確定した。残る未検証は Windows 実機・Zenzai 併用・GPU で、Phase 5 で測る。

## 12. docs/dev/DEVELOPMENT.md 要約（指定パス）
- 構成: Core（共通の判断）/ Engine（meltype.dic 変換+判定）/ Base（契約）/ Windows / Core.CApi（NativeAOT）/ Settings・Setup（NativeAOT）/ mac・linux・tui・android。判定・変換の詳細は §1-4。
- ビルド: .NET 11 SDK 必須（mise.toml で dotnet 11 / node 26 / pnpm 12 固定）。Windows は Install-Meltype.ps1（VS C++ + rustup で TIP DLL）。Linux/macOS は Core とテストが動く。
- テスト/計測: `dotnet test --project src/Meltype.Core.Tests`、DevTools の --eval/--repro/--mixed-context/--perf（-c Release、meltype.dic 必須、--judge-only で判定のみ）、--accuracy は PR「精度の比較」用で meltype.dic 不要。品質基準は全体95%・各80%、新規外れで PR 失敗。
- 辞書: meltype.dic は Mozc データ+Mozc-UT+dictionaries/ から --build-dictionary で生成（§0の手順）。Zenzai は環境変数 MELTYPE_ZENZAI_SERVER/MODEL があるときだけ有効。
- 配布: Build-Package.ps1、同梱ランタイム削減（runtime-closure+selftest）、%LOCALAPPDATA%\Programs\Meltype、IME登録は管理者権限。変更後の確認は dotnet format / 静的解析（警告0）/ ライセンスヘッダ検査。
