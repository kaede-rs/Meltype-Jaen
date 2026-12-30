# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen モデルの回帰テスト。

実行: tools/jaen/.venv/bin/python tools/jaen/test_model.py
"""

import os
import sys
import unittest

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from model import TCN  # noqa: E402


def _batch(lengths, width=None):
    width = width or max(lengths)
    ids = torch.zeros(len(lengths), width, dtype=torch.long)
    kinds = torch.full((len(lengths), width), 5, dtype=torch.long)
    mask = torch.zeros(len(lengths), width, dtype=torch.bool)
    for row, length in enumerate(lengths):
        ids[row, :length] = torch.arange(1, length + 1) + row
        kinds[row, :length] = 0
        mask[row, :length] = True
    context = torch.zeros(len(lengths), dtype=torch.long)
    flags = torch.zeros(len(lengths), 2)
    return ids, kinds, context, flags, mask


class ModelTest(unittest.TestCase):
    def test_tcn_padding_does_not_change_emissions(self):
        torch.manual_seed(20261229)
        model = TCN().eval()
        single = _batch([5])
        padded = _batch([5, 17])
        # 1行目は単体とまったく同じ入力にする。
        padded[0][0, :5] = single[0][0]
        with torch.no_grad():
            expected = model.emissions(*single)[0]
            actual = model.emissions(*padded)[0, :5]
        self.assertTrue(torch.allclose(expected, actual, atol=1e-6),
                        (expected - actual).abs().max().item())

    def test_dict_features_are_required_when_enabled(self):
        model = TCN(dict_feature_dim=3).eval()
        args = _batch([4])
        with self.assertRaises(ValueError):
            model.emissions(*args)
        with torch.no_grad():
            out = model.emissions(*args, dict_features=torch.zeros(1, 4, 3))
        self.assertEqual(tuple(out.shape), (1, 4, 4))


if __name__ == "__main__":
    unittest.main()
