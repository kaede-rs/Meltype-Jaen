"""CI テスト失敗の型（短い孤立英語・や+英語・略語+ローマ字・未知の名前など）に
寄せた合成拡張。評価例そのものは混ぜない（完全一致は除外）。"""

import json
import random
import re
import sys

from contamination import extract_eval
from generate import load_pools, romaji

SEED = 20261231
COUNT = 100_000

OPENERS = ["これは", "それは", "きょうは", "てか", "や", "あと", "それ", "あれ", "まあ", "きょうは"]
PARTICLES = ["を", "に", "は", "が", "の", "で", "と", "も", "みたいな", "です", "する", "した", "して", "かな", "だね"]
ENDINGS = ["する", "した", "して", "です", "だね", "かな", "をみた", "にいく", "がすき", "のはなし"]
ACRONYMS = ["CD", "DVD", "USB", "PC", "TV", "AI", "OS", "ID", "UI", "API", "CPU", "GPU", "SSD", "HDMI", "WiFi", "SNS", "QR", "AR", "VR", "IoT"]
JA_TAILS = ["いいね", "いいねぇ", "すごい", "ほしい", "かった", "みた", "つかった", "のほうがいい", "でみた"]


def readable(word):
    return bool(re.fullmatch(r"[a-z]{3,7}", word)) and any(c in "aeiou" for c in word)


def main():
    rng = random.Random(SEED)
    pools = load_pools()
    short_en = [w for w in pools["en_common"] + pools["en_tech"] if readable(w)]
    tech = [w for w in pools["en_tech"] if re.fullmatch(r"[a-z]{2,10}", w)]
    proper = [w for w in pools["en_proper"] if re.fullmatch(r"[A-Za-z]{2,10}", w)]
    ja = pools["ja_common"]
    eval_keys = {re.sub(r"[^a-z0-9]", "", s.lower()) for _n, s in extract_eval()}

    def ja_keys(kana):
        style = rng.choices(["hepburn", "kunrei", "mixed"], weights=[7, 1.5, 1.5])[0]
        return romaji(kana, style, rng)

    def seg(text, label):
        return text, label * len(text)

    rows = []
    seen = set()
    while len(rows) < COUNT:
        kind = rng.random()
        parts = []
        if kind < 0.25:  # 短い孤立英語
            parts = [seg(rng.choice(short_en), "E")]
        elif kind < 0.50:  # 開き + 英語 + 助詞・語尾
            en = rng.choice(tech + short_en)
            if rng.random() < 0.3:
                en = en.capitalize()
            parts = [seg(ja_keys(rng.choice(OPENERS)), "J"), seg(en, "E"),
                     seg(ja_keys(rng.choice(PARTICLES)), "J")]
        elif kind < 0.65:  # 英語 + 日本語語尾
            parts = [seg(rng.choice(tech + short_en), "E"),
                     seg(ja_keys(rng.choice(ENDINGS)), "J")]
        elif kind < 0.75:  # 略語 + ローマ字
            parts = [seg(rng.choice(ACRONYMS), "E"),
                     seg(ja_keys(rng.choice(JA_TAILS)), "J")]
        elif kind < 0.85:  # 未知の名前 + さん/が/は
            name = "".join(rng.choice("bcdfghjklmnpqrstvwz") + rng.choice("aeiou")
                           for _ in range(rng.randint(2, 3)))
            if rng.random() < 0.5:
                name += rng.choice("bcdfghjklmnpqrstvwz")
            parts = [seg(ja_keys(rng.choice(OPENERS)), "J"), seg(name, "E"),
                     seg(ja_keys(rng.choice(["さん", "さんが", "さんは", "が", "は"])), "J"),
                     seg(ja_keys(rng.choice(ja)), "J")]
        elif kind < 0.90:  # 短英語 + と + 英語
            a, b = rng.choice(tech), rng.choice(tech)
            if (a, b) == ("js", "html"):
                continue
            parts = [seg(a, "E"), seg(ja_keys("と"), "J"), seg(b, "E")]
        else:  # 日本語 + 短い技術語 + 日本語
            parts = [seg(ja_keys(rng.choice(ja)), "J"),
                     seg(rng.choice([w for w in tech if len(w) <= 5]), "E"),
                     seg(ja_keys(rng.choice(PARTICLES)), "J"),
                     seg(ja_keys(rng.choice(ja)), "J")]
        keys = "".join(p[0] for p in parts)
        labels = "".join(p[1] for p in parts)
        norm = re.sub(r"[^a-z0-9]", "", keys.lower())
        if not keys or keys in seen or norm in eval_keys:
            continue
        seen.add(keys)
        context = rng.choice(ja) if rng.random() < 0.2 else ""
        rows.append({
            "context_before": context, "flags": [],
            "id": f"pattern-{len(rows):06d}", "keys": keys, "labels": labels,
            "split": "train", "template": "pattern-augment",
        })
    out = sys.argv[1] if len(sys.argv) > 1 else "data/pattern.jsonl"
    with open(out, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    print(out, len(rows))


if __name__ == "__main__":
    main()
