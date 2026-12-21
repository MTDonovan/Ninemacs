"""Update the Read pane by replacing only the sections whose HTML changed.

``setHtml`` re-imports and lays out the whole document, which costs well over
100 ms on a 100 KB file. The rendered HTML is a flat run of blocks in which
every heading starts a new section, so the old and new HTML are split at
headings and compared. Unchanged sections stay in the document. Changed ones
are imported into a scratch document and copied over the old range. When a
section's text is unchanged but its source lines moved (a line was added or
removed above it), only the line numbers in its anchors are rewritten.

Tests compare the patched document with a fresh ``setHtml`` render using
``QTextDocument.toHtml``, which covers block, character and frame formats.
"""
import re

from PySide6.QtGui import QTextCursor, QTextDocument, QTextDocumentFragment


# Source line numbers inside rendered HTML: anchors and Read's own links.
LINE_REFERENCE = re.compile(r'(name="(?:source|line)-|href="ninemacs:(?:todo|fold|check):)(\d+)')
SECTION = re.compile(r'(?=<h[1-6]>(?:<a name="source-\d+"></a>)?<a name="line-\d+"></a>)')
SECTION_LINE = re.compile(r'<h[1-6]>(?:<a name="source-\d+"></a>)?<a name="line-(\d+)"></a>')
TRAILING_ANCHORS = re.compile(r'(?:<a name="source-\d+"></a>\s*)+$')
LINE_NAME = re.compile(r'^(source-|line-|ninemacs:(?:todo|fold|check):)(\d+)$')
# Renumbering costs about 0.15 ms an anchor. On a 110 KB file it beats a full
# render for an Enter mid-file (~450 anchors after it) but not near the top
# (~900), so past this many the document is rendered in full.
SHIFT_LIMIT = 600


def shift_lines(markup, delta):
    """Add delta to every source line number in rendered HTML."""
    if not delta:
        return markup
    return LINE_REFERENCE.sub(lambda m: m[1] + str(int(m[2]) + delta), markup)


def split(html):
    """Return the HTML before <body> and the body split into sections."""
    start = html.find("<body>")
    end = html.rfind("</body>")
    if start < 0 or end < start:
        return None, []
    return html[:start + 6], SECTION.split(html[start + 6:end])


def section_line(section):
    match = SECTION_LINE.match(section)
    return int(match[1]) if match else None


def relative(section):
    line = section_line(section)
    return section if line is None else shift_lines(section, -line)


def scratch_document(model, html, prepare):
    """Import html with the same document settings as model."""
    document = QTextDocument()
    document.setUndoRedoEnabled(False)
    document.setDefaultFont(model.defaultFont())
    document.setDefaultStyleSheet(model.defaultStyleSheet())
    document.setDefaultTextOption(model.defaultTextOption())
    document.setDocumentMargin(model.documentMargin())
    document.setIndentWidth(model.indentWidth())
    document.setHtml(html)
    prepare(document)
    return document


def heading_line(block):
    """Source line of a Read heading block, or None for other blocks."""
    if not block.blockFormat().headingLevel():
        return None
    names = list(block.charFormat().anchorNames())
    it = block.begin()
    if not it.atEnd():
        # The heading's anchor sits on its first fragment. Qt drops an empty
        # heading's block and moves its anchors onto the next heading, so the
        # block's own anchor is the last one.
        names += it.fragment().charFormat().anchorNames()
    lines = [int(name[5:]) for name in names if name.startswith("line-") and name[5:].isdigit()]
    return lines[-1] if lines else None


def section_starts(document):
    """Map each heading's source line to the position of its block."""
    starts = {}
    block = document.begin()
    while block.isValid():
        line = heading_line(block)
        if line is not None:
            starts.setdefault(line, block.position())
        block = block.next()
    return starts


def renumber(fmt, delta):
    """Shift the source lines in a format's anchors; True if any changed."""
    changed = False
    names = fmt.anchorNames()
    if names:
        moved = [LINE_NAME.sub(lambda m: m[1] + str(int(m[2]) + delta), name) for name in names]
        if moved != names:
            fmt.setAnchorNames(moved)
            changed = True
    href = fmt.anchorHref()
    if href:
        moved = LINE_NAME.sub(lambda m: m[1] + str(int(m[2]) + delta), href)
        if moved != href:
            fmt.setAnchorHref(moved)
            changed = True
    return changed


def shift_from(document, position, delta):
    cursor = QTextCursor(document)
    block = document.findBlock(position)
    while block.isValid():
        fmt = block.charFormat()
        if fmt.anchorNames() and renumber(fmt, delta):
            QTextCursor(block).setBlockCharFormat(fmt)
        changes = []
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            fmt = fragment.charFormat()
            if (fmt.isAnchor() or fmt.anchorNames()) and renumber(fmt, delta):
                changes.append((fragment.position(), fragment.length(), fmt))
            it += 1
        for start, length, fmt in changes:
            cursor.setPosition(start)
            cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(fmt)
        block = block.next()


class ReadPatcher:
    """Remember the HTML shown in a Read document and patch it to new HTML."""

    def __init__(self, document, prepare):
        self.document = document
        # prepare(document) applies the frame and table padding a fresh
        # render gets, so imported sections match the rest.
        self.prepare = prepare
        self.html = None
        self.sections = None
        self.patches = 0

    def forget(self):
        self.html = None
        self.sections = None

    def shown(self, html):
        """Record html as what the document now shows."""
        self.html = html
        self.sections = None

    def patch(self, html):
        """Turn the document into html in place; False if it must be rebuilt."""
        if self.html is None:
            return False
        if html == self.html:
            return True
        head, old = split(self.html)
        new_head, new = split(html)
        if head is None or head != new_head or len(old) < 2 or len(new) < 2:
            return False
        common = min(len(old), len(new))
        before = 0
        while before < common and old[before] == new[before]:
            before += 1
        if before == 0:
            # The text before the first heading changed: it may start inside
            # a frame, which the block-level replacement below cannot place.
            return False
        after = 0
        delta = None
        while after < common - before:
            old_section, new_section = old[-1 - after], new[-1 - after]
            old_line, new_line = section_line(old_section), section_line(new_section)
            if old_line is None or new_line is None:
                break
            # Every kept section must have moved by the same number of lines,
            # since one shift is applied to all of them.
            if delta is not None and new_line - old_line != delta:
                break
            if old_section != new_section and relative(old_section) != relative(new_section):
                break
            delta = new_line - old_line
            after += 1
        delta = delta or 0
        if not after and (before == len(old) or before == len(new)):
            # Sections only added or removed at the very end: the block that
            # ends the document cannot be merged or dropped like a heading's.
            return False
        changed = "".join(new[before:len(new) - after])
        if "<img" in changed:
            # Images load through the browser; let a full render place them.
            return False
        first_kept = len(old) - after
        if after:
            if delta and sum(section.count('<a ') for section in old[first_kept:]) > SHIFT_LIMIT:
                return False
        starts = section_starts(self.document)
        replace_from = starts.get(section_line(old[before]))
        replace_to = starts.get(section_line(old[first_kept])) if after else None
        if replace_from is None or (after and replace_to is None):
            return False
        # With sections kept after the change, the next heading's own block is
        # replaced too, so that block comes whole from the new render.
        first_line = section_line(new[before]) if before < len(new) - after else section_line(new[len(new) - after])
        imported = self._part(head, new[before - 1], changed, new[len(new) - after] if after else "", first_line)
        if imported is None:
            return False
        fragment, first_formats, last_formats, last_offset = imported
        cursor = QTextCursor(self.document)
        cursor.beginEditBlock()
        try:
            if delta and replace_to is not None:
                shift_from(self.document, replace_to, delta)
            cursor.setPosition(replace_from)
            if replace_to is not None:
                heading = self.document.findBlock(replace_to)
                cursor.setPosition(heading.position() + heading.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            else:
                cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            # Merged blocks keep the receiving block's formats; give both ends
            # of the part their own.
            first = cursor.position()
            cursor.insertFragment(fragment)
            ends = [(first_formats, first)]
            if replace_to is not None:
                # The last block is then the next heading. Without one it is
                # content that may carry list membership; leave it alone.
                ends.append((last_formats, first + last_offset))
            for (block_format, char_format), position in ends:
                target = QTextCursor(self.document.findBlock(position))
                target.setBlockFormat(block_format)
                target.setBlockCharFormat(char_format)
        finally:
            cursor.endEditBlock()
        self.html = html
        self.patches += 1
        return True

    def _part(self, head, context, changed, following, first_line):
        """Import the changed sections the way a full render shows them.

        Qt's import shapes blocks at a section's edges by its neighbours: an
        empty last line's anchor moves onto the next heading, for example.
        So the section before the change and the next heading are imported
        too, and only the part from the first changed heading on is used.
        Returns the fragment, the formats of its first and last blocks and
        the last block's offset, or None.
        """
        closing = re.search(r"</h[1-6]>", following)
        sentinel = following[:closing.end()] if closing else ""
        part = scratch_document(self.document, head + context + changed + sentinel + "</body></html>", self.prepare)
        starts = section_starts(part)
        start = starts.get(first_line)
        if start is None:
            return None
        if sentinel:
            cut = starts.get(section_line(sentinel))
            if cut is None or part.findBlock(cut) != part.lastBlock():
                return None
        selection = QTextCursor(part)
        selection.setPosition(start)
        selection.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        first, last = part.findBlock(start), part.lastBlock()
        return (QTextDocumentFragment(selection), (first.blockFormat(), first.charFormat()),
                (last.blockFormat(), last.charFormat()), last.position() - start)
