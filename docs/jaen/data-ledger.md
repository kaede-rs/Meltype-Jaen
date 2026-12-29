# 学習データ台帳（Phase 2）

jaen の学習データ生成（`tools/jaen/generate.py`）が使う出典、ライセンス、
評価データとの分離、生成物の扱いを記録する。方針は phase1-design.md
§6・§11.6。生成手順と形式は `tools/jaen/README.md`。

## 出典とライセンス

使うのは下表の出典だけ。ライセンスが不明・不適合な出典は使わない。
「取得元」は repo 内のファイル（上流の生成元は THIRD-PARTY-NOTICES.md の
記載による）。

| 用途（プール） | 取得元 | 元データ | ライセンス |
| --- | --- | --- | --- |
| 日本語の常用語・動詞・形容詞（ja_common / ja_verb / ja_iadj） | `dictionaries/special/readings.generated.txt` | JMdict（EDRDG）のよく使う語の読みと活用の種類（`tools/make-readings.ts`） | CC BY-SA 4.0（EDRDG）。派生データも CC BY-SA 4.0 |
| 日本語の稀な語（ja_rare） | `dictionaries/special/readings-rare.generated.txt` | JMdict のよく使う語でない語の読み（同上） | CC BY-SA 4.0（同上） |
| カタカナ語の読み（ja_katakana） | `dictionaries/special/katakana.generated.txt` | JMdict のカタカナだけの読み（`tools/make-katakana.ts`） | CC BY-SA 4.0（同上） |
| 分野語の読み・英字綴り（ja_words / en_spelling） | `dictionaries/words/*.txt` のうち冒頭に GPL-3.0-or-later の明記がある手書き辞書（下の除外を除く） | Meltype のために作成 | GPL-3.0-or-later |
| 一般英単語（en_common） | `dictionaries/special/treat-as-english.txt`、`dictionaries/engine/english.txt` | Meltype のために作成（THIRD-PARTY-NOTICES「そのほかの辞書」） | GPL-3.0-or-later |
| 技術語（en_tech の一部） | `dictionaries/special/english-before-suru.txt` | Meltype のために作成（同上） | GPL-3.0-or-later |
| 技術語・日本語文中の英単語（en_tech の一部） | `dictionaries/engine/english-in-japanese.txt` | Tatoeba 日本語文での出現数（CC BY 2.0 FR、投稿者一覧は同ファイル冒頭）と Wiktionary（CC BY-SA 4.0）由来の表 | CC BY 2.0 FR / CC BY-SA 4.0 |
| 英単語の広い語彙（en_scowl） | `dictionaries/special/english-words.generated.txt` | SCOWL 2020.12.07（`tools/make-english-words.ts`） | SCOWL の許諾条件（Copyright 2000-2018 Kevin Atkinson ほか、全文は THIRD-PARTY-NOTICES.md。表示を保持して使用・複製・配布可） |
| 固有名詞（en_proper） | `dictionaries/engine/propernouns.txt` | Meltype のために作成（「そのほかの辞書」） | GPL-3.0-or-later |
| 曖昧語（romanized） | `dictionaries/special/romanized-japanese.txt` | Meltype のために作成（同上） | GPL-3.0-or-later |
| 文型テンプレート・活用・打ち方揺れ・タイプミス規則 | `tools/jaen/generate.py`（本プロジェクトで作成） | — | GPL-3.0-or-later |

使わない出典（理由つき）:

- `dictionaries/words/wikipedia-*.txt`（CC BY-SA 4.0）: 使用自体は可能だが、
  作品名・配信者名に偏り、常用語の分布を歪めるため使わない。
- `dictionaries/words/*.generated.txt`: ファイルごとに出典とライセンスが
  異なる（CC BY / CC BY-SA / GPL-2.0-or-later / 公共データ利用規約など、
  THIRD-PARTY-NOTICES.md の表）。台帳を単純に保つため使わない。
- `dictionaries/words/voice-synthesis.txt`: 冒頭は GPL 明記だが、
  THIRD-PARTY-NOTICES.md によれば一部が Wikipedia 由来（CC BY-SA 4.0）
  のため、出典が混ざるファイルとして使わない。
- `dictionaries/words/contributors.txt`: 人名一覧のため使わない。
- 上表に無い辞書（meanings / translations / loanwords / emoji 等）は
  日英判定の語彙として不要なため使わない。

## 重みへの継承の整理

- 学習データには CC BY-SA 4.0 由来（JMdict、Wiktionary）と CC BY 2.0 FR
  由来（Tatoeba）の語彙が含まれる。ユーザー決定（2026-12-29）により
  台帳付きで使用する。
- これらを含む学習データで学習した重みは、表示（出典明記）と継承を
  満たすため GPL-3.0-or-later で配布する（CC BY-SA 4.0 は GPLv3 へ
  互換、逆は不可のため GPL 側に寄せる。phase1-design.md §11.6）。
- 重みファイルには本台帳への参照とライセンス表示を同梱する（Phase 3 以降）。
  THIRD-PARTY-NOTICES.md の既存記載（JMdict / SCOWL 等）は維持する。
- 生成データセット自体を配布する場合は、CC BY-SA 由来部分の表示・継承
  条件をデータセット側でも満たす形にする。現時点では生成データは repo に
  入れず（下記）、再生成で得る。

## 評価データとの分離（混入禁止）

評価データはライセンス以前に学習混入禁止。生成候補は全件、
`tools/jaen/contamination.py` の検査を通ったものだけを採用し、
ヒットした候補は捨てて作り直す。

- 対象: Quality.cs の Typing 全例（Typed と Before）と CodeLines、
  `data/mixed-context-cases.tsv`、ConversionCases TSV、Typing/Cases TSV
  （いずれも `.skip.tsv` 含む）、perf 例文 2 種
  （`perf-cases.txt`、`zenzai-perf-cases.txt`）。
  Focuses / Titles は打鍵列ではないため対象外。
- 抽出件数: 合計 2,593 件（quality-typing 255、quality-before 13、
  quality-codelines 76、mixed-context 164、conversion-cases 1,280、
  typing-cases 736、perf-cases 60、zenzai-perf-cases 9）。
  正規化（小文字化＋英数字以外を除去）後の相異なる文字列は 1,977 件。
- 検査: (a) 完全一致（長さによらず全件）、(b) 評価打鍵列が生成例の
  部分文字列、(c) 生成例が評価打鍵列の部分文字列。比較は正規化形で行う。
  部分文字列は短い側が 8 文字以上のときだけ数える。8 文字未満は
  "github" "shimasu" のような汎用断片が両側に日常的に現れ、文の混入とは
  言えないため（完全一致は 8 文字未満でも除去する）。
- 生成時に除去した候補: train 2,357 件、heldout 143 件、contrast 45 件。
- 最終検査（生成後、別経路の再検査含む）: 生成 217,000 件に対して
  完全一致 0、部分文字列ヒット 0。証拠は
  `tools/jaen/contamination-report.json`、再実行は
  `python3 tools/jaen/contamination.py`。

## 生成物の扱い

生成データ本体は合計約 44MB のため repo に入れず、`.gitignore` で
`tools/jaen/data/` を除外する。再生成は seed 固定で同一ハッシュになる
ことを確認済み（2026-12-29）。

- 再生成: `python3 tools/jaen/generate.py`（seed 既定 20261229、
  Python 標準ライブラリのみ、実測約 14 秒）
- 件数: train 200,000 文、heldout 12,000 文、contrast 2,500 組（5,000 文）
- SHA-256 / サイズ:
  - train.jsonl: `99bc24ae18550d42f6b06e04e1cd1bed6c4f03bbf3de063e6a1816ba5a6f2fcc`（41,534,372 バイト）
  - heldout.jsonl: `cd4dba2fd5aae48bf391c91763c7f1ee3764aece96a672433c57a115ce16ab08`（2,705,158 バイト）
  - contrast.jsonl: `bd5f2b770dc69868f80fae4e4952dd6573251aa0c6c9882fa4989cc7c11e19a3`（1,587,172 バイト）
- 分布統計の正本は `tools/jaen/stats.json`（生成のたびに更新）。
