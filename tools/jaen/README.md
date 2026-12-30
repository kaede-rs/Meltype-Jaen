# jaen 学習データ生成と学習（Phase 2〜3）

日英判定モデル jaen（分類型・文字ごとタグ付け TCN+CRF、設計は
`docs/jaen/phase1-design.md` §11）の学習・評価データを、本家辞書の語彙と
文型テンプレートから合成する。温存処理（URL・/command 等）と学習上書きは
モデルの外側なので、データは英字列の日英判定に集中する。技術語+する
（pushshita 型）はモデル担当として含め、笑い w は後処理、lone-n は読み側
仕様のため含めない。

出典とライセンス、評価データとの分離は `docs/jaen/data-ledger.md` が正本。

## 生成手順

```sh
python3 tools/jaen/generate.py            # data/*.jsonl と stats.json を作る
python3 tools/jaen/verify.py              # 分割・形式の独立検証
python3 tools/jaen/contamination.py       # 評価データ混入チェック（証拠を残す）
python3 tools/jaen/test_contamination.py  # 混入チェックの fixture 自己テスト
python3 tools/jaen/baseline.py            # 本家判定器の基準値（下記）
```

- Python 標準ライブラリのみ。seed 既定 `20261229` で再現可能
  （再生成で同一 SHA-256 を確認済み）。生成実測約 14 秒。
- 生成物 `data/` は合計約 61MB のため `.gitignore` で除外し、repo には
  入れない。件数・分布・SHA-256 は `stats.json` に残す。

## 形式

1 行 1 例の JSONL（UTF-8）。

```json
{"context_before": "tooth mexico echo stegodon ", "flags": ["variant:mixed"],
 "id": "train-000000", "keys": "kabukiwogaishita",
 "labels": "JJJJJJJJJJJJJJJJ", "split": "train", "template": "tr-amb-01",
 "vocab": ["ambig:kabuki", "がいする", "tooth", "mexico", "echo", "stegodon"]}
```

| フィールド | 内容 |
| --- | --- |
| `id` | 分割内の連番（contrast は `contrast-NNNNNN-ja/en`） |
| `split` | `train` / `heldout` / `contrast` |
| `keys` | 打鍵列（英字・空白・数字・記号）。本家判定器へそのまま入力できる |
| `labels` | `keys` と同じ長さの文字ごとラベル。`J`=日本語、`E`=英語、`-`=literal（空白・数字・記号。前処理で確定する位置） |
| `template` | 文型 ID（分割ごとに専用） |
| `vocab` | 使った内容語彙（日本語はかな読み、英語は小文字形、曖昧語は `ambig:` 付き）。分割検証用 |
| `context_before` | キャレット前の確定済みテキスト（形式 v2、Phase 3 で追加）。空・日本語で終わる・英語で終わる・記号で終わる形を混ぜる。contrast は組の両側で同じ中立な前文脈 |
| `flags` | `typo` / `digit` / `capitalized` / `variant:kunrei` / `variant:mixed` |
| `pair_id`, `target`, `target_kind`, `target_lang` | contrast のみ。同じ綴りの曖昧語を日/英両文脈で打ったペア |

モデル用タグ（B-J/I-J/B-E/I-E）は `labels` の連続区間から機械的に作れる。
`-` の位置はマスクする。

ハイフンの規約: 打鍵列中の `-` が常に literal とは限らない。長音「ー」を
`-` で打った位置は日本語区間の一部なので `J` ラベル、英単語内のハイフン
（`well-known` 型）は英語区間の一部なので `E` ラベルが付く。空白・数字・
記号など前処理で確定する位置だけが literal の `-` ラベルになる。Phase 3 の
マスクは打鍵文字ではなくラベルで決めること（`-` ラベルの位置だけをマスクし、
`J`/`E` ラベルの `-` は学習・採点対象に含める）。

形式 v2（Phase 3、2026-12-30）: v1 に `context_before` を追加して
再生成した。担当（model／前処理マスク／後処理／読み側）メタデータは
含まない（担当分けはラベルと設計 §11.3 で決まる）。前文脈の語彙も
分割専用プールから引くため語彙分割は壊れない。混入チェックは
`context_before` も同じ基準で検査する。

## 規模と分割

| 分割 | 件数 | 文型数 | 平均長 | ラベル文字比 J/E/- |
| --- | ---: | ---: | ---: | --- |
| train | 200,000 文 | 44 | 23.9 字 | 68.9% / 28.6% / 2.6% |
| heldout | 12,000 文 | 20 | 28.5 字 | 66.6% / 29.9% / 3.6% |
| contrast | 2,500 組（5,000 文） | 15 | 20.0 字 | 52.1% / 40.2% / 7.7% |

train 規模の判断: 目安 10 万文に対し、生成 14 秒・約 42MB と現実的な
範囲で語彙カバーを優先し 20 万文とした。

分割の分け方:

- 語彙: 内容語彙を語ハッシュで train 76% / heldout 12% / contrast 12% に
  分ける。同じ語はどの辞書から来ても同じ分割に入る。heldout 専用語彙は
  train に現れない（`verify.py` が全例の `vocab` で機械的に確認する。
  実使用の相異なる内容語彙は前文脈語彙含みで train 127,087 語、heldout 11,005 語、
  contrast 3,563 語で、分割間の重なり 0）。
- 文型: 文型 ID は分割ごとに専用で、重なり 0（同上）。
- seed: 分割ごとに seed を分けて生成する。
- 共有するもの（例外として明記）: 助詞・活用語尾・英語機能語などの文法
  要素と、曖昧語そのもの（contrast の対象語は train でも両ラベルで
  学習する。対象語まで分けると文脈判定の評価にならないため）。

## 中身

- 日本語文 + 英単語混在: 助詞接続（`githubnipushshita` 型）、技術語+する
  の活用（する/した/して/しない/します/したい/している等）、固有名詞形
  （GitHub/iPhone 型の正形大文字）、文頭大文字。
- 英語文: 空白あり中心、一部空白なし。固有名詞・略語の大文字形を含む。
- 曖昧語の対照: 同じ綴りで文脈だけ違う日/英ペア 2,500 組。
  内訳は romanized-japanese 由来 885 組、読みと英単語が一致する同綴語
  （sushi 型のほか same/made/take 等）736 組、短い機能語
  （to/no/so/do/go）879 組。相異なる対象語 128 語。
  train 側にも曖昧語を両ラベルで入れる（文型 tr-amb-*）。
- 打ち方揺れ: ヘボン 55% / 訓令 15% / 混在 30% の文単位スタイル。
  si/shi・ti/chi・tu/tsu・hu/fu・zi/ji・di/ぢ・du/づ、nn/n（母音・y の前は
  nn、b/p/m の前は m も）、ltu/xtu/ltsu/xtsu、長音 ou/oo/oh・ei/ee、
  ー の母音重ね/`-`、促音の子音重ね。揺れスタイルの例は train の 45.0%。
- タイプミス: train 15.7% / heldout 14.4% / contrast 5.9% の例に
  隣接キー・脱落・重複・入替を 1〜2 件。ラベルは意図した言語のまま。
- 数字混じり: 約 3%（前処理担当のため最小限）。ラベルは `-`。
- 大文字始まり: train 19.6%（英文・固有名詞始まり中心）。

語彙の出典プール（件数はフィルタ後）: 日本語は readings 系
（ja_common 17,595、ja_verb 1,589、ja_iadj 316、ja_katakana 40,787、
ja_rare 96,608）と words 系（ja_words 2,309）。英語は en_common 2,680、
en_tech 897、en_scowl 158,849、en_spelling 1,006（words 系 SPELLING）、
en_proper 567。曖昧語は romanized 131 語 + 同綴語 63 語 + 短い機能語
5 語で、かな対応が取れるものは 124 語（tokyo のように日本語として
打つ綴りが違う語は対照対象から外れる）。

## 混入チェック結果

評価データ（Quality 全例・mixed-context・ConversionCases・Typing Cases・
perf 例文 2 種、`.skip.tsv` 含む）2,593 件に対し、正規化形
（小文字化＋英数字以外を除去）で完全一致・両方向の部分文字列
（短い側 8 文字以上）を検査し、ヒット 0。生成時に除去した候補は
train 2,360 件、heldout 143 件、contrast 45 件。
詳細と閾値の理由は台帳、証拠は `contamination-report.json`。

実データ評価セットは `tools/jaen/real-eval/` に置く（個人データのため
`.gitignore` 済み、コミットしない。設計 §12.4）。`contamination.py` は
同ディレクトリの `*.jsonl`（keys / intended / context_before）・`*.tsv`
（1 列目）・`*.txt`（1 行 1 例）があれば混入チェック対象に含め、無ければ
スキップしてレポートの `real_eval` にその旨を記録する。現時点では未受領で
スキップ中（`contamination-report.json` の `real_eval.skipped: true`）。

混入チェック自体の fixture 自己テストは `test_contamination.py`
（完全一致・正規化一致・評価⊂生成・生成⊂評価・短い完全一致を検出し、
無関係文字列と閾値未満の断片を検出しない 10 ケース、2026-12-29 実行で
10/10 通過）。カテゴリ別目視 100 件の記録は `visual-check.md`。

## 本家判定器の基準値

DevTools の `--segments-batch`（stdin で「打鍵列<TAB>前文脈」を受け区間列を
返す）を使い、`baseline.py` で heldout 12,000 文と contrast 5,000 文の
全件を、jaen と同一入力セット・同じ採点コード（`metrics.py`）で測る。
主指標は正解区間再現割合と対照組単位正解率、補助指標は文全体一致と
個別件対照正解率。

前提: DevTools ビルド済み + .NET ランタイム + `MELTYPE_DIC` に
`native/dictionary/meltype.dic` を指すこと。全件で約25秒。
MELTYPE_DIC 未設定等で全件失敗した場合は既存の `baseline-report.json` を
上書きしない。レポートには本家コミット（`upstream_commit: 419986efd`）と
`meltype.dic` の SHA-256 も記録する。

実測（2026-12-30、VM、証拠は `baseline-report.json`）:
heldout 境界F1 0.8836（P 0.8162 / R 0.9632）・区間再現 0.9251・
文全体一致 0.8281。contrast 区間再現 0.9492・文全体一致 0.8742・
対照正解率 組単位 0.8786（2,068組）・個別件 0.9353（4,527件、除外473件）。
contrast の各例は単一言語で正解境界が無く、F1 は定義できない
（レポートでは `boundary_f1: null`）。

## 限界（Phase 3 で見ること）

- 合成文は文型テンプレート由来で、語の組み合わせは意味的に不自然なもの
  を含む。境界判定には使える想定だが、実入力の分布とはずれる
  （phase1-design.md §11.5 の限界と同じ）。
- heldout は語彙・文型とも未見なので、本家判定器・jaen とも実入力より
  厳しい条件になる。基準値はこの条件での比較に使う。
- 曖昧語の対象語は 128 語に限られる。実入力で問題になる同綴語が
  増えたら、評価例そのものではなく似た対照例を足す。

## 学習・評価・書き出し（Phase 3）

```bash
python3 -m venv tools/jaen/.venv
tools/jaen/.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
tools/jaen/.venv/bin/pip install numpy onnx onnxruntime
tools/jaen/.venv/bin/pip install fugashi unidic-lite sudachipy sudachidict_core  # 実コーパス用 (学習時のみ)
tools/jaen/.venv/bin/python tools/jaen/train.py --arch tcn --epochs 4 --lr 1e-3 --augment 40000
tools/jaen/.venv/bin/python tools/jaen/evaluate.py --arch tcn
tools/jaen/.venv/bin/python tools/jaen/export.py --arch tcn
```

seed は既定 20261229。`--augment` は疑似単語（文字2-gramマルコフ鎖で生成した
英単語・ローマ字形状）を epoch ごとに足す件数。`--easy-keep` は ja/en のみの
例を epoch ごとに残す割合（既定0.4）。比較対象は `--arch transformer|bigru|crf`。
出力は `tools/jaen/checkpoints/<arch>.pt` と `<arch>-report.json`（gitignore）、
評価レポートは `docs/jaen/phase3-evaluation.md`、書き出しは `tools/jaen/model/`。
結果と合格ライン照合は `docs/jaen/ledger.md` の Phase 3 結果を参照。

主指標の呼び方は合格ラインに揃えて「区間完全一致」（正解区間が開始・終了・
言語までそのまま再現された割合、`metrics.py` の `span_exact_match`。旧名
`span_reproduction` も同じ値で残す）。

## 精度診断（Phase 3、2026-12-30）

```bash
tools/jaen/.venv/bin/python tools/jaen/diagnose.py overfit
tools/jaen/.venv/bin/python tools/jaen/diagnose.py known
tools/jaen/.venv/bin/python tools/jaen/diagnose.py evaluate \
  --checkpoint tools/jaen/checkpoints/tcn.pt
tools/jaen/.venv/bin/python tools/jaen/train.py --arch tcn --epochs 4 \
  --lr 1e-3 --augment 40000 --dict-features full --out-prefix tcn-dict-full
tools/jaen/.venv/bin/python tools/jaen/test_model.py
tools/jaen/.venv/bin/python tools/jaen/test_dict_features.py
```

- `diagnose.py overfit`: train 1,000文への過学習で実装・容量の健全性を見る。
- `diagnose.py known`: 既知語だけの未知文（heldout文型版・train文型版、
  各12,000文）を `data/known_vocab_*.jsonl` に作る（gitignore）。
- `--dict-features full|train`: 辞書マッチ特徴（各文字が英単語・日本語の語の
  先頭/中/末尾かと最長マッチ長、`dict_features.py`）を足して学習する。
  full は全語彙辞書、train は train 分割の語彙だけ。判定は jaen が行い、
  従来の格子探索は使わない。特徴つきモデルの書き出しは未対応
  （推論側の特徴抽出設計が決まってから）。
- 結果と読み取りは `docs/jaen/phase3-diagnosis.md`。
