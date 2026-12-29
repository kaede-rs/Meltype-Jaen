# Meltype-Jaen Phase 0-1 Ledger

開始: 2026-12-29 JST. Clone先 ~/workspace/meltype-jaen (main 419986efd 時点, clone出力より)
制約メモ: 当初は実行リスクチェックのためテキスト閲覧のみだったが、2026-12-29 にユーザーが clone 内コードの実行・ビルド・テスト・git操作を明示承認。成果物は repo内 docs/jaen/ へ移した。ユーザー決定: GPUがあればGPU・fallbackは失敗時のみ、確定時は推論を最大5ms待つ、JapaneseFirst/JapaneseOnly維持、CC BY-SA辞書は台帳付きで学習に使う、モデル構造最終決定はPhase 3比較後（TCN本命）。

## Phase 0 完了条件
- 指定パス読解の証拠つき要約: 現行日英判定、/command・URL温存、ユーザー修正学習、Zenzai連携(llama-server -ngl 0)、IME登録・アプリ名・設定保存先、辞書とライセンス一覧
- 本家ベースライン: --eval/--accuracy/--perf をVMで動く範囲で実行し正解率・遅延・メモリ記録。動かないものは理由と未検証明記、代替は推定と明記
- 競合・先行例: Web調査、一次情報URLつき比較。動作面競合は設計論点として整理（実機はPhase5）
- 評価データ（品質テスト、mixed-context-cases.tsv）の場所・内容把握、学習混入禁止の記録

検証方法: ファイル引用（パス:行/シンボル）、実行コマンドと出力（実行不可の場合はその旨）、Web一次URL。

## Phase 1 完了条件
- 設計ドキュメント1本: モデル構造比較と推奨、推論組み込み比較（ONNX/llama.cpp/自前、GPU+CPUフォールバック、NativeAOT/reflection回避、キーthread非待機）、曖昧語文脈判定、消す/残すコード一覧（ファイル単位）、名前/IME ID/設定分離、GPL維持・派生明記、合格ライン数値（Phase0ベースライン比）、Phase2-5計画
- 汎用AGENTS.md組み込み（本家を消さず追記、衝突優先順位）。実追記は実施済み（コミット 211ac7ec4）
- 未決事項は承認時決定として明示+推奨案

## 進捗・採点記録
- Phase0開始: clone済、AGENTS.md/DEVELOPMENT.md/THIRD-PARTY-NOTICES.md/Detection目録 読了
- Phase0採点1回目: 76/100 不合格（完了32/40、検証18/25。ベースライン実測なし、AGENTS要約・評価棚卸し欠落）
- 修正: phase0-report §9-11追加（AGENTS要約、評価棚卸し、未測の扱い）。ベースラインは実行承認待ちで修正不可。
- Phase0採点2回目: 83/100 不合格（重大1件=ベースライン実測なしと推定）。実行承認なしには修正不可のため、Phase0は未合格のまま。Phase1設計は「暫定・承認待ち」として作成し、合格扱いしない。実測後にPhase0再採点→Phase1確定。
- Phase1採点1回目: 71/100 不合格（重大3件）。修正: phase1-design §10追加（GPU具体化、入力全形、失敗時、削除前提、AGENTS追記文、合格ライン確定方法）
- Phase1採点2回目: 81/100 不合格（重大1件=GPU方針の設計内矛盾）。修正: §1/3/7/9をGPU既定・CPU fallbackに統一。
- Phase1採点3回目: 78/100 不合格。3回不合格のため規則通り止めて相談。主因はベースライン実測なし（検証証拠不足）と推定。実行承認後に実測→Phase0/1再採点が次の一手。
- 成果物: ledger.md / phase0-report.md / phase0-a/b/c / phase1-design.md（すべて ~/workspace/meltype-jaen-notes/）。repo内コミットなし（git禁止のため）。clone ~/workspace/meltype-jaen main 419986efd。
- 承認後（2026-12-29）: ブランチ meltype-jaen 作成、.NET SDK 11.0.101 で DevTools Release ビルド成功（警告0）、meltype.dic 生成（CI手順、Mozc-UT SHA-256照合）、ベースライン実測完了（phase0-report §5、生出力 docs/jaen/baseline/）。--eval 387/387、--accuracy quality 387/387・word 226,473件、--perf 1キーcold p95 1.405/1.346ms（2回）、judge-only p95 0.846ms、--mixed-context A 143/164・C 158/164（BはZenzai未配置で未測）。
- Phase1設計改訂: §11追加（GPU経路確定=ORT DirectML EP 1.24系・opset20以下・Windows層に隔離、非待機機構、温存/学習の強制適用と再分割規則、数値試算、合格ライン確定値、CC BY-SA重みの扱い）。遅さによる自動CPU固定は削除。
- Phase0再採点（承認・実測後）: 88/100 合格（完了36/40、検証22/25、品質16/20、競合・ライセンス14/15、重大0件）。指摘対応: DEVELOPMENT.md要約追加（report §12）、件数確定（387件/164行、Typing/Cases 84ファイル736行）、accuracy/dic の SHA-256 記録、phase0-a/b/c 冒頭に旧前提の注記。
- Phase1再採点1回目（承認・実測・§11改訂後）: 84/100 不合格（完了34/40、検証22/25、品質16/20、競合・ライセンス12/15、重大1件=遅さによるCPU切替の残文）。修正: §10残文削除と§10/§11優先関係明記、タイムアウトは失敗に数えないと明記、再描画イベント経路、GPU数値ゲート（暫定確定≤1%・結果遅れp95≤50ms）、受容野と前文脈符号化の整合、入力射影込みparams再試算、判定単体指標の標本定義、配線（MeltypeRuntime注入）と分離細部（自動起動・NOTICES・配布増分の承認事項化）。
- Phase1再採点2回目: 88/100 合格（完了36/40、検証22/25、品質17/20、競合・ライセンス13/15、重大0件）。指摘のうち軽微なもの（本文の旧数値・§7旧案注記・分離一覧への Setup.Core/Register-Tip.ps1 追記・GPU常駐上限目安128MB・境界F1定義とテンプレート分割・初回打鍵/リセット時の規則・data-ledger.md 雛形・meltype.dic の gitignore）は修正済み。Phase 1 はユーザー承認待ちで停止し、Phase 2 には進まない。
