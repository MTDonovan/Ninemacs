"""Read rendering of keywords, drawers and blocks; render caching; cheap polling."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from ninemacs.app import Ninemacs
from ninemacs.editing import Text
from ninemacs.render import Renderer, shift_lines

SAMPLE = """#+TITLE: Sample
#+SUBTITLE: Sub
#+AUTHOR: Me
#+DATE: 2026-12-21
#+OPTIONS: toc:nil
#+FILETAGS: :work:
#+STARTUP: overview

* Heading
:PROPERTIES:
:CUSTOM_ID: h1
:END:
:LOGBOOK:
- State "DONE" from "TODO"
:END:
:NOTES:
Drawer *text*.
:END:

#+BEGIN_QUOTE
Quoted *bold* words.
#+END_QUOTE

#+begin_example
example body
#+end_example

#+begin_center
centered
#+end_center

#+begin_verse
  first verse
 second
#+end_verse

#+begin_export html
<b>raw export</b>
#+end_export

#+NAME: tbl
#+CAPTION: Table caption
| a | b |

#+RESULTS:
: fixed one
: fixed two

#+begin_note
Note body.
#+end_note

See note[fn:1].
"""


class AppCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.root / "config", safe_mode=True)
        self.app.error = lambda title, details: self.fail(title + ": " + details)
        self.app.show()
        self.events()

    def tearDown(self):
        for buffer in self.app.buffers.items:
            buffer.document.saved_text = buffer.editor.toPlainText()
        self.app.recovery.stop()
        self.app.close()
        self.app.deleteLater()
        self.events()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.events()
        self.temp.cleanup()

    def events(self):
        for _ in range(4):
            self.qt.processEvents()

    def load(self, text, mode="read"):
        path = self.root / "doc.org"
        path.write_text(text, encoding="utf-8")
        self.app.open_document(path)
        self.app.set_mode(mode)
        self.app.refresh_document()
        self.app.render_preview()
        self.events()


class ReadRenderingTests(AppCase):
    def test_settings_keywords_drawers_and_results_are_hidden(self):
        self.load(SAMPLE)
        text = self.app.preview.toPlainText()
        for hidden in ("#+OPTIONS", "toc:nil", "FILETAGS", "STARTUP", ":PROPERTIES:", "CUSTOM_ID",
                       ":LOGBOOK:", "State \"DONE\"", "#+NAME", "#+RESULTS", "#+BEGIN_QUOTE",
                       "begin_example", "begin_center", "begin_verse", "begin_export", "begin_note",
                       ":NOTES:", ":END:", "#+CAPTION"):
            self.assertNotIn(hidden, text, hidden)
        for shown in ("Sample", "Sub", "Me", "2026-12-21", "Drawer text.", "Quoted bold words.",
                      "example body", "centered", "Table caption", "fixed one\nfixed two",
                      "Note body.", "NOTE", "EXPORT HTML", "<b>raw export</b>"):
            self.assertIn(shown, text, shown)

    def test_block_structure(self):
        self.load(SAMPLE)
        html = Renderer(self.app).document(self.app.root)
        self.assertRegex(html, r'<p align="center">(?:<a name="source-\d+"></a>)?centered')
        self.assertIn("&nbsp;&nbsp;first verse", html)
        self.assertIn("<br>", html)
        self.assertIn("<sup>1</sup>", html)
        self.assertIn("<b>bold</b>", html)
        self.assertIn("EXAMPLE", html)
        # Verse keeps its lines; quote keeps markup.
        text = self.app.preview.toPlainText()
        self.assertRegex(text, r"\s*first verse\n\s*second")

    def test_setting_keywords_hide_but_unknown_keywords_stay_visible(self):
        self.load("#+TODO: A | B\n#+ATTR_LATEX: :width 5cm\n#+CUSTOM_THING: value\n\nBody.\n")
        text = self.app.preview.toPlainText()
        self.assertNotIn("TODO", text)
        self.assertNotIn("ATTR_LATEX", text)
        self.assertIn("#+CUSTOM_THING: value", text)
        self.assertIn("Body.", text)


class ReadCodeFontTests(AppCase):
    def test_code_uses_the_editor_font_at_read_size(self):
        self.app.appearance["editor"] = {"font": "Consolas", "size": 16}
        self.app.appearance["reading"] = {"font": "Segoe UI", "size": 11}
        self.load("Inline ~code~ here.\n\n#+begin_src python\nx = 1\n#+end_src\n\n: fixed\n")
        document = self.app.preview.document()
        for text in ("code", "x = 1", "fixed"):
            fmt = QTextCursor(document.find(text)).charFormat()
            self.assertEqual(fmt.fontFamilies()[0], "Consolas", text)
            # Sized to match the Read text, not the 16 pt Editor size.
            self.assertLess(fmt.fontPointSize(), 12, text)
        # Changing the Editor font in Fonts & sizes re-renders Read.
        self.app.appearance["editor"] = {"font": "Courier New", "size": 16}
        self.app.apply_theme()
        self.events()
        fmt = QTextCursor(self.app.preview.document().find("x = 1")).charFormat()
        self.assertEqual(fmt.fontFamilies()[0], "Courier New")

class RenderCacheTests(AppCase):
    TEXT = "".join(f"* Section {n}\nBody {n} with *bold*.\n** Child {n}\n- [ ] item {n}\n" for n in range(12))

    def fresh(self):
        saved = getattr(self.app, "_render_cache", None)
        self.app._render_cache = None
        try:
            return Renderer(self.app).document(self.app.root)
        finally:
            self.app._render_cache = saved

    def cached(self):
        return Renderer(self.app).document(self.app.root)

    def edit(self, position, value):
        Text(self.app.editor).replace(position, position, value)
        self.app.refresh_document()

    def test_cached_output_matches_a_fresh_render_after_edits(self):
        self.load(self.TEXT, "split")
        self.cached()
        self.assertEqual(self.cached(), self.fresh())
        self.edit(self.TEXT.index("Body 5") + 4, "X")          # typing inside a section
        self.assertEqual(self.cached(), self.fresh())
        self.edit(0, "Intro line\n\n")                             # lines shift below
        self.assertEqual(self.cached(), self.fresh())
        self.app.toggle_fold(self.app.editor.toPlainText().split("\n").index("** Child 3"))
        self.assertEqual(self.cached(), self.fresh())
        self.app.unfold_all()
        self.assertEqual(self.cached(), self.fresh())

    def test_unchanged_headings_are_reused(self):
        self.load(self.TEXT, "split")
        self.cached()
        self.cached()  # a fully reused render must keep subheading entries too
        # Parse an edited text directly, so nothing renders before the check.
        edited = self.TEXT.replace("Body 5", "BodyX 5").replace("* Section 0\n", "* Section 0\nNew line\n")
        self.app.document.text = edited
        self.app.root = self.app.parser.parse(edited)
        titles = []
        original = Renderer.heading
        def spy(renderer, element):
            titles.append(element.attrs["title"])
            return original(renderer, element)
        with patch.object(Renderer, "heading", spy):
            cached = self.cached()
        # Only the two edited sections render again; their unchanged
        # subheadings and every other section come from the cache.
        self.assertEqual(sorted(titles), ["Section 0", "Section 5"])
        self.assertEqual(cached, self.fresh())

    def test_theme_change_and_custom_renderers_bypass_the_cache(self):
        self.load(self.TEXT, "split")
        before = self.cached()
        self.app.theme.values.setdefault("org", {})["heading"] = "#123456"
        self.assertNotEqual(self.cached(), before)
        self.app.renderers.register("paragraph", lambda element, renderer: "<p>custom</p>")
        try:
            self.assertIn("custom", self.cached())
        finally:
            self.app.renderers.items.pop("paragraph")

    def test_shift_lines(self):
        markup = '<a name="source-3"></a><a href="ninemacs:todo:3">T</a><a name="line-10"></a>'
        self.assertEqual(shift_lines(markup, 2),
                         '<a name="source-5"></a><a href="ninemacs:todo:5">T</a><a name="line-12"></a>')
        self.assertEqual(shift_lines(shift_lines(markup, -3), 3), markup)

    def test_preview_waits_longer_after_slow_renders(self):
        from ninemacs.org_analysis import preview_delay
        self.assertEqual(preview_delay(0), 350)
        self.assertEqual(preview_delay(100), 350)
        self.assertEqual(preview_delay(300), 950)
        self.assertEqual(preview_delay(2000), 1200)
        self.load(self.TEXT, "split")
        self.assertGreaterEqual(self.app.last_render_ms, 0)


class GitPollTests(AppCase):
    def test_poll_runs_git_only_when_head_changes(self):
        repo = self.root / "repo"
        repo.mkdir()
        try:
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git is not available")
        status = self.app.git_status
        status.timer.stop()
        path = repo / "a.org"
        path.write_text("* A\n", encoding="utf-8")
        self.app.open_document(path)
        self.assertEqual(status._head_file(), repo / ".git" / "HEAD")
        with patch.object(status, "_start") as start:
            status._busy = False
            status._poll()
            start.assert_not_called()
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/other\n", encoding="utf-8")
            status._poll()
            start.assert_called_once()
            status._busy = False
            start.reset_mock()
            for _ in range(status.FULL_POLL):
                status._poll()
            start.assert_called_once()  # the periodic full poll


if __name__ == "__main__":
    unittest.main()
