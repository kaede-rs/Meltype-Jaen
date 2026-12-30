# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""実コーパス試作: Wikipedia + Tatoeba を読み推定してローマ字化する。

出典とライセンスは docs/jaen/data-ledger.md に記録する。
- 日本語 Wikipedia (wikimedia/wikipedia 20231101.ja 経由、CC BY-SA 4.0)
- Tatoeba 日本語文 (CC BY 2.0 FR、一部 CC0)

分割は記事・出典単位のハッシュで train / dev2 / frozen2 予約に分ける。
同じ記事が学習側と dev2/frozen2 に分かれることはない。
回転前なので dev/frozen の言い回しを含む文は除外する (Kaede 条件)。
生成物は data/corpus.jsonl (学習用 10 万文) と data/dev2.jsonl (調整用 8 千文)。
コーパス本体と生データは repo に入れない (.gitignore)。
"""

import bz2
import hashlib
import json
import os
import random
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contamination import extract_eval, frozen_keys, normalize  # noqa: E402
from generate import romaji  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 20261230

# 回転前に除外する dev/frozen の言い回し (表層と読みの両方で判定)
_EXCLUDED_PHRASES = [
    "による", "について", "にとって", "ばかり", "までに", "に対して",
    "にたいして", "を通じて", "をつうじて", "に関して", "にかんして",
    "のもとで", "をめぐって", "に加えて", "にくわえて", "だけが",
    "みたいな", "くらい", "より", "さえあれば", "なんて", "こそ",
    "向けの", "むけの", "入りの", "いりの", "みたら", "として", "ほど",
]
_EXCLUDED_READINGS = [
    "niyoru", "nitsuite", "nitotte", "bakari", "madeni", "nitaishite",
    "wotsuujite", "nikanshite", "nomotode", "womegutte", "nikuwaete",
    "dakega", "mitaina", "kurai", "saeareba", "nante", "koso",
    "mukeno", "irino", "mitara", "toshite", "hodo",
]

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？])")
_BAD_CHARS = re.compile(r"[<>\[\]{}|\\^~`]|https?://|www\.")


def _bucket(source, source_id):
    digest = hashlib.sha256(f"{SEED}:{source}:{source_id}".encode()).hexdigest()
    value = int(digest[:8], 16) % 100
    if value < 70:
        return "train"
    if value < 85:
        return "dev2"
    return "frozen2-reserve"


def _katakana_to_hiragana(text):
    out = []
    for char in text:
        code = ord(char)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(char)
    return "".join(out)


def _usable_sentence(text):
    if not 10 <= len(text) <= 80:
        return False
    if _BAD_CHARS.search(text):
        return False
    if text.count("（") + text.count("(") > 1:
        return False
    digits = sum(char.isdigit() for char in text)
    if digits / len(text) > 0.15:
        return False
    japanese = sum("\u3040" <= char <= "\u30ff" or "\u4e00" <= char <= "\u9fff"
                   for char in text)
    return japanese / len(text) >= 0.5


def _wiki_sentences():
    path = os.path.join(HERE, "corpus-raw", "wiki-hf-articles.jsonl")
    for line in open(path, encoding="utf-8"):
        article = json.loads(line)
        previous = ""
        for paragraph in article["text"].split("\n"):
            paragraph = paragraph.strip()
            if len(paragraph) < 10 or paragraph.startswith("=="):
                continue
            for sentence in _SENTENCE_SPLIT.split(paragraph):
                sentence = sentence.strip()
                if _usable_sentence(sentence):
                    yield (article["pageid"], sentence, previous)
                    previous = sentence


def _tatoeba_sentences():
    path = os.path.join(HERE, "corpus-raw", "jpn_sentences.tsv.bz2")
    with bz2.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 3:
                continue
            sentence = parts[2].strip()
            if _usable_sentence(sentence):
                yield (int(parts[0]), sentence, "")


def _kana_only(text):
    return "".join(char for char in text
                   if "\u30a1" <= char <= "\u30f6" or char == "ー")


def _reading_agrees(tagger, sudachi, sentence):
    """UniDic と Sudachi のかな読みが一致するか (数字・英字・記号は除く)。

    不一致文は読み誤りの疑いが強いので学習・調整データから外す。
    許容できる読み揺れ (ワタシ/ワタクシ等) も外れるが、安全側に倒す。
    """
    from sudachipy import SplitMode
    def japanese_surface(text):
        return any("\u3040" <= char <= "\u30ff"
                   or "\u4e00" <= char <= "\u9fff" for char in text)
    unidic = _kana_only("".join(
        (word.feature.kana or "") for word in tagger(sentence)
        if japanese_surface(word.surface)))
    other = _kana_only("".join(
        morpheme.reading_form()
        for morpheme in sudachi.tokenize(sentence, SplitMode.C)
        if japanese_surface(morpheme.surface())))
    return unidic == other


def _convert(tagger, sentence, style, rng):
    """文 -> (keys, labels, kana_reading, tokens) または None。"""
    keys, labels, reading_parts, tokens = [], [], [], []
    for word in tagger(sentence):
        surface = word.surface
        kana = word.feature.kana
        tokens.append({"surface": surface, "kana": kana})
        if surface.isascii() and surface.isalpha():
            keys.append(surface)
            labels.append("E" * len(surface))
            reading_parts.append(surface.lower())
        elif surface.isascii():
            for char in surface:
                if char.isalpha():
                    keys.append(char)
                    labels.append("E")
                elif char.isdigit() or char in "-_./":
                    keys.append(char)
                    labels.append("-")
            reading_parts.append(surface.lower())
        elif kana:
            hiragana = _katakana_to_hiragana(kana)
            spelled = romaji(hiragana, style, rng)
            if not spelled:
                return None
            keys.append(spelled)
            labels.append("J" * len(spelled))
            reading_parts.append(hiragana)
        elif all(char in "。、！？「」『』（）・…：；" for char in surface):
            continue
        else:
            return None
    keys_text, labels_text = "".join(keys), "".join(labels)
    if not 8 <= len(keys_text) <= 110:
        return None
    if "J" not in labels_text:
        return None
    if labels_text.count("E") / len(labels_text) > 0.8:
        return None
    return keys_text, labels_text, "".join(reading_parts), tokens


def build(train_wiki=60000, train_tatoeba=40000, out_name="corpus"):
    import fugashi
    from sudachipy import Dictionary
    tagger = fugashi.Tagger()
    sudachi = Dictionary().tokenizer()
    rng = random.Random(SEED)
    eval_norm = {normalize(text) for _src, text in extract_eval()}
    eval_norm = {text for text in eval_norm if len(text) >= 8}
    eval_by_prefix = {}
    for text in eval_norm:
        eval_by_prefix.setdefault(text[:8], []).append(text)
    frozen = frozen_keys()
    targets = {("train", "wiki"): train_wiki,
               ("train", "tatoeba"): train_tatoeba,
               ("dev2", "wiki"): 4800 if out_name == "corpus" else 0,
               ("dev2", "tatoeba"): 3200 if out_name == "corpus" else 0}
    rows = {key: [] for key in targets}
    seen_keys = set()
    if out_name != "corpus":
        # dev2 は固定済み。再生成で変えないよう既存 dev2 の打鍵列を除外する。
        dev2_path = os.path.join(HERE, "data", "dev2.jsonl")
        for line in open(dev2_path, encoding="utf-8"):
            seen_keys.add(normalize(json.loads(line)["keys"]))
    stats = Counter()
    sources = [("wiki", _wiki_sentences()), ("tatoeba", _tatoeba_sentences())]
    for source, sentences in sources:
        candidates = list(sentences)
        rng.shuffle(candidates)
        for source_id, sentence, previous in candidates:
            bucket = _bucket(source, source_id)
            if bucket == "frozen2-reserve":
                stats[f"{source}:frozen2-reserve"] += 1
                continue
            key = (bucket, source)
            if len(rows[key]) >= targets[key]:
                continue
            if any(phrase in sentence for phrase in _EXCLUDED_PHRASES):
                stats[f"{source}:excluded-phrase"] += 1
                continue
            if source == "wiki" and not sentence.endswith(("。", "！", "？")):
                stats[f"{source}:fragment"] += 1
                continue
            if not _reading_agrees(tagger, sudachi, sentence):
                stats[f"{source}:reading-disagreement"] += 1
                continue
            style = "hepburn" if bucket == "dev2" else rng.choices(
                ["hepburn", "kunrei", "mixed"], weights=[7, 1.5, 1.5])[0]
            converted = _convert(tagger, sentence, style, rng)
            if converted is None:
                stats[f"{source}:convert-failed"] += 1
                continue
            keys, labels, reading, tokens = converted
            if any(phrase in keys for phrase in _EXCLUDED_READINGS):
                stats[f"{source}:excluded-reading"] += 1
                continue
            normalized = normalize(keys)
            if normalized in seen_keys or normalized in frozen:
                stats[f"{source}:duplicate-or-frozen"] += 1
                continue
            if normalized in eval_norm or any(
                    item in normalized
                    for start in range(len(normalized) - 7)
                    for item in eval_by_prefix.get(
                        normalized[start:start + 8], ())):
                stats[f"{source}:eval-contamination"] += 1
                continue
            seen_keys.add(normalized)
            context = ""
            if previous:
                prev = _convert(tagger, previous, "hepburn", rng)
                if prev:
                    context = prev[2][-40:]
            rows[key].append({
                "id": f"{bucket}-{source}-{len(rows[key]):06d}",
                "keys": keys, "labels": labels,
                "context_before": context, "flags": [],
                "split": bucket, "template": f"corpus-{source}",
                "vocab": [], "source_id": source_id,
                "surface": sentence, "tokens": tokens,
            })
        print(source, {k: len(v) for k, v in rows.items()}, flush=True)
    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    report = {"seed": SEED, "stats": dict(stats), "files": {}}
    outputs = [(out_name, [("train", "wiki"), ("train", "tatoeba")])]
    if out_name == "corpus":
        outputs.append(("dev2", [("dev2", "wiki"), ("dev2", "tatoeba")]))
    for name, keys_list in outputs:
        merged = [row for key in keys_list for row in rows[key]]
        rng.shuffle(merged)
        path = os.path.join(HERE, "data", name + ".jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            for row in merged:
                handle.write(json.dumps(row, ensure_ascii=False,
                                        sort_keys=True) + "\n")
        digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        latin = sum("E" in row["labels"] for row in merged)
        report["files"][name] = {
            "rows": len(merged), "sha256": digest,
            "latin_sentence_ratio": round(latin / len(merged), 4),
            "avg_keys": round(sum(len(r["keys"]) for r in merged)
                              / len(merged), 1),
        }
    with open(os.path.join(HERE, "corpus-report.json"), "w",
              encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2,
                  sort_keys=True)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--train-wiki", type=int, default=60000)
    parser.add_argument("--train-tatoeba", type=int, default=40000)
    parser.add_argument("--out-name", default="corpus")
    args = parser.parse_args()
    build(args.train_wiki, args.train_tatoeba, args.out_name)
