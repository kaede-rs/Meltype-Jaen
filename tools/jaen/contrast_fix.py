# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""曖昧語対照の悪化 (0.878→0.843) を直す実験 (2026-12-30)。

辞書特徴モデルを、曖昧語対照ペア (評価 contrast / 凍結 contrast とは
別の文型で生成) + train 標本の replay で微調整し、旧 contrast・凍結
セット・未知語 heldout (診断) を測る。評価文そのものは学習に入れない。
"""

import argparse
import json
import os
import random
import sys

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate as gen  # noqa: E402
from contamination import ContaminationIndex, extract_eval, frozen_keys  # noqa: E402
from diagnose import _load_named, load_checkpoint, score_rows, stratified_sample  # noqa: E402
from frozen import _full_pools  # noqa: E402
from train import batch, encode, load  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def _training_pair(c, target, kind):
    """学習用対照ペア。評価・凍結の文型とは分ける。"""
    if kind == "short":
        kana = gen._SHORT_JA_KANA[target]
        if target in ("to", "no"):
            ja = [c.ja(c.ja_noun() + kana + c.ja_noun() + "も" + c.ja_iadj())]
        else:
            starters = [w for w in c.pools["ja_common"]
                        if w.startswith(kana) and len(w) >= 3]
            word = c.rng.choice(starters)
            c.vocab.append(word)
            ja = [c.ja(word + "も" + c.ja_iadj())]
        en_frames = {
            "to": [c.en_seg("i"), c.lit(" "), c.en_seg("went"), c.lit(" "),
                   c.en_seg("to"), c.lit(" "), c.en_seg(c.en())],
            "no": [c.en_seg("no"), c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                   c.en_seg("is"), c.lit(" "), c.en_seg("here")],
            "so": [c.en_seg("so"), c.lit(" "), c.en_seg("the"), c.lit(" "),
                   c.en_seg(c.en()), c.lit(" "), c.en_seg("was"),
                   c.lit(" "), c.en_seg(c.en())],
            "do": [c.en_seg("do"), c.lit(" "), c.en_seg("the"), c.lit(" "),
                   c.en_seg(c.en()), c.lit(" "), c.en_seg("now")],
            "go": [c.en_seg("go"), c.lit(" "), c.en_seg("to"), c.lit(" "),
                   c.en_seg("the"), c.lit(" "), c.en_seg(c.en())],
        }
        return ja, en_frames[target]
    kana = dict(gen._AMBIG_KANA_PAIRS)[target]
    ja_variants = [
        lambda: [c.ja(kana + "も" + c.ja_iadj())],
        lambda: [c.ja(c.ja_noun() + "より" + kana + "が" + c.ja_iadj())],
        lambda: [c.ja(kana + "として" + c.ja_noun() + "を"
                      + c.ja_verb("past"))],
        lambda: [c.ja(kana + "さえ" + c.ja_iadj("nai"))],
    ]
    en_variants = [
        lambda: [c.en_seg("i"), c.lit(" "), c.en_seg("put"), c.lit(" "),
                 c.en_seg("the"), c.lit(" "), c.en_seg(target), c.lit(" "),
                 c.en_seg("here")],
        lambda: [c.en_seg("the"), c.lit(" "), c.en_seg(target), c.lit(" "),
                 c.en_seg("came"), c.lit(" "), c.en_seg("yesterday")],
        lambda: [c.en_seg("we"), c.lit(" "), c.en_seg("found"), c.lit(" "),
                 c.en_seg("the"), c.lit(" "), c.en_seg(target), c.lit(" "),
                 c.en_seg("near"), c.lit(" "), c.en_seg(c.en())],
        lambda: [c.en_seg(target), c.lit(" "), c.en_seg("and"), c.lit(" "),
                 c.en_seg(c.en()), c.lit(" "), c.en_seg("are"), c.lit(" "),
                 c.en_seg("here")],
    ]
    return c.rng.choice(ja_variants)(), c.rng.choice(en_variants)()


def make_training_pairs(pairs, seed="20261230:contrast-fix"):
    pools, ambig = _full_pools()
    contamination = ContaminationIndex([s for _n, s in extract_eval()])
    frozen_norm = frozen_keys()
    from contamination import normalize
    seen = {r["keys"] for name in ("train", "heldout", "contrast",
                                   "frozen", "frozen_contrast")
            for r in _load_named(name)}
    rng = random.Random(seed)
    rows = []
    attempts = 0
    while len(rows) < pairs * 2:
        attempts += 1
        if attempts > pairs * 60:
            raise RuntimeError("contrast-fix: 生成が進まない")
        kind = rng.choices(["romanized", "homograph", "short"],
                           weights=[40, 30, 30])[0]
        if kind == "short":
            target = rng.choice(ambig["short"])
        else:
            target = rng.choice(
                [w for w, _k in gen._AMBIG_KANA_PAIRS
                 if (w in ambig["romanized"]) == (kind == "romanized")])
        ctx = gen.Context(rng, pools, ambig, gen._style(rng))
        pair = _training_pair(ctx, target, kind)
        context_before = gen._context_before(rng, ctx, neutral=True)
        made, ok = [], True
        for side, segments in enumerate(pair):
            keys, labels = gen._join(segments)
            keys, labels, flags = gen.decorate(keys, labels, rng,
                                               typo_rate=0.05)
            if not (6 <= len(keys) <= 96) or keys in seen \
                    or normalize(keys) in frozen_norm \
                    or contamination.hit(keys):
                ok = False
                break
            made.append({"keys": keys, "labels": labels,
                         "context_before": context_before,
                         "template": "contrast-fix",
                         "vocab": ["ambig:" + target] + ctx.vocab,
                         "flags": flags})
        if ok:
            for row in made:
                seen.add(row["keys"])
                rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=15000)
    parser.add_argument("--replay", type=int, default=30000)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--out", default="tcn-dict-contrast.pt")
    args = parser.parse_args()
    torch.set_num_threads(4)
    torch.manual_seed(20261230)
    model, extractor, checkpoint = load_checkpoint(
        os.path.join(HERE, "checkpoints", "tcn-dict-full.pt"))
    pair_rows = make_training_pairs(args.pairs)
    replay = stratified_sample(load("train"), args.replay)
    rows = pair_rows + replay
    random.Random(20261230).shuffle(rows)
    print("training rows", len(rows), "contrast pairs", len(pair_rows) // 2,
          flush=True)
    encoded = encode(rows, extractor)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr,
                                  weight_decay=0.01)
    batch_size = 256
    steps = (len(rows) + batch_size - 1) // batch_size
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=args.lr, total_steps=steps, pct_start=0.05)
    model.train()
    order = torch.randperm(len(rows)).tolist()
    total = 0.0
    for start in range(0, len(order), batch_size):
        indices = order[start:start + batch_size]
        ids, kinds, context, flags, gold, mask, df = batch(encoded, indices)
        loss = model.loss(ids, kinds, context, flags, gold, mask, df)
        optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        scheduler.step()
        total += float(loss.detach())
    print("mean loss", round(total / steps, 4), flush=True)
    model.eval()
    out = os.path.join(HERE, "checkpoints", args.out)
    torch.save({"arch": checkpoint["arch"],
                "dict_features": checkpoint["dict_features"],
                "state_dict": model.state_dict()}, out)
    for name in ("contrast", "frozen", "frozen_contrast", "heldout"):
        result = score_rows(model, _load_named(name), extractor)
        print(name, json.dumps(
            {k: (round(v, 4) if isinstance(v, float) else v)
             for k, v in result.items() if k != "contrast_target"},
            ensure_ascii=False, sort_keys=True), flush=True)
        if "contrast_target" in result:
            print(name + "_target", json.dumps(
                {k: (round(v, 4) if isinstance(v, float) else v)
                 for k, v in result["contrast_target"].items()},
                ensure_ascii=False, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
