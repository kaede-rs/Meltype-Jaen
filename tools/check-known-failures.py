# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
"""既知失敗リスト方式の判定 (core.yml / windows.yml の Test ステップで使う)。

  python3 tools/check-known-failures.py <dotnet test の出力ログ>

テストは全部実行し、このスクリプトは結果だけを判定する:
- リスト (src/Meltype.Core.Tests/known-failures.txt) に無いテストが
  失敗したら終了コード 1。
- リストの事例が失敗しなくなったら (通った・改名・削除) 、
  リストから外すまで終了コード 1。
- ログにテスト実行の要約が無い、または失敗件数が要約と合わない場合も
  終了コード 1 (ビルド失敗や出力形式の変化を素通りさせない)。
リストへの追加は Kaede に相談してからにする。
"""

import pathlib
import re
import sys

LIST_PATH = pathlib.Path("src/Meltype.Core.Tests/known-failures.txt")
# 失敗行: "failed <名前> (<所要時間>)"。名前の引数部分 "(...)" は
# 表示が切り詰められることがあるため、判定では引数の前までを使う。
FAILED_LINE = re.compile(r"^failed (.+?)(?: \(\d+(?:ms|s|m)(?: \d+(?:ms|s))?\))?$")
SUMMARY_FAILED = re.compile(r"^\s+failed: (\d+)$", re.MULTILINE)


def normalize(name: str) -> str:
    return name.split("(", 1)[0].strip()


def read_log(path: str) -> str:
    raw = pathlib.Path(path).read_bytes()
    # Windows のリダイレクトで UTF-16 になる場合に備える。
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:4096]:
        log = raw.decode("utf-16", errors="replace")
    else:
        log = raw.decode("utf-8-sig", errors="replace")
    # Windows の CRLF のままでは要約の正規表現 (行末 $) が一致しない。
    return log.replace("\r\n", "\n")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    known = set()
    for line in LIST_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            known.add(normalize(line.split("\t", 1)[0]))

    log = re.sub(r"\x1b\[[0-9;]*m", "", read_log(sys.argv[1]))
    failed = [normalize(m.group(1)) for m in map(FAILED_LINE.match, log.splitlines()) if m]
    summary_total = sum(int(n) for n in SUMMARY_FAILED.findall(log))
    if "Test run summary:" not in log or summary_total != len(failed):
        print(
            f"テスト結果を読み取れません (要約の失敗 {summary_total} 件、"
            f"失敗行 {len(failed)} 件)。ビルド失敗か出力形式の変化の可能性があります。",
            file=sys.stderr,
        )
        return 1

    failed_set = set(failed)
    unexpected = sorted(failed_set - known)
    fixed = sorted(known - failed_set)
    if unexpected:
        print("既知失敗リストに無いテストが失敗しました:", file=sys.stderr)
        for name in unexpected:
            print(f"  {name}", file=sys.stderr)
    if fixed:
        print(
            "既知失敗リストの事例が失敗しなくなりました。"
            f"{LIST_PATH} から外してください (追加は Kaede に相談):",
            file=sys.stderr,
        )
        for name in fixed:
            print(f"  {name}", file=sys.stderr)
    if unexpected or fixed:
        return 1
    print(f"既知失敗 {len(known)} 件のみが失敗しています (リスト外の失敗なし)。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
