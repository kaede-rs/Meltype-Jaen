# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""評価データ混入チェック。

評価データ (Quality / mixed-context / ConversionCases / Typing Cases /
perf 例文 2 種、.skip.tsv 含む) と実データ評価セット
(tools/jaen/real-eval/、個人データのため .gitignore 済み。無ければ
スキップしレポートに記録する) から打鍵列を抽出し、生成データに対して
  (a) 完全一致
  (b) 評価打鍵列が生成例の部分文字列
  (c) 生成例が評価打鍵列の部分文字列
を検査する。比較は正規化形 (小文字化 + 英数字以外を除去) で行うので、
大文字小文字・空白・記号の違いでは逃げられない。

部分文字列チェックの閾値: 正規化後の短い側が SUBSTRING_MIN (8) 文字以上
のときだけ数える。8 文字未満は "github" "shimasu" "desune" のような
汎用断片が評価側にも生成側にも日常的に現れ、文の混入とは言えないため。
完全一致は長さによらず全件検査する (短い評価例と同一の生成例は除去)。

使い方:
  python3 tools/jaen/contamination.py            # data/*.jsonl を検査し report を書く
  python3 tools/jaen/contamination.py --list-eval  # 評価打鍵列の件数だけ出す
終了コード: ヒット 0 で 0、ヒットありで 1。
"""

import argparse
import glob
import json
import os
import re
import sys
from collections import Counter, deque

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
REPORT = os.path.join(os.path.dirname(__file__), "contamination-report.json")
SUBSTRING_MIN = 8

_NON_ALNUM = re.compile(r"[^a-z0-9]")


def normalize(text):
    return _NON_ALNUM.sub("", text.lower())


def _unescape_cs(literal):
    # C# 文字列リテラルの中身を近似的に戻す (評価文字列の抽出用)。
    if "\\" not in literal:
        return literal
    literal = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), literal)
    return (literal.replace("\\t", "\t").replace("\\n", "\n")
            .replace('\\"', '"').replace("\\\\", "\\"))


def extract_eval():
    """評価打鍵列を (出典名, 文字列) で返す。"""
    out = []

    # Quality.cs: Typing の Typed と Before (前文脈も保守的に含める)、
    # CodeLines の Line (入力行)。Focuses/Titles は打鍵でないので除く。
    quality = open(os.path.join(REPO, "src/Meltype.Core.DevTools/Quality.cs"),
                   encoding="utf-8").read()
    typing = quality[quality.index("Typing ="):quality.index("CodeLines =")]
    pat = re.compile(
        r'new\("((?:[^"\\]|\\.)*)",\s*"((?:[^"\\]|\\.)*)",\s*"((?:[^"\\]|\\.)*)"'
        r'(?:,\s*Before:\s*"((?:[^"\\]|\\.)*)")?\)')
    for _cat, typed, _expected, before in pat.findall(typing):
        out.append(("quality-typing", _unescape_cs(typed)))
        if before:
            out.append(("quality-before", _unescape_cs(before)))
    code = quality[quality.index("CodeLines ="):quality.index("Focuses =")]
    for line in re.findall(r'\(\s*@?"((?:[^"\\]|\\.)*)",\s*LineKind\.', code):
        out.append(("quality-codelines", _unescape_cs(line)))

    # mixed-context / ConversionCases / Typing Cases: 1 列目が打鍵列。
    tsv_sources = [
        ("mixed-context",
         ["src/Meltype.Core.DevTools/data/mixed-context-cases.tsv"]),
        ("conversion-cases",
         sorted(glob.glob(os.path.join(
             REPO, "src/Meltype.Core.Tests/Typing/ConversionCases/**/*.tsv"),
             recursive=True))),
        ("typing-cases",
         sorted(glob.glob(os.path.join(
             REPO, "src/Meltype.Core.Tests/Typing/Cases/**/*.tsv"),
             recursive=True))),
    ]
    for name, files in tsv_sources:
        for path in files:
            if not os.path.isabs(path):
                path = os.path.join(REPO, path)
            for raw in open(path, encoding="utf-8"):
                line = raw.rstrip("\n")
                if not line or (line.startswith("#") and "\t" not in line):
                    continue
                out.append((name, line.split("\t")[0]))

    # perf 例文 2 種: 1 行 1 例 (zenzai 側はかな読みだが保守的に含める)。
    for name in ("perf-cases.txt", "zenzai-perf-cases.txt"):
        path = os.path.join(REPO, "src/Meltype.Core.DevTools/data", name)
        for raw in open(path, encoding="utf-8"):
            line = raw.strip()
            if line and not line.startswith("#"):
                out.append((name, line))

    # 実データ評価セット (設計 §12.4): tools/jaen/real-eval/ 配下の
    # *.jsonl (keys / intended / context_before)・*.tsv (1 列目)・
    # *.txt (1 行 1 例) を混入チェック対象に含める。未受領でディレクトリ
    # 自体が無い場合はスキップし、その旨をレポートに記録する
    # (real_eval_status() が状態を返す)。
    for path in real_eval_files():
        if path.endswith(".jsonl"):
            for raw in open(path, encoding="utf-8"):
                if not raw.strip():
                    continue
                row = json.loads(raw)
                for field in ("keys", "intended", "context_before"):
                    if row.get(field):
                        out.append(("real-eval", str(row[field])))
        elif path.endswith(".tsv"):
            for raw in open(path, encoding="utf-8"):
                line = raw.rstrip("\n")
                if line and not line.startswith("#"):
                    out.append(("real-eval", line.split("\t")[0]))
        else:
            for raw in open(path, encoding="utf-8"):
                line = raw.strip()
                if line and not line.startswith("#"):
                    out.append(("real-eval", line))
    return out


def frozen_keys():
    """合否用凍結セットと調整用 dev セットの打鍵列 (正規化形)。完全一致だけを混入とする。

    凍結セットは17,000文と大きく、部分文字列チェックだと汎用断片で
    大量に誤検出する。フレーズの除外は文型分離 (frozen.py の文型を
    学習生成器に入れない) で担保し、ここでは打鍵列の完全一致を守る。
    """
    out = set()
    for name in ("frozen", "frozen_contrast", "dev", "dev_contrast"):
        path = os.path.join(DATA_DIR, name + ".jsonl")
        if os.path.isfile(path):
            for raw in open(path, encoding="utf-8"):
                if raw.strip():
                    out.add(normalize(json.loads(raw)["keys"]))
    return out


REAL_EVAL_DIR = os.path.join(os.path.dirname(__file__), "real-eval")


def real_eval_files():
    if not os.path.isdir(REAL_EVAL_DIR):
        return []
    return sorted(
        path for ext in ("*.jsonl", "*.tsv", "*.txt")
        for path in glob.glob(os.path.join(REAL_EVAL_DIR, ext)))


def real_eval_status(eval_items=None):
    """実データ評価セットの混入チェック対象としての状態 (レポート用)。"""
    files = real_eval_files()
    count = (sum(1 for name, _s in eval_items if name == "real-eval")
             if eval_items is not None else None)
    return {
        "dir": "tools/jaen/real-eval",
        "present": bool(files),
        "files": [os.path.basename(f) for f in files],
        "extracted_strings": count,
        "skipped": not files,
        "note": ("real-eval 内の評価ファイルを混入チェック対象に含めた"
                 if files else
                 "real-eval が無い (未受領) ためスキップした"),
    }


class AhoCorasick:
    """部分文字列検索 (標準ライブラリのみ)。パターンは正規化済み文字列。"""

    def __init__(self, patterns):
        self.next = [{}]
        self.fail = [0]
        self.out = [[]]
        for pat in patterns:
            node = 0
            for ch in pat:
                nxt = self.next[node].get(ch)
                if nxt is None:
                    nxt = len(self.next)
                    self.next[node][ch] = nxt
                    self.next.append({})
                    self.fail.append(0)
                    self.out.append([])
                node = nxt
            self.out[node].append(pat)
        queue = deque()
        for ch, node in self.next[0].items():
            queue.append(node)
        while queue:
            node = queue.popleft()
            for ch, child in self.next[node].items():
                f = self.fail[node]
                while f and ch not in self.next[f]:
                    f = self.fail[f]
                self.fail[child] = self.next[f].get(ch, 0)
                self.out[child] += self.out[self.fail[child]]
                queue.append(child)

    def search(self, text):
        """text に含まれるパターンを返す (重複なし)。"""
        found = set()
        node = 0
        for ch in text:
            while node and ch not in self.next[node]:
                node = self.fail[node]
            node = self.next[node].get(ch, 0)
            if self.out[node]:
                found.update(self.out[node])
        return found


class ContaminationIndex:
    """生成側の候補 1 件が評価データに触れるかを判定する (生成時の除去用)。"""

    def __init__(self, eval_strings):
        self.eval_norm = {normalize(s) for s in eval_strings}
        self.eval_norm.discard("")
        long_patterns = [s for s in self.eval_norm if len(s) >= SUBSTRING_MIN]
        self.ac = AhoCorasick(long_patterns)
        # (c) 用: 評価文字列の真部分文字列 (閾値以上) の集合。
        self.eval_substrings = set()
        for ev in self.eval_norm:
            for i in range(len(ev)):
                for j in range(i + SUBSTRING_MIN, len(ev) + 1):
                    if j - i < len(ev):
                        self.eval_substrings.add(ev[i:j])

    def hit(self, keys):
        """ヒット理由の文字列、無ければ None。"""
        norm = normalize(keys)
        if norm in self.eval_norm:
            return "exact"
        if len(norm) >= SUBSTRING_MIN and self.ac.search(norm):
            return "eval-in-generated"
        if norm in self.eval_substrings:
            return "generated-in-eval"
        return None


def check_files(paths):
    eval_items = extract_eval()
    eval_strings = [s for _name, s in eval_items]
    index = ContaminationIndex(eval_strings)
    generated_norm = {}
    per_file = {}
    hits = []
    for path in paths:
        count = 0
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            row = json.loads(line)
            count += 1
            norm = normalize(row["keys"])
            generated_norm.setdefault(norm, []).append(
                (os.path.basename(path), row.get("id")))
            reason = index.hit(row["keys"])
            if reason:
                hits.append({"file": os.path.basename(path),
                             "id": row.get("id"), "reason": reason,
                             "field": "keys", "keys": row["keys"]})
            # 形式 v2: 前文脈も同じ基準で検査する
            context = row.get("context_before") or ""
            if context:
                reason = index.hit(context)
                if reason:
                    hits.append({"file": os.path.basename(path),
                                 "id": row.get("id"), "reason": reason,
                                 "field": "context_before",
                                 "keys": context})
        per_file[os.path.basename(path)] = count

    # (c) の独立再検査: 評価文字列の全部分文字列 (閾値以上) と生成集合の交わり。
    # 生成時の hit() とは別経路で数え、証拠を二重にする。
    gen_set = set(generated_norm)
    reverse_hits = 0
    for ev in index.eval_norm:
        if len(ev) <= SUBSTRING_MIN:
            continue
        for i in range(len(ev)):
            for j in range(i + SUBSTRING_MIN, len(ev) + 1):
                if ev[i:j] in gen_set and ev[i:j] != ev:
                    reverse_hits += 1
    exact_hits = len(gen_set & index.eval_norm)
    frozen_exact_hits = len(gen_set & frozen_keys())

    report = {
        "real_eval": real_eval_status(eval_items),
        "substring_min": SUBSTRING_MIN,
        "normalization": "lowercase, strip non [a-z0-9]",
        "eval_sources": dict(Counter(name for name, _s in eval_items)),
        "eval_total": len(eval_items),
        "eval_unique_normalized": len(index.eval_norm),
        "eval_unique_normalized_ge_min": sum(
            1 for s in index.eval_norm if len(s) >= SUBSTRING_MIN),
        "generated_per_file": per_file,
        "generated_total": sum(per_file.values()),
        "hits_exact_unique": exact_hits,
        "hits_frozen_exact_unique": frozen_exact_hits,
        "hits_per_example": len(hits),
        "hits_generated_in_eval_reverse_count": reverse_hits,
        "hit_examples": hits[:20],
    }
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--list-eval", action="store_true")
    parser.add_argument("files", nargs="*",
                        help="検査する JSONL (既定: data/train|heldout|contrast.jsonl)")
    args = parser.parse_args()
    if args.list_eval:
        items = extract_eval()
        print(Counter(name for name, _s in items))
        print("total", len(items),
              "unique-normalized", len({normalize(s) for _n, s in items} - {""}))
        return 0
    paths = args.files or [os.path.join(DATA_DIR, name) for name in
                           ("train.jsonl", "heldout.jsonl", "contrast.jsonl")]
    report = check_files(paths)
    with open(REPORT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    bad = (report["hits_per_example"] or report["hits_exact_unique"]
           or report["hits_frozen_exact_unique"]
           or report["hits_generated_in_eval_reverse_count"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
