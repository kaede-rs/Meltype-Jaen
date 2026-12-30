# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""辞書マッチ特徴の自己テスト (小さい辞書で役割と最長マッチを確認)。

実行: tools/jaen/.venv/bin/python tools/jaen/test_dict_features.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dict_features  # noqa: E402
from dict_features import FEATURE_DIM, DictFeatures  # noqa: E402


class DictFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.original = dict_features.build_lexicons
        dict_features.build_lexicons = lambda scope: (
            {"github", "push"}, {"kyou", "kyouha", "shita"})
        self.addCleanup(
            setattr, dict_features, "build_lexicons", self.original)
        self.features = DictFeatures("full")

    def test_roles_and_longest_cover(self):
        keys = "kyouhagithubnipushshita"
        rows = self.features.encode(keys)
        self.assertEqual(len(rows), len(keys))
        self.assertTrue(all(len(row) == FEATURE_DIM for row in rows))
        # github は 6..11 (0始まり)、push は 14..17、shita は 18..22。
        self.assertEqual(rows[6][0], 1.0)    # en_start
        self.assertEqual(rows[8][1], 1.0)    # en_mid
        self.assertEqual(rows[11][2], 1.0)   # en_end
        self.assertEqual(rows[0][3], 1.0)    # ja_start
        self.assertEqual(rows[5][5], 1.0)    # ja_end (kyouha)
        self.assertEqual(rows[22][5], 1.0)   # ja_end (shita)
        self.assertAlmostEqual(rows[8][8], 6 / 12)    # en_longest_cover
        self.assertAlmostEqual(rows[2][11], 6 / 12)   # ja_longest_cover
        self.assertAlmostEqual(rows[14][6], 4 / 12)   # en_longest_start
        self.assertAlmostEqual(rows[17][7], 4 / 12)   # en_longest_end


class UpstreamDicParseTest(unittest.TestCase):
    def test_sorted_words_front_coded(self):
        # meltype.dic の SortedWords 形式を小さい fixture で復号する。
        import struct
        words = ["github", "push", "sushi"]
        alphabet = sorted(set("".join(words)))
        body = bytearray()
        prev = ""
        for word in words:
            shared = 0
            for a, b in zip(prev, word):
                if a != b or shared >= 15:
                    break
                shared += 1
            rest = word[shared:]
            body.append(shared << 4 | min(len(rest), 15))
            if len(rest) >= 15:
                body.append(len(rest) - 15)
            body.extend(alphabet.index(ch) for ch in rest)
            prev = word
        blocks = struct.pack("<ii", 0, len(words))
        alphabet_bytes = "".join(alphabet).encode("utf-16-le")
        data = blocks + alphabet_bytes + bytes(body)
        sections = [(0, len(blocks)), (len(blocks), len(alphabet_bytes)),
                    (len(blocks) + len(alphabet_bytes), len(body))]
        self.assertEqual(
            dict_features._sorted_words(data, sections, 0, 1, 2), words)


if __name__ == "__main__":
    unittest.main()
