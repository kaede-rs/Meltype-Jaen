# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""生成データの分割・形式検証 (生成スクリプトとは独立にファイルから確かめる)。

- 件数 (train / heldout / contrast ペア)
- keys と labels の長さ一致、ラベル文字種、長さ上限
- 文型 ID が分割間で重ならない
- 内容語彙 (vocab) が語ハッシュ分割と一致する
  (ambig: で始まる曖昧語そのものは共有対象なので除く)
- 打鍵列が全分割を通して重複しない
- contrast がペア構造 (同じ target で J/E 両側) になっている

使い方: python3 tools/jaen/verify.py [data ディレクトリ]
終了コード: 全部通れば 0。
"""

import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate import partition_of  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def load(data_dir, name):
    path = os.path.join(data_dir, name + ".jsonl")
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


def main():
    data_dir = sys.argv[1] if len(sys.argv) > 1 else DATA_DIR
    splits = {name: load(data_dir, name)
              for name in ("train", "heldout", "contrast")}
    errors = []

    for name, rows in splits.items():
        for row in rows:
            if len(row["keys"]) != len(row["labels"]):
                errors.append(f"{row['id']}: keys/labels 長さ不一致")
            if set(row["labels"]) - set("JE-"):
                errors.append(f"{row['id']}: 不正なラベル")
            if not (6 <= len(row["keys"]) <= 96):
                errors.append(f"{row['id']}: 長さ範囲外")
            if row["split"] != name:
                errors.append(f"{row['id']}: split 不一致")
            if not isinstance(row.get("context_before"), str):
                errors.append(f"{row['id']}: context_before が無い (形式 v2)")
            elif len(row["context_before"]) > 100:
                errors.append(f"{row['id']}: context_before が長すぎる")

    templates = {name: {r["template"] for r in rows}
                 for name, rows in splits.items()}
    for a in splits:
        for b in splits:
            if a < b and templates[a] & templates[b]:
                errors.append(f"文型が重なる: {a}/{b} {templates[a] & templates[b]}")

    # 語彙分割: vocab の各語がその分割のハッシュ区分に入っていること
    vocab_bad = Counter()
    vocab_seen = {name: set() for name in splits}
    for name, rows in splits.items():
        for row in rows:
            for word in row["vocab"]:
                if word.startswith("ambig:"):
                    continue
                lang = "ja" if any(ord(ch) > 0x2000 for ch in word) else "en"
                if partition_of(word, lang) != name:
                    vocab_bad[(name, word)] += 1
                vocab_seen[name].add(word)
    if vocab_bad:
        errors.append(f"語彙分割違反 {sum(vocab_bad.values())} 件 "
                      f"(例: {list(vocab_bad)[:5]})")
    for a in splits:
        for b in splits:
            if a < b and vocab_seen[a] & vocab_seen[b]:
                errors.append(f"内容語彙が重なる: {a}/{b} "
                              f"{len(vocab_seen[a] & vocab_seen[b])} 語")

    all_keys = [r["keys"] for rows in splits.values() for r in rows]
    if len(all_keys) != len(set(all_keys)):
        errors.append(f"打鍵列の重複 {len(all_keys) - len(set(all_keys))} 件")

    pairs = defaultdict(list)
    for row in splits["contrast"]:
        pairs[row["pair_id"]].append(row)
    for pair_id, rows in pairs.items():
        if len(rows) != 2 or {r["target_lang"] for r in rows} != {"J", "E"} \
                or len({r["target"] for r in rows}) != 1 \
                or len({r.get("context_before") for r in rows}) != 1:
            errors.append(f"{pair_id}: ペア構造が壊れている")

    summary = {
        "counts": {name: len(rows) for name, rows in splits.items()},
        "contrast_pairs": len(pairs),
        "templates_per_split": {name: len(t) for name, t in templates.items()},
        "unique_vocab_per_split": {name: len(v)
                                   for name, v in vocab_seen.items()},
        "errors": errors[:20],
        "error_count": len(errors),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
