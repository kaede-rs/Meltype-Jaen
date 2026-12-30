# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""実コーパスの読み推定誤り率を層化抜き取り 500 文で測る。

UniDic (fugashi) の読みと Sudachi の読みを突き合わせ、不一致文を
目視判定用に出力する。一致文は両解析器が同じ読みを出したものとして
誤り率の分母に入れる (両方同じ誤りをする可能性は残るため下限推定)。
"""

import json
import os
import random
import re
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))


def _normalize_reading(text):
    text = text.lower()
    return re.sub(r"[。、！？「」『』（）・…：；\s]", "", text)


def main():
    from sudachipy import Dictionary, SplitMode
    sudachi = Dictionary().tokenizer()
    rows = []
    for name in ("corpus", "dev2"):
        path = os.path.join(HERE, "data", name + ".jsonl")
        rows.extend(json.loads(line) for line in open(path, encoding="utf-8"))
    strata = defaultdict(list)
    for row in rows:
        source = "wiki" if "wiki" in row["template"] else "tatoeba"
        latin = "latin" if "E" in row["labels"] else "plain"
        band = "short" if len(row["keys"]) < 35 else (
            "mid" if len(row["keys"]) < 60 else "long")
        strata[(source, latin, band)].append(row)
    rng = random.Random(20261230)
    sample = []
    total = len(rows)
    for key, group in sorted(strata.items()):
        count = max(5, round(500 * len(group) / total))
        sample.extend(rng.sample(group, min(count, len(group))))
    rng.shuffle(sample)
    sample = sample[:500]
    disagreements = []
    for row in sample:
        unidic = _normalize_reading("".join(
            (token["kana"] or token["surface"]) for token in row["tokens"]))
        sudachi_reading = _normalize_reading("".join(
            morpheme.reading_form() for morpheme in
            sudachi.tokenize(row["surface"], SplitMode.C)))
        if unidic != sudachi_reading:
            disagreements.append({
                "id": row["id"], "surface": row["surface"],
                "unidic": unidic, "sudachi": sudachi_reading,
                "tokens": row["tokens"],
            })
    out = os.path.join(HERE, "corpus-sample500.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"sample": len(sample),
                   "strata": {str(k): len(v) for k, v in strata.items()},
                   "disagreements": disagreements},
                  handle, ensure_ascii=False, indent=2)
    print("sample", len(sample), "disagreements", len(disagreements))
    for item in disagreements:
        print(item["id"], item["surface"])
        print("  unidic :", item["unidic"])
        print("  sudachi:", item["sudachi"])


if __name__ == "__main__":
    main()
