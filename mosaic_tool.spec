# PyInstallerの設定。macOSでは MosaicTool.app、Windowsでは MosaicTool.exe（1ファイル）を作る。
import sys

mac = sys.platform == "darwin"

a = Analysis(
    ["mosaic_app.py"],
    # ネット接続は使わないので、Qtの通信部品とPythonの通信部品を入れない
    excludes=["PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "tkinter",
              "_ssl", "_socket", "multiprocessing", "numpy"],
)
# 使わないタッチ入力プラグインが通信部品（QtNetwork）を連れてくるので、一緒に外す
unused = ("qtnetwork", "qt6network", "tuiotouch")
a.binaries = [b for b in a.binaries if not any(u in b[0].lower() for u in unused)]
a.datas = [d for d in a.datas if not any(u in d[0].lower() for u in unused)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts,
    *([] if mac else [a.binaries, a.datas]),
    name="MosaicTool",
    exclude_binaries=mac,
    console=False,
    upx=False,
)
if mac:
    app = BUNDLE(
        COLLECT(exe, a.binaries, a.datas, name="MosaicTool", upx=False),
        name="MosaicTool.app",
        bundle_identifier="local.mosaic-tool",
        version="1.1.0",
        info_plist={
            "CFBundleDisplayName": "モザイクツール",
            "CFBundleDevelopmentRegion": "ja",
            "NSHighResolutionCapable": True,
        },
    )
