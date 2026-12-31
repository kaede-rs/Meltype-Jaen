<!-- Meltype-Jaen リリース手順の調査メモと下書き。
     本家の手順は docs/dev/RELEASE.md、配布物の作り方は
     .github/workflows/release.yml と Build-Package.ps1 が基準。
     ここでは Meltype-Jaen (Windows のみ) に必要な分だけを抜き出す。 -->

# Meltype-Jaen リリース手順（下書き）

## 配布物の作り方（本家の仕組み）

Windows の配布物は `Build-Package.ps1` が作る。インストーラーは
`src/Meltype.Setup`（NativeAOT）のエンジンにアプリ一式を付けた
`setup.exe` で、別途インストーラー作成ツールは使わない。

```powershell
# テスト版: dist\Meltype-test-<日時>-setup.exe と互換 ZIP
powershell -ExecutionPolicy Bypass -File .\Build-Package.ps1

# リリース版: dist\Meltype-<版>-setup.exe と Meltype-<版>-windows.zip
powershell -ExecutionPolicy Bypass -File .\Build-Package.ps1 -Version <版>

# ポータブル版: dist\Meltype-<版>-windows-portable.zip
powershell -ExecutionPolicy Bypass -File .\Build-Package.ps1 -Version <版> -Portable
```

前提:

- 変換辞書 `native\dictionary\meltype.dic` が必要（環境変数 `MELTYPE_DIC`
  でも可）。無ければスクリプトが止まる。生成は
  `dotnet run --project src/Meltype.Core.DevTools -- --build-dictionary ...`
  または CI の手順（windows.yml の `Build meltype.dic`）。
- Zenzai（llama-server とモデル）は `native\zenzai\Get-Zenzai.ps1` で取得される。
- .NET ランタイムは自己完結ビルドではなく、インストール済みランタイムを
  `app\dotnet` に同梱する方式。ビルド機に .NET SDK 11 系が必要。
- IME DLL（x64 / ARM64X / x86）は stub が C++、impl が Rust で、
  `dotnet build` とは別にビルドされる（`-ImeArchitectures` で絞れる）。
- コード署名は任意。環境変数 `MELTYPE_SIGN_PFX` / `MELTYPE_SIGN_PASSWORD`
  がある場合のみ signtool で署名する。無ければ未署名のまま出る
  （SmartScreen の警告が出る）。
- 版番号は `src/Directory.Build.props` の `<Version>` と合わせる。
  リリースノート `docs/release-notes/<版>.md` が無いと、タグのビルドでは
  設定アプリのビルドが止まる。

ビルドとテストの基本コマンド:

```bash
dotnet build Meltype.sln -c Release
dotnet test --solution Meltype.sln -c Release --no-build   # Windows
dotnet run --project src/Meltype.Core.DevTools -- --eval   # 品質テスト
```

## CI（本家の仕組み）

- `.github/workflows/release.yml`: `v*` タグの push、または手動実行で動く。
  windows / mac / linux / tui の各ワークフローを呼び、全部成功したら
  GitHub Release に配布物を添付する。手動実行（タグ以外）は Artifacts に
  置くだけで公開しない。
- `.github/workflows/windows.yml`: `test`（PR・main）と `package`
  （タグ・手動・release.yml からの呼び出し）。package は
  `Build-Package.ps1 -Step Build → Sign → Pack → SignSetup` の段階実行で、
  署名シークレット（`SIGN_PFX_BASE64` / `SIGN_PASSWORD`）は任意。
- release.yml の後段には Homebrew（`Casks/`）・winget・apt/dnf/pacman/Flatpak
  （packages.yml、https://pkg.meltype.moe）への公開ジョブがある。

## Meltype-Jaen で変える必要がある点

- **対象は Windows のみ**。release.yml の mac / linux / tui ジョブと、
  Homebrew・winget・packages の公開ジョブは無効化するか、ワークフロー
  自体を使わず手元（または windows.yml の手動実行）で配布物を作って
  GitHub Release に手で添付する形が最小。
- **自動更新**: 本家は GitHub Releases を見て自動更新する。フォークでは
  更新先が本家を指したままだと本家版に置き換わってしまうため、
  自動更新を無効化するか、更新先を Meltype-Jaen のリポジトリへ変える。
- **名前と ID の分離**: アプリ名・IME の CLSID / プロファイル GUID・
  インストール先（`%ProgramFiles%\Meltype`）・データ保存先
  （`%LOCALAPPDATA%\Meltype`）・環境変数 `MELTYPE_*`・exe 名・辞書名を
  本家と分ける（同時インストールのため）。配布物名も
  `MeltypeJaen-<版>-setup.exe` のように分けるのが望ましいが、
  `Build-Package.ps1` の `$packageName` 等の変更が要る。
- **jaen モデルの同梱**: モデル重みと辞書マッチ特徴用の語彙ファイルを
  配布物に含める手順を `Build-Package.ps1` に足す必要がある。
  ライセンス表示（GPL-3.0-or-later、data-ledger.md への参照）も同梱する。
- **署名**: フォーク側に証明書は無い想定。未署名で出す場合、
  SmartScreen 警告が出ることをリリースノートに書く。
- **リリースノート**: `docs/release-notes/<版>.md` を用意する
  （無いと設定アプリのビルドが止まる）。本家の画像 URL
  （raw.githubusercontent.com/meltype/Meltype）を指した形式は使わず、
  画像なしの簡素な形式にする。

## リリースノート下書き（初版）

```markdown
# Meltype-Jaen v<版>

Meltype の派生版 Meltype-Jaen の初版です。
日英判定を辞書コストの格子探索から、小型モデル jaen
（分類型 TCN + CRF、約 182k パラメータ、辞書マッチ特徴つき、
完全ローカル・CPU 推論）に置き換えています。

## 先に読んでほしいこと

- 本家 Meltype とは別プロジェクトです。不具合の報告は本家ではなく
  こちらへお願いします。
- Windows のみ対応です。GPU 推論は未対応で、推論は CPU で行います。
- 精度は開発側の合格ライン（境界 F1 0.98）にまだ届いていません
  （実文評価セット dev2 で境界 F1 0.9649、区間完全一致 0.9913）。
  短い英字トークン（固有名詞・略語・単位）の判定を誤ることがあります。
  判定を直すと学習します。
- インストーラーは未署名のため、Windows SmartScreen の警告が出ます。
- 本家 Meltype と同時インストールできます。設定と学習データは
  本家とは別に保存されます。

## ライセンス

GPL-3.0-or-later。本家 Meltype の著作権表示と同梱物の表示を維持しています。
jaen の学習データ出典は docs/jaen/data-ledger.md を参照してください
（Wikipedia CC BY-SA 4.0、Tatoeba CC BY 2.0 FR ほか）。
```

## 未確認点

- `Build-Package.ps1` をフォークの名前・ID 分離後に実機（Windows）で
  通しで実行できるか未確認。VM（Linux）では Windows 配布物を作れない。
- jaen モデル重み・辞書特徴語彙の同梱方法（配置先、読み込み経路、
  front-coded 語彙ファイルの生成手順）は組み込み実装側の確定待ち。
- 自動更新の無効化／更新先変更の実装箇所は未特定。
- IME 登録（CLSID / プロファイル GUID の分離）後に、本家と同時
  インストールして両方が動くかの実機確認が未実施。
- CI（windows.yml の package）をフォークのリポジトリで回す場合、
  署名シークレット無しで段階実行（Sign / SignSetup）が素通りするか未確認。
  本家 CI は「シークレットが無くて実行できない手順もスキップせず失敗に
  する」方針のため、フォークでは調整が要る可能性がある。
- 版番号の付け方（本家の版に合わせるか、独立に 0.1.0 から始めるか）は未決定。
