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
| 技術語・日本語文中の英単語（en_tech の一部） | `dictionaries/engine/english-in-japanese.txt` | Tatoeba 日本語文での出現数（CC BY 2.0 FR、投稿者一覧は同ファイル冒頭）、Wiktionary（CC BY-SA 4.0）由来の表（`dictionaries/tables/meanings.txt`）、Visual Studio Code 日本語パック（Japanese Language Pack for Visual Studio Code、Copyright (c) Microsoft Corporation）由来の語（出典は同ファイル冒頭に明記） | CC BY 2.0 FR / CC BY-SA 4.0 / MIT（VS Code 日本語パック分） |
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
- 生成時に除去した候補: train 2,360 件、heldout 143 件、contrast 45 件。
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
  - train.jsonl: `4cc337a40607c39cb70d3e0fc940ea89605e721d2689acac01d47e8fd04b5929`（41,537,094 バイト）
  - heldout.jsonl: `cd4dba2fd5aae48bf391c91763c7f1ee3764aece96a672433c57a115ce16ab08`（2,705,158 バイト）
  - contrast.jsonl: `bd5f2b770dc69868f80fae4e4952dd6573251aa0c6c9882fa4989cc7c11e19a3`（1,587,172 バイト）
- 分布統計の正本は `tools/jaen/stats.json`（生成のたびに更新）。

## 入力辞書ファイルの SHA-256（2026-12-29 時点、使用したもの 64 件）

再生成の入力を特定するための記録。`dictionaries/words/*.txt` は冒頭に
GPL-3.0-or-later の明記があり、除外（wikipedia-* / *.generated.txt /
voice-synthesis.txt / contributors.txt）に当たらない 54 件だけを使う。

- `dictionaries/special/readings.generated.txt`: `7fd67493578658a405260d936ab5aa2a5d57a463b5b193b9951e246a0570cd1c`
- `dictionaries/special/readings-rare.generated.txt`: `e5151f6c1434002517f56b091a06b6f994db5a2de9c01d93c8bd511a214737d9`
- `dictionaries/special/katakana.generated.txt`: `a1a2399fb07344e6b14d2416ff8073d25f3ee242c0f7fc47d53cccee9d4b38cf`
- `dictionaries/special/treat-as-english.txt`: `c7e1f6a8b009284377e4bb24ad5babd821458a3a082c156ab8794ed484df42da`
- `dictionaries/engine/english.txt`: `eaa88a5dc57b5cfacd42a8b9736fcc294fa916a30c0da678676e8423d133d74a`
- `dictionaries/special/english-before-suru.txt`: `6dcea5e7a117af237855b0ce8454de91a35f598b6213d28cf7e1f58358d1d604`
- `dictionaries/engine/english-in-japanese.txt`: `fe005b781deb060177090f0ec6d40e7919bc3987dc63c2c1dd96b05a4c6e220b`
- `dictionaries/special/english-words.generated.txt`: `5b1a10cdd165ed0f1969c0eb6a2f838aea23b96fbd3b0811e26c56c0cbec1c4f`
- `dictionaries/engine/propernouns.txt`: `e8a89823f96142303523f971f28c96af9b48430d48bfebcbe4ebeebfda73fbef`
- `dictionaries/special/romanized-japanese.txt`: `5a5be5ca1bfde0b302768fab6121f6b940258e0a59157d3d68b60de95c75a229`
- `dictionaries/words/ai.txt`: `7a253efe100bada6bb3ec10e81e11e29486a40caa7d2cea93cea566101360a19`
- `dictionaries/words/apps.txt`: `83b436cd1d972ffcfbefee55c4c53a612e9764187f5df4186e049699e9c4f9a0`
- `dictionaries/words/bluearchive.txt`: `95ff9e2330d588c6aeffa55899c6d35af0ddd8ea116677fe0d9bec6ff86b2796`
- `dictionaries/words/business.txt`: `0cfb3f28a1dd6f31f739105aa15a99412ff0262d155da4486be14383d3b19eeb`
- `dictionaries/words/cars.txt`: `74e6296f740a17b772257928d733e3d03873225c2ed9104b80a614dcbf096dc9`
- `dictionaries/words/competitive-programming.txt`: `a82774aa1b222d44c95f3a019d31017869bb1c69a41522aad601cda72643db90`
- `dictionaries/words/computers.txt`: `712b7a463cc9ed89ccca2a3f9877b6844856642aaa6ea3fe7dfd8377129a28f8`
- `dictionaries/words/developer-tools.txt`: `722a389bf20ae54c242bb162e6fe33f4a7fe61b654a9031ccfc651ad694b05f6`
- `dictionaries/words/electronics.txt`: `4148d657d0a7e500920ea772c2d83f01abd348b93f97708c1dde2f8edc946750`
- `dictionaries/words/energy.txt`: `67611476242a2dc98e9ce9d60ae181543ca9a1c46a8f0710ca280755b7a5b9e7`
- `dictionaries/words/english-names.txt`: `2ab2b25968167db65adacede81e82368eef79e356e84d8595d0e210a2a31e9f7`
- `dictionaries/words/fashion.txt`: `136320d12afc63c962c45063f7a26e8f61f874248f6a5293bf5c7bb040657147`
- `dictionaries/words/fonts.txt`: `962c8a25a8eec8d08648941a52fa787a0613bd07321918b1d2422af25ffed876`
- `dictionaries/words/food.txt`: `06cb5d7086afd33632ed151c120eed4827000e678e2baf1cc601e0bc48550691`
- `dictionaries/words/gakumas.txt`: `41d2e09e690e527604b958b3118448682aeee641ac3381182d087de917cd81a3`
- `dictionaries/words/games.txt`: `71a301e62376e34392aee71c44b1a47ac81cea24eec4f7b6e30f26ec9c44b79b`
- `dictionaries/words/gears.txt`: `0178f937e48bbc20ef526935a09d45108fe7c2af469d61f3c1513e7135b2381c`
- `dictionaries/words/general.txt`: `5ef1039d6ab35dfde19a5be9911158a26b782dacb1709fdc91277b03f4a6188e`
- `dictionaries/words/genshin.txt`: `cd79fc05946a5103ad6006f3641fad1ffdb7005c86a14e993932a0912b1d4a75`
- `dictionaries/words/greek-letters.txt`: `b8294e04d84b23818f59440a25e64046d20d50812edef08b2b681053c3b84420`
- `dictionaries/words/housing.txt`: `6ac3269c4f2cd922273d25e8066bcc1be94d71a2641e46c499a6933f2327976d`
- `dictionaries/words/hsr.txt`: `427ac10c37006d8515113b5b66e7533d4d9da242a91355bd26962ee6cf4a9799`
- `dictionaries/words/input-methods.txt`: `bf85ce073860d9629a1a2f1c6c3fa3e61361c7c90eaeefa4c5ef05da00201a9e`
- `dictionaries/words/linux.txt`: `be9ba3ea23d79599c6abe22f0f85cae35378897ba468c2535ce88c8b4ad5bd74`
- `dictionaries/words/mahjong.txt`: `295d074b72b6d9c4160223bd5322cf934a3dfacc1687eddde090f1f136c42a91`
- `dictionaries/words/media-formats.txt`: `3bc2c30eeb12d4ec34e2b82b0de6756eac4b7d77e4972800f931f17072456678`
- `dictionaries/words/mobile-carriers.txt`: `2d5e845f00d2db594c8062f23a7deb26d0b0b6182a4eea26e09789d5cacef816`
- `dictionaries/words/movies.txt`: `4422788152a64dbddd9d9141477b0885271d23e61e62b13d7aaf141dee366cc2`
- `dictionaries/words/music-theory.txt`: `1503ba85f5fc2f5810b2d3b1f3af56d288de06924bc56bad374c83bc65399971`
- `dictionaries/words/music.txt`: `e552486549f1dc0faf080a564682147cf2e888b58923442ddf7cbe97b1ac30bf`
- `dictionaries/words/networking.txt`: `84e3dc8af2a9e1b33b6335a248b2b97b84a094bf2ce5f359b4aa54dcb254fb20`
- `dictionaries/words/payments.txt`: `27b31fb5b89f72247e2aa85edbfba779eab33f07fe2b20d5c7ed07fc94b92442`
- `dictionaries/words/places.txt`: `495e9976e45bead280472232847b33e1d0ed181207f1cd8bd0c8ea97d9a2320d`
- `dictionaries/words/railways-terms.txt`: `abdc6218e05501344291bd8d153c41b9f0181ddab5d79d51ff116db0384c308f`
- `dictionaries/words/retail.txt`: `bd1ff4e8f2feab7fa10a743946010d198af9136e4ae5aa299002015d40b652e2`
- `dictionaries/words/school-subjects.txt`: `9306450fc0d5557d6de6e21730dae32dc68cc24d781721c1d151ea9db160d67a`
- `dictionaries/words/science.txt`: `5e03334c3e39d31cc6ad78731bcad04636c1f86d0d9b76f05b423a508bf56211`
- `dictionaries/words/security.txt`: `f626063fd1afdea68dc7fe6c88c26ed7802f9185324f8e4eeff36913c4b9044d`
- `dictionaries/words/semiconductors.txt`: `5a904ce7219b6dd643371f0d9e4a1f888135d535c92da1f55550c2989d2af6ae`
- `dictionaries/words/slang.txt`: `cb926e12e0a05553dd1b878a353a89e1cabe23d2ceba96ac8e98de4b4052dba2`
- `dictionaries/words/software.txt`: `3c2af35a85ceebfc61cf725839c10b02e953d0a7728036f5c75989673f16d768`
- `dictionaries/words/spoken.txt`: `efcd5290d7a94cb46bf8795791fcfa7de14c0a86b5de8fe02fb36ed110037db4`
- `dictionaries/words/streaming.txt`: `88e64d2d9beb59f80add261ce20799037f39b09c0f0564ac46a0931141b567b0`
- `dictionaries/words/symbols.txt`: `aa18037cdfe80f4f7691ba655721f1a3355e0c281d6aa9e1cb577c5a69d8b14f`
- `dictionaries/words/takanotsume.txt`: `96c14ff1ee0649165e21fe1017422c0b440a769c00a04e9d0641f3ecaed13dc2`
- `dictionaries/words/transport.txt`: `c9a2b213335f3410639f02be52803257d079fcc6c5909e7b27a1d752a89a1c3e`
- `dictionaries/words/unknown-brands.txt`: `4986be9cb453ce2573f3f1aab814dc85533193408341708e377d9ad293ccb184`
- `dictionaries/words/variant-kanji.txt`: `52c9a8c59d2c56ce8fcc3745220edf9b0f0a3eb97ec50b6da90c0fd42d3d9906`
- `dictionaries/words/vrchat.txt`: `b8ca47020cd319866a7337bd0d8dd9ecbfe93732548993fc65bb43834ac88b2b`
- `dictionaries/words/web-services.txt`: `f6c98ceb7e41b1b8101c65fb66b67014ab19fdac75cb7419acd43a3d77a61ce0`
- `dictionaries/words/werewolf.txt`: `e293f7930869826395fd7308fc3a3931529ccc091fb570b5f0ce9086acc016ef`
- `dictionaries/words/works.txt`: `8a105e1d4e9356ae20a698199950a3f80664d787c1da55876f6294f27703e864`
- `dictionaries/words/wuwa.txt`: `41d2e55ecc7969e0d8de541a56a9805a91711135128266f52d3acf81f2bff961`
- `dictionaries/words/zzz.txt`: `b659502898d327f5beccb9fa8bf2a5f1007f3f9689ca102e3b7ec6c4b4f895ac`

## 判定専用辞書の配布判断（設計 §4）

- 判定専用辞書（english-* 系・readings 系・treat-as-english・
  romanized-japanese 等、上表の学習生成元）は、Phase 4 で jaen へ置換する際に
  **配布物から外す方向**とする。変換に要る辞書（meltype.dic 等）は残す。
- ただし学習データの生成元として repo には残す（再生成・再学習に必要で、
  出典・ライセンス表示も repo 側で維持する）。配布から外すのは同梱物の話で、
  repo からの削除ではない。
- Phase 4 で実際に外す際は、全呼び出し元を確認し、温存・後処理（笑い w 等）が
  参照する語彙が残っていないことを確かめてから外す（設計 §4 の前提通り）。

## 実コーパス（2026-12-30 試作）

- 日本語 Wikipedia: wikimedia/wikipedia 20231101.ja 経由でランダム取得した
  記事 10,160 件。CC BY-SA 4.0。重み配布時は表示＋継承（GPL-3.0-or-later、
  既存の JMdict 由来と同じ扱い）。
- Tatoeba 日本語文: downloads.tatoeba.org の jpn_sentences（249,030 文）。
  CC BY 2.0 FR、一部 CC0。
- 形態素解析は学習時のみ: fugashi + UniDic-lite（読み推定）、
  Sudachi + SudachiDict core（読みの突き合わせ）。配布物には入れない。
- 分割は記事・出典単位のハッシュで train 70% / dev2 15% / frozen2 予約 15%。
  同じ記事が学習側と dev2/frozen2 に分かれない。
- 回転前なので dev/frozen の言い回しを含む文は表層・読みの両方で除外。
  評価データとの混入（完全一致・部分文字列）と frozen/dev 打鍵列の
  完全一致も除外。
- UniDic と Sudachi のかな読みが不一致の文は読み誤りの疑いで除外
  （Wikipedia 28,315 文、Tatoeba 3,075 文）。
- 生成物: `data/corpus.jsonl` 100,000 文（Wikipedia 60k + Tatoeba 40k、
  SHA-256 `d6bacdf9…e71f2`、英字を含む文 7.0%）、
  `data/dev2.jsonl` 8,000 文（SHA-256 `6726e096…c682`、英字を含む文 7.6%）。
  本体と生データは repo に入れない。生成は `tools/jaen/corpus.py`（seed 固定）。
- 読み推定の誤り率: 層化抜き取り 500 文（出典×英字有無×長さ）で
  UniDic/Sudachi 突き合わせ＋不一致の目視判定。不一致 145 文はほぼ全て
  数字・英字の読み方と記号の扱いの差（打鍵列では数字・英字は字面通りで正しい）で、
  日本語の読み誤りは目視範囲で 0 件。対策（不一致文の除外）前は
  500 文中 15〜20 文に読み誤りがあった（文単位約 3〜4%、トークン単位約 0.2%）。
  両解析器が同じ誤りをする場合は検出できないため下限推定。

## frozen2（2027-01-01 作成・固定）

- 実コーパスの frozen2 予約分割（記事・出典単位ハッシュ 15%）から生成。
  8,000 件（Wikipedia 4,800 + Tatoeba 3,200）、英字を含む文 7.55%、
  平均 keys 53.6 字。実文のみで未知フレーズ枠は入れていない。
- SHA-256: `5c6b1453177b23badd0ea986913b2de2cc1a8dae98e9c8f8507f3679bdab6d01`
- 学習データ（corpus 系・extra・insert・short-train・pattern・train）と
  dev2 のどちらとも、打鍵列（正規化形）・出典の重なりは 0。
- 生成は `tools/jaen/frozen2.py`（seed 20261230、shuffle seed 20270101）、
  記録は `tools/jaen/frozen2-report.json`。本体 `data/frozen2.jsonl` は
  repo に入れない（gitignore）。
- 測定結果とボーナス 500 見送り決定は `docs/jaen/ledger.md` の
  2027-01-01 項に記録。
