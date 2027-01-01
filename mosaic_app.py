"""モザイクツール: 画像を四角で囲んでモザイクをかけるアプリ（Windows / macOS）。

ネット接続は使わない。元画像は上書きせず、結果は別のフォルダに保存する。
元画像に触れるのは、利用者が選んでゴミ箱へ移すときだけ。
"""

import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QEvent, QFile, QPoint, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction, QColor, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGraphicsPixmapItem, QGraphicsRectItem,
    QGraphicsScene, QGraphicsView, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPushButton, QSlider, QSplitter, QStackedWidget, QToolBar, QToolButton,
    QVBoxLayout, QWidget,
)

APP_NAME = "モザイクツール"
OUT_DIR = "mosaic"
JPG_EXTS = {".jpg", ".jpeg"}
EXTS = {".png"} | JPG_EXTS
JPG_QUALITY = 90
MAX_SCALE = 10  # スライダーの右端は最小ブロックの10倍
THUMB_SIZE = QSize(56, 72)
THUMB_WORKERS = 4
FORMATS = [("元と同じ形式", "same"), ("PNG", "png"), ("JPG（品質90）", "jpg")]


# ---------- 画像処理（画面に依存しない） ----------

def min_block(size):
    """長い辺の1/100以上になる最小のブロック（px）。"""
    return max(1, -(-max(size) // 100))


def natural_key(name):
    return [(0, int(s), "") if s.isdecimal() else (1, 0, s.casefold())
            for s in re.split(r"(\d+)", name) if s]


def name_key(name):
    """同じファイル名とみなすためのキー（大文字小文字と、濁点の持ち方の違いを無視する）。"""
    return unicodedata.normalize("NFC", name).casefold()


def list_images(folder):
    folder = Path(folder)
    with os.scandir(folder) as entries:
        names = [e.name for e in entries
                 if Path(e.name).suffix.lower() in EXTS
                 and not e.name.startswith(".") and e.is_file()]
    return [folder / n for n in sorted(names, key=natural_key)]


def list_names(folder):
    """フォルダにあるファイル名のキーの集合。フォルダがなければ空。"""
    try:
        with os.scandir(folder) as entries:
            return {name_key(e.name) for e in entries if e.is_file()}
    except OSError:
        return set()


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


def output_names(paths):
    """画像ごとの {形式: 保存するファイル名}。拡張子が変わるときだけ付け替える。

    a.png と a.jpg が両方あるフォルダでは、変換した側を a_jpg.png のようにして衝突を避ける。
    """
    taken = {name_key(p.name) for p in paths}
    stems = Counter(name_key(p.stem) for p in paths)
    result = {}
    for p in paths:
        ext = p.suffix.lower()
        names = {"same": p.name}
        for fmt, exts in (("png", {".png"}), ("jpg", JPG_EXTS)):
            name = p.name if ext in exts else f"{p.stem}.{fmt}"
            if ext not in exts and stems[name_key(p.stem)] > 1:
                name = f"{p.stem}_{ext[1:]}.{fmt}"
                while name_key(name) in taken:
                    name = "_" + name
            names[fmt] = name
        result[p] = names
    return result


def output_folder(folder, dest):
    """保存するフォルダ。destは利用者が指定した保存先（なければNone）。

    指定したときは、別のフォルダの同名画像と混ざらないよう、元フォルダ名で分ける。
    """
    if dest is None:
        return folder / OUT_DIR
    out = dest / (folder.name or OUT_DIR)
    if same_folder(out, folder):  # 保存先に元フォルダの親を選んだ場合
        out = dest / f"{folder.name}_{OUT_DIR}"
    return out


def same_folder(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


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


def make_thumb(path, ratio):
    """一覧用の縮小画像。文字の位置がそろうよう、同じ大きさの枠の中央に置く。別スレッドで動く。"""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    canvas = QImage(THUMB_SIZE * ratio, QImage.Format.Format_ARGB32_Premultiplied)
    size = reader.size()
    if size.isValid():
        side = max(canvas.width(), canvas.height())
        reader.setScaledSize(size.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return None
    canvas.fill(Qt.GlobalColor.transparent)
    thumb = image.scaled(canvas.size(), Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(canvas)
    painter.drawImage((canvas.width() - thumb.width()) // 2,
                      (canvas.height() - thumb.height()) // 2, thumb)
    painter.end()
    canvas.setDevicePixelRatio(ratio)
    return canvas


def move_to_trash(path):
    """OSのゴミ箱へ移し、ゴミ箱の中での場所を返す（わからなければNone）。完全削除はしない。"""
    file = QFile(str(path))
    if not file.moveToTrash():
        raise OSError(file.errorString())
    moved = Path(file.fileName()) if file.fileName() else None
    return moved if moved and moved != path else None


# ---------- 画面 ----------

class Doc:
    """画像1枚分の編集内容。画像そのものは持たず、範囲だけを覚える。"""

    def __init__(self, path, names):
        self.path = path
        self.names = names  # {形式: 保存するファイル名}
        self.ops = []
        self.redo = []
        self.saved_ops = []
        self.written = set()  # この起動中に自分で保存したファイル

    @property
    def dirty(self):
        return self.ops != self.saved_ops


class ImageList(QListWidget):
    def mousePressEvent(self, event):
        # 右クリックでは表示中の画像を切り替えない
        if event.button() != Qt.MouseButton.RightButton:
            super().mousePressEvent(event)


class ImageView(QGraphicsView):
    menu_requested = Signal(QPoint)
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
        self.right_click = None  # 右ボタンを押した位置。動かさずに離せばメニュー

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
            if event.button() == Qt.MouseButton.RightButton:
                self.right_click = pos
                return
            self.pan = pos
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.LeftButton and not self.item.pixmap().isNull():
            self.start = self.mapToScene(pos)
            self.band.setRect(QRectF())
            self.band.show()

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.right_click is not None:
            if ((pos - self.right_click).manhattanLength()
                    < QApplication.startDragDistance()):
                return
            self.pan, self.right_click = self.right_click, None
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        if self.pan is not None:
            delta, self.pan = pos - self.pan, pos
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(h.value() - delta.x())
            v.setValue(v.value() - delta.y())
        elif self.start is not None:
            self.band.setRect(self._drag_rect(pos))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self.right_click is not None:
            self.right_click = None
            self.menu_requested.emit(event.globalPosition().toPoint())
            return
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
    thumb_ready = Signal(object, object)

    def __init__(self, settings=None):
        """settingsは保存先を覚えておくQSettings。Noneなら何も記憶しない（テスト用）。"""
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 800)
        self.settings = settings
        saved_dest = settings.value("destination", "") if settings else ""
        self.dest = Path(saved_dest) if saved_dest else None
        self.folder = None
        self.saved_names = set()  # 保存先にあるファイル名
        self.trashed = []  # ゴミ箱へ移した (Doc, ゴミ箱での場所)。後ろが最新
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
        self.dest_start = self.make_dest_button()
        box.addWidget(self.dest_start, alignment=Qt.AlignmentFlag.AlignCenter)

        self.list = ImageList()
        self.list.setIconSize(THUMB_SIZE)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.show_list_menu)
        self.list.setUniformItemSizes(True)
        self.list.currentRowChanged.connect(self.show_row)
        self.view = ImageView()
        self.view.selected.connect(self.add_region)
        self.view.menu_requested.connect(lambda pos: self.show_menu(self.doc, pos))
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
            act.setAutoRepeat(False)  # 押しっぱなしで次々に保存・移動しないようにする
            if keys:
                key = act.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
                act.setToolTip(f"{text}（{key}）")
            menu.addAction(act)
            bar.addAction(act)
            return act

        action(file_menu, "フォルダを選ぶ", ["Ctrl+O"], self.choose_folder)
        self.save_act = action(file_menu, "保存して次へ", ["Ctrl+S"], self.save)
        bar.addSeparator()
        self.undo_act = action(edit_menu, "戻す", ["Ctrl+Z"], self.undo)
        self.redo_act = action(edit_menu, "やり直す", ["Ctrl+Shift+Z"], self.redo)
        bar.addSeparator()
        edit_menu.addSeparator()
        self.trash_act = action(
            edit_menu, "ゴミ箱へ移動",
            ["Ctrl+Backspace"] if sys.platform == "darwin" else ["Delete"],
            lambda: self.trash(self.doc))
        self.restore_act = action(edit_menu, "ゴミ箱から戻す", [], self.restore)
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

        self.addToolBarBreak()
        bar = QToolBar("設定")
        bar.setMovable(False)
        self.addToolBar(bar)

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

        bar.addSeparator()
        self.dest_bar = self.make_dest_button()
        bar.addWidget(self.dest_bar)

        # 一覧の縮小画像は、操作を止めないよう別スレッドで作る
        self.progress = QLabel()
        self.statusBar().addPermanentWidget(self.progress)
        self.pool = ThreadPoolExecutor(THUMB_WORKERS, thread_name_prefix="thumb")
        self.thumb_todo = {}  # まだ始めていないDoc（順番を保つためdict）
        self.thumb_running = {}  # 作成中のDoc: Future
        self.thumb_total = 0
        self.thumb_ready.connect(self.thumb_finished)
        self.show_dest()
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
        names = output_names(paths)
        self.docs = [Doc(p, names[p]) for p in paths]
        self.list.blockSignals(True)
        self.list.clear()
        for _ in self.docs:
            self.list.addItem(self.blank_item())
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self.show_dest()
        self.setWindowTitle(f"{self.folder.name} - {APP_NAME}")
        self.stack.setCurrentIndex(1)
        self.list.setCurrentRow(0)
        self.list.setFocus()
        self.thumb_todo = dict.fromkeys(self.docs)
        self.thumb_total = len(self.docs)
        self.start_thumbs()
        return True

    def blank_item(self):
        blank = QPixmap(THUMB_SIZE)
        blank.fill(Qt.GlobalColor.transparent)
        return QListWidgetItem(QIcon(blank), "")

    # ----- 一覧の縮小画像 -----

    def start_thumbs(self):
        while self.thumb_todo and len(self.thumb_running) < THUMB_WORKERS:
            doc = self.next_thumb()
            del self.thumb_todo[doc]
            self.thumb_running[doc] = self.pool.submit(
                self.thumb_work, doc, self.devicePixelRatioF())
        known = {d for d in self.thumb_running if d in self.docs}
        left = len(self.thumb_todo) + len(known)
        self.progress.setText(
            f"縮小画像 {self.thumb_total - left} / {self.thumb_total} " if left else "")

    def next_thumb(self):
        """一覧で見えている画像を優先する。"""
        top = self.list.indexAt(QPoint(4, 4)).row()
        bottom = self.list.indexAt(QPoint(4, self.list.viewport().height() - 4)).row()
        if top >= 0:
            for doc in self.docs[top:bottom + 1 if bottom >= 0 else None]:
                if doc in self.thumb_todo:
                    return doc
        return next(iter(self.thumb_todo))

    def thumb_work(self, doc, ratio):
        try:
            image = make_thumb(doc.path, ratio)
        except Exception:  # 縮小画像がなくても操作はできる
            image = None
        self.thumb_ready.emit(doc, image)

    def thumb_finished(self, doc, image):
        self.thumb_running.pop(doc, None)
        if image is not None and doc in self.docs:  # 別のフォルダに切り替えた後の分は捨てる
            self.list.item(self.docs.index(doc)).setIcon(QIcon(QPixmap.fromImage(image)))
        self.start_thumbs()

    # ----- 保存先 -----

    def make_dest_button(self):
        button = QToolButton()
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        menu.addAction("フォルダを指定…", self.choose_dest)
        menu.addAction(f"画像フォルダの中の「{OUT_DIR}」に戻す", lambda: self.set_dest(None))
        button.setMenu(menu)
        return button

    def choose_dest(self):
        picked = QFileDialog.getExistingDirectory(
            self, "保存先のフォルダを選ぶ", str(self.dest or self.folder or Path.home()))
        if not picked:
            return
        if self.folder and same_folder(picked, self.folder):
            QMessageBox.warning(
                self, APP_NAME, "画像のフォルダそのものは保存先にできません。別のフォルダを選んでください。")
            return
        self.set_dest(Path(picked))

    def set_dest(self, dest):
        self.dest = dest
        if self.settings:
            self.settings.setValue("destination", str(dest) if dest else "")
        self.show_dest()

    def show_dest(self):
        """保存先の表示と、一覧の「保存済み」の印を合わせる。"""
        name = (self.dest.name or str(self.dest)) if self.dest else OUT_DIR
        if self.folder:
            tip = str(self.out_folder())
        else:
            tip = str(self.dest) if self.dest else f"画像フォルダの中の「{OUT_DIR}」"
        name = name if len(name) <= 24 else name[:23] + "…"
        self.dest_start.setText(f"保存先: {name}　")
        self.dest_bar.setText(f"保存先: {name} ▾")  # ツールバーでは矢印が出ないため
        for button in (self.dest_start, self.dest_bar):
            button.setToolTip(tip)
        if self.folder:
            self.saved_names = list_names(self.out_folder())
            for row in range(len(self.docs)):
                self.mark(row)

    def out_folder(self):
        return output_folder(self.folder, self.dest)

    def out_path(self, doc, fmt):
        return self.out_folder() / doc.names[fmt]

    def mark(self, row):
        """保存済みは「✓」、保存していない変更があれば「●」を付ける。"""
        doc = self.docs[row]
        saved = any(name_key(n) in self.saved_names for n in doc.names.values())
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
        self.trash_act.setEnabled(self.doc is not None)
        self.restore_act.setEnabled(bool(self.trashed))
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

    # ----- ゴミ箱 -----

    def image_menu(self, doc):
        menu = QMenu(self)
        menu.addAction("ゴミ箱へ移動", lambda: self.trash(doc))
        return menu

    def show_menu(self, doc, pos):
        if doc is not None:
            menu = self.image_menu(doc)
            menu.exec(pos)
            menu.deleteLater()

    def show_list_menu(self, pos):
        row = self.list.indexAt(pos).row()
        if row >= 0:
            self.show_menu(self.docs[row], self.list.viewport().mapToGlobal(pos))

    def trash(self, doc):
        """元画像をゴミ箱へ移す。保存済みの画像には触らない。"""
        if doc not in self.docs:
            return
        if doc.dirty and not self.ask(
                f"{doc.path.name} には保存していない変更があります。\n"
                "保存せずに、元画像をゴミ箱へ移動しますか？", "ゴミ箱へ移動"):
            return
        if doc in self.thumb_running:  # Windowsでは読み込み中のファイルを移せない
            self.thumb_running[doc].result()
        try:
            place = move_to_trash(doc.path)
        except OSError as e:
            self.error(f"{doc.path.name} をゴミ箱へ移動できませんでした。画像は元の場所にあります。", e)
            return
        if place:
            self.trashed.append((doc, place))
        row = self.docs.index(doc)
        self.list.blockSignals(True)
        del self.docs[row]
        self.list.takeItem(row)
        if doc in self.thumb_todo:
            del self.thumb_todo[doc]
        self.thumb_total -= 1
        if doc is self.doc:
            self.doc = self.base = None
            if self.docs:
                self.list.setCurrentRow(min(row, len(self.docs) - 1))
        self.list.blockSignals(False)
        if self.doc is None:
            if self.docs:
                self.show_row(self.list.currentRow())
            else:
                self.view.set_pixmap(QPixmap(), True)
        self.refresh()
        saved = any(name_key(n) in self.saved_names for n in doc.names.values())
        self.statusBar().showMessage(
            f"{doc.path.name} をゴミ箱へ移動しました"
            + ("（保存済みの画像は残っています）" if saved else ""))

    def restore(self):
        """最後にゴミ箱へ移した画像を元の場所に戻す。"""
        if not self.trashed:
            return
        doc, place = self.trashed[-1]
        try:
            if doc.path.exists():
                raise OSError("同じ名前のファイルが元の場所にあります")
            os.rename(place, doc.path)
        except OSError as e:
            # ゴミ箱を空にした場合など。次の画像を戻せるよう、この1枚は候補から外す
            self.trashed.pop()
            self.refresh()
            self.error(f"{doc.path.name} を戻せませんでした。OSのゴミ箱を確認してください。", e)
            return
        self.trashed.pop()
        if doc.path.parent == self.folder:
            key = natural_key(doc.path.name)
            row = sum(natural_key(d.path.name) < key for d in self.docs)
            self.list.blockSignals(True)
            self.docs.insert(row, doc)
            self.list.insertItem(row, self.blank_item())
            self.list.setCurrentRow(row)
            self.list.blockSignals(False)
            self.mark(row)
            self.show_row(row)
            self.thumb_todo[doc] = None
            self.thumb_total += 1
            self.start_thumbs()
        self.refresh()
        self.statusBar().showMessage(f"{doc.path.name} を元の場所に戻しました")

    # ----- 保存 -----

    def save(self):
        if self.base is None:
            return
        doc = self.doc
        dest = self.out_path(doc, self.format.currentData())
        try:
            if self.dest and not self.dest.is_dir():
                raise OSError(f"保存先のフォルダが見つかりません: {self.dest}")
            # 保存先が元フォルダを指すリンクだと、元画像を置き換えてしまう
            if same_folder(dest.parent, self.folder):
                raise OSError(f"「{dest.parent.name}」が元のフォルダを指しています")
            if dest.exists() and dest not in doc.written and not self.ask(
                    f"保存先の「{dest.parent.name}」に、前からある {dest.name} があります。\n"
                    "いま表示している内容で置き換えますか？", "置き換える"):
                return
            save_image(render(self.base, doc.ops), dest)
        except Exception as e:
            self.error("保存できませんでした", e)
            return
        doc.written.add(dest)
        self.saved_names.add(name_key(dest.name))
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
        if not self.confirm_discard():
            event.ignore()
            return
        self.thumb_todo.clear()
        self.pool.shutdown(wait=True, cancel_futures=True)
        event.accept()


def self_test(window, folder):
    """ビルドした実行ファイルの確認用。1枚目の保存と、ゴミ箱への往復を試す。"""
    def fail(title, exc):
        raise RuntimeError(f"{title}: {exc}")

    window.error = fail
    if not window.open_folder(folder):
        return 1
    doc = window.doc
    dest = window.out_path(doc, "same")
    window.view.selected.emit(0, 0, window.base.width // 2, window.base.height // 2)
    window.save()
    window.trash(doc)
    gone = not doc.path.exists()
    window.restore()
    ok = dest.is_file() and gone and doc.path.is_file()
    window.close()
    return 0 if ok else 1


def main():
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        return self_test(MainWindow(), sys.argv[2])
    window = MainWindow(QSettings(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, "mosaic-tool", "MosaicTool"))
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
