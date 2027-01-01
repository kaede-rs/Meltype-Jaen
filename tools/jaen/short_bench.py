# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""checkpoint と本家判定器を dev2 / dev-short で測り、誤りを分類する。

使い方:
  DOTNET_ROOT=... PATH=... MELTYPE_DIC=native/dictionary/meltype.dic \
    tools/jaen/.venv/bin/python tools/jaen/short_bench.py \
      --checkpoint tools/jaen/checkpoints/tcn-final-j-best.pt [--upstream]
誤り分類は正解区間単位: 固有名詞 / 略語 / 単位 / 短い英単語 /
ローマ字と同綴 / 正解ラベルの誤り候補 / その他。
"""

import argparse
import collections
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from baseline import predict_batch, DEFAULT_DEVTOOLS  # noqa: E402
from diagnose import load_checkpoint, score_rows  # noqa: E402
from generate import ambiguous_words, load_pools, romaji  # noqa: E402
from metrics import mask, score, spans  # noqa: E402
from pattern_augment import UNITS  # noqa: E402
from train import encode, predict  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(HERE, "data", name + ".jsonl")
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


class Classifier:
    def __init__(self):
        pools = load_pools()
        ambig = ambiguous_words(pools)
        self.homographs = set(ambig["homograph"]) | set(ambig["romanized"])
        rng = random.Random(0)
        self.ja_spellings = set()
        for name in ("ja_common", "ja_katakana"):
            for reading in pools[name]:
                spelled = romaji(reading, "hepburn", rng)
                if spelled:
                    self.ja_spellings.add(spelled)
        self.en_words = {w.lower() for name in ("en_common", "en_tech", "en_scowl")
                         for w in pools[name]}
        self.units = set(UNITS)

    def classify(self, text, lang):
        lower = text.lower()
        if lang == "E":
            if len(text) == 1 or any(c.isdigit() for c in text) \
                    or not any(c.isalpha() for c in text):
                return "正解ラベルの誤り候補"
            if lower in self.units:
                return "単位"
            if re.fullmatch(r"[A-Z][A-Z0-9]{1,}", text):
                return "略語"
            if re.fullmatch(r"[A-Z][a-z]+", text) \
                    or re.search(r"[a-z][A-Z]", text):
                return "固有名詞"
            if lower in self.homographs or lower in self.ja_spellings:
                return "ローマ字と同綴"
            if len(text) <= 5:
                return "短い英単語"
            return "その他(英)"
        if lower in self.homographs or lower in self.en_words:
            return "ローマ字と同綴"
        return "その他(日->英)"

    def errors(self, rows, preds):
        counts = collections.Counter()
        examples = collections.defaultdict(list)
        error_rows = 0
        for row, pred in zip(rows, preds):
            if pred is None:
                counts["予測失敗"] += 1
                continue
            gold = row["labels"]
            masked = mask(gold, pred)
            if masked == gold:
                continue
            error_rows += 1
            pred_spans = set(spans(masked))
            for start, end, lang in spans(gold):
                if (start, end, lang) in pred_spans:
                    continue
                text = row["keys"][start:end]
                category = self.classify(text, lang)
                counts[category] += 1
                if len(examples[category]) < 3:
                    examples[category].append(
                        f"{row['keys']} gold={gold} pred={masked} span={text}/{lang}")
        return error_rows, counts, examples


def fmt(result):
    return (f"F1 {result['boundary_f1']:.4f} 区間 {result['span_exact_match']:.4f} "
            f"文全体 {result['sentence_exact']:.4f} n={result['n']} "
            f"failed={result['failed']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--sets", default="dev2,dev-short")
    parser.add_argument("--upstream", action="store_true",
                        help="本家判定器でも測る (DevTools + MELTYPE_DIC 要)")
    parser.add_argument("--devtools", default=DEFAULT_DEVTOOLS)
    args = parser.parse_args()

    model, extractor, checkpoint = load_checkpoint(args.checkpoint)
    print("checkpoint arch", checkpoint.get("arch"),
          "dict_features", checkpoint.get("dict_features"),
          "best", checkpoint.get("best"))
    classifier = Classifier()
    for name in args.sets.split(","):
        rows = load(name)
        result = score_rows(model, rows, extractor)
        print(f"[jaen] {name}: {fmt(result)}")
        preds = predict(model, rows, encode(rows, extractor), batch_size=512)
        error_rows, counts, examples = classifier.errors(rows, preds)
        print(f"  誤り行 {error_rows}/{len(rows)} 区間分類 {dict(counts.most_common())}")
        for category, ex in examples.items():
            for line in ex:
                print(f"    {category}: {line}")
        # カテゴリ別 (template 別) の内訳
        by_template = collections.defaultdict(list)
        for row, pred in zip(rows, preds):
            by_template[row.get("template", "?")].append(
                {"gold": row["labels"], "pred": pred})
        if len(by_template) > 1 and len(by_template) <= 8:
            for template in sorted(by_template):
                sub = score(by_template[template])
                f1 = f"{sub['boundary_f1']:.4f}" if sub["boundary_f1"] is not None else "-"
                print(f"  [{template}] F1 {f1} 区間 {sub['span_exact_match']:.4f} "
                      f"文全体 {sub['sentence_exact']:.4f} n={sub['n']}")
        if args.upstream:
            up_preds = predict_batch(args.devtools, rows)
            up = score([{"gold": r["labels"], "pred": p}
                        for r, p in zip(rows, up_preds)])
            print(f"[本家] {name}: {fmt(up)}")
            error_rows, counts, _ = classifier.errors(rows, up_preds)
            print(f"  誤り行 {error_rows}/{len(rows)} 区間分類 {dict(counts.most_common())}")


if __name__ == "__main__":
    main()
