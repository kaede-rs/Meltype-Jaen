# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""短い入力（単語1つ・2〜3語混在・略語+日本語・打ちかけ接頭辞）の合成生成。

語彙分割（generate.partition_of、train 76% / heldout 12% / contrast 12%）を
守る: --split heldout で dev-short（評価用、学習と語彙を分ける）、
--split train で実験 L の短い入力拡張（train 語彙のみ）を作る。
助詞・語尾・開きの言い回しは文法要素として共有する（generate.py と同じ例外）。
曖昧語（ローマ字と同綴）も共有プールで、文脈で言語が決まる形だけ入れる。
打ちかけ接頭辞は、接頭辞自体が反対言語の語・綴りにならない例だけ入れる
（正解が一意に決まる条件）。
評価データ（品質テスト・TSV・dev2・frozen・dev 等）との混入は
contamination.py の基準 + 既存評価セットの打鍵列完全一致で除去する。
"""

import argparse
import hashlib
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contamination import ContaminationIndex, extract_eval, normalize  # noqa: E402
from generate import ambiguous_words, load_pools, partition_of, romaji, split_pools  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

OPENERS = ["これは", "それは", "きょうは", "てか", "や", "あと", "それ", "あれ", "まあ"]
PARTICLES = ["を", "に", "は", "が", "の", "で", "と", "も", "みたいな", "です",
             "する", "した", "して", "かな", "だね", "から", "まで"]
ENDINGS = ["する", "した", "して", "です", "だね", "かな", "をみた", "にいく",
           "がすき", "のはなし", "ほしい", "つかった"]
JA_TAILS = ["いいね", "いいねぇ", "すごい", "ほしい", "かった", "みた",
            "つかった", "のほうがいい", "でみた", "がほしい"]
# 単位・略語の一般形。語彙分割に合わせて該当分割のものだけ使う。
UNITS = ["km", "cm", "mm", "kg", "mg", "gb", "mb", "tb", "hz", "khz", "mhz",
         "ghz", "kw", "ml", "cc", "ha", "fx", "tv", "id", "ui", "ai", "os",
         "pc", "cd", "dvd", "usb", "api", "cpu", "gpu", "ssd", "sns", "qr",
         "ar", "vr", "hdmi", "wifi", "iot"]
EVAL_FILES = ["dev2", "dev", "dev_contrast", "frozen", "frozen_contrast",
              "heldout", "contrast"]


def readable(word, lo=2, hi=7):
    return bool(re.fullmatch(r"[a-z]{%d,%d}" % (lo, hi), word)) \
        and any(c in "aeiouy" for c in word)


class Generator:
    def __init__(self, split, seed):
        self.split = split
        self.rng = random.Random(seed)
        pools = load_pools()
        self.split_pools = split_pools(pools)[split]
        self.ambig = ambiguous_words(pools)
        # 同綴判定用: 全プールの日本語ローマ字綴りと英単語集合
        rng = random.Random(0)
        self.ja_spellings = set()
        for name in ("ja_common", "ja_katakana"):
            for reading in pools[name]:
                spelled = romaji(reading, "hepburn", rng)
                if spelled:
                    self.ja_spellings.add(spelled)
        self.en_words = {w.lower() for name in ("en_common", "en_tech", "en_scowl")
                         for w in pools[name]}
        sp = self.split_pools
        self.short_en = sorted({w for w in sp["en_common"] + sp["en_tech"]
                                if readable(w)})
        self.tech = sorted({w for w in sp["en_tech"]
                            if re.fullmatch(r"[a-z]{2,10}", w)})
        self.scowl_short = sorted({w for w in sp["en_scowl"] if readable(w, 3, 6)})
        self.proper = sorted({w for w in sp["en_proper"]
                              if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,11}", w)})
        self.acronyms = sorted(
            {w for w in self.proper if re.fullmatch(r"[A-Z][A-Z0-9]{1,5}", w)}
            | {u.upper() if len(u) <= 3 else u for u in UNITS
               if partition_of(u, "en") == split})
        self.ja = sorted({w for w in sp["ja_common"] if 2 <= len(w) <= 6})
        self.ja_katakana = sorted({w for w in sp["ja_katakana"] if 3 <= len(w) <= 6})
        self.homographs = sorted(set(self.ambig["homograph"])
                                 | set(self.ambig["romanized"]))

    def ja_keys(self, kana):
        style = self.rng.choices(["hepburn", "kunrei", "mixed"],
                                 weights=[7, 1.5, 1.5])[0]
        return romaji(kana, style, self.rng)

    def en_word(self):
        rng = self.rng
        pool = rng.choices(
            [self.short_en, self.tech, self.scowl_short, self.proper],
            weights=[4, 3, 2, 1])[0]
        word = rng.choice(pool)
        if rng.random() < 0.15 and word.islower():
            word = word.capitalize()
        return word

    def ja_word_keys(self):
        kana = self.rng.choice(self.ja + self.ja_katakana)
        return self.ja_keys(kana)

    @staticmethod
    def seg(text, label):
        return text, label * len(text)

    def single(self):
        # 単語1つは文脈が無いので、反対言語の綴り・語になる例は除く (一意性)
        rng = self.rng
        for _ in range(20):
            if rng.random() < 0.6:
                word = self.en_word()
                if word.lower() not in self.ja_spellings:
                    return [self.seg(word, "E")]
            else:
                keys = self.ja_word_keys()
                if keys and keys not in self.en_words:
                    return [self.seg(keys, "J")]
        return None

    def mix(self):
        rng = self.rng
        kind = rng.random()
        if kind < 0.10:  # ローマ字と同綴: 文脈で言語が決まる形だけ
            word = rng.choice(self.homographs)
            if rng.random() < 0.5:  # 英語として: 開き + 語 + 助詞
                return [self.seg(self.ja_keys(rng.choice(OPENERS)), "J"),
                        self.seg(word, "E"),
                        self.seg(self.ja_keys(rng.choice(PARTICLES)), "J")]
            # 日本語として: 語 + 日本語語尾
            return [self.seg(word, "J"),
                    self.seg(self.ja_keys(rng.choice(ENDINGS)), "J")]
        if kind < 0.40:
            return [self.seg(self.ja_keys(rng.choice(OPENERS)), "J"),
                    self.seg(self.en_word(), "E"),
                    self.seg(self.ja_keys(rng.choice(PARTICLES)), "J")]
        if kind < 0.60:
            return [self.seg(self.en_word(), "E"),
                    self.seg(self.ja_keys(rng.choice(ENDINGS)), "J")]
        if kind < 0.75:
            return [self.seg(self.ja_word_keys(), "J"),
                    self.seg(self.en_word(), "E"),
                    self.seg(self.ja_keys(rng.choice(PARTICLES)), "J")]
        if kind < 0.90:
            a = rng.choice(self.tech) if self.tech else self.en_word()
            b = rng.choice(self.tech) if self.tech else self.en_word()
            return [self.seg(a, "E"), self.seg(self.ja_keys("と"), "J"),
                    self.seg(b, "E")]
        return [self.seg(self.ja_word_keys(), "J"),
                self.seg(self.en_word(), "E")]

    def acronym(self):
        rng = self.rng
        acro = rng.choice(self.acronyms)
        kind = rng.random()
        if kind < 0.45:
            return [self.seg(acro, "E"),
                    self.seg(self.ja_keys(rng.choice(JA_TAILS)), "J")]
        if kind < 0.80:
            return [self.seg(self.ja_keys(rng.choice(OPENERS)), "J"),
                    self.seg(acro, "E"),
                    self.seg(self.ja_keys(rng.choice(PARTICLES)), "J")]
        if kind < 0.90:  # 数字 + 単位
            unit = rng.choice([u for u in UNITS
                               if partition_of(u, "en") == self.split]
                              or self.acronyms)
            digits = str(rng.randint(2, 999))
            return [self.seg(digits, "-"), self.seg(unit, "E"),
                    self.seg(self.ja_keys(rng.choice(PARTICLES)), "J")]
        return [self.seg(acro, "E")]

    def prefix(self):
        """打ちかけ接頭辞。正解が一意な例だけ返す (無ければ None)。"""
        rng = self.rng
        kind = rng.random()
        if kind < 0.55:  # 英語の打ちかけ
            for _ in range(20):
                word = rng.choice(self.short_en + self.tech + self.scowl_short)
                if len(word) < 5:
                    continue
                cut = rng.randint(4, len(word) - 1)
                head = word[:cut]
                if head in self.ja_spellings:
                    continue
                if rng.random() < 0.4:
                    return [self.seg(self.ja_keys(rng.choice(OPENERS)), "J"),
                            self.seg(head, "E")]
                return [self.seg(head, "E")]
            return None
        # 日本語ローマ字の打ちかけ
        for _ in range(20):
            keys = self.ja_word_keys()
            if not keys or len(keys) < 5:
                continue
            cut = rng.randint(4, len(keys) - 1)
            head = keys[:cut]
            if head in self.en_words:
                continue
            return [self.seg(head, "J")]
        return None

    def context(self):
        rng = self.rng
        if rng.random() < 0.5:
            return ""
        kind = rng.random()
        if kind < 0.6:
            return rng.choice(self.ja) + rng.choice(["は", "が", "を", "に", "の", ""])
        if kind < 0.85:
            return rng.choice(self.short_en) + " " + rng.choice(self.short_en) + " "
        return rng.choice(self.ja) + "。"

    def make(self, category):
        parts = getattr(self, category)()
        if not parts or any(not text for text, _ in parts):
            return None
        keys = "".join(text for text, _ in parts)
        labels = "".join(label for _, label in parts)
        if len(keys) != len(labels) or not (2 <= len(keys) <= 24):
            return None
        return keys, labels


def excluded_keys(extra_files):
    """既存評価セットと追加除外ファイルの打鍵列 (正規化形)。"""
    out = set()
    for name in EVAL_FILES:
        path = os.path.join(HERE, "data", name + ".jsonl")
        if os.path.isfile(path):
            for line in open(path, encoding="utf-8"):
                if line.strip():
                    out.add(normalize(json.loads(line)["keys"]))
    for path in extra_files:
        for line in open(path, encoding="utf-8"):
            if line.strip():
                out.add(normalize(json.loads(line)["keys"]))
    out.discard("")
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["train", "heldout"], required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--seed", type=int, default=20270101)
    parser.add_argument("--out", required=True)
    parser.add_argument("--exclude-file", action="append", default=[])
    args = parser.parse_args()

    gen = Generator(args.split, args.seed)
    contamination = ContaminationIndex([s for _n, s in extract_eval()])
    excluded = excluded_keys(args.exclude_file)
    categories = ["single", "mix", "acronym", "prefix"]
    quotas = {c: args.count // 4 for c in categories}
    for c in categories[:args.count % 4]:
        quotas[c] += 1

    rows, seen, rejected = [], set(), 0
    for category in categories:
        made = attempts = 0
        while made < quotas[category]:
            attempts += 1
            if attempts > quotas[category] * 50:
                raise SystemExit(f"{category}: 生成が尽きた ({made}/{quotas[category]})")
            result = gen.make(category)
            if result is None:
                rejected += 1
                continue
            keys, labels = result
            context = gen.context()
            if keys in seen or normalize(keys) in excluded \
                    or contamination.hit(keys) \
                    or (context and contamination.hit(context)):
                rejected += 1
                continue
            seen.add(keys)
            rows.append({
                "context_before": context, "flags": [],
                "id": f"short-{args.split}-{len(rows):06d}",
                "keys": keys, "labels": labels,
                "split": args.split, "template": f"short-{category}",
            })
            made += 1
    gen.rng.shuffle(rows)
    for i, row in enumerate(rows):
        row["id"] = f"short-{args.split}-{i:06d}"
    out_path = args.out if os.path.isabs(args.out) \
        else os.path.join(HERE, args.out)
    with open(out_path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    digest = hashlib.sha256(open(out_path, "rb").read()).hexdigest()
    with_ctx = sum(1 for r in rows if r["context_before"])
    print(f"{out_path} split={args.split} count={len(rows)} "
          f"with_context={with_ctx} rejected={rejected}")
    print(f"sha256 {digest}")
    print("pools short_en", len(gen.short_en), "tech", len(gen.tech),
          "scowl_short", len(gen.scowl_short), "proper", len(gen.proper),
          "acronyms", len(gen.acronyms), "ja", len(gen.ja))


if __name__ == "__main__":
    main()
