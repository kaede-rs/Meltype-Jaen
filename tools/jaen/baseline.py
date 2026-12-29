# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""本家判定器の基準値測定 (heldout / contrast)。

DevTools の --segments に打鍵列を 1 件ずつ渡し、EN:/JA: 区間を
文字ごとラベルに戻して、境界 F1・区間完全一致・対照正解率を測る。
jaen の合格条件「jaen >= 本家」の基準値になる。

前提: DevTools がビルド済みで .NET ランタイムが使えること。
  dotnet build -c Release src/Meltype.Core.DevTools
使い方:
  python3 tools/jaen/baseline.py [--heldout 1000] [--contrast-pairs 500]
                                 [--devtools PATH] [--workers 8]
出力: tools/jaen/baseline-report.json
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_DEVTOOLS = os.path.join(
    REPO, "src/Meltype.Core.DevTools/bin/Release/net11.0/Meltype.Core.DevTools")


def load(name):
    path = os.path.join(HERE, "data", name + ".jsonl")
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


def predict(devtools, keys):
    """--segments の出力から文字ごとラベル (J/E/-) を作る。失敗は None。"""
    try:
        proc = subprocess.run([devtools, "--segments", keys],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        if line.startswith("segments:"):
            body = line[len("segments:"):].strip()
            segments = []
            for part in body.split(" | ") if body else []:
                kind, _, raw = part.partition(":")
                segments.append((kind, raw))
            return _labels(keys, segments)
    return None


def _labels(keys, segments):
    joined = "".join(raw for _kind, raw in segments)
    labels = []
    if joined == keys:
        for kind, raw in segments:
            # 空白・数字・記号は literal としてマスクする (前処理担当)
            labels.extend("-" if not ch.isalpha()
                          else "E" if kind == "EN" else "J" for ch in raw)
        return "".join(labels)
    if joined == keys.replace(" ", ""):
        # 空白は区間に入らない: 空白位置を literal として差し込む
        flat = []
        for kind, raw in segments:
            flat.extend(("E" if kind == "EN" else "J") * len(raw))
        it = iter(flat)
        return "".join("-" if ch == " " else next(it) for ch in keys)
    return None


def boundaries(labels):
    return {i for i in range(1, len(labels))
            if labels[i] in "JE" and labels[i - 1] in "JE"
            and labels[i] != labels[i - 1]}


def score_rows(devtools, rows, workers):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        preds = list(pool.map(lambda r: predict(devtools, r["keys"]), rows))
    tp = fp = fn = exact = scored = failed = 0
    for row, pred in zip(rows, preds):
        if pred is None or len(pred) != len(row["keys"]):
            failed += 1
            continue
        scored += 1
        gold_b, pred_b = boundaries(row["labels"]), boundaries(pred)
        tp += len(gold_b & pred_b)
        fp += len(pred_b - gold_b)
        fn += len(gold_b - pred_b)
        gold_je = [c for c in row["labels"] if c in "JE"]
        pred_je = [c for c, g in zip(pred, row["labels"]) if g in "JE"]
        exact += gold_je == pred_je
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {
        "scored": scored,
        "failed": failed,
        "boundary_tp": tp, "boundary_fp": fp, "boundary_fn": fn,
        "boundary_precision": round(precision, 4),
        "boundary_recall": round(recall, 4),
        # 正解境界が無い集合 (contrast は単一言語) では F1 は定義できない
        # ので 0.0 でなく null にする。
        "boundary_f1": (round(2 * precision * recall / (precision + recall), 4)
                        if tp + fn and precision + recall else None),
        "span_exact_rate": round(exact / scored, 4) if scored else None,
    }, preds


def contrast_accuracy(rows, preds):
    correct = scored = unscorable = 0
    for row, pred in zip(rows, preds):
        if pred is None:
            unscorable += 1
            continue
        start = row["keys"].lower().find(row["target"])
        if start < 0:
            unscorable += 1  # 揺れ・ミスで対象綴りがそのまま無い
            continue
        span = pred[start:start + len(row["target"])]
        majority = "E" if span.count("E") > span.count("J") else "J"
        scored += 1
        correct += majority == row["target_lang"]
    return {
        "scored": scored,
        "unscorable": unscorable,
        "accuracy": round(correct / scored, 4) if scored else None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--heldout", type=int, default=1000)
    parser.add_argument("--contrast-pairs", type=int, default=500)
    parser.add_argument("--devtools", default=DEFAULT_DEVTOOLS)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    heldout = load("heldout")[:args.heldout]
    contrast = load("contrast")[:args.contrast_pairs * 2]
    dic_path = os.environ.get("MELTYPE_DIC") or os.path.join(
        REPO, "native/dictionary/meltype.dic")
    dic_sha256 = None
    if os.path.isfile(dic_path):
        dic_sha256 = hashlib.sha256(open(dic_path, "rb").read()).hexdigest()
    report = {"devtools": os.path.relpath(args.devtools, REPO),
              "upstream_commit": "419986efd",
              "meltype_dic": os.path.relpath(dic_path, REPO),
              "meltype_dic_sha256": dic_sha256,
              "heldout_n": len(heldout), "contrast_n": len(contrast)}
    report["heldout"], _ = score_rows(args.devtools, heldout, args.workers)
    report["contrast"], preds = score_rows(args.devtools, contrast, args.workers)
    report["contrast_target"] = contrast_accuracy(contrast, preds)
    path = os.path.join(HERE, "baseline-report.json")
    if not report["heldout"]["scored"] and not report["contrast"]["scored"]:
        # MELTYPE_DIC 未設定・DevTools 未ビルド等で全件失敗した場合は、
        # 既存の基準値レポートを空の結果で上書きしない。
        print("全件失敗のため baseline-report.json は上書きしない "
              "(MELTYPE_DIC と DevTools ビルドを確認)", file=sys.stderr)
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 1
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["heldout"]["scored"] else 1


if __name__ == "__main__":
    sys.exit(main())
