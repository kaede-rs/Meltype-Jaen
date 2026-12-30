# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen / 本家 共通の採点コード (設計 §12.3)。

入力は正解ラベル列と予測ラベル列 (どちらも keys と同じ長さ、J/E/-)。
- 前処理で確定する位置 (正解が '-') は採点から除く。予測側も '-' に
  揃えてから比べる (両者とも同じ扱い)。
- 境界F1: 採点対象の隣接文字間で言語が切り替わる位置の precision/recall/F1。
- 区間完全一致 (主指標): 正解区間 (開始・終了・言語) がそのまま再現された割合。
  補助指標は文全体 (採点対象ラベル列) が完全一致した割合。
- 曖昧語対照 (主指標): 組の両方とも対象語の多数決ラベルが意図した言語と
  一致した組の割合。補助指標は個別件の割合。
合成データと実データは呼び出し側で分けて集計する (混ぜない)。
"""

from collections import defaultdict


def mask(gold, pred):
    """正解 '-' の位置を予測でも '-' に揃える。"""
    return "".join("-" if g == "-" else p for g, p in zip(gold, pred))


def boundaries(labels):
    return {i for i in range(1, len(labels))
            if labels[i] in "JE" and labels[i - 1] in "JE"
            and labels[i] != labels[i - 1]}


def spans(labels):
    """最大の J/E 連続区間を (start, end, lang) で返す。'-' で区切れる。"""
    out = []
    start = None
    for i, ch in enumerate(labels + "-"):
        if ch in "JE" and start is None:
            start = i
        elif start is not None and ch != labels[start]:
            out.append((start, i, labels[start]))
            start = i if ch in "JE" else None
    return out


def score(rows):
    """rows: [{gold, pred}] -> 指標 dict。pred が None の行は失敗として数える。"""
    tp = fp = fn = 0
    span_total = span_hit = 0
    exact = scored = failed = 0
    char_total = char_hit = 0
    for row in rows:
        gold = row["gold"]
        if row.get("pred") is None:
            failed += 1
            continue
        pred = mask(gold, row["pred"])
        scored += 1
        gb, pb = boundaries(gold), boundaries(pred)
        tp += len(gb & pb)
        fp += len(pb - gb)
        fn += len(gb - pb)
        pred_spans = set(spans(pred))
        for span in spans(gold):
            span_total += 1
            span_hit += span in pred_spans
        exact += pred == gold
        for g, p in zip(gold, pred):
            if g in "JE":
                char_total += 1
                char_hit += g == p
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    # 正解境界が無い集合 (contrast は単一言語) では F1 は定義できない
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall else (0.0 if tp + fn else None))
    span_exact_match = span_hit / span_total if span_total else None
    return {
        "n": len(rows),
        "scored": scored,
        "failed": failed,
        "boundary_f1": f1,
        "boundary_precision": precision,
        "boundary_recall": recall,
        "boundary_tp": tp, "boundary_fp": fp, "boundary_fn": fn,
        # 合格ラインの「区間完全一致」。旧レポートとの互換のため
        # span_reproduction も同じ値を残す。
        "span_exact_match": span_exact_match,
        "span_reproduction": span_exact_match,
        "span_total": span_total,
        "sentence_exact": exact / scored if scored else None,
        "char_accuracy": char_hit / char_total if char_total else None,
    }


def contrast_score(rows):
    """rows: [{pair_id, target, target_lang, keys, gold, pred}]。

    対象語 span は keys 中の target 出現位置 (最初の出現)。揺れ・ミスで
    綴りが無い行は除外し、件数を記録する。
    """
    pairs = defaultdict(list)
    excluded = 0
    for row in rows:
        at = row["keys"].find(row["target"])
        if at < 0 or row.get("pred") is None:
            excluded += 1
            continue
        pred = mask(row["gold"], row["pred"])
        window = [c for c in pred[at:at + len(row["target"])] if c in "JE"]
        correct = bool(window) and \
            max(set(window), key=window.count) == row["target_lang"]
        pairs[row["pair_id"]].append(correct)
    complete = [v for v in pairs.values() if len(v) == 2]
    individual = [c for v in pairs.values() for c in v]
    return {
        "pairs": len(complete),
        "pair_accuracy": (sum(all(v) for v in complete) / len(complete)
                          if complete else None),
        "individual_n": len(individual),
        "individual_accuracy": (sum(individual) / len(individual)
                                if individual else None),
        "excluded": excluded,
    }
