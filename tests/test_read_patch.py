"""Read updates only the sections that changed, matching a full render."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import random
import re
import unittest

from PySide6.QtGui import QImage

from ninemacs.editing import Text
from ninemacs.read_patch import scratch_document
from ninemacs.reading import prepare_document
from ninemacs.render import Renderer
from tests.test_read_rendering_speed import AppCase

SECTIONS = """#+TITLE: Sample
#+AUTHOR: Me

Intro paragraph.

* TODO First :tag:
:PROPERTIES:
:CUSTOM_ID: h1
:END:
Text with *bold* and a [[https://example.com][link]].

#+BEGIN_QUOTE
Quoted *bold* text
#+END_QUOTE

#+begin_src python
print("hi")
#+end_src

* Second
- [ ] task one
- [X] task two
- term :: description

| a | b |
|---+---|
| 1 | 2 |

#+begin_example
example text
#+end_example
** Child
#+begin_verse
  verse line
#+end_verse

: fixed width
* Third
#+begin_export html
<b>raw</b>
#+end_export

#+BEGIN: clocktable :scope file
| a |
#+END:

Footnote ref[fn:1].

[fn:1] The footnote.
* Last
Closing paragraph.
"""

EDITS = ["z", "\n", "z\n", "\n\n", "* New heading\n", "- item\n", "| x | y |\n",
         "#+begin_src python\nx = 1\n#+end_src\n", "DEL", "DELLINE", "FOLD"]


class ReadPatchTests(AppCase):
    def full_html(self):
        return Renderer(self.app).document(self.app.root)

    def assert_matches_full_render(self, message=""):
        document = self.app.preview.document()
        full = scratch_document(document, self.full_html(), prepare_document)
        full.rootFrame().setFrameFormat(document.rootFrame().frameFormat())
        self.assertEqual(full.toHtml(), document.toHtml(), message)

    def render(self):
        self.app._ensure_org_parsed()
        before = self.app.preview.patcher.patches
        self.app.render_preview()
        return self.app.preview.patcher.patches > before

    def edit(self, position, text, end=None):
        Text(self.app.editor).replace(position, position if end is None else end, text)

    def test_typing_inside_a_section_patches_only_that_section(self):
        self.load(SECTIONS, "split")
        self.edit(self.app.editor.toPlainText().index("example text"), "new ")
        self.assertTrue(self.render())
        self.assert_matches_full_render()
        self.assertIn("new example text", self.app.preview.toPlainText())

    def test_line_shifts_renumber_later_sections(self):
        self.load(SECTIONS, "split")
        self.edit(self.app.editor.toPlainText().index("Text with"), "One\nTwo\n")
        self.assertTrue(self.render())
        self.assert_matches_full_render()
        # Scroll sync and Read's fold links use the shifted lines.
        lines = self.app.editor.toPlainText().split("\n")
        third = lines.index("* Third")
        self.assertIn(third, [line for line, _ in self.app.preview.source_map])
        self.assertIn(f'href="ninemacs:fold:{third}"', self.full_html())

    def test_folding_and_unfolding_patch(self):
        self.load(SECTIONS, "split")
        lines = self.app.editor.toPlainText().split("\n")
        self.app.toggle_fold(lines.index("* Second"))
        self.render()
        self.assert_matches_full_render()
        self.assertNotIn("task one", self.app.preview.toPlainText())
        self.app.toggle_fold(lines.index("* Second"))
        self.render()
        self.assert_matches_full_render()
        self.assertIn("task one", self.app.preview.toPlainText())

    def test_changes_that_need_a_full_render(self):
        self.load(SECTIONS, "split")
        text = self.app.editor.toPlainText()
        self.edit(text.index("Intro paragraph"), "New ")  # before the first heading
        self.assertFalse(self.render())
        self.assert_matches_full_render()
        self.edit(len(self.app.editor.toPlainText()), "* Added at the end\n")
        self.render()
        self.assert_matches_full_render()
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0x3366CC)
        image.save(str(self.root / "box.png"))
        self.edit(self.app.editor.toPlainText().index("Closing"), "[[file:box.png]]\n")
        self.assertFalse(self.render())  # images load through the browser
        self.assertIn("\ufffc", self.app.preview.toPlainText())
        self.assert_matches_full_render()

    def test_custom_renderers_always_render_in_full(self):
        self.load(SECTIONS, "split")
        self.app.renderers.register("paragraph", lambda element, renderer: "<p>custom</p>")
        try:
            self.edit(self.app.editor.toPlainText().index("Closing"), "x")
            self.assertFalse(self.render())
            self.assertIn("custom", self.app.preview.toPlainText())
        finally:
            self.app.renderers.items.pop("paragraph")

    def test_sections_shifted_by_different_amounts_are_not_reused_wrongly(self):
        self.load(SECTIONS, "split")
        text = self.app.editor.toPlainText()
        # Two blank lines in different sections between renders.
        self.edit(text.index("* Third"), "\n")
        self.edit(self.app.editor.toPlainText().index("* Second"), "\n")
        self.render()
        self.assert_matches_full_render()

    def test_random_edits_match_a_full_render(self):
        self.load(SECTIONS, "split")
        rng = random.Random(7)
        patched = 0
        for step in range(150):
            for _ in range(rng.choice((1, 1, 2, 3))):
                text = self.app.editor.toPlainText()
                if rng.random() < 0.33:
                    last = max((m.start() for m in re.finditer(r"(?m)^\*+ ", text)), default=0)
                    position = rng.randrange(last, len(text) + 1)
                else:
                    position = rng.randrange(len(text) + 1)
                kind = rng.choice(EDITS)
                if kind == "DEL":
                    self.edit(position, "", min(len(text), position + rng.randrange(1, 40)))
                elif kind == "DELLINE":
                    start = text.rfind("\n", 0, position) + 1
                    end = text.find("\n", position)
                    self.edit(start, "", len(text) if end < 0 else end + 1)
                elif kind == "FOLD":
                    headings = [n for n, line in enumerate(text.split("\n")) if re.match(r"\*+ ", line)]
                    if headings:
                        self.app._ensure_org_parsed()
                        self.app.toggle_fold(rng.choice(headings))
                else:
                    start = text.rfind("\n", 0, position) + 1 if kind.endswith("\n") else position
                    self.edit(start, kind)
            patched += self.render()
            self.assert_matches_full_render(f"step {step}")
        self.assertGreater(patched, 50)


if __name__ == "__main__":
    unittest.main()
