# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Meltype Contributors
# jaen GPU スパイク実行 (設計 phase1-design.md §12.1)。管理者権限不要。
# publish して配布増分 (native DLL の実サイズ) を測り、ベンチを実行して
# jaen-spike-result.json にまとめる。結果ファイルと GPU 型番・ドライバ・
# 電源状態 (AC/バッテリー) を添えて返してほしい。
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$publish = Join-Path $here "publish"

if (Test-Path (Join-Path $here "jaen-spike.exe")) {
    # 同梱の自己完結 exe を使う (SDK 不要)。配布増分の測定対象は同じフォルダ
    $publish = $here
} else {
    dotnet publish (Join-Path $here "JaenSpike.csproj") -c Release -r win-x64 `
        --self-contained false -o $publish
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish に失敗" }
}

Push-Location $here
try {
    & (Join-Path $publish "jaen-spike.exe")
    if ($LASTEXITCODE -ne 0) { throw "jaen-spike 実行に失敗" }
} finally { Pop-Location }

# 配布増分: publish 出力のファイル一覧とサイズを結果 JSON に追記する
$resultPath = Join-Path $here "jaen-spike-result.json"
$result = Get-Content $resultPath -Raw | ConvertFrom-Json
$files = Get-ChildItem $publish -File | ForEach-Object {
    [ordered]@{ name = $_.Name; bytes = $_.Length }
}
# 製品同梱になる native DLL だけ数える (pdb / Debug / .lib は除く)
$native = $files | Where-Object {
    $_.name -in @("onnxruntime.dll", "onnxruntime_providers_shared.dll", "DirectML.dll")
}
$result | Add-Member -NotePropertyName "distribution" -NotePropertyValue ([ordered]@{
    publish_files = $files
    publish_total_bytes = ($files | Measure-Object -Property bytes -Sum).Sum
    ort_directml_native_bytes = ($native | Measure-Object -Property bytes -Sum).Sum
    note = "CPUのみ配布との差分が配布増分。モデル dummy.onnx は含まない側で読む"
})
$result | ConvertTo-Json -Depth 10 | Set-Content $resultPath -Encoding utf8
Write-Host "完了: $resultPath"
Write-Host "このファイルと、GPU型番・ドライバ・電源状態(AC/バッテリー)を添えて返してほしい"
