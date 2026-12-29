# カテゴリ別目視確認（Phase 2、2026-12-29）

生成データ（笑い w 除外後の再生成版、train SHA-256
`4cc337a40607c39cb70d3e0fc940ea89605e721d2689acac01d47e8fd04b5929`）から、
文型カテゴリ別に計 100 件を seed=20261229 で決定的に抽出して目視確認した。
確認観点: 区間境界とラベルの対応、助詞・活用の J ラベル、英単語の E ラベル、
曖昧語の文脈側ラベル、タイプミス位置の意図ラベル、長音 `-` の J ラベル、
数字・空白の `-` ラベル。語の組み合わせの意味的な不自然さは合成データの
既知の限界（README「限界」）として問題に数えない。

| 分割/カテゴリ | 件数 | 問題件数 |
| --- | ---: | ---: |
| train/ja | 15 | 0 |
| train/mix | 20 | 0 |
| train/en | 10 | 0 |
| train/amb | 10 | 0 |
| heldout/ja | 5 | 0 |
| heldout/mix | 10 | 0 |
| heldout/en | 5 | 0 |
| heldout/amb | 5 | 0 |
| contrast/ja | 10 | 0 |
| contrast/en | 10 | 0 |
| 合計 | 100 | 0 |

結果: 誤ラベル・境界ずれは 0 件。代表例:

- `Zenzainiproxysite` / `EEEEEEJJEEEEEJJJJ`（train-180668）: 固有名詞 E、
  助詞「に」J、技術語 E、「して」J の境界が正しい。
- `Sinkshimashita` / `EEEEJJJJJJJJJJ`（train-020889）: 技術語+する活用。
- `katabaminibi-bi-esugaaru`（train-169536）: 長音の `-` 打ちが J ラベル
  （literal の `-` ラベルではない。README ハイフン規約）。
- `ww need to scp it today` 型のタイプミス（抽出外の全件確認でも同型）は
  英語文脈で意図した語（we）の E ラベルのまま。日本語文脈で www=E の例は
  全件確認で 0 件（vocab の w のみトークンも 0 件）。
- contrast の `vocab` には対の相手側で使う語彙も含まれる（分割検証用に
  ペアで共有するメタデータであり、打鍵列に現れない語が混ざるのは仕様）。
  ラベル自体は対象語の文脈側言語と一致していた。

再抽出方法: 各分割 JSONL を文型 ID のカテゴリ部（ja/mix/en/amb）で分け、
`random.Random(20261229)` で上表の件数を標本抽出する。
