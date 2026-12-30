# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen 用の辞書マッチ特徴。

打鍵列の各文字について、英単語辞書・日本語読み辞書の語がその文字を
先頭・中・末尾として含むかと、そこで始まる／終わる最長マッチ長を出す。
判定そのものは jaen が行い、従来の辞書コスト格子探索は使わない。

辞書の範囲:
  full     全語彙 (最終モデル候補。heldout の語も辞書には入る)
  train    train 分割の語彙だけ (未知語の切り分け用)
  upstream 本家辞書 meltype.dic そのもの (実行時に再利用できる形)。
           英語は EnglishWords のうち List が None でない語、日本語は
           Readings のうちひらがなのみで最小コストが上限以下の読みを
           ローマ字綴りに展開したもの。全読み (225万件) は常駐上限
           (増分 16MB) に入らず、部分文字列が何にでも当たって特徴が
           潰れるため、コストで切る。出典は meltype.dic の出典
           (Mozc / Mozc-UT 等) に従う。
出典とライセンスは docs/jaen/data-ledger.md の生成プールと同じ。
"""

import heapq
import os
import random
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate import (  # noqa: E402
    _SURU_FORMS, ambiguous_words, iadj_form, load_pools, romaji,
    split_pools, verb_form)

FEATURE_NAMES = [
    "en_start", "en_mid", "en_end",
    "ja_start", "ja_mid", "ja_end",
    "en_longest_start", "en_longest_end", "en_longest_cover",
    "ja_longest_start", "ja_longest_end", "ja_longest_cover",
]
FEATURE_DIM = len(FEATURE_NAMES)
MIN_WORD_LEN = 3
MAX_WORD_LEN = 18
_LENGTH_SCALE = 12.0
_WORD_RE = re.compile(r"[a-z][a-z'-]{2,17}\Z")
_JA_FUNCTION_KANA = [
    "から", "まで", "より", "しか", "ばかり", "など", "です", "ます",
    "した", "して", "しない", "したい", "ほしい", "ください",
    "ありがとう", "じゃない", "だった", "がある", "がない",
]


class _Trie:
    def __init__(self, words):
        self.children = [{}]
        self.terminal = [False]
        self.max_len = 0
        for word in words:
            node = 0
            for ch in word:
                nxt = self.children[node].get(ch)
                if nxt is None:
                    nxt = len(self.children)
                    self.children[node][ch] = nxt
                    self.children.append({})
                    self.terminal.append(False)
                node = nxt
            self.terminal[node] = True
            self.max_len = max(self.max_len, len(word))

    def matches(self, text):
        """(start, end_exclusive) の全マッチ。"""
        out = []
        for start in range(len(text)):
            node = 0
            stop = min(len(text), start + self.max_len)
            for end in range(start, stop):
                node = self.children[node].get(text[end])
                if node is None:
                    break
                if self.terminal[node] and end - start + 1 >= MIN_WORD_LEN:
                    out.append((start, end + 1))
        return out


def _spellings(kana):
    out = set()
    for style, seed in (("hepburn", 0), ("kunrei", 0),
                        ("mixed", 1), ("mixed", 2)):
        spelled = romaji(kana, style, random.Random(seed))
        if spelled and _WORD_RE.fullmatch(spelled):
            out.add(spelled)
    return out


def _ambiguous_kana(pools, ambig):
    kana_of = {}
    rng = random.Random(0)
    for reading in pools["ja_common"] + pools["ja_katakana"] \
            + pools["ja_words"]:
        spelled = romaji(reading, "hepburn", rng)
        if spelled:
            kana_of.setdefault(spelled, reading)
    return [kana_of[word] for word in ambig["romanized"]
            + ambig["homograph"] if word in kana_of]


# meltype.dic のセクション番号 (SystemDictionary.Section の順)。
_SEC_READING_BLOCKS, _SEC_READING_ALPHABET, _SEC_READINGS = 4, 5, 6
_SEC_ENTRY_STARTS, _SEC_ENTRIES = 7, 8
_SEC_ENGLISH_BLOCKS, _SEC_ENGLISH_ALPHABET, _SEC_ENGLISH_WORDS = 18, 19, 20
_SEC_ENGLISH_ROWS, _SEC_ENGLISH = 21, 22
# 読みの最小コスト上限。6000 は現行 full の日本語綴り数 (約39万) と
# 同じ規模になる値で、常駐上限から逆算した。上げる場合は trie の
# ノード数と常駐見積もりを測り直すこと。
UPSTREAM_MAX_COST = 6000
_HIRAGANA_RE = re.compile(r"[ぁ-ゖー]+\Z")


def _dic_sections(data):
    if data[:8] != b"MLTDIC08":
        raise ValueError("not a Meltype dictionary (bad magic)")
    sections = []
    pos = 16
    for _ in range(25):
        offset, length = struct.unpack_from("<ii", data, pos)
        pos += 8
        sections.append((offset, length))
    return sections


def _sorted_words(data, sections, blocks_i, alphabet_i, words_i):
    """SortedWords (front-coded) を全件復号する。"""
    blocks_off, blocks_len = sections[blocks_i]
    alphabet_off, alphabet_len = sections[alphabet_i]
    words_off, words_len = sections[words_i]
    blocks = struct.unpack_from("<%di" % (blocks_len // 4), data, blocks_off)
    alphabet = data[alphabet_off:alphabet_off + alphabet_len].decode(
        "utf-16-le")
    body = data[words_off:words_off + words_len]
    out = []
    prev = b""
    i = 0
    for _ in range(blocks[-1]):
        head = body[i]
        shared, more = head >> 4, head & 15
        i += 1
        if more == 15:
            more += body[i]
            i += 1
        word = prev[:shared] + body[i:i + more]
        i += more
        prev = word
        out.append("".join(alphabet[byte] for byte in word))
    return out


def _upstream_lexicons(max_cost=UPSTREAM_MAX_COST):
    path = os.environ.get("MELTYPE_DIC") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..",
        "native", "dictionary", "meltype.dic")
    with open(path, "rb") as fh:
        data = fh.read()
    sections = _dic_sections(data)

    english_words = _sorted_words(data, sections, _SEC_ENGLISH_BLOCKS,
                                  _SEC_ENGLISH_ALPHABET, _SEC_ENGLISH_WORDS)
    rows_off, rows_len = sections[_SEC_ENGLISH_ROWS]
    row_of = struct.unpack_from("<%di" % (rows_len // 4), data, rows_off)
    english_off = sections[_SEC_ENGLISH][0]
    # RawEnglish は 27 バイト、List は 25 バイト目 (0=None)。
    english = {word for word, row in zip(english_words, row_of)
               if data[english_off + row * 27 + 25] != 0
               and _WORD_RE.fullmatch(word)}

    readings = _sorted_words(data, sections, _SEC_READING_BLOCKS,
                             _SEC_READING_ALPHABET, _SEC_READINGS)
    starts_off, _ = sections[_SEC_ENTRY_STARTS]
    entries_off = sections[_SEC_ENTRIES][0]
    count = len(readings)
    block_count = (count >> 8) + 1
    blocks = struct.unpack_from("<%di" % block_count, data, starts_off)
    within = struct.unpack_from("<%dH" % (count + 1), data,
                                starts_off + block_count * 4)
    starts = [blocks[i >> 8] + within[i] for i in range(count + 1)]
    japanese = set()
    for i, reading in enumerate(readings):
        if not _HIRAGANA_RE.fullmatch(reading):
            continue
        # RawEntry は 7 バイト、Cost は 2 バイト目の i16。
        cheapest = min(
            (struct.unpack_from("<h", data, entries_off + e * 7 + 2)[0]
             for e in range(starts[i], starts[i + 1])),
            default=None)
        if cheapest is None or cheapest > max_cost:
            continue
        japanese.update(_spellings(reading))
    return english, japanese


def build_lexicons(scope="full"):
    """(英単語集合, 日本語ローマ字集合) を返す。"""
    if scope == "upstream":
        return _upstream_lexicons()
    if scope not in ("full", "train"):
        raise ValueError(f"unknown scope: {scope}")
    pools = load_pools()
    ambig = ambiguous_words(pools)
    use = pools if scope == "full" else split_pools(pools)["train"]

    english = set()
    for name in ("en_common", "en_tech", "en_scowl", "en_spelling",
                 "en_proper"):
        english.update(word.lower() for word in use[name])
    # 曖昧語は日英どちらにも入りうるので両辞書に入れる。
    english.update(ambig["romanized"])
    english.update(ambig["homograph"])
    english.update(ambig["short"])
    english = {w for w in english if _WORD_RE.fullmatch(w)}

    kana_words = []
    for name in ("ja_common", "ja_katakana", "ja_rare", "ja_words"):
        kana_words.extend(use[name])
    rng = random.Random(0)
    for reading, cls in use["ja_verb"]:
        for form in ("dict", "past", "te", "nai", "masu", "tai"):
            kana_words.append(verb_form(reading, cls, form, rng))
    for reading in use["ja_iadj"]:
        for form in ("dict", "past", "nai", "te", "adv"):
            kana_words.append(iadj_form(reading, form))
    kana_words.extend(_SURU_FORMS)
    kana_words.extend(_JA_FUNCTION_KANA)
    kana_words.extend(_ambiguous_kana(pools, ambig))

    japanese = set()
    for kana in set(kana_words):
        japanese.update(_spellings(kana))
    # 曖昧語の綴りそのものも日本語側に入れる (打ち方揺れで kana から
    # 再現できない綴りがあるため)。
    japanese.update(w for w in ambig["romanized"] + ambig["homograph"]
                    if _WORD_RE.fullmatch(w))
    return english, japanese


class DictFeatures:
    """打鍵列 -> 文字ごとの辞書マッチ特徴 (FEATURE_DIM 次元)。"""

    def __init__(self, scope="full"):
        self.scope = scope
        english, japanese = build_lexicons(scope)
        self.english_words = english
        self.japanese_words = japanese
        self._tries = (_Trie(sorted(english)), _Trie(sorted(japanese)))

    @staticmethod
    def _language_features(matches, length):
        start_any = [0.0] * length
        mid_any = [0.0] * length
        end_any = [0.0] * length
        longest_start = [0] * length
        longest_end = [0] * length
        mid_delta = [0] * (length + 1)
        for start, end in matches:
            size = end - start
            start_any[start] = 1.0
            end_any[end - 1] = 1.0
            if end - start > 2:
                mid_delta[start + 1] += 1
                mid_delta[end - 1] -= 1
            longest_start[start] = max(longest_start[start], size)
            longest_end[end - 1] = max(longest_end[end - 1], size)
        running = 0
        for i in range(length):
            running += mid_delta[i]
            mid_any[i] = 1.0 if running else 0.0

        # 各位置を覆う最長マッチ長 (開始位置順に掃く)。
        longest_cover = [0] * length
        by_start = [[] for _ in range(length)]
        for start, end in matches:
            by_start[start].append(end)
        active = []  # (-length, end)
        for i in range(length):
            for end in by_start[i]:
                heapq.heappush(active, (-(end - i), end))
            while active and active[0][1] <= i:
                heapq.heappop(active)
            if active:
                longest_cover[i] = -active[0][0]
        scale = lambda values: [min(v, _LENGTH_SCALE) / _LENGTH_SCALE
                                for v in values]
        return (start_any, mid_any, end_any, scale(longest_start),
                scale(longest_end), scale(longest_cover))

    def encode(self, keys):
        text = keys.lower()
        per_language = [self._language_features(trie.matches(text),
                                                len(text))
                        for trie in self._tries]
        rows = []
        for i in range(len(text)):
            en, ja = per_language
            rows.append([
                en[0][i], en[1][i], en[2][i],
                ja[0][i], ja[1][i], ja[2][i],
                en[3][i], en[4][i], en[5][i],
                ja[3][i], ja[4][i], ja[5][i],
            ])
        return rows
