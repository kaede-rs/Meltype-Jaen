# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen 学習データ生成 (Phase 2、形式 v2 は Phase 3)。

辞書 (出典とライセンスは docs/jaen/data-ledger.md) の語彙をテンプレート文型に
入れて、日英混在の打鍵列 + 文字ごと日/英ラベル + 前文脈 (context_before、
形式 v2 で追加) を作る。標準ライブラリのみ、seed 固定で再現可能。

分割:
  train    200,000 文
  heldout   12,000 文 (語彙・文型とも train と重ならない)
  contrast   2,500 組 (同じ綴りの曖昧語を日/英両文脈で。文脈語彙と文型は専用)
語彙の分割は語のハッシュで決める (同じ語はどの辞書から来ても同じ分割)。
助詞・活用語尾・英語機能語などの文法要素と曖昧語そのものは全分割で共有する
(文法と対象語まで分けると学習も評価も成立しないため。台帳と README に明記)。

生成候補は評価データ混入チェック (contamination.py) を通ったものだけを
採用する。ヒットした候補は捨てて作り直し、捨てた件数を統計に残す。

使い方:
  python3 tools/jaen/generate.py [--seed N] [--train N] [--heldout N]
                                 [--contrast-pairs N] [--out DIR]
出力: <out>/train.jsonl, heldout.jsonl, contrast.jsonl と
      tools/jaen/stats.json (件数・分布・SHA-256)。
"""

import argparse
import hashlib
import json
import os
import random
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contamination import ContaminationIndex, extract_eval  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_SEED = 20261229

# ---------------------------------------------------------------- ローマ字

_BASIC = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "ゐ": "wi", "ゑ": "we", "を": "wo",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ゔ": "vu",
    "ぁ": "xa", "ぃ": "xi", "ぅ": "xu", "ぇ": "xe", "ぉ": "xo",
    "ゃ": "xya", "ゅ": "xyu", "ょ": "xyo", "ゎ": "xwa",
}
# 拗音・小書き母音の組み合わせ (ヘボン式)
_COMBO = {}
for _stem, _cons in [("き", "k"), ("ぎ", "g"), ("に", "n"), ("ひ", "h"),
                     ("び", "b"), ("ぴ", "p"), ("み", "m"), ("り", "r")]:
    for _small, _vowel in [("ゃ", "ya"), ("ゅ", "yu"), ("ょ", "yo")]:
        _COMBO[_stem + _small] = _cons + _vowel
_COMBO.update({
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho", "しぇ": "she",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho", "ちぇ": "che",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo", "じぇ": "je",
    "ぢゃ": "ja", "ぢゅ": "ju", "ぢょ": "jo",
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo", "ふゅ": "fyu",
    "うぃ": "wi", "うぇ": "we", "うぉ": "wo",
    "ゔぁ": "va", "ゔぃ": "vi", "ゔぇ": "ve", "ゔぉ": "vo",
    "てぃ": "ti", "でぃ": "di", "とぅ": "tu", "どぅ": "du",
    "つぁ": "tsa", "つぃ": "tsi", "つぇ": "tse", "つぉ": "tso",
    "くぁ": "kwa", "くぃ": "kwi", "くぇ": "kwe", "くぉ": "kwo",
    "ぐぁ": "gwa", "すぃ": "si", "ずぃ": "zi",
})
# 訓令式などの打ち方揺れ (ヘボン -> 揺れ候補)
_VARIANT = {
    "shi": "si", "chi": "ti", "tsu": "tu", "fu": "hu", "ji": "zi",
    "sha": "sya", "shu": "syu", "sho": "syo", "she": "sye",
    "cha": "tya", "chu": "tyu", "cho": "tyo", "che": "tye",
    "ja": "jya", "ju": "jyu", "jo": "jyo", "je": "jye",
    "wo": "o",
}
_KANA = set(_BASIC) | {"っ", "ん", "ー"}


def _morae(kana):
    """かな列をモーラ (ローマ字単位) に割る。読めない文字は None。"""
    out = []
    i = 0
    while i < len(kana):
        two = kana[i:i + 2]
        if two in _COMBO:
            out.append(two)
            i += 2
        elif kana[i] in _KANA:
            out.append(kana[i])
            i += 1
        else:
            return None
    return out


def romaji(kana, style, rng):
    """かな -> 打鍵列。style: hepburn / kunrei / mixed。読めなければ None。

    揺れ: si/shi・tu/tsu・hu/fu 等、nn/n、ltu/xtu、長音 ou/oo/oh・ei/ee、
    ー の -/母音重ね、促音の子音重ね。
    """
    morae = _morae(kana)
    if morae is None:
        return None

    def vary(default, variant):
        if style == "kunrei":
            return variant
        if style == "mixed" and rng.random() < 0.5:
            return variant
        return default

    parts = []
    prev_vowel = ""
    for idx, mora in enumerate(morae):
        nxt = morae[idx + 1] if idx + 1 < len(morae) else ""
        if mora == "っ":
            nxt_romaji = _COMBO.get(nxt, _BASIC.get(nxt, ""))
            if nxt_romaji and nxt_romaji[0] not in "aiueon":
                # 促音: 子音重ねが既定、ltu/xtu 系も混ぜる
                r = rng.random()
                if style != "hepburn" and r < 0.12:
                    parts.append(rng.choice(["ltu", "xtu", "ltsu", "xtsu"]))
                elif nxt_romaji.startswith("ch"):
                    parts.append("t")  # matchi 型
                else:
                    parts.append(nxt_romaji[0])
            else:
                parts.append(rng.choice(["ltu", "xtu"]))
            prev_vowel = ""
            continue
        if mora == "ん":
            nxt_romaji = _COMBO.get(nxt, _BASIC.get(nxt, ""))
            if not nxt:
                parts.append(vary("nn", "n"))
            elif nxt_romaji[:1] in "aiueoy":
                parts.append("nn")
            elif nxt_romaji[:1] in "bpm" and style != "hepburn" and rng.random() < 0.3:
                parts.append("m")
            else:
                parts.append(vary("n", "nn"))
            prev_vowel = ""
            continue
        if mora == "ー":
            if prev_vowel:
                parts.append(vary(prev_vowel, "-"))
            else:
                parts.append("-")
            continue
        base = _COMBO.get(mora, _BASIC.get(mora))
        if base is None:
            return None
        # ぢ・づ は ji/zu が既定、di/du の揺れ
        if mora == "ぢ":
            base = vary("ji", "di")
        elif mora == "づ":
            base = vary("zu", "du")
        elif base in _VARIANT:
            base = vary(base, _VARIANT[base])
        # 長音: おう -> ou/oo/oh、えい -> ei/ee
        if mora == "う" and prev_vowel == "o":
            base = vary("u", rng.choice(["o", "h"]))
        elif mora == "い" and prev_vowel == "e":
            base = vary("i", "e")
        parts.append(base)
        prev_vowel = base[-1] if base[-1] in "aiueo" else ""
    return "".join(parts)


def is_kana(text):
    return bool(text) and all(ch in _KANA or ch in "ゃゅょぁぃぅぇぉ" for ch in text) \
        and _morae(text) is not None


# ---------------------------------------------------------------- 辞書読み込み

def _read_lines(relpath):
    with open(os.path.join(REPO, relpath), encoding="utf-8") as fh:
        return [line.rstrip("\n") for line in fh]


def _tokens(relpath):
    out = []
    for line in _read_lines(relpath):
        if line.startswith("#") or not line.strip():
            continue
        out.extend(line.split())
    return out


def load_pools():
    """出典ごとの語彙プール。出典・ライセンスは docs/jaen/data-ledger.md。"""
    pools = {}

    # JMdict 由来 readings (CC BY-SA 4.0)
    ja_common, ja_verb, ja_iadj = [], [], []
    for line in _read_lines("dictionaries/special/readings.generated.txt"):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        reading, cls = parts[0], parts[1] if len(parts) > 1 else ""
        if not is_kana(reading):
            continue
        if cls.startswith("v") or cls == "vs":
            if 2 <= len(reading) <= 8:
                ja_verb.append((reading, cls.split(",")[0]))
        elif cls == "i":
            if 2 <= len(reading) <= 7 and reading.endswith("い"):
                ja_iadj.append(reading)
        elif 2 <= len(reading) <= 7:
            ja_common.append(reading)
    pools["ja_common"] = sorted(set(ja_common))
    pools["ja_verb"] = sorted(set(ja_verb))
    pools["ja_iadj"] = sorted(set(ja_iadj))

    # JMdict 由来 katakana / readings-rare (CC BY-SA 4.0)
    pools["ja_katakana"] = sorted({
        line.split("\t")[0] for line in
        _read_lines("dictionaries/special/katakana.generated.txt")
        if line and not line.startswith("#")
        and 3 <= len(line.split("\t")[0]) <= 8
        and is_kana(line.split("\t")[0])})
    pools["ja_rare"] = sorted({
        line.split("\t")[0] for line in
        _read_lines("dictionaries/special/readings-rare.generated.txt")
        if line and not line.startswith("#") and "\t" not in line
        and 3 <= len(line) <= 8 and is_kana(line)})

    # words 系: GPL ヘッダのある手書き辞書だけ (wikipedia-* / *.generated /
    # voice-synthesis は出典が混ざるため使わない。台帳参照)
    import glob as _glob
    ja_words, en_spelling = [], []
    for path in sorted(_glob.glob(os.path.join(REPO, "dictionaries/words/*.txt"))):
        name = os.path.basename(path)
        if name.startswith("wikipedia-") or name.endswith(".generated.txt") \
                or name in ("voice-synthesis.txt", "contributors.txt"):
            continue
        text = open(path, encoding="utf-8").read()
        if "GPL-3.0-or-later" not in text[:600]:
            continue
        for line in text.splitlines():
            if line.startswith("#") or "\t" not in line:
                continue
            for field in line.split("\t")[1:]:
                if field.startswith("READING "):
                    reading = field[len("READING "):].split()
                    if reading and not ({"MISSPELLED", "SHORTENED"} & set(reading[1:])):
                        if 2 <= len(reading[0]) <= 9 and is_kana(reading[0]):
                            ja_words.append(reading[0])
                elif field.startswith("SPELLING "):
                    spelling = field[len("SPELLING "):].split()
                    if spelling and re.fullmatch(r"[a-z][a-z'-]{1,14}", spelling[0]):
                        en_spelling.append(spelling[0])
    pools["ja_words"] = sorted(set(ja_words))
    pools["en_spelling"] = sorted(set(en_spelling))

    # 英語系
    alpha = lambda w: bool(re.fullmatch(r"[a-z][a-z'-]{1,14}", w))  # noqa: E731
    pools["en_common"] = sorted({
        w for w in _tokens("dictionaries/special/treat-as-english.txt")
        + _tokens("dictionaries/engine/english.txt") if alpha(w)})
    pools["en_tech"] = sorted({
        w for w in _tokens("dictionaries/special/english-before-suru.txt")
        if alpha(w)} | {
        line.split()[0] for line in
        _read_lines("dictionaries/engine/english-in-japanese.txt")
        if line and not line.startswith("#") and alpha(line.split()[0])})
    pools["en_scowl"] = sorted({
        line.strip() for line in
        _read_lines("dictionaries/special/english-words.generated.txt")
        if line and not line.startswith("#")
        and re.fullmatch(r"[a-z]{3,11}", line.strip())})
    pools["en_proper"] = sorted({
        w for w in _tokens("dictionaries/engine/propernouns.txt")
        if re.fullmatch(r"[A-Za-z][A-Za-z]{1,14}", w)})
    pools["romanized"] = sorted({
        w for w in _tokens("dictionaries/special/romanized-japanese.txt")
        if alpha(w)})
    # 笑い w (w / ww / www ...) は後処理 (WordJudge) の担当。英語プールに
    # 残すと日本語文脈で www=E の例を学習してしまうため全英語プールから除く。
    for name in ("en_common", "en_tech", "en_scowl", "en_spelling",
                 "en_proper", "romanized"):
        pools[name] = [w for w in pools[name]
                       if not re.fullmatch(r"w+", w.lower())]
    return pools


def partition_of(word, lang):
    """語彙分割: train 76% / heldout 12% / contrast 12% (語ハッシュ)。"""
    digest = hashlib.sha256(f"{lang}:{word}".encode("utf-8")).digest()
    bucket = digest[0] % 100
    if bucket < 76:
        return "train"
    if bucket < 88:
        return "heldout"
    return "contrast"


def split_pools(pools):
    """プールを分割ごとに分ける。曖昧語 (romanized) は共有プールのまま。"""
    out = {split: {} for split in ("train", "heldout", "contrast")}
    for name, words in pools.items():
        if name == "romanized":
            continue
        lang = "ja" if name.startswith("ja_") else "en"
        for split in out:
            out[split][name] = []
        for word in words:
            key = word[0] if isinstance(word, tuple) else word
            out[partition_of(key.lower(), lang)][name].append(word)
    return out


def ambiguous_words(pools):
    """日英両読みの曖昧語: romanized-japanese + 読みのローマ字と英単語の一致。"""
    rng = random.Random(0)
    ja_romaji = {}
    for reading in pools["ja_common"]:
        spelled = romaji(reading, "hepburn", rng)
        if spelled and 3 <= len(spelled) <= 10:
            ja_romaji.setdefault(spelled, reading)
    english = set(pools["en_common"]) | set(pools["en_tech"])
    homographs = sorted(w for w in english if w in ja_romaji)
    return {
        "romanized": pools["romanized"],
        "homograph": [w for w in homographs if w not in set(pools["romanized"])],
        "short": ["to", "no", "so", "do", "go"],
    }


# ---------------------------------------------------------------- 活用

_SURU_FORMS = ["する", "した", "して", "しない", "します", "しました",
               "したい", "している", "してる", "しよう", "すれば",
               "される", "させた", "しなかった", "してほしい"]
_GODAN = {  # 終止形末尾 -> (過去, て形, ない形語幹, ます形語幹)
    "く": ("いた", "いて", "か", "き"), "ぐ": ("いだ", "いで", "が", "ぎ"),
    "す": ("した", "して", "さ", "し"), "つ": ("った", "って", "た", "ち"),
    "ぬ": ("んだ", "んで", "な", "に"), "ぶ": ("んだ", "んで", "ば", "び"),
    "む": ("んだ", "んで", "ま", "み"), "る": ("った", "って", "ら", "り"),
    "う": ("った", "って", "わ", "い"),
}


def verb_form(reading, cls, form, rng):
    """動詞の活用形 (かな)。form: dict/past/te/nai/masu/tai"""
    if form == "dict":
        return reading
    if cls == "vs" or reading.endswith("する"):
        stem = reading[:-2]
        return stem + {"past": "した", "te": "して", "nai": "しない",
                       "masu": "します", "tai": "したい"}[form]
    if cls == "vk" or reading.endswith("くる"):
        stem = reading[:-2]
        return stem + {"past": "きた", "te": "きて", "nai": "こない",
                       "masu": "きます", "tai": "きたい"}[form]
    if cls == "v1":
        stem = reading[:-1]
        return stem + {"past": "た", "te": "て", "nai": "ない",
                       "masu": "ます", "tai": "たい"}[form]
    # 五段 (v5* / v5aru / v5k-s)
    stem, last = reading[:-1], reading[-1]
    if reading.endswith("いく") and form in ("past", "te"):
        return reading[:-2] + ("いった" if form == "past" else "いって")
    past, te, nai_stem, masu_stem = _GODAN.get(last, ("った", "って", "ら", "り"))
    return stem + {"past": past, "te": te, "nai": nai_stem + "ない",
                   "masu": masu_stem + "ます", "tai": masu_stem + "たい"}[form]


def iadj_form(reading, form):
    stem = reading[:-1]
    return {"dict": reading, "past": stem + "かった", "nai": stem + "くない",
            "te": stem + "くて", "adv": stem + "く"}[form]


# ---------------------------------------------------------------- 文脈 (1 例分)

class Context:
    """1 例の生成文脈。分割専用プールから語を引く。"""

    def __init__(self, rng, pools, ambig, style):
        self.rng = rng
        self.pools = pools
        self.ambig = ambig
        self.style = style
        self.vocab = []

    def _pick(self, pool_name):
        return self.rng.choice(self.pools[pool_name])

    def ja_noun(self):
        """日本語名詞のかな。出典プールを混ぜる。"""
        r = self.rng.random()
        pool = ("ja_common" if r < 0.42 else "ja_katakana" if r < 0.67
                else "ja_words" if r < 0.88 else "ja_rare")
        word = self._pick(pool)
        self.vocab.append(word)
        return word

    def ja_verb(self, form="past"):
        reading, cls = self._pick("ja_verb")
        self.vocab.append(reading)
        return verb_form(reading, cls, form, self.rng)

    def ja_iadj(self, form="dict"):
        reading = self._pick("ja_iadj")
        self.vocab.append(reading)
        return iadj_form(reading, form)

    def en(self):
        """一般英単語。"""
        r = self.rng.random()
        pool = "en_common" if r < 0.55 else "en_scowl" if r < 0.9 else "en_spelling"
        word = self._pick(pool)
        self.vocab.append(word)
        return word

    def en_tech(self):
        word = self._pick("en_tech") if self.rng.random() < 0.8 else self._pick("en_common")
        self.vocab.append(word)
        return word

    def en_proper(self):
        word = self._pick("en_proper")
        self.vocab.append(word.lower())
        return word

    def ambig_word(self, kind=None):
        kind = kind or self.rng.choices(
            ["romanized", "homograph", "short"], weights=[45, 35, 20])[0]
        word = self.rng.choice(self.ambig[kind])
        self.vocab.append("ambig:" + word)
        return word

    # セグメント生成: (打鍵列, ラベル) の列を返す部品
    def ja(self, kana):
        spelled = romaji(kana, self.style, self.rng)
        assert spelled, kana
        return (spelled, "J")

    def en_seg(self, word):
        return (word, "E")

    def lit(self, text):
        return (text, "-")


def _join(segments):
    keys = "".join(text for text, _label in segments)
    labels = "".join(label * len(text) for text, label in segments)
    return keys, labels


# ---------------------------------------------------------------- 文型
# 各文型は Context を受けてセグメント列を返す。文型 ID は分割ごとに専用。
# 固定の文法要素 (助詞・機能語・定型句) は全分割で共有する。

def _train_templates():
    T = {}
    # 日本語のみ
    T["tr-ja-01"] = lambda c: [c.ja(c.ja_noun() + "は" + c.ja_noun() + "です")]
    T["tr-ja-02"] = lambda c: [c.ja(c.ja_noun() + "を" + c.ja_verb("past"))]
    T["tr-ja-03"] = lambda c: [c.ja(c.ja_noun() + "が" + c.ja_iadj())]
    T["tr-ja-04"] = lambda c: [c.ja(c.rng.choice(["きょうは", "あしたは", "きのうは", "いまは"])
                                    + c.ja_noun() + "が" + c.ja_iadj())]
    T["tr-ja-05"] = lambda c: [c.ja(c.ja_noun() + "に" + c.ja_noun() + "がある")]
    T["tr-ja-06"] = lambda c: [c.ja(c.ja_noun() + "から" + c.ja_noun() + "まで"
                                    + c.ja_verb("past"))]
    T["tr-ja-07"] = lambda c: [c.ja(c.ja_noun() + "と" + c.ja_noun() + "を"
                                    + c.ja_verb("past"))]
    T["tr-ja-08"] = lambda c: [c.ja(c.rng.choice(["わたしは", "かれは", "かのじょは", "みんなは"])
                                    + c.ja_noun() + "がすきです")]
    T["tr-ja-09"] = lambda c: [c.ja(c.ja_noun() + "の" + c.ja_noun() + "は"
                                    + c.ja_iadj("past"))]
    T["tr-ja-10"] = lambda c: [c.ja(c.ja_verb("te") + "ください")]
    T["tr-ja-11"] = lambda c: [c.ja(c.ja_noun() + "を" + c.ja_verb("nai"))]
    T["tr-ja-12"] = lambda c: [c.ja(c.ja_noun() + "が" + c.ja_verb("masu"))]
    # 混在
    T["tr-mix-01"] = lambda c: [c.en_seg(c.en_tech()), c.ja("を" + c.ja_verb("past"))]
    T["tr-mix-02"] = lambda c: [c.en_seg(c.en_tech()),
                                c.ja(c.rng.choice(_SURU_FORMS))]
    T["tr-mix-03"] = lambda c: [c.en_seg(c.en()), c.ja("の" + c.ja_noun() + "を"
                                                       + c.ja_verb("past"))]
    T["tr-mix-04"] = lambda c: [c.ja(c.ja_noun() + "は"), c.en_seg(c.en_tech()),
                                c.ja("で" + c.ja_verb("past"))]
    T["tr-mix-05"] = lambda c: [c.en_seg(c.en()), c.ja("が" + c.ja_iadj())]
    T["tr-mix-06"] = lambda c: [c.ja(c.ja_noun() + "で"), c.en_seg(c.en()),
                                c.ja("を" + c.ja_verb("past"))]
    T["tr-mix-07"] = lambda c: [c.en_seg(c.en_proper()),
                                c.ja("の" + c.ja_noun() + "は" + c.ja_iadj())]
    T["tr-mix-08"] = lambda c: [c.ja(c.ja_noun() + "に"), c.en_seg(c.en()),
                                c.ja("がある")]
    T["tr-mix-09"] = lambda c: [c.en_seg(c.en_tech()), c.ja("と"),
                                c.en_seg(c.en_tech()), c.ja("を" + c.ja_verb("past"))]
    T["tr-mix-10"] = lambda c: [c.ja(c.ja_verb("past") + "ので"),
                                c.en_seg(c.en_tech()), c.ja("を" + c.ja_verb("masu"))]
    T["tr-mix-11"] = lambda c: [c.en_seg(c.en()), c.ja("から" + c.ja_noun()
                                                       + "が" + c.ja_verb("past"))]
    T["tr-mix-12"] = lambda c: [c.ja(c.ja_noun() + "は"), c.en_seg(c.en()),
                                c.ja(c.rng.choice(["じゃない", "です", "だった"]))]
    T["tr-mix-13"] = lambda c: [c.en_seg(c.en_proper()), c.ja("に"),
                                c.en_seg(c.en_tech()),
                                c.ja(c.rng.choice(_SURU_FORMS))]
    T["tr-mix-14"] = lambda c: [c.ja(c.ja_noun() + "の"), c.en_seg(c.en()),
                                c.ja("を" + c.ja_verb("te") + "ほしい")]
    T["tr-mix-15"] = lambda c: [c.en_seg(c.en_tech()),
                                c.ja("の" + c.ja_noun() + "が" + c.ja_iadj("nai"))]
    T["tr-mix-16"] = lambda c: [c.ja(c.rng.choice(["あしたの", "らいしゅうの", "きょうの"])),
                                c.en_seg(c.en()), c.ja("は" + c.ja_noun() + "です")]
    # 英語のみ (空白は literal)
    T["tr-en-01"] = lambda c: [c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("is"), c.lit(" "),
                               c.en_seg(c.en())]
    T["tr-en-02"] = lambda c: [c.en_seg("i"), c.lit(" "), c.en_seg("want"),
                               c.lit(" "), c.en_seg("to"), c.lit(" "),
                               c.en_seg(c.en()), c.lit(" "), c.en_seg("the"),
                               c.lit(" "), c.en_seg(c.en())]
    T["tr-en-03"] = lambda c: [c.en_seg("this"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("is"), c.lit(" "),
                               c.en_seg("not"), c.lit(" "), c.en_seg(c.en())]
    T["tr-en-04"] = lambda c: [c.en_seg("we"), c.lit(" "), c.en_seg("need"),
                               c.lit(" "), c.en_seg("to"), c.lit(" "),
                               c.en_seg(c.en_tech()), c.lit(" "), c.en_seg("it"),
                               c.lit(" "), c.en_seg(c.rng.choice(["today", "tomorrow", "now"]))]
    T["tr-en-05"] = lambda c: [c.en_seg("please"), c.lit(" "),
                               c.en_seg(c.en_tech()), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en())]
    T["tr-en-06"] = lambda c: [c.en_seg(c.en_proper()), c.lit(" "),
                               c.en_seg("is"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(" "), c.en_seg("and"), c.lit(" "),
                               c.en_seg(c.en())]
    T["tr-en-07"] = lambda c: [c.en_seg("do"), c.lit(" "), c.en_seg("you"),
                               c.lit(" "), c.en_seg("know"), c.lit(" "),
                               c.en_seg(c.en())]
    T["tr-en-08"] = lambda c: [c.en_seg("the"), c.en_seg(c.en()),
                               c.en_seg("is"), c.en_seg(c.en())]  # 空白なし英文
    # 曖昧語 (学習側にも両ラベルを入れる)
    T["tr-amb-01"] = lambda c: [c.ja(_ambig_kana(c)), c.ja("を" + c.ja_verb("past"))]
    T["tr-amb-02"] = lambda c: [c.ja(c.ja_noun() + "は"), c.ja(_ambig_kana(c)),
                                c.ja("です")]
    T["tr-amb-03"] = lambda c: [c.en_seg("i"), c.lit(" "), c.en_seg("like"),
                                c.lit(" "), c.en_seg(c.ambig_word("romanized"))]
    T["tr-amb-04"] = lambda c: [c.en_seg("we"), c.lit(" "), c.en_seg("call"),
                                c.lit(" "), c.en_seg("it"), c.lit(" "),
                                c.en_seg(c.ambig_word("homograph")), c.lit(" "),
                                c.en_seg("here")]
    T["tr-amb-05"] = lambda c: [c.ja(c.ja_noun() + "と" + c.ja_noun() + "が"
                                    + c.ja_iadj())]
    T["tr-amb-06"] = lambda c: [c.en_seg("i"), c.lit(" "), c.en_seg("want"),
                                c.lit(" "), c.en_seg("to"), c.lit(" "),
                                c.en_seg(c.en())]
    T["tr-amb-07"] = lambda c: [c.ja(c.ja_noun() + "の" + c.ja_noun() + "を"
                                    + c.ja_verb("past"))]
    T["tr-amb-08"] = lambda c: [c.en_seg("no"), c.lit(" "), c.en_seg(c.en()),
                                c.lit(" "), c.en_seg("today")]
    return T


def _ambig_kana(c):
    """曖昧語を日本語として打つ形のかな (romaji() を通すと揺れが付く)。"""
    word, kana = c.rng.choice(_AMBIG_KANA_PAIRS)
    c.vocab.append("ambig:" + word)
    return kana


# 曖昧語の (綴り, かな) 一覧。main() で辞書から作る。
_AMBIG_KANA_PAIRS = []


def _heldout_templates():
    T = {}
    T["ho-ja-01"] = lambda c: [c.ja(c.ja_noun() + "には" + c.ja_noun() + "が"
                                    + c.ja_verb("past"))]
    T["ho-ja-02"] = lambda c: [c.ja(c.ja_noun() + "より" + c.ja_noun()
                                    + "のほうが" + c.ja_iadj())]
    T["ho-ja-03"] = lambda c: [c.ja(c.ja_verb("te") + "から" + c.ja_noun()
                                    + "へ" + c.ja_verb("past"))]
    T["ho-ja-04"] = lambda c: [c.ja(c.ja_noun() + "も" + c.ja_noun() + "も"
                                    + c.ja_iadj("past"))]
    T["ho-mix-01"] = lambda c: [c.en_seg(c.en()), c.ja("だったので" + c.ja_noun()
                                                       + "を" + c.ja_verb("past"))]
    T["ho-mix-02"] = lambda c: [c.ja(c.ja_noun() + "も"), c.en_seg(c.en()),
                                c.ja("も" + c.ja_verb("past"))]
    T["ho-mix-03"] = lambda c: [c.en_seg(c.en_tech()), c.ja("しか" + c.ja_noun()
                                                           + "がない")]
    T["ho-mix-04"] = lambda c: [c.ja(c.ja_noun() + "という"), c.en_seg(c.en()),
                                c.ja("を" + c.ja_verb("past"))]
    T["ho-mix-05"] = lambda c: [c.en_seg(c.en()), c.ja("ばかり" + c.ja_verb("te")
                                                       + "いる")]
    T["ho-mix-06"] = lambda c: [c.ja(c.ja_noun() + "なら"), c.en_seg(c.en_tech()),
                                c.ja(c.rng.choice(_SURU_FORMS))]
    T["ho-mix-07"] = lambda c: [c.en_seg(c.en_proper()), c.ja("でも"),
                                c.en_seg(c.en()), c.ja("は" + c.ja_iadj())]
    T["ho-mix-08"] = lambda c: [c.ja(c.ja_iadj("adv") + "なったので"),
                                c.en_seg(c.en()), c.ja("を" + c.ja_verb("tai"))]
    T["ho-en-01"] = lambda c: [c.en_seg("if"), c.lit(" "), c.en_seg("you"),
                               c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit(", "), c.en_seg("tell"), c.lit(" "),
                               c.en_seg("me")]
    T["ho-en-02"] = lambda c: [c.en_seg(c.en()), c.lit(" "), c.en_seg("and"),
                               c.lit(" "), c.en_seg(c.en()), c.lit(" "),
                               c.en_seg("are"), c.lit(" "), c.en_seg(c.en())]
    T["ho-en-03"] = lambda c: [c.en_seg("can"), c.lit(" "), c.en_seg("you"),
                               c.lit(" "), c.en_seg(c.en_tech()), c.lit(" "),
                               c.en_seg("the"), c.lit(" "), c.en_seg(c.en()),
                               c.lit("?")]
    T["ho-en-04"] = lambda c: [c.en_seg("she"), c.lit(" "), c.en_seg("said"),
                               c.lit(" "), c.en_seg("the"), c.lit(" "),
                               c.en_seg(c.en()), c.lit(" "), c.en_seg("was"),
                               c.lit(" "), c.en_seg(c.en())]
    T["ho-amb-01"] = lambda c: [c.ja(_ambig_kana(c)), c.ja("から" + c.ja_noun()
                                                           + "が" + c.ja_verb("past"))]
    T["ho-amb-02"] = lambda c: [c.en_seg("the"), c.lit(" "),
                                c.en_seg(c.ambig_word("romanized")), c.lit(" "),
                                c.en_seg("was"), c.lit(" "), c.en_seg(c.en())]
    T["ho-amb-03"] = lambda c: [c.ja(c.ja_noun() + "と" + c.ja_noun() + "は"
                                    + c.ja_iadj("past"))]
    T["ho-amb-04"] = lambda c: [c.en_seg("go"), c.lit(" "), c.en_seg("to"),
                                c.lit(" "), c.en_seg(c.en())]
    return T


# 対照: 同じ綴りの曖昧語を日/英両文脈で。文型は対照専用。
_SHORT_EN = {
    "to": lambda c: [c.en_seg("i"), c.lit(" "), c.en_seg("have"), c.lit(" "),
                     c.en_seg("to"), c.lit(" "), c.en_seg(c.en())],
    "no": lambda c: [c.en_seg("there"), c.lit(" "), c.en_seg("is"), c.lit(" "),
                     c.en_seg("no"), c.lit(" "), c.en_seg(c.en())],
    "so": lambda c: [c.en_seg("it"), c.lit(" "), c.en_seg("was"), c.lit(" "),
                     c.en_seg("so"), c.lit(" "), c.en_seg(c.en())],
    "do": lambda c: [c.en_seg("what"), c.lit(" "), c.en_seg("do"), c.lit(" "),
                     c.en_seg("you"), c.lit(" "), c.en_seg(c.en())],
    "go": lambda c: [c.en_seg("let"), c.lit(" "), c.en_seg("us"), c.lit(" "),
                     c.en_seg("go"), c.lit(" "), c.en_seg(c.en())],
}
_SHORT_JA_KANA = {"to": "と", "no": "の", "so": "そ", "do": "ど", "go": "ご"}


def _contrast_pair(c, target, kind):
    """(日本語文脈の例, 英語文脈の例) のセグメント列ペア。"""
    if kind == "short":
        if target in ("to", "no"):
            ja = [c.ja(c.ja_noun() + _SHORT_JA_KANA[target] + c.ja_noun()
                       + "が" + c.ja_iadj())]
            ja_template = "ct-ja-short-particle"
        else:
            # そ/ど/ご で始まる日本語の語 (対象は先頭モーラ)
            starters = [w for w in c.pools["ja_common"]
                        if w.startswith(_SHORT_JA_KANA[target]) and len(w) >= 3]
            word = c.rng.choice(starters)
            c.vocab.append(word)
            ja = [c.ja(word + "は" + c.ja_iadj())]
            ja_template = "ct-ja-short-initial"
        en = _SHORT_EN[target](c)
        return (ja_template, ja), ("ct-en-short-" + target, en)

    kana = dict(_AMBIG_KANA_PAIRS)[target]
    ja_variants = [
        ("ct-ja-01", lambda: [c.ja(kana + "を" + c.ja_verb("past"))]),
        ("ct-ja-02", lambda: [c.ja(c.ja_noun() + "は" + kana + "だった")]),
        ("ct-ja-03", lambda: [c.ja(kana + "の" + c.ja_noun() + "が" + c.ja_iadj())]),
        ("ct-ja-04", lambda: [c.ja(kana + "に" + c.ja_noun() + "がある")]),
    ]
    en_variants = [
        ("ct-en-01", lambda: [c.en_seg("i"), c.lit(" "), c.en_seg("saw"),
                              c.lit(" "), c.en_seg(target), c.lit(" "),
                              c.en_seg("yesterday")]),
        ("ct-en-02", lambda: [c.en_seg("the"), c.lit(" "), c.en_seg(target),
                              c.lit(" "), c.en_seg("and"), c.lit(" "),
                              c.en_seg("the"), c.lit(" "), c.en_seg(c.en())]),
        ("ct-en-03", lambda: [c.en_seg("we"), c.lit(" "), c.en_seg("named"),
                              c.lit(" "), c.en_seg("it"), c.lit(" "),
                              c.en_seg(target)]),
        ("ct-en-04", lambda: [c.en_seg(target), c.lit(" "), c.en_seg("is"),
                              c.lit(" "), c.en_seg(c.en())]),
    ]
    ja_template, ja_fn = c.rng.choice(ja_variants)
    en_template, en_fn = c.rng.choice(en_variants)
    return (ja_template, ja_fn()), (en_template, en_fn())


# ---------------------------------------------------------------- 変形 (ミス等)

_QWERTY = ["qwertyuiop", "asdfghjkl", "zxcvbnm"]
_ADJACENT = {}
for _row in _QWERTY:
    for _i, _ch in enumerate(_row):
        _ADJACENT[_ch] = [n for n in (_row[_i - 1] if _i else "",
                                      _row[_i + 1] if _i + 1 < len(_row) else "")
                          if n]


def apply_typo(keys, labels, rng):
    """タイプミス 1 件。ラベルは意図した言語のまま付ける。"""
    positions = [i for i, ch in enumerate(keys) if ch.isalpha()]
    if not positions:
        return keys, labels
    i = rng.choice(positions)
    kind = rng.choice(["adjacent", "drop", "duplicate", "swap"])
    chars, labs = list(keys), list(labels)
    if kind == "adjacent" and chars[i].lower() in _ADJACENT:
        repl = rng.choice(_ADJACENT[chars[i].lower()])
        chars[i] = repl.upper() if chars[i].isupper() else repl
    elif kind == "drop" and len(chars) > 6:
        del chars[i], labs[i]
    elif kind == "duplicate":
        chars.insert(i, chars[i])
        labs.insert(i, labs[i])
    elif kind == "swap" and i + 1 < len(chars) and chars[i + 1].isalpha():
        chars[i], chars[i + 1] = chars[i + 1], chars[i]
        labs[i], labs[i + 1] = labs[i + 1], labs[i]
    return "".join(chars), "".join(labs)


def decorate(keys, labels, rng, typo_rate):
    """大文字化・数字・タイプミス。戻り値 (keys, labels, flags)。"""
    flags = []
    # 文頭大文字 (英文・固有名詞始まり) と英単語の大文字化
    if keys[:1].islower() and labels[:1] == "E" and rng.random() < 0.45:
        keys = keys[0].upper() + keys[1:]
        flags.append("capitalized")
    elif rng.random() < 0.03:
        # 日本語区間の先頭大文字 (名前風)
        keys = keys[0].upper() + keys[1:]
        flags.append("capitalized")
    # 数字混じりは最小限 (前処理担当)。英単語末尾か文末に付ける。
    if rng.random() < 0.03:
        digit = rng.choice("123456789")
        pos = len(keys)
        keys = keys[:pos] + digit + keys[pos:]
        labels = labels[:pos] + "-" + labels[pos:]
        flags.append("digit")
    if rng.random() < typo_rate:
        keys, labels = apply_typo(keys, labels, rng)
        if rng.random() < 0.2:
            keys, labels = apply_typo(keys, labels, rng)
        flags.append("typo")
    return keys, labels, flags


# ---------------------------------------------------------------- 生成

def _style(rng):
    return rng.choices(["hepburn", "kunrei", "mixed"], weights=[55, 15, 30])[0]


_PARTICLES = ["は", "が", "を", "に", "の", "で", "も", "と"]


def _context_before(rng, ctx, neutral=False):
    """キャレット前の確定済みテキスト (形式 v2 の context_before)。

    空・日本語で終わる・英語で終わる・記号で終わる形を混ぜる。語彙は
    分割専用プールから引く (ctx 経由) ので語彙分割は壊れない。日本語は
    かな表記 (確定済みテキストの近似)。neutral は対照用で、文末記号で
    終わる中立な前文脈か空だけにし、組の判定を前文脈で決めない。
    """
    r = rng.random()
    if neutral:
        if r < 0.5:
            return ""
        if r < 0.8:
            return ctx.ja_noun() + rng.choice(_PARTICLES) + ctx.ja_verb("past") + "。"
        return " ".join(ctx.en() for _ in range(rng.randint(2, 4))) + ". "
    if r < 0.20:
        return ""
    if r < 0.45:  # 日本語の文が終わった直後
        return (ctx.ja_noun() + rng.choice(_PARTICLES)
                + ctx.ja_verb(rng.choice(["past", "masu", "dict"]))
                + rng.choice(["。", "。", "！", "？"]))
    if r < 0.60:  # 日本語の文の途中 (助詞で終わる)
        return ctx.ja_noun() + rng.choice(_PARTICLES)
    if r < 0.75:  # 英文の途中 (空白で終わる)
        return " ".join(ctx.en() for _ in range(rng.randint(2, 5))) + " "
    if r < 0.85:  # 日本語文の中の英単語+助詞
        return ctx.ja_noun() + rng.choice(_PARTICLES) + ctx.en_tech() \
            + rng.choice(_PARTICLES)
    if r < 0.93:  # 英単語で終わる (空白なし)
        return ctx.ja_noun() + rng.choice(_PARTICLES) + ctx.en_tech()
    # 数字・記号で終わる
    return ctx.ja_noun() + rng.choice(_PARTICLES) \
        + str(rng.randint(2, 99)) + rng.choice(["個", "円", "時", "分"])


def _make_example(rng, pools, ambig, template_id, template_fn, typo_rate):
    ctx = Context(rng, pools, ambig, _style(rng))
    segments = template_fn(ctx)
    keys, labels = _join(segments)
    keys, labels, flags = decorate(keys, labels, rng, typo_rate)
    if ctx.style != "hepburn":
        flags.append("variant:" + ctx.style)
    return {
        "keys": keys,
        "labels": labels,
        "context_before": _context_before(rng, ctx),
        "template": template_id,
        "vocab": ctx.vocab,
        "flags": flags,
    }


def generate_split(split, count, rng, pools, ambig, templates, weights,
                   contamination, seen, typo_rate=0.15):
    template_ids = list(templates)
    rows, rejected_contamination, rejected_duplicate = [], 0, 0
    attempts = 0
    while len(rows) < count:
        attempts += 1
        if attempts > count * 30:
            raise RuntimeError(f"{split}: 生成が進まない ({len(rows)}/{count})")
        template_id = rng.choices(template_ids, weights=weights)[0]
        row = _make_example(rng, pools, ambig, template_id,
                            templates[template_id], typo_rate)
        if not (6 <= len(row["keys"]) <= 96):
            continue
        if row["keys"] in seen:
            rejected_duplicate += 1
            continue
        if contamination.hit(row["keys"]) \
                or (row["context_before"]
                    and contamination.hit(row["context_before"])):
            rejected_contamination += 1
            continue
        seen.add(row["keys"])
        row["id"] = f"{split}-{len(rows):06d}"
        row["split"] = split
        rows.append(row)
    return rows, rejected_contamination, rejected_duplicate


def generate_contrast(pairs, rng, pools, ambig, contamination, seen):
    rows, rejected_contamination, rejected_duplicate = [], 0, 0
    kinds = ["romanized", "homograph", "short"]
    attempts = 0
    while len(rows) < pairs * 2:
        attempts += 1
        if attempts > pairs * 60:
            raise RuntimeError("contrast: 生成が進まない")
        kind = rng.choices(kinds, weights=[40, 30, 30])[0]
        if kind == "short":
            target = rng.choice(ambig["short"])
        else:
            target = rng.choice([w for w, _k in _AMBIG_KANA_PAIRS
                                 if (w in ambig["romanized"]) == (kind == "romanized")])
        pair_id = f"contrast-{len(rows) // 2:06d}"
        made = []
        ok = True
        ctx = Context(rng, pools, ambig, _style(rng))
        pair = _contrast_pair(ctx, target, kind)
        # 前文脈は組の両側で同じ中立なもの (判定は打鍵列内の文脈で決める)
        context_before = _context_before(rng, ctx, neutral=True)
        for side, (template_id, segments) in enumerate(pair):
            keys, labels = _join(segments)
            keys, labels, flags = decorate(keys, labels, rng, typo_rate=0.05)
            if not (6 <= len(keys) <= 96) or keys in seen \
                    or contamination.hit(keys) \
                    or (context_before and contamination.hit(context_before)):
                ok = False
                if contamination.hit(keys) or (
                        context_before and contamination.hit(context_before)):
                    rejected_contamination += 1
                else:
                    rejected_duplicate += 1
                break
            made.append({
                "id": f"{pair_id}-{'ja' if side == 0 else 'en'}",
                "split": "contrast",
                "pair_id": pair_id,
                "target": target,
                "target_kind": kind,
                "target_lang": "J" if side == 0 else "E",
                "keys": keys,
                "labels": labels,
                "context_before": context_before,
                "template": template_id,
                # 文脈語彙はペア両側の合算 (分割検証用)
                "vocab": ["ambig:" + target] + ctx.vocab,
                "flags": flags,
            })
        if not ok:
            continue
        for row in made:
            seen.add(row["keys"])
            rows.append(row)
    return rows, rejected_contamination, rejected_duplicate


def _template_weights(templates):
    weights = []
    for template_id in templates:
        if "-mix-" in template_id:
            weights.append(3.0)
        elif "-amb-" in template_id:
            weights.append(1.6)
        elif "-en-" in template_id:
            weights.append(1.8)
        else:
            weights.append(2.2)
    return weights


def _stats(rows):
    lengths = sorted(len(r["keys"]) for r in rows)
    label_chars = Counter("".join(r["labels"] for r in rows))
    total_chars = sum(label_chars.values())
    flags = Counter(f.split(":")[0] for r in rows for f in r["flags"])
    return {
        "count": len(rows),
        "key_length": {
            "mean": round(sum(lengths) / len(lengths), 2),
            "p50": lengths[len(lengths) // 2],
            "p95": lengths[int(len(lengths) * 0.95)],
            "max": lengths[-1],
        },
        "label_char_ratio": {k: round(v / total_chars, 4)
                             for k, v in sorted(label_chars.items())},
        "templates": dict(sorted(Counter(r["template"] for r in rows).items())),
        "flag_rate": {k: round(v / len(rows), 4) for k, v in sorted(flags.items())},
        "space_rate": round(sum(" " in r["keys"] for r in rows) / len(rows), 4),
        "context_before": _context_stats(rows),
    }


def _context_stats(rows):
    def tail(text):
        if not text:
            return "empty"
        last = text.rstrip()[-1] if text.rstrip() else ""
        if text.endswith(" "):
            return "en_space"
        if last.isascii() and last.isalpha():
            return "en_word"
        if last in "。！？":
            return "ja_sentence_end"
        if last in _PARTICLES:
            return "ja_particle"
        return "other"

    kinds = Counter(tail(r.get("context_before", "")) for r in rows)
    lengths = sorted(len(r.get("context_before", "")) for r in rows)
    return {
        "tail_rate": {k: round(v / len(rows), 4)
                      for k, v in sorted(kinds.items())},
        "length_mean": round(sum(lengths) / len(lengths), 2),
        "length_max": lengths[-1],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--train", type=int, default=200000)
    parser.add_argument("--heldout", type=int, default=12000)
    parser.add_argument("--contrast-pairs", type=int, default=2500)
    parser.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "data"))
    args = parser.parse_args()

    pools = load_pools()
    ambig = ambiguous_words(pools)
    # 曖昧語のかな対応: 読みのヘボン綴りが曖昧語と一致するもの
    rng0 = random.Random(0)
    kana_of = {}
    for reading in pools["ja_common"] + pools["ja_katakana"] + pools["ja_words"]:
        spelled = romaji(reading, "hepburn", rng0)
        if spelled:
            kana_of.setdefault(spelled, reading)
    global _AMBIG_KANA_PAIRS
    _AMBIG_KANA_PAIRS = sorted(
        (w, kana_of[w]) for w in ambig["romanized"] + ambig["homograph"]
        if w in kana_of)
    # en プールから曖昧語を除く (ラベルは文脈で決める対象なので通常スロットに入れない)
    ambig_set = set(ambig["romanized"]) | set(ambig["homograph"]) | set(ambig["short"])
    for name in ("en_common", "en_tech", "en_scowl", "en_spelling"):
        pools[name] = [w for w in pools[name] if w not in ambig_set]
    split = split_pools(pools)

    contamination = ContaminationIndex([s for _n, s in extract_eval()])
    # 合否用凍結セットの打鍵列は学習側に生成しない (完全一致除外)。
    seen = set()
    for _name in ("frozen", "frozen_contrast", "dev", "dev_contrast"):
        _path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "data", _name + ".jsonl")
        if os.path.isfile(_path):
            for _line in open(_path, encoding="utf-8"):
                if _line.strip():
                    seen.add(json.loads(_line)["keys"])
    os.makedirs(args.out, exist_ok=True)

    plan = [
        ("train", args.train, _train_templates()),
        ("heldout", args.heldout, _heldout_templates()),
    ]
    stats = {
        "seed": args.seed,
        "pool_sizes": {name: len(words) for name, words in sorted(pools.items())},
        "split_pool_sizes": {
            s: {name: len(words) for name, words in sorted(split[s].items())}
            for s in split},
        "ambiguous": {kind: len(words) for kind, words in ambig.items()},
        "ambiguous_with_kana": len(_AMBIG_KANA_PAIRS),
        "splits": {},
    }
    for name, count, templates in plan:
        rng = random.Random(f"{args.seed}:{name}")
        rows, rej_c, rej_d = generate_split(
            name, count, rng, split[name], ambig, templates,
            _template_weights(templates), contamination, seen)
        _write_jsonl(os.path.join(args.out, name + ".jsonl"), rows)
        stats["splits"][name] = _stats(rows)
        stats["splits"][name]["rejected_contamination"] = rej_c
        stats["splits"][name]["rejected_duplicate"] = rej_d
        print(name, len(rows), "rejected contamination", rej_c,
              "duplicate", rej_d)

    rng = random.Random(f"{args.seed}:contrast")
    rows, rej_c, rej_d = generate_contrast(
        args.contrast_pairs, rng, split["contrast"], ambig, contamination, seen)
    _write_jsonl(os.path.join(args.out, "contrast.jsonl"), rows)
    stats["splits"]["contrast"] = _stats(rows)
    stats["splits"]["contrast"]["pairs"] = args.contrast_pairs
    stats["splits"]["contrast"]["rejected_contamination"] = rej_c
    stats["splits"]["contrast"]["rejected_duplicate"] = rej_d
    stats["splits"]["contrast"]["target_kind"] = dict(sorted(
        Counter(r["target_kind"] for r in rows if r["target_lang"] == "J").items()))
    stats["splits"]["contrast"]["unique_targets"] = len(
        {r["target"] for r in rows})
    print("contrast", len(rows), "rejected contamination", rej_c,
          "duplicate", rej_d)

    for name in ("train", "heldout", "contrast"):
        path = os.path.join(args.out, name + ".jsonl")
        digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        stats["splits"][name]["sha256"] = digest
        stats["splits"][name]["bytes"] = os.path.getsize(path)

    stats_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "stats.json")
    with open(stats_path, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print("stats:", stats_path)


def _write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
