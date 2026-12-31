# Meltype-Jaen

ローマ字で打つだけ。日本語か英語かは小型モデル **jaen** が見分けて、その場で切り替えます。

```
kyouhagithubnipushshita  →  今日はgithubにpushした
ashitanomeetingwotsuika  →  明日のmeetingを追加
I want to go to the park →  I want to go to the park
```

## これは何か

Meltype-Jaen は、日本語入力 [Meltype](https://github.com/meltype/Meltype) の**派生版（フォーク）**です。
本家とは別プロジェクトであり、本家の開発者・コミュニティとは関係ありません。
不具合の報告や質問は本家ではなく、こちらへお願いします。

本家との違いは日英判定の方式です。本家は辞書のコストを使った格子探索で
「どこからどこまでが日本語か」を決めますが、Meltype-Jaen は小型の学習モデル
jaen の判定を格子探索へ強い事前分布として組み込み、区切りの決定に使います。
jaen だけに完全強制すると短い英語句で弱いため、現時点ではこの併用方式です。
かな漢字変換（Mozc / Zenzai）、`/command`・URL などの温存処理、
ユーザーが直した判定の学習は本家と同じ仕組みを引き継いでいます。

本家と同時インストールできるよう、アプリ名・IME ID・設定保存先を分けています。

## jaen モデルについて

- **方式**: 分類型の文字ごと日/英タグ付け。dilated TCN + CRF
  （パラメータ数 182,140、約 182k）
- **特徴量**: 打鍵列の文字に加え、辞書マッチ特徴
  （英単語・日本語ローマ字綴りの辞書にその位置から何文字マッチするか）を使う。
  判定そのものはモデルが行い、辞書は特徴だけを供給する
- **学習**: 既存の事前学習モデルは使わず、ランダム初期値から学習した専用モデル。
  担当は日英判定のみで、かな漢字変換は Mozc / Zenzai のまま
- **動作**: 完全ローカル。推論は CPU で行い、打った文字が外部に送られることはない

## インストール

[Releases](https://github.com/kaede-rs/Meltype-Jaen/releases) から
`Meltype-1.0.0-setup.exe` をダウンロードして実行してください。
署名していないため、Windows SmartScreen の警告が出ることがあります。

## 現在の精度

実文評価セット dev2（日本語 Wikipedia と Tatoeba から記事・出典単位で
取り置いた未知文 8,000 文）での測定値です。

| 指標 | 値 |
| --- | --- |
| 境界 F1（dev2） | 0.9649 |
| 区間完全一致（dev2） | 0.9913 |
| 境界 F1（合成 dev、診断用） | 0.9343 |
| 境界 F1（未知語 heldout、診断用） | 0.9281 |

参考として、本家 Meltype の判定器を合否用凍結セット（合成、12,000 文）で
測った境界 F1 は 0.8500 でした。jaen の最終判定は、学習に使っていない
凍結セットと実データ評価セットで本家と並べて測る形を予定しており、
現時点の数値は調整用セットでの値です。

## 既知の制限

- **Windows のみ**対応です。Mac / Linux / Android 版はありません。
- **GPU 推論は未対応**です。推論は CPU のみで行います。
- 精度は開発側で定めた合格ライン（境界 F1 0.98）にまだ届いていません。
  固有名詞・略語・単位など、短い英字トークンを日本語側へ吸ってしまう
  誤りが残っています。判定を直すと学習するので、よく使う語は直すほど合います。
- 本家 Meltype の機能・修正の取り込みは保証しません。

## 学習データの出典

jaen の学習データは、合成データ（辞書語彙と文型テンプレートから生成）と
実コーパスの混合です。

- 日本語 Wikipedia（CC BY-SA 4.0）
- Tatoeba（CC BY 2.0 FR）
- 辞書語彙: JMdict（CC BY-SA 4.0）、SCOWL、Meltype の辞書（GPL-3.0-or-later）など

出典ごとのライセンスと、評価データとの分離の記録は
[docs/jaen/data-ledger.md](docs/jaen/data-ledger.md) にあります。
CC BY-SA 由来の素材を含む学習データで学習したモデル重みは、
表示と継承の条件を満たすため GPL-3.0-or-later で配布します。

## ライセンス

[GNU GPL v3.0](LICENSE)（GPL-3.0-or-later）。
本家 Meltype の著作権表示と、同梱物の表示（[THIRD-PARTY-NOTICES.md](../../THIRD-PARTY-NOTICES.md)）を維持しています。

```
Meltype
Copyright (C) 2026 雪代 / Yukishiro (@yksr_melt / @yksr-melt)

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without
even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
General Public License for more details.
```

Meltype-Jaen の追加分（jaen モデル、学習コード、判定置換）も同じく
GPL-3.0-or-later です。ソースファイルには
`SPDX-License-Identifier: GPL-3.0-or-later` を付けています。
