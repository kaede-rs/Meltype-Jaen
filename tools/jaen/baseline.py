# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""本家判定器の基準値測定 (heldout / contrast、全件)。

DevTools の --segments-batch に「打鍵列<TAB>前文脈」を渡し、区間列を
文字ごとラベルに戻して、jaen と同じ採点コード (metrics.py、設計 §12.3 の
主指標=正解区間再現割合・対照は組単位) で測る。jaen の合格条件
「jaen >= 本家」の基準値になる。入力は jaen 評価と同一セット
(打鍵列+context_before) で、学習メモリ・ユーザー辞書は空。

前提: DevTools ビルド済み + .NET ランタイム + MELTYPE_DIC。
  dotnet build -c Release src/Meltype.Core.DevTools
使い方:
  MELTYPE_DIC=native/dictionary/meltype.dic python3 tools/jaen/baseline.py
      [--heldout N] [--contrast-pairs N] [--devtools PATH]
  既定は全件 (heldout 12,000 / contrast 2,500組)。
出力: tools/jaen/baseline-report.json (合成データの結果。実データは別)
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from metrics import contrast_score, score  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_DEVTOOLS = os.path.join(
    REPO, "src/Meltype.Core.DevTools/bin/Release/net11.0/Meltype.Core.DevTools")


def load(name):
    path = os.path.join(HERE, "data", name + ".jsonl")
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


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


def predict_batch(devtools, rows):
    """--segments-batch で全件を 1 プロセスで測る。失敗行は None。"""
    payload = "".join(
        f"{r['keys']}\t{r.get('context_before', '')}\n" for r in rows)
    proc = subprocess.run([devtools, "--segments-batch"], input=payload,
                          capture_output=True, text=True, timeout=3600)
    if proc.returncode != 0:
        print(proc.stderr[-2000:], file=sys.stderr)
        return [None] * len(rows)
    lines = proc.stdout.splitlines()
    if len(lines) != len(rows):
        print(f"出力行数 {len(lines)} != 入力 {len(rows)}", file=sys.stderr)
        return [None] * len(rows)
    preds = []
    for row, line in zip(rows, lines):
        segments = []
        for part in line.split(" | ") if line else []:
            kind, _, raw = part.partition(":")
            segments.append((kind, raw))
        pred = _labels(row["keys"], segments)
        preds.append(pred if pred and len(pred) == len(row["keys"]) else None)
    return preds


def rounded(obj):
    if isinstance(obj, float):
        return round(obj, 4)
    if isinstance(obj, dict):
        return {k: rounded(v) for k, v in obj.items()}
    return obj


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--heldout", type=int, default=0,
                        help="0 = 全件")
    parser.add_argument("--contrast-pairs", type=int, default=0,
                        help="0 = 全件")
    parser.add_argument("--devtools", default=DEFAULT_DEVTOOLS)
    args = parser.parse_args()

    heldout = load("heldout")
    contrast = load("contrast")
    if args.heldout:
        heldout = heldout[:args.heldout]
    if args.contrast_pairs:
        contrast = contrast[:args.contrast_pairs * 2]
    dic_path = os.environ.get("MELTYPE_DIC") or os.path.join(
        REPO, "native/dictionary/meltype.dic")
    started = time.time()
    heldout_preds = predict_batch(args.devtools, heldout)
    contrast_preds = predict_batch(args.devtools, contrast)
    elapsed = round(time.time() - started, 1)

    def with_pred(rows, preds):
        return [{"gold": r["labels"], "pred": p, **r}
                for r, p in zip(rows, preds)]

    report = {
        "kind": "synthetic",
        "note": "合成 heldout/contrast の本家基準値。実データ評価は別に報告する",
        "devtools": os.path.relpath(args.devtools, REPO),
        "upstream_commit": "419986efd",
        "meltype_dic": os.path.relpath(dic_path, REPO),
        "meltype_dic_sha256": sha256(dic_path) if os.path.isfile(dic_path)
        else None,
        "data_sha256": {
            name: sha256(os.path.join(HERE, "data", name + ".jsonl"))
            for name in ("heldout", "contrast")},
        "input": "keys + context_before (jaen 評価と同一セット)",
        "elapsed_seconds": elapsed,
        "heldout": rounded(score(with_pred(heldout, heldout_preds))),
        "contrast": rounded(score(with_pred(contrast, contrast_preds))),
        "contrast_target": rounded(contrast_score(
            with_pred(contrast, contrast_preds))),
    }
    if not report["heldout"]["scored"] and not report["contrast"]["scored"]:
        print("全件失敗のため baseline-report.json は上書きしない "
              "(MELTYPE_DIC と DevTools ビルドを確認)", file=sys.stderr)
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 1
    path = os.path.join(HERE, "baseline-report.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
