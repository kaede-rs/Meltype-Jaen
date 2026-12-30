# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen 精度未達の原因切り分け (Phase 3 診断、2026-12-30)。

合格ラインは下げず、増量・容量増の前に次を測る。
  overfit   1,000文だけに過学習させ、境界F1がほぼ1になるか
  known     既知語だけの未知文を作る (heldout文型版が主、train文型版が補助)
  evaluate  checkpoint を train標本 / 既知語未知文 / heldout / contrast で測る

主指標は合格ラインに揃えて「区間完全一致」(正解区間が開始・終了・言語まで
そのまま再現された割合、metrics.py の span_exact_match)。
"""

import argparse
import collections
import hashlib
import json
import os
import random
import sys
import time

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate as gen  # noqa: E402
from contamination import ContaminationIndex, extract_eval  # noqa: E402
from dict_features import FEATURE_DIM, DictFeatures  # noqa: E402
from metrics import contrast_score, score  # noqa: E402
from model import ARCHITECTURES  # noqa: E402
from train import batch, encode, load, predict  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 20261229


def stratified_sample(rows, count, seed=SEED):
    """文型種別 (ja/mix/en/amb) の比率を保った決定的標本。"""
    groups = collections.defaultdict(list)
    for row in rows:
        groups[row["template"].split("-")[1]].append(row)
    rng = random.Random(seed)
    quotas = {}
    remainders = []
    for kind, group in groups.items():
        exact = count * len(group) / len(rows)
        quotas[kind] = int(exact)
        remainders.append((exact - int(exact), kind))
    for _frac, kind in sorted(remainders, reverse=True):
        if sum(quotas.values()) >= count:
            break
        quotas[kind] += 1
    sample = []
    for kind in sorted(groups):
        sample.extend(rng.sample(groups[kind], quotas[kind]))
    rng.shuffle(sample)
    return sample


def score_rows(model, rows, extractor=None, batch_size=512):
    preds = predict(model, rows, encode(rows, extractor),
                    batch_size=batch_size)
    scored = [{"gold": r["labels"], "pred": p, **r}
              for r, p in zip(rows, preds)]
    result = score(scored)
    if rows and "pair_id" in rows[0]:
        result["contrast_target"] = contrast_score(scored)
    return result


def load_checkpoint(path):
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    scope = checkpoint.get("dict_features", "none")
    extractor = DictFeatures(scope) if scope != "none" else None
    model = ARCHITECTURES[checkpoint["arch"]](
        dict_feature_dim=FEATURE_DIM if extractor else 0)
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    return model, extractor, checkpoint


def _rounded(obj):
    if isinstance(obj, float):
        return round(obj, 4)
    if isinstance(obj, dict):
        return {k: _rounded(v) for k, v in obj.items()}
    return obj


def overfit(args):
    torch.set_num_threads(args.threads)
    torch.manual_seed(SEED)
    rows = stratified_sample(load("train"), args.count)
    encoded = encode(rows)
    model = ARCHITECTURES["tcn"]()
    # 過学習テストでは正則化を切る (実装・容量の健全性だけを見る)。
    for module in model.modules():
        if isinstance(module, torch.nn.Dropout):
            module.p = 0.0
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr,
                                  weight_decay=0.0)
    steps_per_epoch = (len(rows) + args.batch_size - 1) // args.batch_size
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=args.lr,
        total_steps=steps_per_epoch * args.epochs, pct_start=0.05)
    generator = torch.Generator().manual_seed(SEED)
    history = []
    started = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        order = torch.randperm(len(rows), generator=generator).tolist()
        total_loss = steps = 0
        for start in range(0, len(order), args.batch_size):
            indices = order[start:start + args.batch_size]
            ids, kinds, context, flags, gold, mask, _df = batch(
                encoded, indices)
            loss = model.loss(ids, kinds, context, flags, gold, mask)
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            total_loss += float(loss.detach())
            steps += 1
        if epoch % args.eval_every == 0 or epoch == args.epochs:
            result = score_rows(model, rows)
            entry = {
                "epoch": epoch,
                "loss": round(total_loss / steps, 4),
                "boundary_precision": round(
                    result["boundary_precision"], 4),
                "boundary_recall": round(result["boundary_recall"], 4),
                "boundary_f1": round(result["boundary_f1"], 4),
                "span_exact_match": round(result["span_exact_match"], 4),
                "sentence_exact": round(result["sentence_exact"], 4),
                "elapsed_seconds": round(time.time() - started, 1),
            }
            history.append(entry)
            print(json.dumps(entry), flush=True)
            if result["boundary_f1"] >= 0.995 \
                    and result["span_exact_match"] >= 0.99:
                break
    final = score_rows(model, rows)
    preds = predict(model, rows, encoded)
    misses = []
    for r, p in zip(rows, preds):
        masked = "".join("-" if g == "-" else c
                         for g, c in zip(r["labels"], p))
        if masked != r["labels"]:
            misses.append({"id": r["id"], "keys": r["keys"],
                           "gold": r["labels"], "pred": masked,
                           "template": r["template"]})
    report = {
        "kind": "overfit_1000",
        "count": len(rows),
        "template_kinds": dict(sorted(collections.Counter(
            r["template"].split("-")[1] for r in rows).items())),
        "batch_size": args.batch_size,
        "lr": args.lr,
        "dropout": 0.0,
        "weight_decay": 0.0,
        "history": history,
        "final": _rounded(final),
        "misses": misses[:50],
        "miss_count": len(misses),
    }
    path = os.path.join(HERE, "checkpoints", "diagnosis-overfit.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: report[k] for k in
                      ("count", "template_kinds", "final", "miss_count")},
                     ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _known_pools(train_rows):
    """train に実際に出た内容語彙だけに絞った train 分割プール。"""
    counts = collections.Counter(
        word for row in train_rows for word in row["vocab"])
    pools = gen.load_pools()
    ambig = gen.ambiguous_words(pools)
    kana_of = {}
    rng = random.Random(0)
    for reading in pools["ja_common"] + pools["ja_katakana"] \
            + pools["ja_words"]:
        spelled = gen.romaji(reading, "hepburn", rng)
        if spelled:
            kana_of.setdefault(spelled, reading)
    gen._AMBIG_KANA_PAIRS = sorted(
        (w, kana_of[w]) for w in ambig["romanized"] + ambig["homograph"]
        if w in kana_of)
    ambig_set = (set(ambig["romanized"]) | set(ambig["homograph"])
                 | set(ambig["short"]))
    for name in ("en_common", "en_tech", "en_scowl", "en_spelling"):
        pools[name] = [w for w in pools[name] if w not in ambig_set]
    split = gen.split_pools(pools)["train"]
    known = {}
    for name, words in split.items():
        if name == "ja_verb":
            known[name] = [w for w in words if counts[w[0]] > 0]
        elif name == "en_proper":
            known[name] = [w for w in words if counts[w.lower()] > 0]
        else:
            known[name] = [w for w in words if counts[w] > 0]
    return known, ambig, counts


def make_known(args):
    train_rows, heldout, contrast = load("train"), load("heldout"), \
        load("contrast")
    pools, ambig, counts = _known_pools(train_rows)
    seen = {r["keys"] for r in train_rows + heldout + contrast}
    contamination = ContaminationIndex([s for _n, s in extract_eval()])
    plan = [
        ("known_vocab_heldout_template", gen._heldout_templates()),
        ("known_vocab_train_template", gen._train_templates()),
    ]
    summary = {}
    for name, templates in plan:
        rng = random.Random(f"20261230:{name}")
        rows, rej_c, rej_d = gen.generate_split(
            name, args.count, rng, pools, ambig, templates,
            gen._template_weights(templates), contamination, seen)
        path = os.path.join(HERE, "data", name + ".jsonl")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False,
                                    sort_keys=True) + "\n")
        # 内容語彙が train に出た回数の最小値で文を分ける材料。
        min_counts = []
        for row in rows:
            content = [counts[w] for w in row["vocab"]
                       if not w.startswith("ambig:")]
            min_counts.append(min(content) if content else 0)
        summary[name] = {
            "count": len(rows),
            "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
            "rejected_contamination": rej_c,
            "rejected_duplicate": rej_d,
            "template_kinds": dict(sorted(collections.Counter(
                r["template"].split("-")[1] for r in rows).items())),
            "min_vocab_train_count_buckets": {
                "1": sum(c == 1 for c in min_counts),
                "2-4": sum(2 <= c <= 4 for c in min_counts),
                "5+": sum(c >= 5 for c in min_counts),
            },
        }
        print(name, json.dumps(summary[name], ensure_ascii=False),
              flush=True)
    path = os.path.join(HERE, "checkpoints", "diagnosis-known.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return 0


def _load_named(name):
    path = os.path.join(HERE, "data", name + ".jsonl")
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


def evaluate(args):
    torch.set_num_threads(args.threads)
    model, extractor, checkpoint = load_checkpoint(args.checkpoint)
    train_rows = load("train")
    sets = {
        "train_sample": stratified_sample(train_rows, args.train_sample),
        "known_vocab_heldout_template":
            _load_named("known_vocab_heldout_template"),
        "known_vocab_train_template":
            _load_named("known_vocab_train_template"),
        "heldout": load("heldout"),
        "contrast": load("contrast"),
    }
    if args.full_train:
        sets["train_full"] = train_rows
    results = {}
    for name, rows in sets.items():
        results[name] = _rounded(score_rows(model, rows, extractor))
        print(name, json.dumps(results[name], ensure_ascii=False),
              flush=True)
    report = {
        "checkpoint": os.path.relpath(args.checkpoint, HERE),
        "arch": checkpoint["arch"],
        "dict_features": checkpoint.get("dict_features", "none"),
        "results": results,
    }
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2,
                      sort_keys=True)
            fh.write("\n")
    return 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("overfit")
    p.add_argument("--count", type=int, default=1000)
    p.add_argument("--epochs", type=int, default=200)
    p.add_argument("--batch-size", type=int, default=64)
    p.add_argument("--lr", type=float, default=3e-3)
    p.add_argument("--eval-every", type=int, default=10)
    p.add_argument("--threads", type=int, default=4)
    p.set_defaults(fn=overfit)

    p = sub.add_parser("known")
    p.add_argument("--count", type=int, default=12000)
    p.set_defaults(fn=make_known)

    p = sub.add_parser("evaluate")
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--train-sample", type=int, default=12000)
    p.add_argument("--full-train", action="store_true")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--out", default="")
    p.set_defaults(fn=evaluate)

    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
