# Meltype-Jaen Phase0調査A: Detection

> 注（2026-12-29）: 本書は実行承認前のテキスト閲覧調査。ベースライン実測・GPU方針（GPUがあればGPU、fallbackは失敗時のみ）の正は phase0-report.md §0/§5 と phase1-design.md §11。本文中の「未実測」「CPU一択」等の旧前提はその範囲で上書きされている。

対象: `src/Meltype.Engine/Detection/` 全5ファイル、`src/Meltype.Core/Detection/` 全20ファイル（テキスト閲覧のみ。実行・ビルド・git操作なし）。関連するConversion側は入口確認のため `Conversion/TextSegments.cs`・`KeyReader.cs`・`ProtectedSpan.cs`・`SigilWord.cs`、`Composition/CompositionLearning.cs`、`Ime/MeltypeRuntime.cs` も読んだ。行番号は目安（ファイル先頭=1）。

## 0. 全体像: 格子が2つある（重要）

現行の区間分け経路はEngine側の新格子で、Core側の旧格子 `ReadingLattice` はこの経路では使われていない。

- 現行: `CompositionDetector.Segment/SegmentAlternatives`（Core/Detection/CompositionDetector.cs:78-110）→ 私的 `Read()`（同:161-178）が `Engine.Detector.ReadWords(raw, DetectionOptions, conditions.Learned)` を呼ぶ → `LanguageSegments.Of(KeyReading)`（Core/Detection/LanguageSegments.cs:24-71）で `CompositionSegment` 列にする。
- 旧: `ReadingLattice.FindSpanAlternatives`（Core/Detection/ReadingLattice.cs:190-198、Viterbi・doubleコスト）は、読んだ範囲では呼び出し元が見つからなかった。`CompositionDetector` がコンストラクタで生成し `Lattice` プロパティで公開するだけ（CompositionDetector.cs:31-44）。DevTools/テスト/未読ファイルからの利用は未確認（推測: 移行残り、または道具用）。
- ただし旧格子の部品の一部は現役: `WordJudge`（`Detector.Words`）は `Conversion/KeyReader.cs:KeepLaughterAt`（笑いw判定で `IsKnownEnglishWord/IsListedEnglishWord`）等から呼ばれる。`RomajiDetector` は単位化（KeyReader.Normalize）・学習ゲート等で広く現役。`JapaneseLexicon` は `Ime/MeltypeRuntime.cs:Connect` 経由で学習の `IsCommonJapanese` に現役。

## 1. 現行の日英判定の仕組み

### 入口APIと呼び出し元

- Conversion側入口: `TextSegments.Segments(this TypedText)` / `SegmentAlternatives(this TypedText, int)`（Conversion/TextSegments.cs:18-24, 75-76）。表示・Space/Enter確定で同じ区切りを使う。結果はキー（単位・pending・前後文脈・学習版・ユーザー辞書版）でキャッシュ（同:26-37, 84-97）。
- `TextSegments.ComputeSegments`（同:139-156）→ 保護区間が無ければ `env.Detector.SegmentAlternatives(units, pending, text.Conditions(), count, reasons)`。条件は `TextSegments.Conditions`（同:100-116）が `SegmentConditions`（Core/Detection/SegmentConditions.cs:8-40: Before/BeforeEnglish/Manual/EnglishMentions/SlashAsDot/AfterEnglish/PunctuateAfterEnglish/Learned/KeepUnitReadings）に詰める。
- `CompositionDetector.Read`（CompositionDetector.cs:161-178）が条件を `DetectionOptions`（Engine/Detection/LanguageDetector.cs:28-46）に変換: Manual→`JapaneseFirst`、通常→`Auto`、全かな強制→`JapaneseOnly`。直近32件キャッシュ（ReadKeyに学習版・ユーザー辞書版・Lean含む、同:140-160）。
- Engine入口: `LanguageDetector.ReadWords(string raw, DetectionOptions?, IDetectionMemory?) : KeyReading`（LanguageDetector.cs:105-170）。`Explain`（同:205-211）はDevTools用。
- 別案: k-bestではなくバイアス再探索。英語語コスト±4000 / lone-n ±4000 の4方向で読み直し、選定より3000超重い案を捨てる（CompositionDetector.cs:22-27, 99-110, `Leaned` 同:181-186）。最後に全ローマ字案を足す（同:112-115）。

### データ型（単位・区間分け）

- 入力単位: `CompositionUnit(string Kana, string Raw)`（Core/Detection/CompositionSegment.cs:10）。ローマ字1音・読めない英字1文字・記号1文字。`Prepared.Of`（Core/Detection/Prepared.cs:29-50）が Raw/Kana 連結とオフセット表を作る。pending=入力途中の子音は単位列の後ろに文字列で付く。
- Engine出力: `KeyWord(int Start, int End, SpanKind Kind, string Surface, int Cost)` + `LoneNs/Reading/IsHyphen/IsLaughter`（LanguageDetector.cs:49-61）、`KeyReading(IReadOnlyList<KeyWord> Words, int Cost)`（同:64）。`SpanKind = Japanese/English/Literal/Space/Verbatim`（同:9-20）。
- 表示区間: `CompositionSegment(bool IsEnglish, string Kana, string Raw)` + `IsProtected`（CompositionSegment.cs:13-16）。`LanguageSegments.Of`（LanguageSegments.cs:24-71）: 英語語は1語1区間（ハイフン連結は合体）、連続する日本語/空白は合体、Literal（数字・記号）は別扱いで英文中の記号は半角英語区間化（条件付き、同:96-110）。笑いw（IsLaughter）は英語にしない。日本語語でも表記=打った英字（fanza→FANZA）なら英語区間（同:74-80）。

### 格子探索

- `KeyLattice.Build`（Engine/Detection/KeyLattice.cs:245-249）が位置ごとに候補ノード `KeyNode : KanaKanjiConverter.Node`（同:10-44）を `BeginAt/EndAt` 表に敷き、接続コスト関数 `KeyConnections.Cost` を持つ `Lattice` を返す。探索はかな漢字変換と共通の `KanaKanjiConverter.Search(keys, follows, count)`（LanguageDetector.cs:183-195 `WaysWithBefore`）。Search内部（Engine/Conversion側）は未読のため、DP/Viterbiであることは推測。ただし「最安経路を返す」ことは型とコメントから確実。
- 文脈: キャレット前のASCII末尾（最大40字、`LastTyped` LanguageDetector.cs:197-204）を格子に含めて再読し、前文脈の語の重み（`_converter.After`）と接続させる（there is no→no / GitHub no→GitHubの）。後ろが英語なら `BeforeEnglish` で終端接続を英語寄りに（KeyLattice.Build の Follows）。
- 長文は増分再利用: 共通接頭辞から44キー以上手前の語境界で切り、接尾辞だけ格子構築+探索（LanguageDetector.cs:90-145、`TailWindow=44`）。
- 候補生成 `KeyLattice.WordsAt(i)`（KeyLattice.cs:269-303）: 位置iから、空白/Verbatim/かな漢字ラン/数字/記号/英字の各候補を並行に生成。英字位置では英数字語（k8s等 `Alphanumerics`）・日本語語（`JapaneseWords→Spell`）・英語語（`EnglishWords`）・ドメイン・ファイル名を全部候補化する。つまり「語単位の分類」ではなく「打鍵列全体の同時分割+言語判定」。
- 日本語候補: ローマ字単位列をたどり辞書読みトライ（`Dictionary.Readings.GoingOnWith`）と照合し、辞書語ノード（品詞Lid/Rid・辞書コスト）を生成（`Spell/Words` KeyLattice.cs:790-960付近）。最安読み+6000超の同読み語は切り捨て（`Dearer`）。未知かな・未完成読み・lone-n（n1つでん）・英字入り読み（みとうjr）・ユーザー辞書語（`IUserWords.ExtraWords`）も候補化。
- 英語候補: 英単語リストのトライを1字ずつ進め、各長さで候補化（`EnglishWords` KeyLattice.cs:470-620付近、最長40字）。通常ノード（日本語文中）と英文ノード（`KeyPos.EnglishText`、文頭割引・InTextコスト）の2種を出す。大文字パターン（全大文字=略語、先頭大文字、内部大文字=固有名詞形一致 iPhone/GitHub）でコスト分岐（`EnglishCost` 同:660-685付近）。未知語は文字遷移コスト（`LetterCosts`）+定数。接頭辞（proto/kilo等）・-ing省略形・単位（数字後）・笑いw・技術語+する（BeforeSuru割引）等の特殊候補あり。

### 辞書コスト（単位: 辞書単位、500でe倍。KeyLattice.cs:124-126）

- 日本語語: `meltype.dic` の語コストそのまま + 打ち方の珍しさ（c行/x・l小書き/v/大文字混入等の `Unusual`、同:962-975）+ 文頭の緩さ補正（`KeyConnections.AtStart`）。
- 英語語: `LanguageLexicon.Word`（Engine/Detection/LanguageLexicon.cs:72-88）。リスト区分 Common=5000 / Ambiguous=6000 / Rare=6700、辞書のラテン表記コスト+1600、カタカナ語コスト+2500、既出コスト（SeenCost）の最小値。英文中コスト InText=7600（Rare=9700）。ユーザー一覧の語はCommon扱い。
- 未知英語: 3800+綴りコスト（大文字始まり2800、ファイル名1000等、KeyLattice.cs:128-200付近の定数群）。未知日本語: 3900+2300/かな。1文字英語6100、略語6000等、IME固有の定数が大量にある。
- 接続コスト: `KeyConnections.Cost`（Engine/Detection/KeyConnections.cs:95-140）。辞書語同士は辞書の接続行列、英語語の前後は `EnglishConnections.Before/After`（辞書側、未読）、英文開始+3300/終了+3900、空白後2語目英語+900、英語同士の無空白連結は名詞-名詞接続相当、等。品詞は辞書品詞の後ろに `KeyPos`（English/EnglishText/Hyphened/EnglishHyphen/Model/FileName/Space系/LongVowel/UnknownKana/Unfinished）を追加した拡張空間（同:9-44）。

### モード

- `Auto`: 上記格子。`JapaneseFirst`（自動判定OFF）: 大文字始まりの語だけ英語（コスト0）、他は全日本語（KeyLattice.cs:`Letters` 405-415付近）。`JapaneseOnly`: 全日本語候補のみ（`AllJapanese`）。

## 2. そのまま残す処理（/command・URL等）— 4層ある

1. **打鍵パススルー** `Conversion/SigilWord.cs:PassesAfter/InNameAfter`（:25-41）: 行頭/空白直後の `/` `$` `@`（@はEnglishMentions設定時）+名前文字（空白以外のASCII印字可能）は変換ボックスに入れずアプリへ直接渡す（補完のため）。コードの `//` コメント文脈は例外。呼び出し元は未読（Composition/Ime側と推測）。
2. **保護区間** `Conversion/ProtectedSpan.cs:ProtectedSpanScanner.Scan`（:32-52）: URL（scheme://）→Windows/UNCパス→メール→メンション→POSIXパス（./ ../ ~/ /先頭/）→:emoji:→LaTeXコマンド（\frac）の優先順で原文スキャン。`TextSegments.SegmentWithProtection`（TextSegments.cs:159-185）が保護区間を `IsProtected=true` の英語区間にし、別案を出さない。EnglishMentions OFF時はMentionだけ外す。先頭 `/` が・化している場合はパス扱いしない。
3. **不透明トークン** `CompositionDetector.IsOpaqueToken`（CompositionDetector.cs:198-225）: トークン全体がASCIIで、@含み（条件付き）/ `_`含み / `://`含み / 様式化名前（B.o.B、A$AP）/ 16進色（#30b0e8）なら全体を1英語区間。格子を通さない。
4. **格子内Verbatim** `Engine/Detection/VerbatimWords.cs:EndOf/IsVerbatim`（:15-44）: 語頭（先頭か空白直後）でのみ、空白まで（末尾の . , ! ? は除く）が条件を満たせばコスト0のVerbatimノード: `/command`・`$skill`（CommandPrefixVerbatim設定、ただし全かな読みなら除く KeyLattice.cs:282）、`/a/b` パス、@名前（AtSignVerbatim設定）、:emoji_code:、`://`含み、`www.`、`_`含み、バックスラッシュパス、様式化名前、非英字+既知拡張子のファイル名。加えてコスト付き候補としてドメイン（youtu.be、`Domain`）・ファイル名（memo.txt、`FileName`）・`\n`エスケープ（`Sign`）も格子内で競合する。

注: 層1-3はDetection外（Conversion/CompositionDetector）だが、jaen置換で判定器だけ替えてもこれらは残る/残すべき層。

## 3. ユーザー修正学習

### 保存形式

- `LanguageMemory`（Core/Detection/LanguageMemory.cs:17-240付近）: `languages.json`（%LOCALAPPDATA%\Meltype\、同:14コメント）に `Dictionary<string, Entry>` をJSON保存。Entry = `{English: bool, Used: DateTime, Count: int, Explicit: bool}`（同:29-41）。キーは小文字英字のみ、2文字以上（`Remember` 同:145-152）。上限3000件、超過時は古い順に2700件まで間引き。保存は `DeferredSaver` 遅延書き込み、他プロセス変更は `FileStamp` で再読込（`Refresh/Reload`）。旧形式の文脈付きキー（@e/@j）は読込時に破棄。JSONはソース生成 `LanguageJsonContext`（Core/Detection/LanguageJsonContext.cs:9-11、NativeAOT対策）。

### 学習トリガ

- 明示修正: `Composition/CompositionLearning.cs:LearnLanguage`（:111-133）。入力全体が英字のみで、F10/F6/Tab等で自動判定と逆に確定したときだけ `Remember(explicit=true)`。
- 候補選択: 同 `LearnLanguages`（:42-54）。変換候補から打ったままの英字を選ぶ→英語、日本語候補を選ぶ→日本語（explicit=false）。
- 逆向きに明示修正したら覚え直さず忘れて自動判定に戻す（LanguageMemory.cs:154-167、#2549）。

### 反映方法

- `LanguageMemory : IDetectionMemory`（Engine側インターフェース LanguageDetector.cs:67-73）。`SegmentConditions.Learned` 経由で `ReadWords` に渡り、`KeyLattice.EnglishWords` 内で各候補長さごとに `Lookup(小文字語)`（KeyLattice.cs:530付近）。
  - 日本語と学習: その区間は日本語ノード（コスト3000、表記=ローマ字読みかな）のみ出し、英語候補を出さない。
  - 英語と学習: 英語コストを上限3500（入力全体がその語なら0）にし、日本語名詞候補があればそのコスト-1000まで下げる。
  - ユーザー一覧（english.txt/propernouns.txt）の語とユーザー辞書登録語も「英語と選択済み」として同じ扱い（`LanguageLexicon.IsOwn` / `IUserWords.IsRegistered`）。
- 2回必要な語（`NeedsTwice` LanguageMemory.cs:60-63）: 英語学習でも、(a) よく使う日本語になる語（sushi/kyouha、`IsCommonJapanese` は `JapaneseLexicon.IsCommonJapanese` をRuntimeが注入）、または (b) 明示でない2文字以下のローマ字語（go/to/no）は、1回目では `Get` がnullを返し効かない。2回目で有効化。
- 版管理: `Version` が変わるたび増え、CompositionDetector/TextSegments/LanguageDetectorの各キャッシュキーに入るので即時反映。

### ユーザー辞書一覧（学習とは別）

- `LanguageLexicon.Load`（LanguageLexicon.cs:44-55）: ユーザーフォルダの `english.txt`・`propernouns.txt`（大文字形保持）・`japanese.txt`（英語一覧から除去し、読みかな集合化）。japanese.txt語は格子で日本語ノード（コスト3000）になる（KeyLattice.cs:`Words` 末尾）。
- ユーザー辞書本体は `EngineUserWords`（Core/Detection/LanguageEngine.cs:52-105）が `IUserWords` として判定・変換共有。登録読みは日本語候補、登録綴りは英語選択扱い。

## 4. 各ファイルの役割と行数感、jaen置換の一次所見

前提（推測）: jaenは日英判定の置換先（外部モデル/ライブラリ等）。「消せる」は現行経路から外せる候補、「残す」はjaenが何であれIME側に要るもの。

### Engine/Detection（5）

| ファイル | 行数感 | 役割 |
|---|---|---|
| LanguageDetector.cs | ~215 | 入口 `ReadWords`、型（SpanKind/KeyWord/KeyReading/DetectionOptions/IDetectionMemory）、文脈再読、増分キャッシュ、別案用バイアス |
| KeyLattice.cs | ~975 | 格子構築本体。候補生成（日/英/Verbatim/数字/記号/ファイル名/ドメイン/笑い/lone-n/未完成）と全コスト定数 |
| LanguageLexicon.cs | ~130 | 英語語コスト決定、ユーザー一覧（english/propernouns/japanese.txt）、固有名詞形 |
| KeyConnections.cs | ~165 | 拡張品詞 KeyPos と接続コスト（英文開始/終了・空白・ハイフン等） |
| VerbatimWords.cs | ~95 | そのまま残す語の判定、拡張子/ドメイン接尾辞表 |

### Core/Detection（20）

| ファイル | 行数感 | 役割 |
|---|---|---|
| CompositionDetector.cs | ~215 | 区間分けファサード、別案（バイアス再探索）、不透明トークン、キャッシュ、理由説明 |
| LanguageSegments.cs | ~125 | KeyReading→CompositionSegment変換（合体・記号・笑い・かな復元） |
| LanguageEngine.cs | ~105 | meltype.dic読込・Detector/Converter共有、ユーザー辞書語（EngineUserWords） |
| LanguageMemory.cs | ~240 | 修正学習の保存・2回ゲート・忘却 |
| LanguageJsonContext.cs | ~12 | languages.json用JSONソース生成 |
| SegmentConditions.cs | ~40 | 区間分け条件の受け渡し型 |
| CompositionSegment.cs | ~18 | CompositionUnit/CompositionSegment型 |
| Prepared.cs | ~55 | 単位列のRaw/Kana連結・オフセット・読めない英字数 |
| DetectorParts.cs | ~30 | 旧部品+新部品の組み立て（Romaji/English/Proper/Keys/Lexicon） |
| RomajiDetector.cs | ~285 | ローマ字解析（判定用/変換ボックス用2表、カスタム表/AZIK） |
| SpellingTrie.cs | ~55 | 綴り→かなトライ |
| WordJudge.cs | ~190 | 旧格子用の語判定（英単語/固有名詞/日本人名/する活用/ハイフン語/技術語/日本語由来語） |
| ReadingLattice.cs | ~1490 | 旧格子（Viterbi、doubleコスト、字句規則で強制英語化する区間多数） |
| LinkWeights.cs | ~75 | 旧格子の辺特徴重み |
| JapaneseLexicon.cs | ~290 | よく使う読み・活用形・付属語と語コスト、IsCommonJapanese |
| CommonReadings.cs | ~110 | 読み集合（通常/rare/カタカナ/名前/助数詞/ブランド/英字入り読み）の遅延読込 |
| EnglishDetector.cs | ~18 | 英単語集合の薄いラッパ |
| WordList.cs | ~65 | 単語集合+prefix集合 |
| ProperNouns.cs | ~85 | 固有名詞の正形（GitHub/iPhone）、rare区別、propernouns.txt |
| BuiltInWordChecker.cs | ~25 | 同梱英単語一覧（SCOWL由来）の照会 |

### 消せそうな候補（根拠つき、要呼び出し元全数確認）

- `ReadingLattice.cs`（~1490行）+ `LinkWeights.cs`: 現行 `Segment` 経路はEngine格子のみ使用（CompositionDetector.cs:78-178）。`FindSpanAlternatives` の呼び出し元は読んだ範囲に無い。最大の削除候補。ただし `--segments`/`--tune-weights` 等DevToolsが `Lattice/LatticeTrace` を使う可能性は未確認（CompositionDetector.cs:52コメントに言及あり）。
- 旧格子専用部品: `EnglishDetector/WordList/BuiltInWordChecker/CommonReadings` は主にReadingLattice/WordJudge/JapaneseLexiconから参照。旧格子削除と連動して消える可能性が高いが、`WordJudge` はKeyReader（笑いw）等Conversion側から現役参照があるため、必要メソッド（IsKnownEnglishWord/IsListedEnglishWord等）だけ残す切り分けが要る。
- `JapaneseLexicon/CommonReadings`: 学習ゲート `IsCommonJapanese`（Runtime注入）と旧格子が主用途。前者は「よく使う日本語か」の小さい判定に置換可能（推測）。
- `DetectorParts` の旧部品組み立て（English/Properの旧経路分）: 新経路は `Keys(RomajiConverter)+Lexicon(LanguageLexicon)` のみ必須。ProperNounsは `Detector.ProperNouns` 経由で固有名詞大文字化（CompositionLearning.AutoRecased）にも使われるため即削除は不可。

### 残すべき候補

- 契約層: `CompositionDetector` ファサード、`SegmentConditions`、`CompositionSegment/Unit`、`LanguageSegments`（区間化・かな復元・記号扱いはIME表示仕様そのもの）。
- 学習: `LanguageMemory` + `languages.json` 形式（既存ユーザーデータ互換、2回ゲート・逆修正で忘却の仕様）。jaen側は `IDetectionMemory.Lookup` 相当を受け取る形にしないと学習が効かなくなる。
- そのまま残す層: SigilWord/ProtectedSpanScanner/IsOpaqueToken/VerbatimWords（§2）。判定モデル置換では代替できない構造規則。
- ローマ字: `RomajiDetector/SpellingTrie`（単位化・カスタム表・AZIKは判定と独立に現役）。
- Engine格子のIME固有候補: ファイル名/ドメイン/英数字型番/笑いw/lone-n/未完成読み/技術語+する/数字+単位。これらは「単語の日英分類」ではなく打鍵列分割の仕様なので、jaenが語単位分類器なら格子（KeyLattice/KeyConnections/LanguageLexicon）の骨格は残し、語コスト供給だけ差し替える形が自然（推測）。jaenが分割+コストまで出すなら `KeyReading` 契約へのアダプタが要る。

## 5. 曖昧語（sushi/to/no等）の現行扱い

固定の例外表ではなく、コスト競合+文脈+学習で決まる。

- **sushi型（日本語由来・両読み可能）**: 英語候補はリスト区分コスト（Ambiguousなら6000、LanguageLexicon.cs:20,78）vs 日本語候補「すし」の辞書コスト+接続。単独・日本語文中では日本語が勝ちやすい設計（推測: 実コストは辞書依存で未実測）。英文中（前が英語+空白）では英文ノード（InText 7600、開始コスト免除・2語目割引）が競合を変える。旧格子では romanized-japanese.txt 語として日本語辺（コスト1）と英語辺を並べていた（ReadingLattice.cs:`AddKnownWord` 1075付近）が現行経路では使われない。学習では「よく使う日本語」として英語化に2回必要（§3）。
- **to/no/go型（2文字・助詞と同綴り）**: 小文字でかなとして読める語は、英語リストに無ければ通常英語候補自体が出ない（`EnglishCost`: かな全体+珍しくない→既知コストのみ、無ければnull。KeyLattice.cs:665付近）。リストにあってもAmbiguous級コスト vs 助詞「と/の」の低コスト+接続で、日本語文中は助詞が勝つ。英文中では英文ノード（InText）だけが候補化され、文頭割引（TextAtStart 2100）や前文脈再読で英語に寄る。1文字（a/i）はさらに厳しく、文頭単独aは「あ」扱い（EnglishWords内のtext条件）。学習は2文字ローマ字語として非明示では2回必要。
- **文脈依存の一般形**: 前テキスト再読（最大40字）・英文開始/終了コスト（3300/3900）・空白後の英語割引・後ろが英語（BeforeEnglish）・単独入力割引（Alone 550、リスト語が入力全体のとき）で、同じ綴りでも置かれた場所で結果が変わる。別案はバイアス再探索で候補として提示される（§1）。
- **ユーザー上書きが最終決定**: 学習済み・ユーザー一覧・ユーザー辞書登録はコスト競合をほぼ無効化する（§3）。逆に言えば未学習の曖昧語は辞書コスト表の調整でしか動かせない。

## 未確認事項

- `KanaKanjiConverter.Search` の探索方式と `EnglishConnections` の中身（Engine/Conversion・Lexicon側、今回対象外）。
- `ReadingLattice.FindSpanAlternatives` / `CompositionDetector.Lattice` の全呼び出し元（DevTools・テスト含む）。削除判断には全数確認が要る。
- sushi/to等の実コスト値と実際の判定結果（実行禁止のため未実測。辞書 meltype.dic の中身次第）。
- SigilWord の呼び出し元（パススルー実施箇所）。
