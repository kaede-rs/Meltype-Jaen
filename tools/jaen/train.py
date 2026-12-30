# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen 学習と比較評価 (Phase 3)。

ランダム初期値から学習し、合成 heldout / contrast で本家と同じ採点コード
(metrics.py)・同じ入力セット (打鍵列+context_before) で評価する。
実データ評価は分けて報告する (未受領の間は evaluate.py が明記する)。

使い方 (venv は tools/jaen/README.md の手順で作る):
  tools/jaen/.venv/bin/python tools/jaen/train.py --arch tcn [--epochs N]
出力: tools/jaen/checkpoints/<arch>.pt と <arch>-report.json
"""

import argparse
from array import array
import copy
import json
import os
import random
import statistics
import sys
import time
from collections import defaultdict

import torch
from torch import nn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dict_features import FEATURE_DIM, DictFeatures  # noqa: E402
from metrics import contrast_score, score  # noqa: E402
from model import (ARCHITECTURES, char_id, char_kind, context_flags,  # noqa: E402
                   context_kind, gold_tags, tags_to_labels)

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    path = os.path.join(HERE, "data", name + ".jsonl")
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


def encode(rows, dict_features=None):
    # 38万件規模でもメモリに収まるよう、数値列は bytes / array('f') で持つ
    # (list[float] のままだと辞書特徴だけで数GBになり OOM した)。
    encoded = []
    for row in rows:
        keys = row["keys"][:128]
        item = {
            "ids": bytes(char_id(c) for c in keys),
            "kinds": bytes(char_kind(c) for c in keys),
            "context": context_kind(row.get("context_before", "")),
            "flags": context_flags(row.get("context_before", "")),
            "gold": bytes(gold_tags(row["labels"][:128])),
        }
        if dict_features is not None:
            item["dict_features"] = array(
                "f", (value for values in dict_features.encode(keys)
                      for value in values))
        encoded.append(item)
    return encoded


class Markov:
    """文字2-gramマルコフ鎖。疑似単語の生成用 (形状だけを学ばせる)。"""

    def __init__(self, words):
        self.next = defaultdict(list)
        for word in words:
            padded = "^^" + word + "$"
            for i in range(len(padded) - 2):
                self.next[padded[i:i + 2]].append(padded[i + 2])

    def sample(self, rng, length):
        for _ in range(20):
            out, state = [], "^^"
            while len(out) < length + 4:
                nxt = rng.choice(self.next.get(state, ["$"]))
                if nxt == "$":
                    break
                out.append(nxt)
                state = state[1] + nxt
            if abs(len(out) - length) <= 2 and len(out) >= 3:
                return "".join(out)
        return "".join(out) or "aaa"


def build_augmenters(train_rows):
    english, japanese = set(), set()
    for row in train_rows:
        for word in row["vocab"]:
            if word.isascii() and word.isalpha() and len(word) >= 3:
                english.add(word.lower())
        keys, labels = row["keys"], row["labels"]
        start = None
        for i, label in enumerate(labels + "-"):
            if label == "J" and start is None:
                start = i
            elif start is not None and label != "J":
                span = keys[start:i]
                if span.isalpha() and len(span) >= 4:
                    japanese.add(span.lower())
                start = None
    return Markov(sorted(english)), Markov(sorted(japanese))


def augment_row(row, rng, english, japanese):
    """E/J 区間を疑似単語に差し替えた複製を作る (ラベルは区間単位で維持)。"""
    keys, labels = row["keys"], row["labels"]
    out_keys, out_labels = [], []
    i = 0
    while i < len(keys):
        j = i
        while j < len(keys) and labels[j] == labels[i]:
            j += 1
        span, label = keys[i:j], labels[i]
        if label == "E" and span.isalpha() and len(span) >= 3 \
                and rng.random() < 0.8:
            pseudo = english.sample(rng, len(span))
            if span[0].isupper():
                pseudo = pseudo.capitalize()
            out_keys.append(pseudo)
            out_labels.append("E" * len(pseudo))
        elif label == "J" and span.isalpha() and len(span) >= 6 \
                and rng.random() < 0.5:
            pseudo = japanese.sample(rng, len(span))
            out_keys.append(pseudo)
            out_labels.append("J" * len(pseudo))
        else:
            out_keys.append(span)
            out_labels.append(labels[i:j])
        i = j
    return {**row, "keys": "".join(out_keys),
            "labels": "".join(out_labels)}


def batch(encoded, indices):
    rows = [encoded[i] for i in indices]
    length = max(len(r["ids"]) for r in rows)
    ids = torch.zeros(len(rows), length, dtype=torch.long)
    kinds = torch.full((len(rows), length), 5, dtype=torch.long)
    gold = torch.zeros(len(rows), length, dtype=torch.long)
    mask = torch.zeros(len(rows), length, dtype=torch.bool)
    for i, row in enumerate(rows):
        n = len(row["ids"])
        ids[i, :n] = torch.tensor(list(row["ids"]))
        kinds[i, :n] = torch.tensor(list(row["kinds"]))
        gold[i, :n] = torch.tensor(list(row["gold"]))
        mask[i, :n] = True
    context = torch.tensor([r["context"] for r in rows])
    flags = torch.tensor([r["flags"] for r in rows], dtype=torch.float32)
    dict_features = None
    if rows and "dict_features" in rows[0]:
        dict_features = torch.zeros(len(rows), length, FEATURE_DIM)
        for i, row in enumerate(rows):
            values = row["dict_features"]
            dict_features[i, :len(values) // FEATURE_DIM] = \
                torch.tensor(values).view(-1, FEATURE_DIM)
    return ids, kinds, context, flags, gold, mask, dict_features


@torch.no_grad()
def predict(model, rows, encoded, batch_size=512):
    model.eval()
    preds = []
    for start in range(0, len(rows), batch_size):
        indices = list(range(start, min(start + batch_size, len(rows))))
        ids, kinds, context, flags, _gold, mask, dict_features = batch(
            encoded, indices)
        paths = model.predict(ids, kinds, context, flags, mask,
                              dict_features)
        preds.extend(tags_to_labels(path) for path in paths)
    return preds


def evaluate(model, heldout, contrast, heldout_enc, contrast_enc):
    def with_pred(rows, preds):
        return [{"gold": r["labels"], "pred": p, **r}
                for r, p in zip(rows, preds)]

    heldout_preds = predict(model, heldout, heldout_enc)
    contrast_preds = predict(model, contrast, contrast_enc)
    return {
        "heldout": score(with_pred(heldout, heldout_preds)),
        "contrast": score(with_pred(contrast, contrast_preds)),
        "contrast_target": contrast_score(with_pred(contrast, contrast_preds)),
    }


def fake_quantize_int8(model):
    """重みを per-channel symmetric int8 に丸めて戻す (自前 int8 推論の近似)。

    埋め込み・CRF・norm・bias は fp32 のまま (製品でも小さいため)。
    """
    quantized = copy.deepcopy(model)
    with torch.no_grad():
        for module in quantized.modules():
            if isinstance(module, (nn.Conv1d, nn.Linear, nn.GRU)):
                for name, param in module.named_parameters(recurse=False):
                    if "weight" not in name or param.dim() < 2:
                        continue
                    flat = param.reshape(param.size(0), -1)
                    scale = (flat.abs().amax(dim=1, keepdim=True) / 127
                             ).clamp(min=1e-12)
                    rounded = torch.round(flat / scale).clamp(-127, 127)
                    param.copy_((rounded * scale).reshape(param.shape))
    return quantized


@torch.no_grad()
def cpu_speed(model, lengths=(16, 32, 64, 128), warmup=20, reps=200):
    """batch=1 の推論 (emission+CRF decode) p50/p95 (ms)。"""
    model.eval()
    out = {}
    for length in lengths:
        ids = torch.randint(1, 96, (1, length))
        kinds = torch.zeros(1, length, dtype=torch.long)
        context = torch.tensor([2])
        flags = torch.zeros(1, 2)
        mask = torch.ones(1, length, dtype=torch.bool)
        dict_features = (torch.zeros(1, length, model.dict_feature_dim)
                         if model.dict_feature_dim else None)
        for _ in range(warmup):
            model.predict(ids, kinds, context, flags, mask, dict_features)
        times = []
        for _ in range(reps):
            started = time.perf_counter()
            model.predict(ids, kinds, context, flags, mask, dict_features)
            times.append((time.perf_counter() - started) * 1000)
        times.sort()
        out[str(length)] = {
            "p50_ms": round(statistics.median(times), 3),
            "p95_ms": round(times[int(len(times) * 0.95)], 3),
        }
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", choices=sorted(ARCHITECTURES),
                        default="tcn")
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--lr", type=float, default=2e-3)
    parser.add_argument("--seed", type=int, default=20261229)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--easy-keep", type=float, default=0.4,
                        help="ja/en のみの例を epoch ごとに残す割合")
    parser.add_argument("--augment", type=int, default=0,
                        help="epoch ごとに足す疑似単語 augmentation の件数")
    parser.add_argument("--init", default="",
                        help="初期重みにする checkpoint パス (継続学習)")
    parser.add_argument("--dict-features", choices=("none", "train", "full"),
                        default="none",
                        help="辞書マッチ特徴の範囲 (full=全語彙辞書)")
    parser.add_argument("--out-prefix", default="",
                        help="checkpoint/report 名の接頭辞 (既定は arch)")
    args = parser.parse_args()

    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    train_rows, heldout, contrast = load("train"), load("heldout"), \
        load("contrast")
    extractor = (DictFeatures(args.dict_features)
                 if args.dict_features != "none" else None)
    train_enc = encode(train_rows, extractor)
    heldout_enc = encode(heldout, extractor)
    contrast_enc = encode(contrast, extractor)

    model = ARCHITECTURES[args.arch](
        dict_feature_dim=FEATURE_DIM if extractor else 0)
    if args.init:
        checkpoint = torch.load(args.init, map_location="cpu",
                                weights_only=True)
        model.load_state_dict(checkpoint["state_dict"])
        print(f"init from {args.init} (epoch {checkpoint.get('epoch')})",
              flush=True)
    params = sum(p.numel() for p in model.parameters())
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr,
                                  weight_decay=0.01)
    generator = torch.Generator().manual_seed(args.seed)

    # 混在 (mix) と曖昧語 (amb) が境界判定の本題で、ja/en のみの例は
    # 早期に飽和するので間引く (epoch ごとに回す)。長さ順に
    # 束ねて padding を減らす。束の順序だけ epoch ごとに混ぜる。
    hard = [i for i, r in enumerate(train_rows)
            if "-mix-" in r["template"] or "-amb-" in r["template"]]
    hard_set = set(hard)
    easy = [i for i in range(len(train_rows)) if i not in hard_set]

    augmenters = build_augmenters(train_rows) if args.augment else None

    def epoch_data(epoch):
        """(encoded, indices) を返す。augmentation 分は末尾に足す。"""
        rng = torch.Generator().manual_seed(args.seed + epoch)
        keep = torch.randperm(len(easy), generator=rng)[
            :int(len(easy) * args.easy_keep)].tolist()
        indices = hard + [easy[i] for i in keep]
        encoded = train_enc
        if args.augment:
            py_rng = random.Random(args.seed * 1000 + epoch)
            aug_rows = [augment_row(train_rows[py_rng.choice(hard)], py_rng,
                                    *augmenters)
                        for _ in range(args.augment)]
            encoded = train_enc + encode(aug_rows, extractor)
            indices += list(range(len(train_enc), len(encoded)))
        indices.sort(key=lambda i: len(encoded[i]["ids"]))
        # 固定バッチ256 (大バッチは更新回数が減って境界精度が落ちた)
        chunks = [indices[i:i + args.batch_size]
                  for i in range(0, len(indices), args.batch_size)]
        return encoded, chunks

    steps_per_epoch = len(epoch_data(0)[1])
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=args.lr, total_steps=steps_per_epoch * args.epochs,
        pct_start=0.05)

    history = []
    started = time.time()
    for epoch in range(args.epochs):
        model.train()
        encoded, chunks = epoch_data(epoch)
        order = torch.randperm(len(chunks), generator=generator).tolist()
        total_loss = steps = 0
        for chunk_index in order:
            indices = chunks[chunk_index]
            ids, kinds, context, flags, gold, mask, dict_features = batch(
                encoded, indices)
            loss = model.loss(ids, kinds, context, flags, gold, mask,
                              dict_features)
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            total_loss += float(loss.detach())
            steps += 1
        result = evaluate(model, heldout, contrast, heldout_enc, contrast_enc)
        entry = {
            "epoch": epoch + 1,
            "loss": round(total_loss / steps, 4),
            "heldout_boundary_f1": round(result["heldout"]["boundary_f1"], 4),
            "heldout_span_exact_match": round(
                result["heldout"]["span_exact_match"], 4),
            "contrast_pair_accuracy": round(
                result["contrast_target"]["pair_accuracy"], 4),
            "elapsed_seconds": round(time.time() - started, 1),
        }
        history.append(entry)
        print(json.dumps(entry), flush=True)
        os.makedirs(os.path.join(HERE, "checkpoints"), exist_ok=True)
        torch.save({"arch": args.arch, "seed": args.seed,
                    "epoch": epoch + 1,
                    "dict_features": args.dict_features,
                    "state_dict": model.state_dict()},
                   os.path.join(HERE, "checkpoints",
                                (args.out_prefix or args.arch) + ".pt"))
    train_seconds = round(time.time() - started, 1)

    fp32 = evaluate(model, heldout, contrast, heldout_enc, contrast_enc)
    quantized = fake_quantize_int8(model)
    int8 = evaluate(quantized, heldout, contrast, heldout_enc, contrast_enc)
    speed = cpu_speed(model)

    os.makedirs(os.path.join(HERE, "checkpoints"), exist_ok=True)
    checkpoint = os.path.join(
        HERE, "checkpoints", (args.out_prefix or args.arch) + ".pt")
    torch.save({"arch": args.arch, "seed": args.seed,
                "dict_features": args.dict_features,
                "state_dict": model.state_dict()}, checkpoint)

    def rounded(obj):
        if isinstance(obj, float):
            return round(obj, 4)
        if isinstance(obj, dict):
            return {k: rounded(v) for k, v in obj.items()}
        return obj

    report = {
        "arch": args.arch,
        "seed": args.seed,
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "lr": args.lr,
        "dict_features": args.dict_features,
        "params": params,
        "train_seconds": train_seconds,
        "history": history,
        "synthetic": {
            "note": "合成 heldout/contrast。実データは別に報告する",
            "fp32": rounded(fp32),
            "int8_fake_quant": rounded(int8),
            "int8_degradation": {
                "boundary_f1": round(
                    fp32["heldout"]["boundary_f1"]
                    - int8["heldout"]["boundary_f1"], 4),
                "span_exact_match": round(
                    fp32["heldout"]["span_exact_match"]
                    - int8["heldout"]["span_exact_match"], 4),
            },
        },
        "cpu_speed_batch1": speed,
        "checkpoint": os.path.relpath(checkpoint, HERE),
    }
    path = os.path.join(HERE, "checkpoints",
                        (args.out_prefix or args.arch) + "-report.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
