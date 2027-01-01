# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""実文へ英字トークンを挿入した拡張データを生成する。

dev2 誤りの主因は固有名詞・略語・単位・短い英字トークンが
日本語側へ吸われること。実コーパスの文の助詞の前に英字トークンを
挿入し、境界を学習させる。評価セットの文は使わない。
"""
import hashlib
import json
import os
import random
import re

from corpus import _katakana_to_hiragana
from generate import load_pools, romaji

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 20261231
PARTICLES = {"を", "に", "は", "が", "の", "で", "へ", "と", "も",
             "から", "まで", "より"}
UNITS = ["km", "m", "cm", "mm", "kg", "g", "GB", "MB", "TB", "Hz",
         "kHz", "MHz", "GHz", "W", "kW", "V", "A", "L", "ml", "cc",
         "ha", "fx", "de", "tv", "TV", "QB", "BR", "id", "ID", "ui",
         "UI", "ai", "AI", "os", "OS", "pc", "PC", "x", "y", "z",
         "a", "b", "c", "J", "Q", "e", "i", "n", "s", "t"]


def latin_tokens(rng, pools):
    proper = pools["en_proper"]
    common = pools["en_common"] + pools["en_tech"]
    while True:
        kind = rng.random()
        if kind < 0.30:
            yield rng.choice(proper)
        elif kind < 0.50:
            yield rng.choice(UNITS)
        elif kind < 0.65:
            word = rng.choice(common)
            yield word.capitalize() + rng.choice(common).capitalize()
        elif kind < 0.80:
            yield "".join(rng.choice("abcdefghijklmnopqrstuvwxyz")
                          for _ in range(rng.randint(2, 5)))
        elif kind < 0.90:
            yield "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                          for _ in range(rng.randint(2, 4)))
        else:
            yield rng.choice(common)


def kana_to_keys(kana, rng):
    if not kana:
        return ""
    style = rng.choices(["hepburn", "kunrei", "mixed"],
                        weights=[7, 1.5, 1.5])[0]
    return romaji(_katakana_to_hiragana(kana), style, rng)


def build(count=80000):
    rng = random.Random(SEED)
    pools = load_pools()
    tokens = latin_tokens(rng, pools)
    rows = []
    with open(os.path.join(HERE, "data", "corpus330k.jsonl"),
              encoding="utf-8") as f:
        corpus = [json.loads(line) for line in f if line.strip()]
    rng.shuffle(corpus)
    seen = set()
    for row in corpus:
        if len(rows) >= count:
            break
        toks = row.get("tokens") or []
        spots = [i for i, t in enumerate(toks)
                 if t["surface"] in PARTICLES and 2 <= i < len(toks) - 1]
        if not spots or "E" in row["labels"]:
            continue
        at = rng.choice(spots)
        left = "".join(kana_to_keys(t["kana"], rng) or ""
                       for t in toks[:at]
                       if t["surface"] not in "。、")
        right = "".join(kana_to_keys(t["kana"], rng) or ""
                        for t in toks[at:]
                        if t["surface"] not in "。、")
        if len(left) < 6 or len(right) < 4:
            continue
        latin = next(tokens)
        # 数字+単位型も混ぜる (1500km, 408m 等)。
        prefix = ""
        if latin in UNITS and rng.random() < 0.5:
            prefix = str(rng.randint(2, 9999))
        keys = left + prefix + latin + right
        labels = ("J" * len(left) + "-" * len(prefix)
                  + "E" * len(latin) + "J" * len(right))
        if len(keys) != len(labels) or keys in seen:
            continue
        if not re.fullmatch(r"[A-Za-z0-9\-]+", keys):
            continue
        seen.add(keys)
        rows.append({
            "id": f"insert-{len(rows):06d}",
            "keys": keys,
            "labels": labels,
            "context_before": row.get("context_before", ""),
            "flags": [],
            "template": "insert-augment",
            "split": "train",
        })
    path = os.path.join(HERE, "data", "insert.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True)
                    + "\n")
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    print(len(rows), digest)


if __name__ == "__main__":
    build()
