# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""調整用 dev セット (既知語、学習とも凍結とも違う文型)。

2026-12-30 Kaede 指示。比率・epoch などの調整は dev で選び、frozen は
最終判定だけに使う。ここの文型・言い回しは学習側生成器に入れない。
語彙は辞書全語彙 (既知語)。

出力 (gitignore、ハッシュを台帳に記録):
  data/dev.jsonl           8,000文
  data/dev_contrast.jsonl  1,500組 / 3,000文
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
from frozen import _full_pools  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = "20261230:dev"


def _dev_templates():
    T = {}
    # 日本語のみ (train/heldout/frozen に無い言い回し)
    T["dv-ja-01"] = lambda c: [c.ja(c.ja_noun() + "ばかり" + c.ja_iadj())]
    T["dv-ja-02"] = lambda c: [c.ja(c.ja_noun() + "までに" + c.ja_noun()
                                    + "を" + c.ja_verb("past"))]
    T["dv-ja-03"] = lambda c: [c.ja(c.ja_noun() + "について" + c.ja_noun()
                                    + "が" + c.ja_iadj())]
    T["dv-ja-04"] = lambda c: [c.ja(c.ja_noun() + "にとって" + c.ja_noun()
                                    + "は" + c.ja_iadj("nai"))]
    # 混在
    T["dv-mix-01"] = lambda c: [c.ja(c.ja_noun() + "による"),
                                c.en_seg(c.en()),
                                c.ja("が" + c.ja_iadj())]
    T["dv-mix-02"] = lambda c: [c.en_seg(c.en()),
                                c.ja("にたいして" + c.ja_noun() + "を"
                                     + c.ja_verb("past"))]
    T["dv-mix-03"] = lambda c: [c.ja(c.ja_noun() + "をつうじて"),
                                c.en_seg(c.en_tech()),
                                c.ja("を" + c.ja_verb("masu"))]
    T["dv-mix-04"] = lambda c: [c.en_seg(c.en()),
                                c.ja("にかんして" + c.ja_noun() + "は"
                                     + c.ja_iadj())]
    T["dv-mix-05"] = lambda c: [c.ja(c.ja_noun() + "のもとで"),
                                c.en_seg(c.en_tech()),
                                c.ja(c.rng.choice(gen._SURU_FORMS))]
    T["dv-mix-06"] = lambda c: [c.en_seg(c.en()),
                                c.ja("をめぐって" + c.ja_noun() + "が"
                                     + c.ja_verb("past"))]
    T["dv-mix-07"] = lambda c: [c.ja(c.ja_noun() + "にくわえて"),
                                c.en_seg(c.en()),
                                c.ja("も" + c.ja_iadj())]
    T["dv-mix-08"] = lambda c: [c.en_seg(c.en_tech()),
                                c.ja("ばかり" + c.ja_noun() + "が"
                                     + c.ja_iadj("past"))]
    T["dv-mix-09"] = lambda c: [c.ja(c.ja_noun() + "までに"),
                                c.en_seg(c.en()),
                                c.ja("を" + c.ja_verb("tai"))]
    T["dv-mix-10"] = lambda c: [c.en_seg(c.en()),
                                c.ja("について" + c.ja_noun() + "を"
                                     + c.ja_verb("past"))]
    # 英語のみ
    T["dv-en-01"] = lambda c: [c.en_seg("although"), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("was"), c.lit(" "),
                               c.en_seg(c.en())]
    T["dv-en-02"] = lambda c: [c.en_seg("unless"), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("is"), c.lit(" "),
                               c.en_seg("ready")]
    T["dv-en-03"] = lambda c: [c.en_seg("whenever"), c.lit(" "),
                               c.en_seg("we"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("the"), c.lit(" "),
                               c.en_seg(c.en())]
    T["dv-en-04"] = lambda c: [c.en_seg("wherever"), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("goes")]
    # 曖昧語
    T["dv-amb-01"] = lambda c: [c.ja(gen._ambig_kana(c) + "ばかり"
                                     + c.ja_iadj())]
    T["dv-amb-02"] = lambda c: [c.en_seg("although"), c.lit(" "),
                                c.en_seg("the"), c.lit(" "),
                                c.en_seg(c.ambig_word("romanized")),
                                c.lit(" "), c.en_seg("was"), c.lit(" "),
                                c.en_seg(c.en())]
    T["dv-amb-03"] = lambda c: [c.ja(c.ja_noun() + "にとって"
                                     + gen._ambig_kana(c) + "は"
                                     + c.ja_iadj())]
    T["dv-amb-04"] = lambda c: [c.en_seg("whenever"), c.lit(" "),
                                c.en_seg("we"), c.lit(" "),
                                c.en_seg(c.ambig_word("homograph")),
                                c.lit(" "), c.en_seg("the"), c.lit(" "),
                                c.en_seg(c.en())]
    return T


def _dev_contrast_pair(c, target, kind):
    """dev 対照ペア。評価・凍結・学習側の文型とは分ける。"""
    if kind == "short":
        kana = gen._SHORT_JA_KANA[target]
        if target in ("to", "no"):
            ja = [c.ja(c.ja_noun() + kana + c.ja_noun() + "ばかり"
                       + c.ja_iadj())]
            ja_template = "dv-ct-ja-short-particle"
        else:
            starters = [w for w in c.pools["ja_common"]
                        if w.startswith(kana) and len(w) >= 3]
            word = c.rng.choice(starters)
            c.vocab.append(word)
            ja = [c.ja(word + "ばかり" + c.ja_iadj())]
            ja_template = "dv-ct-ja-short-initial"
        en_frames = {
            "to": [c.en_seg("although"), c.lit(" "), c.en_seg("we"),
                   c.lit(" "), c.en_seg("went"), c.lit(" "), c.en_seg("to"),
                   c.lit(" "), c.en_seg(c.en())],
            "no": [c.en_seg("unless"), c.lit(" "), c.en_seg("no"), c.lit(" "),
                   c.en_seg(c.en()), c.lit(" "), c.en_seg("is"), c.lit(" "),
                   c.en_seg("ready")],
            "so": [c.en_seg("although"), c.lit(" "), c.en_seg("so"),
                   c.lit(" "), c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                   c.lit(" "), c.en_seg("was"), c.lit(" "), c.en_seg(c.en())],
            "do": [c.en_seg("whenever"), c.lit(" "), c.en_seg("we"),
                   c.lit(" "), c.en_seg("do"), c.lit(" "), c.en_seg("the"),
                   c.lit(" "), c.en_seg(c.en())],
            "go": [c.en_seg("wherever"), c.lit(" "), c.en_seg("we"),
                   c.lit(" "), c.en_seg("go"), c.lit(" "), c.en_seg("the"),
                   c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                   c.en_seg("follows")],
        }
        return (ja_template, ja), ("dv-ct-en-short-" + target,
                                   en_frames[target])
    kana = dict(gen._AMBIG_KANA_PAIRS)[target]
    ja_variants = [
        ("dv-ct-ja-01", lambda: [c.ja(kana + "ばかり" + c.ja_iadj())]),
        ("dv-ct-ja-02", lambda: [c.ja(c.ja_noun() + "にとって" + kana + "は"
                                      + c.ja_iadj())]),
        ("dv-ct-ja-03", lambda: [c.ja(kana + "について" + c.ja_noun() + "が"
                                      + c.ja_iadj())]),
        ("dv-ct-ja-04", lambda: [c.ja(kana + "による" + c.ja_noun() + "が"
                                      + c.ja_iadj("past"))]),
    ]
    en_variants = [
        ("dv-ct-en-01", lambda: [c.en_seg("although"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("was"), c.lit(" "),
                                 c.en_seg(c.en())]),
        ("dv-ct-en-02", lambda: [c.en_seg("whenever"), c.lit(" "),
                                 c.en_seg("we"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(c.en())]),
        ("dv-ct-en-03", lambda: [c.en_seg("unless"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("is"), c.lit(" "),
                                 c.en_seg("ready")]),
        ("dv-ct-en-04", lambda: [c.en_seg("wherever"), c.lit(" "),
                                 c.en_seg("the"), c.lit(" "),
                                 c.en_seg(target), c.lit(" "),
                                 c.en_seg("goes")]),
    ]
    ja_template, ja_fn = c.rng.choice(ja_variants)
    en_template, en_fn = c.rng.choice(en_variants)
    return (ja_template, ja_fn()), (en_template, en_fn())


def _existing_keys():
    seen = set()
    for name in ("train", "heldout", "contrast", "frozen",
                 "frozen_contrast", "known_vocab_heldout_template",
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
    contamination = ContaminationIndex(
        [s for name, s in extract_eval() if name != "frozen"])
    seen = _existing_keys()

    templates = _dev_templates()
    rows, rej_c, rej_d = gen.generate_split(
        "dev", 8000, random.Random(SEED + ":main"), pools, ambig, templates,
        gen._template_weights(templates), contamination, seen)
    path = _write("dev", rows)
    summary = {"dev": {
        "count": len(rows),
        "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
        "rejected_contamination": rej_c,
        "rejected_duplicate": rej_d,
        "template_kinds": dict(sorted(collections.Counter(
            r["template"].split("-")[1] for r in rows).items())),
        "templates": sorted(templates),
    }}
    print("dev", json.dumps(summary["dev"], ensure_ascii=False), flush=True)

    original = gen._contrast_pair
    gen._contrast_pair = _dev_contrast_pair
    try:
        crows, rej_c, rej_d = gen.generate_contrast(
            1500, random.Random(SEED + ":contrast"), pools, ambig,
            contamination, seen)
    finally:
        gen._contrast_pair = original
    for row in crows:
        row["split"] = "dev_contrast"
        row["id"] = "dev-" + row["id"]
        row["pair_id"] = "dev-" + row["pair_id"]
    path = _write("dev_contrast", crows)
    summary["dev_contrast"] = {
        "count": len(crows),
        "pairs": len(crows) // 2,
        "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
        "rejected_contamination": rej_c,
        "rejected_duplicate": rej_d,
        "target_kind": dict(sorted(collections.Counter(
            r["target_kind"] for r in crows).items())),
    }
    print("dev_contrast",
          json.dumps(summary["dev_contrast"], ensure_ascii=False),
          flush=True)
    with open(os.path.join(HERE, "dev-report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
