# モザイクツール（mosaic-tool）

画像を四角で囲んでモザイクをかけるアプリです。いらない画像をゴミ箱へ移しながら選別もできます。
WindowsとMacで動きます。ネット接続は使わず、画像やモザイクの位置を外部に送ることはありません。

## ダウンロード

[Releases](https://github.com/nineball292000-prog/mosaic-tool/releases/latest) からダウンロードできます。

| パソコン | ファイル |
| --- | --- |
| Windows（64ビット） | `MosaicTool.exe` |
| Mac（Apple Silicon） | `MosaicTool-Mac.zip`（展開すると `MosaicTool.app`） |

開発元の署名がないため、初回だけ警告が出ます。

- Windows: 「WindowsによってPCが保護されました」と出たら、「詳細情報」→「実行」
- Mac: 一度開いて警告を閉じ、「システム設定」→「プライバシーとセキュリティ」の「このまま開く」

## 使い方

1. 起動して「フォルダを選ぶ」を押します。フォルダ直下のPNG・JPGが左に並びます。
2. 右の画像の上をドラッグして囲むと、モザイクがかかります。何か所でもかけられます。
3. 「保存して次へ」で保存し、次の画像に進みます。
4. いらない画像は「ゴミ箱へ移動」で外します。

一覧の印は、「✓」が保存済み、「●」が保存していない変更ありです。

| 操作 | Windows | Mac |
| --- | --- | --- |
| 保存して次へ | Ctrl＋S | Command＋S |
| モザイクを戻す | Ctrl＋Z | Command＋Z |
| やり直す | Ctrl＋Shift＋Z | Command＋Shift＋Z |
| ゴミ箱へ移動 | Delete、右クリック | Command＋Delete、右クリック |
| 拡大・縮小 | Ctrl＋ホイール、Ctrl＋「+」「-」 | ピンチ、Command＋「+」「-」 |
| 全体を表示 / 100% | Ctrl＋0 / Ctrl＋1 | Command＋0 / Command＋1 |
| 表示位置を動かす | ホイール、右ボタンでドラッグ | 2本指スクロール、右ボタンでドラッグ |
| フォルダを選ぶ | Ctrl＋O | Command＋O |

### モザイクの粗さ

- 初期値は、画像の長い辺の1/100以上になる最小のブロックです（1600pxなら16px）。これより細かくはできません。
- スライダーで10倍まで粗くできます。変えた粗さは、次に囲む範囲から使われます。かけ終えた範囲は、上から重ねて囲むと粗くできます。

### 保存先と形式

- 初めは、画像フォルダの中の `mosaic` に同じファイル名で保存します。
- 「保存先」から別のフォルダを指定できます。`保存先/元のフォルダ名/` に保存し、次に起動したときも同じ保存先を使います。
- 形式は「元と同じ」「PNG」「JPG（品質90）」から選べます。
- 前からあるファイルを置き換えるときは、確認が出ます。

### ゴミ箱

- 右クリックは、右の画像と左の一覧の両方で使えます。一覧では、表示中の画像を変えずに移せます。
- 確認が出るのは、保存していないモザイクがあるときだけです。
- 「ゴミ箱から戻す」で、最後に移したものから順に戻せます。アプリを閉じた後は、OSのゴミ箱から戻してください。
- 保存済みのモザイク画像は残ります。

## 知っておくこと

- 元画像は上書きしません。元画像に触れるのは、ゴミ箱へ移すときだけです。
- 保存済みの画像を開き直すと、モザイクのない元画像から始まります。
- モザイクをかけずに保存すると、そのままの絵で保存先に入ります。
- 撮影情報（EXIF）やPNGに埋め込まれた生成プロンプトは、保存した画像に入りません。
- 透明な部分は、JPGでは白になります。
- 同じ名前の画像フォルダが2つあると、指定した保存先では同じ場所に保存されます。「✓」も共通になるので、フォルダ名を変えて使ってください。
- 保存先にiCloudやDropboxなどの同期フォルダを選ぶと、その同期サービスが画像をアップロードします。

## 自分でビルドする

Python 3.12を使います。`.app` はMac、`.exe` はWindowsでだけ作れます。

Mac:

```bash
git clone https://github.com/nineball292000-prog/mosaic-tool.git
cd mosaic-tool
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pyinstaller --noconfirm mosaic_tool.spec
```

Windows:

```bat
git clone https://github.com/nineball292000-prog/mosaic-tool.git
cd mosaic-tool
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pyinstaller --noconfirm mosaic_tool.spec
```

`dist` フォルダに `MosaicTool.app` または `MosaicTool.exe` ができます。
開発の決まりとコードの説明は [AGENTS.md](AGENTS.md) にあります（AI向け）。

## ライセンス

ライセンス：MIT（[LICENSE](LICENSE)）

MITの対象は、このリポジトリのコードと文書です。次のライブラリには、それぞれのライセンスが適用されます。

## 使用しているライブラリ

| ライブラリ | ライセンス | `.exe` / `.app` への同梱 |
| --- | --- | --- |
| Qt / PySide6 / Shiboken6 | LGPL v3 | あり |
| Pillow | MIT-CMU（旧表記はHPND） | あり |
| Python | PSF License | あり |
| OpenSSL | Apache License 2.0 | あり |
| PyInstaller | GPL v2以降（作ったアプリの配布を認める例外つき） | 起動部分のみ |

ライセンスの全文、Qt / PySide6のソースコードの入手先、差し替え方は [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt) にあります。
`.exe` や `.app` を再配布するときは、`LICENSE` と `THIRD_PARTY_LICENSES.txt` を必ず添えてください。Qt / PySide6を改変した場合は、改変したソースコードの提供も必要です。
