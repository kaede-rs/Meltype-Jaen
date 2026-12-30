# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""合否用凍結セット (既知語・未知文・未知フレーズ) の生成。

2026-12-30 の方針決定に基づく。学習データを広げる前に作り、ここの
文型・言い回しは学習側の生成器 (generate.py の train 文型と、今後足す
フレーズ合成) から除外する。語彙は辞書全語彙 (既知語) を使い、文と
フレーズだけが未知。heldout は原因分析に使ったため合否には使わない。

出力 (gitignore、ハッシュを台帳に記録):
  data/frozen.jsonl           12,000文
  data/frozen_contrast.jsonl  2,500組 / 5,000文
混入チェック: 評価データ (Quality 等) と既存 train/heldout/contrast/
known_vocab_* の打鍵列重なりを除去して生成する。生成後は
contamination.py が frozen を評価側として扱い、学習データ側の混入を
検査する。
"""

import collections
import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate as gen  # noqa: E402
from contamination import ContaminationIndex, extract_eval  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = "20261230:frozen"


def _frozen_templates():
    T = {}
    # 日本語のみ
    T["fz-ja-01"] = lambda c: [c.ja(c.ja_noun() + "だけが" + c.ja_iadj())]
    T["fz-ja-02"] = lambda c: [c.ja(c.ja_verb("te") + "みたら" + c.ja_noun()
                                    + "が" + c.ja_verb("past"))]
    T["fz-ja-03"] = lambda c: [c.ja(c.ja_noun() + "として" + c.ja_noun()
                                    + "を" + c.ja_verb("past"))]
    T["fz-ja-04"] = lambda c: [c.ja(c.ja_noun() + "ほど" + c.ja_iadj("nai"))]
    # 混在 (助詞・言い回しは train/heldout 文型に無い組み合わせ)
    T["fz-mix-01"] = lambda c: [c.ja(c.ja_noun() + "って"), c.en_seg(c.en()),
                                c.ja("のことだ")]
    T["fz-mix-02"] = lambda c: [c.en_seg(c.en()),
                                c.ja("みたいな" + c.ja_noun() + "が"
                                     + c.ja_iadj())]
    T["fz-mix-03"] = lambda c: [c.ja(c.ja_noun() + "くらい"), c.en_seg(c.en()),
                                c.ja("が" + c.ja_iadj())]
    T["fz-mix-04"] = lambda c: [c.en_seg(c.en()),
                                c.ja("より" + c.ja_noun() + "のほうが"
                                     + c.ja_iadj())]
    T["fz-mix-05"] = lambda c: [c.ja(c.ja_noun() + "さえあれば"),
                                c.en_seg(c.en_tech()),
                                c.ja("を" + c.ja_verb("tai"))]
    T["fz-mix-06"] = lambda c: [c.en_seg(c.en()),
                                c.ja("なんて" + c.ja_noun() + "は"
                                     + c.ja_iadj("nai"))]
    T["fz-mix-07"] = lambda c: [c.ja(c.ja_noun() + "こそ"), c.en_seg(c.en()),
                                c.ja("だ")]
    T["fz-mix-08"] = lambda c: [c.en_seg(c.en_tech()),
                                c.ja("こそ" + c.ja_noun() + "に"
                                     + c.ja_verb("tai"))]
    T["fz-mix-09"] = lambda c: [c.ja(c.ja_noun() + "むけの"),
                                c.en_seg(c.en()),
                                c.ja("を" + c.ja_verb("past"))]
    T["fz-mix-10"] = lambda c: [c.en_seg(c.en()),
                                c.ja("いりの" + c.ja_noun() + "が"
                                     + c.ja_iadj())]
    # 英語のみ
    T["fz-en-01"] = lambda c: [c.en_seg("after"), c.lit(" "), c.en_seg("the"),
                               c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                               c.en_seg("we"), c.lit(" "),
                               c.en_seg(c.en_tech()), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en())]
    T["fz-en-02"] = lambda c: [c.en_seg("because"), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("was"), c.lit(" "),
                               c.en_seg(c.en())]
    T["fz-en-03"] = lambda c: [c.en_seg("without"), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("i"), c.lit(" "),
                               c.en_seg("cannot"), c.lit(" "),
                               c.en_seg(c.en())]
    T["fz-en-04"] = lambda c: [c.en_seg("before"), c.lit(" "),
                               c.en_seg("you"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("the"), c.lit(" "),
                               c.en_seg(c.en()), c.lit(" "),
                               c.en_seg("please"), c.lit(" "),
                               c.en_seg(c.en_tech()), c.lit(" "),
                               c.en_seg("it")]
    # 曖昧語
    T["fz-amb-01"] = lambda c: [c.ja(gen._ambig_kana(c) + "って" + c.ja_noun()
                                     + "のことだ")]
    T["fz-amb-02"] = lambda c: [c.en_seg("the"), c.lit(" "),
                                c.en_seg(c.ambig_word("romanized")),
                                c.lit(" "), c.en_seg("belongs"), c.lit(" "),
                                c.en_seg("here")]
    T["fz-amb-03"] = lambda c: [c.ja(c.ja_noun() + "と" + gen._ambig_kana(c)
                                     + "のどちらが" + c.ja_iadj())]
    T["fz-amb-04"] = lambda c: [c.en_seg("we"), c.lit(" "), c.en_seg("keep"),
                                c.lit(" "), c.en_seg("the"), c.lit(" "),
                                c.en_seg(c.ambig_word("homograph")),
                                c.lit(" "), c.en_seg("near"), c.lit(" "),
                                c.en_seg("the"), c.lit(" "), c.en_seg(c.en())]
    return T


def _frozen_contrast_pair(c, target, kind):
    """凍結対照ペア。文型は評価 contrast / 学習側のどちらとも分ける。"""
    if kind == "short":
        kana = gen._SHORT_JA_KANA[target]
        if target in ("to", "no"):
            ja = [c.ja(c.ja_noun() + kana + c.ja_noun() + "だけが"
                       + c.ja_iadj())]
            ja_template = "fz-ct-ja-short-particle"
        else:
            starters = [w for w in c.pools["ja_common"]
                        if w.startswith(kana) and len(w) >= 3]
            word = c.rng.choice(starters)
            c.vocab.append(word)
            ja = [c.ja(word + "だけが" + c.ja_iadj())]
            ja_template = "fz-ct-ja-short-initial"
        en_frames = {
            "to": [c.en_seg("we"), c.lit(" "), c.en_seg("went"), c.lit(" "),
                   c.en_seg("to"), c.lit(" "), c.en_seg("the"), c.lit(" "),
                   c.en_seg(c.en())],
            "no": [c.en_seg("we"), c.lit(" "), c.en_seg("have"), c.lit(" "),
                   c.en_seg("no"), c.lit(" "), c.en_seg(c.en()),
                   c.lit(" "), c.en_seg("here")],
            "so": [c.en_seg("the"), c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                   c.en_seg("was"), c.lit(" "), c.en_seg("so"), c.lit(" "),
                   c.en_seg(c.en())],
            "do": [c.en_seg("we"), c.lit(" "), c.en_seg("do"), c.lit(" "),
                   c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                   c.lit(" "), c.en_seg("here")],
            "go": [c.en_seg("the"), c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                   c.en_seg("will"), c.lit(" "), c.en_seg("go"), c.lit(" "),
                   c.en_seg("home")],
        }
        return (ja_template, ja), ("fz-ct-en-short-" + target,
                                   en_frames[target])
    kana = dict(gen._AMBIG_KANA_PAIRS)[target]
    ja_variants = [
        ("fz-ct-ja-01", lambda: [c.ja(kana + "だけが" + c.ja_iadj())]),
        ("fz-ct-ja-02", lambda: [c.ja(kana + "って" + c.ja_noun()
                                      + "のことだ")]),
        ("fz-ct-ja-03", lambda: [c.ja(c.ja_noun() + "より" + kana
                                      + "のほうが" + c.ja_iadj())]),
        ("fz-ct-ja-04", lambda: [c.ja(kana + "みたいな" + c.ja_noun()
                                      + "が" + c.ja_iadj())]),
    ]
    en_variants = [
        ("fz-ct-en-01", lambda: [c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("belongs"), c.lit(" "),
                                 c.en_seg("here")]),
        ("fz-ct-en-02", lambda: [c.en_seg("we"), c.lit(" "),
                                 c.en_seg("keep"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("near"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(c.en())]),
        ("fz-ct-en-03", lambda: [c.en_seg("after"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("we"), c.lit(" "),
                                 c.en_seg(c.en())]),
        ("fz-ct-en-04", lambda: [c.en_seg("because"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("was"), c.lit(" "),
                                 c.en_seg(c.en())]),
    ]
    ja_template, ja_fn = c.rng.choice(ja_variants)
    en_template, en_fn = c.rng.choice(en_variants)
    return (ja_template, ja_fn()), (en_template, en_fn())


def _full_pools():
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
    return pools, ambig


def _existing_keys():
    seen = set()
    for name in ("train", "heldout", "contrast",
                 "known_vocab_heldout_template",
                 "known_vocab_train_template"):
        path = os.path.join(HERE, "data", name + ".jsonl")
        if os.path.isfile(path):
            for line in open(path, encoding="utf-8"):
                if line.strip():
                    seen.add(json.loads(line)["keys"])
    return seen


def _write(name, rows):
    path = os.path.join(HERE, "data", name + ".jsonl")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True)
                     + "\n")
    return path


def main():
    pools, ambig = _full_pools()
    # 凍結セット自体は評価側なので、生成時の混入チェックは
    # 既存評価データに対してだけ行う (frozen を含めない)。
    eval_strings = [s for name, s in extract_eval()
                    if name != "frozen"]
    contamination = ContaminationIndex(eval_strings)
    seen = _existing_keys()

    templates = _frozen_templates()
    rng = random.Random(SEED + ":main")
    rows, rej_c, rej_d = gen.generate_split(
        "frozen", 12000, rng, pools, ambig, templates,
        gen._template_weights(templates), contamination, seen)
    path = _write("frozen", rows)
    summary = {
        "frozen": {
            "count": len(rows),
            "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
            "rejected_contamination": rej_c,
            "rejected_duplicate": rej_d,
            "template_kinds": dict(sorted(collections.Counter(
                r["template"].split("-")[1] for r in rows).items())),
            "templates": sorted(templates),
        }
    }
    print("frozen", json.dumps(summary["frozen"], ensure_ascii=False),
          flush=True)

    # 凍結対照: generate_contrast と同じ手順で、ペア生成だけ差し替える。
    rng = random.Random(SEED + ":contrast")
    original = gen._contrast_pair
    gen._contrast_pair = _frozen_contrast_pair
    try:
        crows, rej_c, rej_d = gen.generate_contrast(
            2500, rng, pools, ambig, contamination, seen)
    finally:
        gen._contrast_pair = original
    for row in crows:
        row["split"] = "frozen_contrast"
        row["id"] = "frozen-" + row["id"]
        row["pair_id"] = "frozen-" + row["pair_id"]
    path = _write("frozen_contrast", crows)
    summary["frozen_contrast"] = {
        "count": len(crows),
        "pairs": len(crows) // 2,
        "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
        "rejected_contamination": rej_c,
        "rejected_duplicate": rej_d,
        "target_kind": dict(sorted(collections.Counter(
            r["target_kind"] for r in crows).items())),
    }
    print("frozen_contrast",
          json.dumps(summary["frozen_contrast"], ensure_ascii=False),
          flush=True)
    with open(os.path.join(HERE, "frozen-report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
