"""python -m unittest discover tests で実行。画像はその場で作るので、手元の画像は使わない。"""

import hashlib
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import mosaic_app as m

app = QApplication.instance() or QApplication([])


def noise(size, mode="RGB"):
    return Image.frombytes(mode, size, random.randbytes(size[0] * size[1] * len(mode)))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def runs(values):
    out, n = [], 1
    for a, b in zip(values, values[1:]):
        if a == b:
            n += 1
        else:
            out.append(n)
            n = 1
    return out + [n]


class ImageTests(unittest.TestCase):
    def test_min_block(self):
        self.assertEqual([m.min_block(s) for s in ((1000, 1600), (1601, 10), (50, 50))], [16, 17, 1])

    def test_blocks_never_finer_than_minimum(self):
        base = noise((400, 1600))
        for op in [(3, 5, 61, 97, 16), (390, 1590, 10, 10, 16), (0, 0, 1, 1, 1), (7, 9, 200, 333, 23)]:
            img = m.render(base, [op])
            size = max(16, op[4])
            x, w = m.fit_span(op[0], op[2], size, 400)
            y, h = m.fit_span(op[1], op[3], size, 1600)
            row = [img.getpixel((i, y)) for i in range(x, x + w)]
            col = [img.getpixel((x, j)) for j in range(y, y + h)]
            self.assertGreaterEqual(min(runs(row) + runs(col)), size)
            # 範囲の外は変わらない
            img.paste(base.crop((x, y, x + w, y + h)), (x, y))
            self.assertEqual(img.tobytes(), base.tobytes())

    def test_output_names(self):
        a, b, c = Path("a.png"), Path("a.jpg"), Path("b.JPEG")
        s = [a, b, c]
        self.assertEqual(m.output_name(c, "same", s), "b.JPEG")
        self.assertEqual(m.output_name(c, "jpg", s), "b.JPEG")
        self.assertEqual(m.output_name(c, "png", s), "b.png")
        self.assertEqual(m.output_name(b, "png", s), "a_jpg.png")

    def test_metadata_and_modes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            exif = Image.Exif()
            exif[0x0112] = 6
            exif[0x010E] = "SECRET"
            noise((60, 40)).save(d / "a.jpg", exif=exif, comment=b"SECRET")
            img = m.load_image(d / "a.jpg")
            self.assertEqual(img.size, (40, 60))
            m.save_image(img, d / "out" / "a.jpg")
            self.assertNotIn(b"SECRET", (d / "out" / "a.jpg").read_bytes())
            Image.new("I;16", (20, 20), 32768).save(d / "g.png")
            self.assertEqual(m.load_image(d / "g.png").getpixel((0, 0)), 128)
            for mode in ("1", "L", "P", "LA", "RGBA"):
                Image.new(mode, (20, 20)).save(d / "m.png")
                loaded = m.load_image(d / "m.png")
                for name in ("m.png", "m.jpg"):
                    m.save_image(m.render(loaded, [(1, 1, 9, 9, 3)]), d / "out" / name)
            Image.new("CMYK", (20, 20)).save(d / "c.jpg")
            self.assertEqual(m.load_image(d / "c.jpg").mode, "RGB")


class WindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for i in (10, 2, 1):
            noise((300, 500)).save(self.dir / f"p{i}.png")
        noise((500, 300)).save(self.dir / "q.jpg")
        self.before = {p: digest(p) for p in self.dir.iterdir()}
        self.w = m.MainWindow()
        self.w.show()
        self.assertTrue(self.w.open_folder(self.dir))
        app.processEvents()

    def tearDown(self):
        self.assertEqual({p: digest(p) for p in self.before}, self.before)
        for d in self.w.docs:
            d.saved_ops = list(d.ops)
        self.w.close()

    def drag(self, a, b):
        v = self.w.view
        p, q = (v.mapFromScene(*t) for t in (a, b))
        left = Qt.MouseButton.LeftButton
        QTest.mousePress(v.viewport(), left, pos=p)
        QTest.mouseMove(v.viewport(), (p + q) / 2)
        QTest.mouseRelease(v.viewport(), left, pos=q)

    def test_flow(self):
        w, ctrl = self.w, Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        self.assertEqual([d.path.name for d in w.docs], ["p1.png", "p2.png", "p10.png", "q.jpg"])
        self.drag((50, 50), (150, 150))
        w.view.zoom_by(3)
        self.drag((130, 230), (170, 270))
        ops = list(w.doc.ops)
        self.assertEqual(len(ops), 2)
        for got, want in zip(ops[1][:4], (130, 230, 40, 40)):
            self.assertAlmostEqual(got, want, delta=2)
        QTest.keyClick(w, Qt.Key.Key_Z, ctrl)
        self.assertEqual(w.doc.ops, ops[:1])
        QTest.keyClick(w, Qt.Key.Key_Z, ctrl | shift)
        self.assertEqual(w.doc.ops, ops)
        self.assertIn("●", w.list.item(0).text())
        QTest.mouseClick(w.view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(200, 200))
        self.assertEqual(w.doc.ops, ops)

        first = w.doc
        QTest.keyClick(w, Qt.Key.Key_S, ctrl)
        self.assertEqual(w.list.currentRow(), 1)
        self.assertTrue(w.list.item(0).text().startswith("✓"))
        self.assertNotIn("●", w.list.item(0).text())
        with Image.open(self.dir / "mosaic" / "p1.png") as out:
            self.assertEqual(out.tobytes(), m.render(m.load_image(first.path), ops).tobytes())

        w.list.setCurrentRow(3)
        w.format.setCurrentIndex(1)
        w.save()
        self.assertEqual(w.list.currentRow(), 3)
        self.assertEqual({p.name for p in (self.dir / "mosaic").iterdir()}, {"p1.png", "q.png"})

    def test_slider(self):
        w = self.w
        self.assertEqual(w.block(), 5)
        w.slider.setValue(0)
        self.assertEqual(w.block(), 5)
        w.slider.setValue(30)
        self.assertEqual(w.block(), 15)

    def test_overwrite_of_earlier_result_asks(self):
        w = self.w
        w.save()
        w.open_folder(self.dir)
        self.assertTrue(w.list.item(0).text().startswith("✓"))
        w.add_region(0, 0, 50, 50)
        out = self.dir / "mosaic" / "p1.png"
        before, asked = digest(out), []
        w.ask = lambda *a: asked.append(a) or False
        w.save()
        self.assertEqual((len(asked), digest(out), w.list.currentRow()), (1, before, 0))
        w.ask = lambda *a: True
        w.save()
        self.assertNotEqual(digest(out), before)

    @unittest.skipIf(os.name == "nt", "リンクの作成に権限が要る")
    def test_link_to_source_folder_is_refused(self):
        (self.dir / "mosaic").symlink_to(self.dir)
        errors = []
        self.w.error = lambda *a: errors.append(a)
        self.w.add_region(0, 0, 50, 50)
        self.w.save()
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
