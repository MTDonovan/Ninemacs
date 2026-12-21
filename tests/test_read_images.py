"""Org Read view shows bare links to local image files as images."""
import os
import struct
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QImage, QTextDocument
from PySide6.QtWidgets import QApplication
from ninemacs.app import Ninemacs
from ninemacs.images import local_path


class ReadImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.root / "config")
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.resize(1000, 700)
        self.app.show()
        self.app.set_mode("read")
        self.picture(self.root / "pics" / "café #1 50%.png", 300, 100)
        self.picture(self.root / "wide.png", 2400, 100)

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.close(); self.app.deleteLater(); self.qt.processEvents()
        self.temp.cleanup()

    @staticmethod
    def picture(path, width, height):
        path.parent.mkdir(parents=True, exist_ok=True)
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        image.save(str(path))

    def show(self, text):
        path = self.root / "notes.org"
        path.write_text(text, encoding="utf-8")
        self.app.open_document(path)
        self.app.set_mode("read")
        self.app.render_preview()
        self.qt.processEvents()

    def narrow_to(self, sidebar):
        """Shrink the document pane by widening the sidebar (the window has a minimum width)."""
        splitter = self.app.sidebar_splitter
        splitter.setSizes([sidebar, max(240, sum(splitter.sizes()) - sidebar)])
        self.qt.processEvents()

    def images(self):
        found = []
        block = self.app.preview.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fmt = it.fragment().charFormat()
                if fmt.isImageFormat():
                    found.append(fmt.toImageFormat())
                it += 1
            block = block.next()
        return found

    def test_bare_links_to_local_images_display_including_lists_and_odd_names(self):
        self.show("[[file:pics/café #1 50%.png]]\n\n- item [[./pics/café #1 50%.png]]\n")
        images = self.images()
        self.assertEqual(len(images), 2)
        self.assertEqual([round(i.width()) for i in images], [300, 300])
        self.assertEqual(round(images[0].height()), 100)
        for image in images:
            resource = self.app.preview.document().resource(QTextDocument.ResourceType.ImageResource, image.name())
            self.assertFalse(QImage(resource).isNull(), image.name())

    def test_described_missing_web_and_non_image_links_stay_links(self):
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        # Readable picture data, so only the .pdf name keeps it a link.
        (self.root / "report.pdf").write_bytes((self.root / "wide.png").read_bytes())
        self.show("[[file:pics/café #1 50%.png][the picture]]\n\n[[file:gone.png]]\n\n"
                  "[[https://example.com/a.png]]\n\n[[file:notes.txt]]\n\n[[file:report.pdf]]\n")
        self.assertEqual(self.images(), [])
        html = self.app.preview.toHtml()
        for text in ("the picture", "file:gone.png", "https://example.com/a.png", "file:notes.txt", "file:report.pdf"):
            self.assertIn(text, self.app.preview.toPlainText() + html, text)

    def test_caption_shows_under_the_image_and_attributes_set_width(self):
        self.show("#+CAPTION: A blue box\n#+ATTR_ORG: :width 150\n[[file:pics/café #1 50%.png]]\n\n"
                  "#+CAPTION: Not an image\nplain text\n")
        images = self.images()
        self.assertEqual([round(i.width()) for i in images], [150])
        self.assertEqual(round(images[0].height()), 50)
        text = self.app.preview.toPlainText()
        self.assertIn("A blue box", text)
        self.assertNotIn("ATTR_ORG", text)
        self.assertLess(text.index("\ufffc"), text.index("A blue box"))
        # A caption without an image is shown as a caption, not as markup.
        self.assertIn("Not an image", text)
        self.assertNotIn("#+CAPTION", text)

    def test_wide_images_fit_the_pane_and_refit_after_resizing(self):
        self.show("[[file:wide.png]]\n")
        first = round(self.images()[0].width())
        self.assertLess(first, self.app.preview.viewport().width())
        self.narrow_to(600)
        self.app.scroll_sync.refresh(); self.qt.processEvents()
        second = round(self.images()[0].width())
        self.assertLess(second, first)
        self.assertLess(second, self.app.preview.viewport().width())

    def test_name_between_caption_and_image_keeps_the_caption_attached(self):
        self.show("#+CAPTION: Named box\n#+NAME: fig:box\n[[file:pics/café #1 50%.png]]\n")
        self.assertEqual(len(self.images()), 1)
        text = self.app.preview.toPlainText()
        self.assertIn("Named box", text)
        self.assertNotIn("fig:box", text)

    def test_resizing_refits_images_without_rerendering(self):
        self.show("[[file:wide.png]]\n")
        wide = round(self.images()[0].width())
        renders = []
        original = self.app.render_preview
        self.app.render_preview = lambda: (renders.append(1), original())
        try:
            for sidebar in (400, 500, 600):
                self.narrow_to(sidebar)
                self.app.scroll_sync.refresh(); self.qt.processEvents()
        finally:
            self.app.render_preview = original
        self.assertEqual(renders, [])
        self.assertLess(round(self.images()[0].width()), wide)
        image = self.images()[0]
        self.assertLess(round(image.width()), self.app.preview.viewport().width())
        self.assertEqual(round(image.height()), round(image.width() / 24))

    def test_preview_hidden_during_render_refits_when_shown(self):
        path = self.root / "notes.org"
        path.write_text("[[file:wide.png]]\n", encoding="utf-8")
        self.app.set_mode("source")
        self.app.open_document(path)
        self.app.set_mode("read"); self.qt.processEvents()
        self.app.scroll_sync.refresh(); self.qt.processEvents()
        width = round(self.images()[0].width())
        self.assertGreater(width, self.app.preview.viewport().width() // 2)
        self.assertLess(width, self.app.preview.viewport().width())

    def test_images_refit_after_resizing_while_another_tab_is_active(self):
        self.show("[[file:wide.png]]\n")
        first = self.app.buffers.current
        wide = round(self.images()[0].width())
        other = self.root / "other.org"
        other.write_text("text\n", encoding="utf-8")
        self.app.open_document(other); self.qt.processEvents()
        self.narrow_to(600)
        self.app.buffers.activate(first); self.qt.processEvents()
        self.app.scroll_sync.refresh(); self.qt.processEvents()
        narrow = round(self.images()[0].width())
        self.assertLess(narrow, wide)
        self.assertLess(narrow, self.app.preview.viewport().width())

    def test_custom_renderers_adding_images_do_not_cause_repeated_renders(self):
        source = QUrl.fromLocalFile(str(self.root / "wide.png")).toString()
        self.app.renderers.register("special_keyword", lambda e, r: f'<p><img src="{source}" width="50"></p>', replace=True)
        self.show("#+TITLE: x\n[[file:wide.png]]\n")
        self.assertEqual(len(self.images()), 2)
        renders = []
        original = self.app.render_preview
        self.app.render_preview = lambda: (renders.append(1), original())
        try:
            self.narrow_to(600)
            for _ in range(3):
                self.app.scroll_sync.refresh(); self.qt.processEvents()
        finally:
            self.app.render_preview = original
        self.assertEqual(renders, [])

    def test_exif_rotation_is_applied(self):
        path = self.root / "phone.jpg"
        self.picture(path, 400, 200)
        data = path.read_bytes()
        # An EXIF block whose only entry is Orientation = 6 (rotate 90).
        tiff = (b"MM\x00*" + struct.pack(">I", 8) + struct.pack(">H", 1)
                + struct.pack(">HHIHH", 0x0112, 3, 1, 6, 0) + struct.pack(">I", 0))
        app1 = b"Exif\x00\x00" + tiff
        path.write_bytes(data[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + data[2:])
        self.show("[[file:phone.jpg]]\n")
        image = self.images()[0]
        self.assertEqual((round(image.width()), round(image.height())), (200, 400))
        resource = self.app.preview.document().resource(QTextDocument.ResourceType.ImageResource, image.name())
        self.assertEqual((resource.width(), resource.height()), (200, 400))

    def test_network_and_web_targets_are_not_loaded(self):
        for target in ("//server/share/a.png", "file://server/share/a.png", "\\\\server\\share\\a.png",
                       "https://example.com/a.png", "attachment:a.png"):
            self.assertIsNone(local_path(target, self.root / "notes.org"), target)
        self.assertEqual(local_path("file:pics/a.png", self.root / "notes.org"), self.root / "pics" / "a.png")

    def test_images_beside_unsaved_documents_resolve_from_the_working_directory(self):
        previous = Path.cwd()
        os.chdir(self.root)
        try:
            self.app.set_buffer("[[file:wide.png]]\n")
            self.app.set_mode("read"); self.app.render_preview()
            self.assertEqual(len(self.images()), 1)
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
