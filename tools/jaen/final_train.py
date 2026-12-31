# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""最終学習レシピ (2026-12-30 Kaede 承認)。

全語彙プールで、(1) 既存 train 文型、(2) フレーズのランダム合成
(助詞×英単語の組み合わせを広げる。凍結セットの文型・言い回しは使わない)、
(3) 曖昧語対照ペア (評価・凍結とは別文型) を最初から混ぜて学習する。
合否は凍結セット + 実データ。未知語 heldout は診断指標として報告する。
epoch 数は固定で、凍結セットによるモデル選択はしない。
"""

import argparse
import hashlib
import json
import os
import random
import sys
import time

import torch
from torch import nn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate as gen  # noqa: E402
from contamination import (ContaminationIndex, extract_eval,  # noqa: E402
                           frozen_keys, normalize)
from contrast_fix import make_training_pairs  # noqa: E402
from diagnose import _load_named, score_rows  # noqa: E402
from dict_features import FEATURE_DIM, DictFeatures  # noqa: E402
from frozen import _full_pools  # noqa: E402
from model import ARCHITECTURES  # noqa: E402
from metrics import score as _score  # noqa: E402
from train import batch, encode, predict  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 20261230

# 凍結セットの言い回しは学習側で使わない (frozen.py の文型と分離)。
_FORBIDDEN = ("って", "みたいな", "くらい", "のほうが", "さえあれば",
              "なんて", "こそ", "むけの", "いりの", "だけが", "として",
              "ほど", "みたら", "belongs", "keep the", "after the",
              "because the", "without the", "before you",
              # dev セットの言い回しも学習側で使わない
              "ばかり", "までに", "について", "にとって", "による",
              "にたいして", "をつうじて", "にかんして", "のもとで",
              "をめぐって", "にくわえて", "although", "unless",
              "whenever", "wherever")


def _phrase_templates():
    """フレーズのランダム合成。助詞・接続・語順の組み合わせを広げる。"""
    T = {}
    particles = ["は", "が", "を", "に", "へ", "と", "も", "で", "から",
                 "まで", "の", "や"]
    connectives = ["けど", "ので", "たら", "ても", "ながら", "し",
                   "てから", "まえに", "あとで"]

    def noun_phrase(c):
        kind = c.rng.random()
        if kind < 0.45:
            return [c.ja(c.ja_noun())]
        if kind < 0.8:
            return [c.en_seg(c.en())]
        return [c.en_seg(c.en_tech())]

    def joined(c, parts):
        segments = []
        for part in parts:
            if isinstance(part, str):
                segments.append(c.ja(part))
            elif isinstance(part, tuple):
                segments.append(part)
            else:
                segments.extend(part)
        return segments

    def synth(c):
        pattern = c.rng.randrange(8)
        p = lambda: c.rng.choice(particles)  # noqa: E731
        if pattern == 0:
            return joined(c, [noun_phrase(c), p(), noun_phrase(c), p(),
                              c.ja(c.ja_verb(c.rng.choice(
                                  ["past", "masu", "nai", "tai"])))])
        if pattern == 1:
            return joined(c, [noun_phrase(c), p(), noun_phrase(c), "は",
                              c.ja(c.ja_iadj(c.rng.choice(
                                  ["dict", "past", "nai"])))])
        if pattern == 2:
            return joined(c, [c.ja(c.ja_noun() + p()), c.en_seg(c.en_tech()),
                              c.ja(c.rng.choice(gen._SURU_FORMS)),
                              c.rng.choice(connectives),
                              noun_phrase(c), p(),
                              c.ja(c.ja_verb("past"))])
        if pattern == 3:
            return joined(c, [noun_phrase(c), "と", noun_phrase(c), "を",
                              c.ja(c.ja_verb("past") + c.rng.choice(
                                  connectives)),
                              noun_phrase(c), "が",
                              c.ja(c.ja_iadj())])
        if pattern == 4:
            words = [c.en_seg(c.en())]
            for _ in range(c.rng.randrange(1, 4)):
                words += [c.lit(" "), c.en_seg(c.en())]
            return joined(c, [c.ja(c.ja_noun() + "は")] + words +
                          [c.ja(c.rng.choice(["です", "だった", "をみた",
                                              "がすき"]))])
        if pattern == 5:
            return joined(c, [c.en_seg(c.en_proper()), "の", noun_phrase(c),
                              p(), c.ja(c.ja_verb("past") + "ので"),
                              noun_phrase(c), "も",
                              c.ja(c.ja_iadj("past"))])
        if pattern == 6:
            return joined(c, [noun_phrase(c), p(), noun_phrase(c), p(),
                              noun_phrase(c), p(),
                              c.ja(c.ja_verb(c.rng.choice(
                                  ["past", "masu", "te"])))])
        return joined(c, [c.ja(c.rng.choice(
            ["きょうは", "あした", "いま", "さっき", "あとで"])),
            noun_phrase(c), p(), c.en_seg(c.en_tech()),
            c.ja(c.rng.choice(gen._SURU_FORMS) + c.rng.choice(connectives)),
            noun_phrase(c), "は", c.ja(c.ja_iadj())])

    for i in range(8):
        T[f"phrase-synth-{i}"] = synth
    return T


def build_rows(base_count=120000, phrase_count=140000, contrast_pairs=20000):
    pools, ambig = _full_pools()
    contamination = ContaminationIndex([s for _n, s in extract_eval()])
    frozen_norm = frozen_keys()
    seen = {r["keys"] for name in ("train", "heldout", "contrast",
                                   "frozen", "frozen_contrast", "dev", "dev_contrast",
                                   "known_vocab_heldout_template",
                                   "known_vocab_train_template")
            for r in _load_named(name)}

    def checked(rows):
        out = []
        for row in rows:
            if normalize(row["keys"]) in frozen_norm:
                continue
            if any(word in row["keys"] for word in _FORBIDDEN
                   if word.isascii()):
                continue
            out.append(row)
        return out

    base_templates = gen._train_templates()
    base, rej_c, rej_d = gen.generate_split(
        "final-base", base_count, random.Random(f"{SEED}:base"), pools, ambig,
        base_templates, gen._template_weights(base_templates),
        contamination, seen)
    print("base", len(base), "rejected", rej_c, rej_d, flush=True)

    phrase_templates = _phrase_templates()
    phrase, rej_c, rej_d = gen.generate_split(
        "final-phrase", phrase_count, random.Random(f"{SEED}:phrase"), pools,
        ambig, phrase_templates,
        [1.0] * len(phrase_templates), contamination, seen)
    print("phrase", len(phrase), "rejected", rej_c, rej_d, flush=True)

    contrast = make_training_pairs(contrast_pairs, seed=f"{SEED}:contrast")
    print("contrast pairs", len(contrast) // 2, flush=True)

    rows = checked(base) + checked(phrase) + contrast
    random.Random(SEED).shuffle(rows)
    digest = hashlib.sha256(
        "\n".join(r["keys"] for r in rows).encode()).hexdigest()
    print("total rows", len(rows), "keys sha256", digest, flush=True)
    return rows, digest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=int, default=120000)
    parser.add_argument("--phrase", type=int, default=140000)
    parser.add_argument("--contrast-pairs", type=int, default=20000)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--dict-features", choices=("full", "upstream"),
                        default="full")
    parser.add_argument("--out", default="tcn-final")
    parser.add_argument("--resume", action="store_true",
                        help="epoch ごとの学習状態から再開する")
    parser.add_argument("--eval-every-steps", type=int, default=400,
                        help="dev2 で評価して最良 checkpoint を残す間隔")
    parser.add_argument("--corpus", type=int, default=0,
                        help="実コーパスを混ぜる件数")
    parser.add_argument("--corpus-file", default="corpus.jsonl")
    parser.add_argument("--extra-file", default="",
                        help="追加学習データ (data/ 配下の jsonl)")
    parser.add_argument("--arch", default="tcn",
                        choices=sorted(ARCHITECTURES))
    parser.add_argument("--corpus-latin-repeat", type=int, default=1,
                        help="英字入り実文の複製倍率")
    args = parser.parse_args()
    torch.set_num_threads(int(os.environ.get("JAEN_THREADS", "4")))
    torch.manual_seed(SEED)
    rows, digest = build_rows(args.base, args.phrase, args.contrast_pairs)
    if args.corpus:
        corpus_path = os.path.join(HERE, "data", args.corpus_file)
        corpus_rows = [json.loads(line) for line in
                       open(corpus_path, encoding="utf-8") if line.strip()]
        random.Random(SEED).shuffle(corpus_rows)
        picked = corpus_rows[:args.corpus]
        del corpus_rows
        for r in picked:
            r.pop("tokens", None)
            r.pop("surface", None)
        rows = rows + picked
        if args.corpus_latin_repeat > 1:
            latin = [r for r in picked if "E" in r["labels"]]
            rows = rows + latin * (args.corpus_latin_repeat - 1)
            print(f"latin repeat x{args.corpus_latin_repeat}: "
                  f"+{len(latin) * (args.corpus_latin_repeat - 1)}")
        random.Random(SEED + 1).shuffle(rows)
        digest = hashlib.sha256(
            "\n".join(r["keys"] for r in rows).encode()).hexdigest()
        print("with corpus", args.corpus, "total", len(rows),
              "keys sha256", digest, flush=True)
    if args.extra_file:
        extra_path = os.path.join(HERE, "data", args.extra_file)
        extra = [json.loads(line) for line in
                 open(extra_path, encoding="utf-8") if line.strip()]
        rows = rows + extra
        print("with extra", len(extra), "total", len(rows), flush=True)
        del extra
    extractor = DictFeatures(args.dict_features)
    encoded = encode(rows, extractor)
    row_count = len(rows)
    del rows
    # 調整は dev2 (実文) を主、今の dev は診断。frozen は最終判定だけ。
    eval_names = [name for name in
                  ("dev2", "dev", "dev_contrast", "contrast", "heldout")
                  if os.path.exists(os.path.join(HERE, "data",
                                                 name + ".jsonl"))]
    eval_sets = {name: _load_named(name) for name in eval_names}
    select_name = "dev2" if "dev2" in eval_sets else "dev"
    select_rows = eval_sets[select_name]
    select_encoded = encode(select_rows, extractor)
    model = ARCHITECTURES[args.arch](dict_feature_dim=FEATURE_DIM)
    print("params", sum(p.numel() for p in model.parameters()), flush=True)
    epochs, batch_size, lr = args.epochs, 256, 1e-3
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr,
                                  weight_decay=0.01)
    steps_per_epoch = (row_count + batch_size - 1) // batch_size
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=lr, total_steps=steps_per_epoch * epochs,
        pct_start=0.05)
    generator = torch.Generator().manual_seed(SEED)
    history = []
    started = time.time()
    start_epoch = 0
    global_step = 0
    best = {"score": -1.0, "step": 0, "epoch": 0}
    state_path = os.path.join(HERE, "checkpoints", args.out + "-state.pt")
    if args.resume and os.path.exists(state_path):
        state = torch.load(state_path, weights_only=False)
        assert state["keys_sha256"] == digest, "resume: data mismatch"
        assert state["args"] == vars(args) | {"resume": True}, \
            "resume: args mismatch"
        model.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        generator.set_state(state["generator"])
        history = state["history"]
        start_epoch = state["epoch"]
        global_step = state.get("global_step", 0)
        best = state.get("best", best)
        started -= state["elapsed_seconds"]
        print("resumed after epoch", start_epoch, flush=True)
    for epoch in range(start_epoch, epochs):
        model.train()
        indices = list(range(row_count))
        indices.sort(key=lambda i: len(encoded[i]["ids"]))
        chunks = [indices[i:i + batch_size]
                  for i in range(0, len(indices), batch_size)]
        order = torch.randperm(len(chunks), generator=generator).tolist()
        total_loss = steps = 0
        for chunk_index in order:
            ids, kinds, context, flags, gold, mask, df = batch(
                encoded, chunks[chunk_index])
            loss = model.loss(ids, kinds, context, flags, gold, mask, df)
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            total_loss += float(loss.detach())
            steps += 1
            global_step += 1
            if (args.eval_every_steps
                    and global_step % args.eval_every_steps == 0):
                model.eval()
                preds = predict(model, select_rows, select_encoded)
                result = _score([{"gold": r["labels"], "pred": pred, **r}
                                 for r, pred in zip(select_rows, preds)])
                value = result["boundary_f1"] or 0.0
                print(json.dumps(
                    {"step": global_step, "epoch": epoch + 1,
                     select_name: {
                         "boundary_f1": round(value, 4),
                         "span_exact_match": round(
                             result["span_exact_match"], 4)}},
                    sort_keys=True), flush=True)
                if value > best["score"]:
                    best = {"score": value, "step": global_step,
                            "epoch": epoch + 1,
                            "span_exact_match": result["span_exact_match"]}
                    torch.save(
                        {"arch": args.arch, "seed": SEED, "epoch": epoch + 1,
                         "step": global_step, "best": best,
                         "dict_features": args.dict_features,
                         "state_dict": model.state_dict()},
                        os.path.join(HERE, "checkpoints",
                                     args.out + "-best.pt"))
                model.train()
        model.eval()
        entry = {"epoch": epoch + 1,
                 "loss": round(total_loss / steps, 4),
                 "elapsed_seconds": round(time.time() - started, 1)}
        for name, eval_rows in eval_sets.items():
            result = score_rows(model, eval_rows, extractor)
            entry[name] = {
                "boundary_f1": (round(result["boundary_f1"], 4)
                                if result["boundary_f1"] is not None
                                else None),
                "span_exact_match": round(result["span_exact_match"], 4),
            }
            if "contrast_target" in result:
                entry[name]["pair_accuracy"] = round(
                    result["contrast_target"]["pair_accuracy"], 4)
        history.append(entry)
        print(json.dumps(entry, ensure_ascii=False, sort_keys=True),
              flush=True)
        torch.save({"arch": args.arch, "seed": SEED, "epoch": epoch + 1,
                    "dict_features": args.dict_features,
                    "state_dict": model.state_dict()},
                   os.path.join(HERE, "checkpoints", args.out + ".pt"))
        # ランタイム再起動で落ちても epoch 境界から正確に再開できるよう、
        # optimizer / scheduler / 乱数状態まで保存する。
        torch.save({"args": vars(args) | {"resume": True},
                    "keys_sha256": digest, "epoch": epoch + 1,
                    "model": model.state_dict(),
                    "optimizer": optimizer.state_dict(),
                    "scheduler": scheduler.state_dict(),
                    "generator": generator.get_state(),
                    "history": history, "global_step": global_step,
                    "best": best,
                    "elapsed_seconds": time.time() - started},
                   state_path)
    report = {"recipe": f"full-vocab base{args.base} + phrase{args.phrase} + contrast{args.contrast_pairs} pairs",
              "dict_features": args.dict_features,
              "rows": row_count, "keys_sha256": digest, "epochs": epochs,
              "lr": lr, "history": history, "best": best,
              "select_on": select_name, "corpus": args.corpus,
              "train_seconds": round(time.time() - started, 1)}
    with open(os.path.join(HERE, "checkpoints", args.out + "-report.json"),
              "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
