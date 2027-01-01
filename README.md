# モザイクツール（mosaic-tool）

画像を四角で囲んでモザイクをかけるアプリです。WindowsとMacで動きます。
ネット接続は使いません。画像やモザイクの位置を外部に送ることはありません。

## ダウンロード

[Releases](https://github.com/nineball292000-prog/mosaic-tool/releases/latest) からダウンロードできます。

| パソコン | ファイル |
| --- | --- |
| Windows（64ビット） | `MosaicTool.exe` |
| Mac（Apple Silicon） | `MosaicTool-Mac.zip`（展開すると `MosaicTool.app`） |

リリース前の最新版は、[Actions](https://github.com/nineball292000-prog/mosaic-tool/actions/workflows/build.yml) の実行結果を開き、一番下の「Artifacts」から取れます（GitHubへのログインが必要、保存期間は90日）。

どちらも開発元の署名がないため、初回だけ警告が出ます。

- Windows: 「WindowsによってPCが保護されました」と出たら、「詳細情報」→「実行」
- Mac: 一度開いて警告を閉じ、「システム設定」→「プライバシーとセキュリティ」の「このまま開く」

## 使い方

1. 起動して「フォルダを選ぶ」を押すと、フォルダ直下のPNG・JPGが左に並びます。
2. 右の画像の上をドラッグして囲むと、モザイクがかかります。何か所でもかけられます。
3. 保存すると、次の画像に進みます。

| 操作 | Windows | Mac |
| --- | --- | --- |
| 保存して次へ | Ctrl＋S | Command＋S |
| 戻す | Ctrl＋Z | Command＋Z |
| やり直す | Ctrl＋Shift＋Z | Command＋Shift＋Z |
| 拡大・縮小 | Ctrl＋ホイール、Ctrl＋「+」「-」 | ピンチ、Command＋「+」「-」 |
| 全体を表示 / 100% | Ctrl＋0 / Ctrl＋1 | Command＋0 / Command＋1 |
| 表示位置を動かす | ホイール、右ボタンでドラッグ | 2本指スクロール、右ボタンでドラッグ |
| フォルダを選ぶ | Ctrl＋O | Command＋O |

一覧の印は、「✓」が保存済み、「●」が保存していない変更ありです。

### モザイクの粗さ

- 初期値は、画像の長い辺の1/100以上になる最小のブロックです（1600pxなら16px）。これより細かくはできません。
- スライダーで10倍まで粗くできます。変えた粗さは、次に囲む範囲から使われます。かけ終えた範囲を粗くするには、戻して囲み直すか、上から重ねて囲みます。
- 囲んだ範囲がブロック1個より小さいときは、1個分に広げます。

## 保存

- 元画像は変更しません。選んだフォルダの中の `mosaic` フォルダに、同じファイル名で保存します。
- 形式は「元と同じ」「PNG」「JPG（品質90）」から選べます。形式を変えると、拡張子だけが変わります。
- `a.png` と `a.jpg` が両方あるフォルダで形式を変えると、上書きを避けるため `a_jpg.png` のような名前になります。
- モザイクをかけずに保存すると、そのままの絵で `mosaic` に入ります。
- 前に保存した画像をもう一度開くと、モザイクのない元画像から始まります。保存するときは、置き換えてよいか確認が出ます。
- 撮影情報（EXIF）やPNGに埋め込まれた生成プロンプトは、保存した画像に入りません。加工前の縮小画像が残るのを防ぐためです。
- 透明な部分は、JPGでは白になります。

## 自分でビルドする

Python 3.12で確認しています。`.app` はMac、`.exe` はWindowsでだけ作れます。

Mac:

```bash
git clone https://github.com/nineball292000-prog/mosaic-tool.git
cd mosaic-tool
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pyinstaller --noconfirm mosaic_tool.spec
```

`dist/MosaicTool.app` ができます。ビルドせずに動かすときは `.venv/bin/python mosaic_app.py` です。

Windows:

```bat
git clone https://github.com/nineball292000-prog/mosaic-tool.git
cd mosaic-tool
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pyinstaller --noconfirm mosaic_tool.spec
```

テストは `python -m unittest discover tests` です。

### GitHub Actions

| きっかけ | 作るもの |
| --- | --- |
| `main` へのpush | Windows用 |
| 手動実行（Actionsの「Run workflow」） | Windows用とMac用 |
| `v1.0.1` のようなタグのpush | Windows用とMac用を作り、Releasesに置く |

## 構成

- `mosaic_app.py` … アプリ本体
- `mosaic_tool.spec` … ビルドの設定
- `tests/` … テスト
- `THIRD_PARTY_LICENSES.txt` … 使っている部品のライセンス

## 使っている部品

配布している `.exe` と `.app` には、Qt / PySide6（LGPL v3）、Pillow（MIT-CMU）、Pythonなどが入っています。
一覧とライセンスの全文は [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt) にあります。
