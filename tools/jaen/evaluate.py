# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""jaen 最終評価レポート (Phase 3、合成と実データを分けて報告)。

合成 heldout/contrast は本家基準値 (baseline-report.json、同一入力セット・
同じ採点コード) と並べ、絶対値と jaen >= 本家 の両方で判定する。
実データ評価セット (tools/jaen/real-eval/) が未受領の間は
「実データ: 未受領」と明記し、合成の数値と混ぜない。

使い方:
  tools/jaen/.venv/bin/python tools/jaen/evaluate.py --arch tcn
出力: docs/jaen/phase3-evaluation.md と tools/jaen/checkpoints/evaluation.json
"""

import argparse
import glob
import json
import os
import sys

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dict_features import FEATURE_DIM, DictFeatures  # noqa: E402
from metrics import contrast_score, score  # noqa: E402
from model import ARCHITECTURES  # noqa: E402
from train import encode, evaluate, fake_quantize_int8, load, predict  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))


def fmt(value):
    return "—" if value is None else f"{value:.4f}"


def real_eval(model, extractor=None):
    """実データ評価。未受領なら None。JSONL (keys/spans) を読む。"""
    files = sorted(glob.glob(os.path.join(HERE, "real-eval", "*.jsonl")))
    if not files:
        return None
    rows = []
    for path in files:
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            labels = ["-"] * len(row["keys"])
            for span in row.get("spans", []):
                lang = "J" if span["lang"] == "ja" else "E"
                for i in range(span["start"], min(span["end"], len(labels))):
                    labels[i] = lang
            row["labels"] = "".join(labels)
            rows.append(row)
    if not rows:
        return None
    preds = predict(model, rows, encode(rows, extractor))
    scored = score([{"gold": r["labels"], "pred": p}
                    for r, p in zip(rows, preds)])
    misses = []
    for r, p in zip(rows, preds):
        masked = "".join("-" if g == "-" else c
                         for g, c in zip(r["labels"], p))
        if masked != r["labels"]:
            misses.append({"id": r.get("id"), "keys": r["keys"],
                           "intended": r.get("intended"),
                           "gold": r["labels"], "pred": masked})
    return {"n": len(rows), "score": scored, "misses": misses}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", choices=sorted(ARCHITECTURES),
                        default="tcn")
    parser.add_argument("--checkpoint", default="",
                        help="checkpoint パス (既定は checkpoints/<arch>.pt)")
    parser.add_argument("--out-md", default="",
                        help="Markdown 出力先 (既定は phase3-evaluation.md)")
    parser.add_argument("--out-json", default="",
                        help="JSON 出力先 (既定は checkpoints/evaluation.json)")
    args = parser.parse_args()

    checkpoint = torch.load(
        args.checkpoint or os.path.join(
            HERE, "checkpoints", args.arch + ".pt"),
        map_location="cpu", weights_only=True)
    dict_scope = checkpoint.get("dict_features", "none")
    extractor = DictFeatures(dict_scope) if dict_scope != "none" else None
    model = ARCHITECTURES[args.arch](
        dict_feature_dim=FEATURE_DIM if extractor else 0)
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()

    heldout, contrast = load("heldout"), load("contrast")
    heldout_enc = encode(heldout, extractor)
    contrast_enc = encode(contrast, extractor)
    synthetic = evaluate(model, heldout, contrast,
                         heldout_enc, contrast_enc)
    int8 = evaluate(fake_quantize_int8(model), heldout, contrast,
                    heldout_enc, contrast_enc)
    baseline = json.load(open(os.path.join(HERE, "baseline-report.json"),
                              encoding="utf-8"))
    real = real_eval(model, extractor)

    h, bh = synthetic["heldout"], baseline["heldout"]
    c = synthetic["contrast_target"]
    bc = baseline["contrast_target"]
    checks = [
        ("境界F1 ≥ 0.98", h["boundary_f1"] >= 0.98, fmt(h["boundary_f1"])),
        ("区間完全一致 ≥ 0.95",
         h["span_exact_match"] >= 0.95, fmt(h["span_exact_match"])),
        ("曖昧語対照 (組単位) ≥ 0.90", c["pair_accuracy"] >= 0.90,
         fmt(c["pair_accuracy"])),
        ("境界F1 jaen ≥ 本家", h["boundary_f1"] >= bh["boundary_f1"],
         f"{fmt(h['boundary_f1'])} vs {fmt(bh['boundary_f1'])}"),
        ("区間完全一致 jaen ≥ 本家",
         h["span_exact_match"] >= bh["span_reproduction"],
         f"{fmt(h['span_exact_match'])} vs {fmt(bh['span_reproduction'])}"),
        ("対照 (組単位) jaen ≥ 本家",
         c["pair_accuracy"] >= bc["pair_accuracy"],
         f"{fmt(c['pair_accuracy'])} vs {fmt(bc['pair_accuracy'])}"),
        ("int8 境界F1低下 ≤ 0.002",
         h["boundary_f1"] - int8["heldout"]["boundary_f1"] <= 0.002,
         fmt(h["boundary_f1"] - int8["heldout"]["boundary_f1"])),
        ("int8 区間完全一致低下 ≤ 0.005",
         h["span_exact_match"] - int8["heldout"]["span_exact_match"]
         <= 0.005,
         fmt(h["span_exact_match"]
             - int8["heldout"]["span_exact_match"])),
    ]

    lines = [
        "# jaen Phase 3 評価レポート",
        "",
        f"モデル: {args.arch} (seed {checkpoint['seed']})。"
        "合成データと実データは分けて報告する。",
        "",
        "## 合成データ (heldout 12,000文 / contrast 2,500組、全件)",
        "",
        "本家とは同一入力セット (打鍵列+context_before)・同じ採点コード"
        " (metrics.py) で比較。",
        "",
        "| 指標 | jaen | 本家 |",
        "| --- | ---: | ---: |",
        f"| heldout 境界F1 | {fmt(h['boundary_f1'])} | {fmt(bh['boundary_f1'])} |",
        f"| heldout 区間完全一致 (主指標) | {fmt(h['span_exact_match'])} | {fmt(bh['span_reproduction'])} |",
        f"| heldout 文全体完全一致 (補助) | {fmt(h['sentence_exact'])} | {fmt(bh['sentence_exact'])} |",
        f"| contrast 対照正解率・組単位 (主指標) | {fmt(c['pair_accuracy'])} | {fmt(bc['pair_accuracy'])} |",
        f"| contrast 対照正解率・個別件 (補助) | {fmt(c['individual_accuracy'])} | {fmt(bc['individual_accuracy'])} |",
        f"| int8 境界F1 | {fmt(int8['heldout']['boundary_f1'])} | — |",
        f"| int8 区間完全一致 | {fmt(int8['heldout']['span_exact_match'])} | — |",
        "",
        "### 合格ライン照合 (合成)",
        "",
        "| 条件 | 結果 | 値 |",
        "| --- | --- | --- |",
    ]
    for name, ok, value in checks:
        lines.append(f"| {name} | {'合格' if ok else '不合格'} | {value} |")
    lines += ["", "## 実データ", ""]
    if real is None:
        lines += [
            "実データ: **未受領**。手書きテンプレート"
            " (docs/jaen/real-eval-template.md) の返却待ち。",
            "凍結期限は Phase 3 最終評価の前。受領後に凍結"
            " (件数と SHA-256 を台帳記録) し、本家/jaen を同じセットで"
            "並測して外れを全件提示する。合成の数値とは混ぜない。",
        ]
    else:
        s = real["score"]
        lines += [
            f"実データ {real['n']} 件。区間完全一致 {fmt(s['span_exact_match'])}、"
            f"文全体完全一致 {fmt(s['sentence_exact'])}、"
            f"境界F1 {fmt(s['boundary_f1'])}。",
            f"外れ {len(real['misses'])} 件 (全件は evaluation.json)。",
        ]
    lines.append("")

    out_md = args.out_md or os.path.join(
        REPO, "docs/jaen/phase3-evaluation.md")
    with open(out_md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    report = {"arch": args.arch, "synthetic": synthetic, "int8": int8,
              "baseline": baseline, "real": real,
              "checks": [{"name": n, "ok": bool(ok), "value": v}
                         for n, ok, v in checks]}
    out_json = args.out_json or os.path.join(
        HERE, "checkpoints", "evaluation.json")
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print("\n".join(lines))
    return 0 if all(ok for _n, ok, _v in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
