# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""混入チェックの fixture 自己テスト。

意図的に重複を仕込んだ小さいフィクスチャで、完全一致・評価⊂生成・
生成⊂評価・短い完全一致を検出し、無関係文字列を検出しないことを確認する。

使い方: python3 tools/jaen/test_contamination.py
終了コード: 全ケース期待通りなら 0。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contamination import ContaminationIndex  # noqa: E402

# 評価側フィクスチャ (正規化後 8 文字以上と短いものを含む)
EVAL = [
    "kyouhagoogledekennsakushita",   # 長い評価例
    "GitHub ni push shita",          # 正規化で githubnipushshita
    "sushi",                         # 短い評価例 (8 文字未満)
]

CASES = [
    # (生成候補, 期待する hit 理由 or None, 説明)
    ("kyouhagoogledekennsakushita", "exact", "完全一致"),
    ("KYOUHA GOOGLEDEKENNSAKUSHITA", "exact", "正規化後の完全一致"),
    ("githubnipushshita", "exact", "空白・大文字違いの完全一致"),
    ("ashitakyouhagoogledekennsakushitayo", "eval-in-generated",
     "評価打鍵列が生成例の部分文字列 (評価⊂生成)"),
    ("googledekennsaku", "generated-in-eval",
     "生成例が評価打鍵列の部分文字列 (生成⊂評価)"),
    ("sushi", "exact", "短い完全一致 (8 文字未満でも検出)"),
    ("SUSHI", "exact", "短い完全一致 (正規化後)"),
    ("konnnichiwasekai", None, "無関係文字列は検出しない"),
    ("sushiya", None, "短い評価例を含むだけでは検出しない (閾値未満)"),
    ("google", None, "短い汎用断片は検出しない (閾値未満)"),
]


def main():
    index = ContaminationIndex(EVAL)
    failures = []
    for keys, expected, desc in CASES:
        got = index.hit(keys)
        ok = got == expected
        print(f"{'ok' if ok else 'NG'}: {desc}: {keys!r} -> {got!r} "
              f"(期待 {expected!r})")
        if not ok:
            failures.append(desc)
    print(f"{len(CASES) - len(failures)}/{len(CASES)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
