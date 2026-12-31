"""モザイクツール: 画像を四角で囲んでモザイクをかけるアプリ（Windows / macOS）。

ネット接続は使わない。元画像は読むだけで、結果は選んだフォルダの中の「mosaic」に保存する。
"""

import os
import re
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction, QColor, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGraphicsPixmapItem, QGraphicsRectItem,
    QGraphicsScene, QGraphicsView, QLabel, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QSlider, QSplitter, QStackedWidget, QToolBar, QVBoxLayout,
    QWidget,
)

APP_NAME = "モザイクツール"
OUT_DIR = "mosaic"
JPG_EXTS = {".jpg", ".jpeg"}
EXTS = {".png"} | JPG_EXTS
JPG_QUALITY = 90
MAX_SCALE = 10  # スライダーの右端は最小ブロックの10倍
FORMATS = [("元と同じ形式", "same"), ("PNG", "png"), ("JPG（品質90）", "jpg")]


# ---------- 画像処理（画面に依存しない） ----------

def min_block(size):
    """長い辺の1/100以上になる最小のブロック（px）。"""
    return max(1, -(-max(size) // 100))


def natural_key(name):
    return [(0, int(s), "") if s.isdecimal() else (1, 0, s.casefold())
            for s in re.split(r"(\d+)", name) if s]


def list_images(folder):
    return sorted(
        (p for p in Path(folder).iterdir()
         if p.suffix.lower() in EXTS and not p.name.startswith(".") and p.is_file()),
        key=lambda p: natural_key(p.name))


def load_image(path):
    """画像を向きを直したL / RGB / RGBAで読む。色プロファイルだけを引き継ぐ。"""
    with Image.open(path) as src:
        src.load()
        icc = src.info.get("icc_profile")
        img = ImageOps.exif_transpose(src)
    if img.mode.startswith("I"):  # 16ビットのグレースケール
        img = img.convert("I").point(lambda v: v * (1 / 256)).convert("L")
        icc = None
    elif img.has_transparency_data:
        img = img.convert("RGBA")
    elif img.mode not in ("L", "RGB"):
        if img.mode == "CMYK":
            icc = None
        img = img.convert("L" if img.mode == "1" else "RGB")
    # EXIF（加工前の縮小画像を含むことがある）や生成プロンプトは引き継がない
    img.info = {"icc_profile": icc} if icc else {}
    return img


def fit_span(start, length, block, limit):
    """範囲がブロック1個より狭いときは、画像の中で広げる。"""
    if length < block:
        start -= (block - length) // 2
        length = block
    length = min(length, limit)
    return max(0, min(start, limit - length)), length


def apply_mosaic(img, op):
    """op = (x, y, 幅, 高さ, ブロック)。端数は各ブロックに配り、指定より細かい所を作らない。"""
    x, y, w, h, block = op
    block = max(block, min_block(img.size))
    x, w = fit_span(x, w, block, img.width)
    y, h = fit_span(y, h, block, img.height)
    box = (x, y, x + w, y + h)
    cells = (max(1, w // block), max(1, h // block))
    small = img.crop(box).resize(cells, Image.Resampling.BOX)
    img.paste(small.resize((w, h), Image.Resampling.NEAREST), box)


def render(base, ops):
    img = base.copy()
    for op in ops:
        apply_mosaic(img, op)
    return img


def output_name(path, fmt, siblings):
    """保存するファイル名。拡張子が変わるときだけ付け替える。

    a.png と a.jpg が両方あるフォルダでは、変換した側を a_jpg.png のようにして衝突を避ける。
    """
    ext = path.suffix.lower()
    if fmt == "same" or (fmt == "png" and ext == ".png") or (fmt == "jpg" and ext in JPG_EXTS):
        return path.name
    name = f"{path.stem}.{fmt}"
    taken = {p.name.casefold() for p in siblings}
    others = {p.stem.casefold() for p in siblings if p != path}
    if path.stem.casefold() in others:
        name = f"{path.stem}_{ext[1:]}.{fmt}"
        while name.casefold() in taken:
            name = "_" + name
    return name


def save_image(img, dest):
    """一時ファイルに書いてから置き換える。途中で失敗しても壊れたファイルを残さない。"""
    dest = Path(dest)
    dest.parent.mkdir(exist_ok=True)
    options = {}
    if "icc_profile" in img.info:
        options["icc_profile"] = img.info["icc_profile"]
    if dest.suffix.lower() in JPG_EXTS:
        if img.mode == "RGBA":  # JPGは透明を持てないので白地にする
            flat = Image.new("RGB", img.size, "white")
            flat.paste(img, mask=img.getchannel("A"))
            img = flat
        options.update(format="JPEG", quality=JPG_QUALITY)
    else:
        options.update(format="PNG")
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            img.save(f, **options)
        if os.name != "nt":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def to_pixmap(img):
    rgba = img.convert("RGBA")
    data = rgba.tobytes()
    return QPixmap.fromImage(
        QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888))


# ---------- 画面 ----------

class Doc:
    """画像1枚分の編集内容。画像そのものは持たず、範囲だけを覚える。"""

    def __init__(self, path):
        self.path = path
        self.ops = []
        self.redo = []
        self.saved_ops = []
        self.written = set()  # この起動中に自分で保存したファイル

    @property
    def dirty(self):
        return self.ops != self.saved_ops


class ImageView(QGraphicsView):
    selected = Signal(int, int, int, int)
    zoomed = Signal(float)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.scene().addItem(self.item)
        self.band = QGraphicsRectItem()
        pen = QPen(QColor("#ff3b30"), 2)
        pen.setCosmetic(True)
        self.band.setPen(pen)
        self.band.setBrush(QColor(255, 59, 48, 40))
        self.band.hide()
        self.scene().addItem(self.band)
        self.setBackgroundBrush(QColor("#3a3a3c"))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.fitted = True
        self.start = None
        self.pan = None

    def set_pixmap(self, pixmap, reset):
        self.item.setPixmap(pixmap)
        if reset:
            self.cancel_drag()
            self.setSceneRect(QRectF(pixmap.rect()))
            self.fit()

    def zoom(self):
        return self.transform().m11()

    def _zoom_changed(self):
        smooth = self.zoom() * self.devicePixelRatioF() < 2
        self.item.setTransformationMode(
            Qt.TransformationMode.SmoothTransformation if smooth
            else Qt.TransformationMode.FastTransformation)
        self.zoomed.emit(self.zoom())

    def fit(self):
        self.fitted = True
        if not self.item.pixmap().isNull():
            self.fitInView(self.item, Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom_changed()

    def zoom_by(self, factor):
        if self.item.pixmap().isNull():
            return
        target = min(20.0, max(0.02, self.zoom() * factor))
        self.fitted = False
        self.scale(target / self.zoom(), target / self.zoom())
        self._zoom_changed()

    def actual_size(self):
        self.zoom_by(1 / self.zoom())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.0015 ** event.angleDelta().y())
            event.accept()
        else:
            super().wheelEvent(event)

    def viewportEvent(self, event):
        if (event.type() == QEvent.Type.NativeGesture
                and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture):
            self.zoom_by(1 + event.value())
            return True
        return super().viewportEvent(event)

    def _drag_rect(self, pos):
        rect = QRectF(self.start, self.mapToScene(pos)).normalized()
        return rect.intersected(QRectF(self.item.pixmap().rect()))

    def cancel_drag(self):
        self.start = None
        self.band.hide()

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self.cancel_drag()
            self.pan = pos
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.LeftButton and not self.item.pixmap().isNull():
            self.start = self.mapToScene(pos)
            self.band.setRect(QRectF())
            self.band.show()

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.pan is not None:
            delta, self.pan = pos - self.pan, pos
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(h.value() - delta.x())
            v.setValue(v.value() - delta.y())
        elif self.start is not None:
            self.band.setRect(self._drag_rect(pos))

    def mouseReleaseEvent(self, event):
        if self.pan is not None:
            if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
                self.pan = None
                self.viewport().unsetCursor()
            return
        if event.button() != Qt.MouseButton.LeftButton or self.start is None:
            return
        rect = self._drag_rect(event.position().toPoint())
        self.cancel_drag()
        # クリックや手ぶれ（画面上で4px未満）は無視する
        if min(rect.width(), rect.height()) * self.zoom() >= 4:
            box = rect.toAlignedRect().intersected(self.item.pixmap().rect())
            self.selected.emit(box.x(), box.y(), box.width(), box.height())

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_drag()
        else:
            super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 800)
        self.folder = None
        self.docs = []
        self.doc = None
        self.base = None

        start = QWidget()
        box = QVBoxLayout(start)
        box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.setSpacing(16)
        lead = QLabel("モザイクをかけたい画像（PNG・JPG）のフォルダを選んでください")
        lead.setAlignment(Qt.AlignmentFlag.AlignCenter)
        choose = QPushButton("フォルダを選ぶ")
        choose.setMinimumSize(220, 56)
        choose.setDefault(True)
        choose.clicked.connect(self.choose_folder)
        box.addWidget(lead)
        box.addWidget(choose, alignment=Qt.AlignmentFlag.AlignCenter)

        self.list = QListWidget()
        self.list.setIconSize(QSize(56, 72))
        self.list.setUniformItemSizes(True)
        self.list.currentRowChanged.connect(self.show_row)
        self.view = ImageView()
        self.view.selected.connect(self.add_region)
        split = QSplitter()
        split.addWidget(self.list)
        split.addWidget(self.view)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 920])

        self.stack = QStackedWidget()
        self.stack.addWidget(start)
        self.stack.addWidget(split)
        self.setCentralWidget(self.stack)

        bar = QToolBar("操作")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(bar)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        file_menu = self.menuBar().addMenu("ファイル")
        edit_menu = self.menuBar().addMenu("編集")
        view_menu = self.menuBar().addMenu("表示")

        def action(menu, text, keys, slot):
            act = QAction(text, self)
            act.setShortcuts([QKeySequence(k) for k in keys])
            act.triggered.connect(lambda: slot())
            act.setToolTip(f"{text}（{act.shortcut().toString(QKeySequence.SequenceFormat.NativeText)}）")
            menu.addAction(act)
            bar.addAction(act)
            return act

        action(file_menu, "フォルダを選ぶ", ["Ctrl+O"], self.choose_folder)
        self.save_act = action(file_menu, "保存して次へ", ["Ctrl+S"], self.save)
        bar.addSeparator()
        self.undo_act = action(edit_menu, "戻す", ["Ctrl+Z"], self.undo)
        self.redo_act = action(edit_menu, "やり直す", ["Ctrl+Shift+Z"], self.redo)
        bar.addSeparator()
        self.view_acts = [
            action(view_menu, "縮小", ["Ctrl+-"], lambda: self.view.zoom_by(1 / 1.25)),
            action(view_menu, "拡大", ["Ctrl++", "Ctrl+="], lambda: self.view.zoom_by(1.25)),
            action(view_menu, "全体", ["Ctrl+0"], self.view.fit),
            action(view_menu, "100%", ["Ctrl+1"], self.view.actual_size),
        ]
        self.zoom_label = QLabel()
        self.zoom_label.setMinimumWidth(52)
        self.view.zoomed.connect(lambda z: self.zoom_label.setText(f" {z * 100:.0f}% "))
        bar.addWidget(self.zoom_label)
        bar.addSeparator()

        # 画像ごとに最小値が違うので、スライダーは「最小の何倍か」を0.1刻みで持つ
        bar.addWidget(QLabel(" 粗さ "))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(10, MAX_SCALE * 10)
        self.slider.setPageStep(10)
        self.slider.setFixedWidth(150)
        self.slider.setToolTip("これから囲む範囲のブロックの大きさ。左端が最小（長い辺の1/100）")
        self.slider.valueChanged.connect(self.update_block_label)
        bar.addWidget(self.slider)
        self.block_label = QLabel()
        self.block_label.setMinimumWidth(56)
        bar.addWidget(self.block_label)
        bar.addSeparator()
        bar.addWidget(QLabel(" 保存形式 "))
        self.format = QComboBox()
        for text, value in FORMATS:
            self.format.addItem(text, value)
        bar.addWidget(self.format)

        # 一覧の縮小画像は、操作を止めないよう1枚ずつ作る
        self.thumb_queue = []
        self.thumb_timer = QTimer(self)
        self.thumb_timer.setInterval(0)
        self.thumb_timer.timeout.connect(self.make_thumb)
        self.refresh()

    # ----- フォルダ -----

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "画像のフォルダを選ぶ", str(self.folder or Path.home()))
        if folder and self.confirm_discard():
            self.open_folder(folder)

    def open_folder(self, folder):
        try:
            paths = list_images(folder)
        except OSError as e:
            self.error("フォルダを開けません", e)
            return False
        if not paths:
            QMessageBox.information(self, APP_NAME, "このフォルダにはPNG・JPGがありません。")
            return False
        self.folder = Path(folder)
        self.doc = self.base = None
        self.docs = [Doc(p) for p in paths]
        self.list.blockSignals(True)
        self.list.clear()
        blank = QPixmap(self.list.iconSize())
        blank.fill(Qt.GlobalColor.transparent)
        for _ in self.docs:
            self.list.addItem(QListWidgetItem(QIcon(blank), ""))
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        for row in range(len(self.docs)):
            self.mark(row)
        self.thumb_queue = list(range(len(self.docs)))
        self.thumb_timer.start()
        self.setWindowTitle(f"{self.folder.name} - {APP_NAME}")
        self.stack.setCurrentIndex(1)
        self.list.setCurrentRow(0)
        self.list.setFocus()
        return True

    def make_thumb(self):
        if not self.thumb_queue:
            self.thumb_timer.stop()
            return
        row = self.thumb_queue.pop(0)
        reader = QImageReader(str(self.docs[row].path))
        reader.setAutoTransform(True)
        ratio = self.devicePixelRatioF()
        size = reader.size()
        if size.isValid():
            side = round(72 * ratio)
            reader.setScaledSize(size.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            return
        # 文字の位置がそろうよう、同じ大きさの枠の中央に置く
        icon = self.list.iconSize()
        canvas = QPixmap(icon * ratio)
        canvas.fill(Qt.GlobalColor.transparent)
        thumb = image.scaled(canvas.size(), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(canvas)
        painter.drawImage((canvas.width() - thumb.width()) // 2,
                          (canvas.height() - thumb.height()) // 2, thumb)
        painter.end()
        canvas.setDevicePixelRatio(ratio)
        self.list.item(row).setIcon(QIcon(canvas))

    def out_path(self, doc, fmt):
        name = output_name(doc.path, fmt, [d.path for d in self.docs])
        return self.folder / OUT_DIR / name

    def mark(self, row):
        """保存済みは「✓」、保存していない変更があれば「●」を付ける。"""
        doc = self.docs[row]
        saved = any(self.out_path(doc, f).is_file() for _, f in FORMATS)
        item = self.list.item(row)
        item.setText(f"{'✓' if saved else '　'}{' ●' if doc.dirty else ''} {doc.path.name}")
        item.setToolTip("、".join(
            t for t, on in (("保存済み", saved), ("保存していない変更あり", doc.dirty)) if on))
        item.setData(Qt.ItemDataRole.ForegroundRole, QColor("#2e9e4f") if saved else None)

    # ----- 編集 -----

    def show_row(self, row):
        if not 0 <= row < len(self.docs):
            return
        self.doc = self.docs[row]
        try:
            self.base = load_image(self.doc.path)
        except Exception as e:  # 壊れた画像でも一覧の操作は続けられるようにする
            self.base = None
            self.view.set_pixmap(QPixmap(), True)
            self.refresh()
            self.error(f"{self.doc.path.name} を開けません", e)
            return
        self.redraw(reset=True)

    def redraw(self, reset=False):
        self.view.set_pixmap(to_pixmap(render(self.base, self.doc.ops)), reset)
        self.mark(self.docs.index(self.doc))
        self.refresh()

    def block(self):
        smallest = min_block(self.base.size)
        return max(smallest, round(smallest * self.slider.value() / 10))

    def update_block_label(self):
        self.block_label.setText(f" {self.block()} px " if self.base else "")

    def refresh(self):
        ready = self.base is not None
        self.save_act.setEnabled(ready)
        self.undo_act.setEnabled(ready and bool(self.doc.ops))
        self.redo_act.setEnabled(ready and bool(self.doc.redo))
        for act in self.view_acts:
            act.setEnabled(ready)
        self.slider.setEnabled(ready)
        self.update_block_label()
        if ready:
            self.statusBar().showMessage(
                f"{self.docs.index(self.doc) + 1} / {len(self.docs)} 枚　"
                f"{self.base.width}×{self.base.height}　モザイク {len(self.doc.ops)} か所")

    def add_region(self, x, y, w, h):
        self.doc.ops.append((x, y, w, h, self.block()))
        self.doc.redo.clear()
        self.redraw()

    def undo(self):
        if self.doc.ops:
            self.doc.redo.append(self.doc.ops.pop())
            self.redraw()

    def redo(self):
        if self.doc.redo:
            self.doc.ops.append(self.doc.redo.pop())
            self.redraw()

    # ----- 保存 -----

    def save(self):
        if self.base is None:
            return
        doc = self.doc
        dest = self.out_path(doc, self.format.currentData())
        try:
            # mosaicが元フォルダを指すリンクだと、元画像を置き換えてしまう
            if dest.parent.exists() and dest.parent.samefile(self.folder):
                raise OSError(f"「{OUT_DIR}」が元のフォルダを指しています")
            if dest.exists() and dest not in doc.written and not self.ask(
                    f"「{OUT_DIR}」に、前に保存した {dest.name} があります。\n"
                    "いま表示している内容で置き換えますか？", "置き換える"):
                return
            save_image(render(self.base, doc.ops), dest)
        except Exception as e:
            self.error("保存できませんでした", e)
            return
        doc.written.add(dest)
        doc.saved_ops = list(doc.ops)
        row = self.docs.index(doc)
        self.mark(row)
        if row + 1 < len(self.docs):
            self.list.setCurrentRow(row + 1)
            self.statusBar().showMessage(f"{dest.name} を保存しました")
        else:
            self.statusBar().showMessage(f"{dest.name} を保存しました（最後の画像です）")

    # ----- 確認 -----

    def ask(self, text, yes):
        box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, text, parent=self)
        ok = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def confirm_discard(self):
        count = sum(d.dirty for d in self.docs)
        return not count or self.ask(
            f"保存していない変更が {count} 枚あります。破棄しますか？", "破棄する")

    def error(self, title, exc):
        QMessageBox.warning(self, APP_NAME, f"{title}\n\n{exc}")

    def closeEvent(self, event):
        event.accept() if self.confirm_discard() else event.ignore()


def self_test(window, folder):
    """ビルドした実行ファイルの確認用。フォルダの1枚目にモザイクをかけて保存する。"""
    if not window.open_folder(folder):
        return 1
    dest = window.out_path(window.doc, "same")
    window.view.selected.emit(0, 0, window.base.width // 2, window.base.height // 2)
    window.save()
    return 0 if dest.is_file() else 1


def main():
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    window = MainWindow()
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        return self_test(window, sys.argv[2])
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
