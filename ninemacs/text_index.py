"""A shared source snapshot and UTF-16 index, invalidated only by text edits."""
from bisect import bisect_left, bisect_right
import re
import weakref
from contextlib import contextmanager

ASTRAL = re.compile(r"[\U00010000-\U0010ffff]")


class TextIndex:
    def __init__(self, document):
        self.document = weakref.ref(document)
        self._generation = 0
        self._notified_revision = document.revision()
        self._format_depth = 0
        self._text = None
        self._astral = None
        self._qt_astral = None
        document.contentsChange.connect(self.changed)
        document.contentsChanged.connect(self.notified)

    def changed(self, position, removed, added):
        # Syntax highlighting emits contentsChanged too, but does not change
        # source positions. It must not invalidate source-derived caches.
        if removed or added:
            self._generation += 1
            self._notified_revision = self.document().revision()
            self._text = self._astral = self._qt_astral = None

    def notified(self):
        if not self._format_depth:
            self._notified_revision = self.document().revision()

    def _sync(self):
        document = self.document()
        # Qt defers both content signals until endEditBlock(). A differing
        # revision means a user command/macro may be reading mid-transaction;
        # read the live source then, including equal-length replacements.
        if self._text is None or (not self._format_depth and
                                  document.revision() != self._notified_revision):
            value = document.toPlainText()
            if self._text is not None and value != self._text:
                self._generation += 1
                self._astral = self._qt_astral = None
            self._text = value

    @property
    def generation(self):
        self._sync()
        return self._generation

    @property
    def text(self):
        self._sync()
        return self._text

    @contextmanager
    def formatting(self):
        # Our syntax changes are known not to mutate source. Avoid mistaking
        # their intermediate Qt revisions for an open text-edit transaction.
        revision = self._notified_revision
        unpublished = self.document().revision() != revision
        self._format_depth += 1
        try:
            yield
        finally:
            self._format_depth -= 1
            self._notified_revision = revision if unpublished else self.document().revision()

    def _positions(self):
        self._sync()
        if self._astral is None:
            self._astral = [match.start() for match in ASTRAL.finditer(self.text)]
            # UTF-16 offsets of the second (low-surrogate) code units.
            self._qt_astral = [point + i + 1 for i, point in enumerate(self._astral)]

    def utf16(self, point):
        self._positions()
        return point + bisect_left(self._astral, point)

    def characters(self, point):
        self._positions()
        return point - bisect_right(self._qt_astral, point)


def text_index(widget):
    document = widget.document()
    index = getattr(document, "_ninemacs_text_index", None)
    if index is None:
        index = document._ninemacs_text_index = TextIndex(document)
    return index
