# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""frozen2: 実コーパスの frozen2 予約分割 (15%) から独立評価セットを作る。

分割は corpus.py と同じ記事・出典単位ハッシュ (train 70% / dev2 15% /
frozen2 予約 15%)。予約分割の文だけを使い、学習側・dev2 と記事/出典が
重ならない。フィルタは dev2 と同じ (dev/frozen 言い回し除外、読み一致、
評価データ混入除外、hepburn 固定)。加えて学習データと dev2 の打鍵列
(正規化形) と重なる文は除外し、重なり 0 を確認してから固定する。

生成物は data/frozen2.jsonl (gitignore) と frozen2-report.json。
一度固定したら再生成で変えない (ハッシュを台帳に記録する)。
"""

import hashlib
import json
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import corpus  # noqa: E402
from contamination import extract_eval, frozen_keys, normalize  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SHUFFLE_SEED = 20270101
TARGETS = {"wiki": 4800, "tatoeba": 3200}
# 学習側データ (打鍵列の重なりを除外・確認する対象)
TRAIN_FILES = ["corpus", "corpus220k", "corpus330k", "extra-l", "extra2",
               "insert", "short-train", "pattern", "train"]


def _load_keys(name):
    path = os.path.join(HERE, "data", name + ".jsonl")
    keys, source_ids = set(), set()
    if not os.path.isfile(path):
        return keys, source_ids
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        row = json.loads(line)
        keys.add(normalize(row["keys"]))
        if "source_id" in row:
            source = row.get("template", "").removeprefix("corpus-")
            source_ids.add((source, row["source_id"]))
    return keys, source_ids


def build():
    import fugashi
    from sudachipy import Dictionary
    tagger = fugashi.Tagger()
    sudachi = Dictionary().tokenizer()
    rng = random.Random(SHUFFLE_SEED)

    eval_norm = {normalize(text) for _src, text in extract_eval()}
    eval_norm = {text for text in eval_norm if len(text) >= 8}
    eval_by_prefix = {}
    for text in eval_norm:
        eval_by_prefix.setdefault(text[:8], []).append(text)
    frozen = frozen_keys()

    train_keys, train_sources = set(), set()
    for name in TRAIN_FILES:
        keys, sources = _load_keys(name)
        train_keys |= keys
        train_sources |= sources
    dev2_keys, dev2_sources = _load_keys("dev2")
    seen_keys = set(train_keys) | set(dev2_keys)

    rows = {source: [] for source in TARGETS}
    stats = Counter()
    sources = [("wiki", corpus._wiki_sentences()),
               ("tatoeba", corpus._tatoeba_sentences())]
    for source, sentences in sources:
        candidates = list(sentences)
        rng.shuffle(candidates)
        for source_id, sentence, previous in candidates:
            if corpus._bucket(source, source_id) != "frozen2-reserve":
                continue
            stats[f"{source}:reserve"] += 1
            if len(rows[source]) >= TARGETS[source]:
                continue
            if any(phrase in sentence
                   for phrase in corpus._EXCLUDED_PHRASES):
                stats[f"{source}:excluded-phrase"] += 1
                continue
            if source == "wiki" and not sentence.endswith(("。", "！", "？")):
                stats[f"{source}:fragment"] += 1
                continue
            if not corpus._reading_agrees(tagger, sudachi, sentence):
                stats[f"{source}:reading-disagreement"] += 1
                continue
            converted = corpus._convert(tagger, sentence, "hepburn", rng)
            if converted is None:
                stats[f"{source}:convert-failed"] += 1
                continue
            keys, labels, reading, tokens = converted
            if any(phrase in keys
                   for phrase in corpus._EXCLUDED_READINGS):
                stats[f"{source}:excluded-reading"] += 1
                continue
            normalized = normalize(keys)
            if normalized in seen_keys or normalized in frozen:
                stats[f"{source}:duplicate-or-overlap"] += 1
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
                prev = corpus._convert(tagger, previous, "hepburn", rng)
                if prev:
                    context = prev[2][-40:]
            rows[source].append({
                "id": f"frozen2-{source}-{len(rows[source]):06d}",
                "keys": keys, "labels": labels,
                "context_before": context, "flags": [],
                "split": "frozen2", "template": f"corpus-{source}",
                "vocab": [], "source_id": source_id,
                "surface": sentence, "tokens": tokens,
            })
        print(source, len(rows[source]), flush=True)

    merged = rows["wiki"] + rows["tatoeba"]
    rng.shuffle(merged)

    # 固定前の確認: 学習・dev2 との打鍵列/出典の重なり、予約分割であること
    frozen2_keys = {normalize(row["keys"]) for row in merged}
    frozen2_sources = {(row["template"].removeprefix("corpus-"),
                        row["source_id"]) for row in merged}
    assert len(frozen2_keys) == len(merged), "frozen2 内に重複"
    assert not frozen2_keys & train_keys, "学習データと打鍵列が重なる"
    assert not frozen2_keys & dev2_keys, "dev2 と打鍵列が重なる"
    assert not frozen2_sources & train_sources, "学習データと出典が重なる"
    assert not frozen2_sources & dev2_sources, "dev2 と出典が重なる"
    for source, source_id in frozen2_sources:
        assert corpus._bucket(source, source_id) == "frozen2-reserve"

    path = os.path.join(HERE, "data", "frozen2.jsonl")
    with open(path, "w", encoding="utf-8") as handle:
        for row in merged:
            handle.write(json.dumps(row, ensure_ascii=False,
                                    sort_keys=True) + "\n")
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    latin = sum("E" in row["labels"] for row in merged)
    report = {
        "seed": corpus.SEED,
        "shuffle_seed": SHUFFLE_SEED,
        "rows": len(merged),
        "by_source": {source: len(rows[source]) for source in TARGETS},
        "sha256": digest,
        "latin_sentence_ratio": round(latin / len(merged), 4),
        "avg_keys": round(sum(len(r["keys"]) for r in merged)
                          / len(merged), 1),
        "overlap_train_keys": 0,
        "overlap_dev2_keys": 0,
        "overlap_train_sources": 0,
        "overlap_dev2_sources": 0,
        "train_files_checked": TRAIN_FILES,
        "stats": dict(stats),
    }
    with open(os.path.join(HERE, "frozen2-report.json"), "w",
              encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2,
                  sort_keys=True)
        handle.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    build()
