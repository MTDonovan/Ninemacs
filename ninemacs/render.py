"""Qt rich text renderer. Override any element renderer through app.renderers."""
import html
import re
import json
from dataclasses import replace
from pygments import highlight
from pygments.lexers import get_lexer_by_name
from pygments.formatters import HtmlFormatter
from pygments.util import ClassNotFound
from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QTextDocumentFragment
from .urls import linkify
from .comments import visible_text
from .images import fitted, image_size, local_path
from .reading import SOURCE_BLOCK_STATE, DESCRIPTION_BLOCK_STATE
from .read_patch import shift_lines  # noqa: F401  (also used by tests)

esc = html.escape

# Org's own setting keywords, hidden in Read as Org's export hides them.
# Keywords Ninemacs does not know stay visible, so nothing silently vanishes.
SETTING_KEYWORDS = {
    "OPTIONS", "STARTUP", "FILETAGS", "SETUPFILE", "INCLUDE", "NAME", "TODO", "SEQ_TODO", "TYP_TODO",
    "PRIORITIES", "TAGS", "PROPERTY", "CATEGORY", "COLUMNS", "ARCHIVE", "LINK", "MACRO", "BIND",
    "CONSTANTS", "LANGUAGE", "DESCRIPTION", "KEYWORDS", "CREATOR", "EXPORT_FILE_NAME", "EXCLUDE_TAGS",
    "SELECT_TAGS", "INDEX", "TOC", "HEADER", "HEADERS", "PLOT", "CITE_EXPORT", "BIBLIOGRAPHY",
    "PRINT_BIBLIOGRAPHY", "LINK_HOME", "LINK_UP", "INFOJS_OPT", "STYLE",
}
SETTING_PREFIXES = ("ATTR_", "LATEX", "HTML", "EXPORT_", "ODT_", "TEXINFO_", "BEAMER_", "MAN_", "ASCII_")

# Image files can change on disk while the text stays the same.
IMAGE_LINK = re.compile(r"\[\[[^\]]*\.(?:png|jpe?g|gif|bmp|webp|svg|ico|tiff?)\]", re.I)

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
PLANNING_ITEM = re.compile(r"(CLOSED|SCHEDULED|DEADLINE):\s*[\[<](\d{4})-(\d{2})-(\d{2})[^\]>\d]*(\d{1,2}:\d{2})?[^\]>]*[\]>]")


def descendant_headings(element):
    for child in element.children:
        if child.kind == "heading":
            yield child
        yield from descendant_headings(child)


def planning_text(text):
    """'CLOSED: [2026-10-25 Sun 13:18]' -> 'Closed 25 Oct 2026, 13:18'."""
    parts = []
    for match in PLANNING_ITEM.finditer(text):
        keyword, year, month, day, clock = match.groups()
        if not 1 <= int(month) <= 12:
            return text.strip()
        when = f"{int(day)} {MONTHS[int(month) - 1]} {year}" + (f", {clock}" if clock else "")
        parts.append(f"{keyword.capitalize()} {when}")
    return " · ".join(parts) if parts else text.strip()


class Renderer:
    def __init__(self, app):
        self.app = app
        self._reading_styles = {}
        self.description_layouts = []
        # Loading the HTML can add a scroll bar, so keep the width rendered for.
        self.viewport_width = app.preview.viewport().width()
        self._description_width = max(1, self.viewport_width - 40)
        self._description_context = None
        self._description_parts = {}
        # (wanted width, margin, height / width) of each displayed image, so
        # Read can refit them when the pane is resized. The margin is the
        # pane width the image cannot use, or None if the pane was too narrow
        # to measure it (for example, hidden).
        self.image_widths = []
        self._image_width = None
        # Reuse the HTML of unchanged headings from the previous render. The
        # context covers every input besides the heading's own text.
        previous = getattr(app, "_render_cache", None)
        theme = getattr(app, "theme", None)
        try:
            theme_values = json.dumps(theme.values, sort_keys=True, default=str) if theme is not None else ""
        except (AttributeError, TypeError):
            theme_values = None
        font = app.area_font("reading")
        context = (theme_values, id(theme), font.family(), font.pointSizeF(), self.viewport_width,
                   str(app.document.path), tuple(app.parser.todo_states), tuple(app.parser.done_states),
                   repr(getattr(app, "novelist_settings", {}).get("read")))
        self._cache_enabled = theme_values is not None and not app.renderers.items
        self._cache_old = previous[1] if previous and previous[0] == context else {}
        self._cache_new = {}
        app._render_cache = (context, self._cache_new)
        self._cache_parents = []

    def _cache_key(self, element):
        last = element.line + element.text.count("\n")
        folded = tuple(sorted(row - element.line for row in self.app.folded if element.line <= row <= last))
        comments = tuple((max(a, element.start) - element.start, min(b, element.end) - element.start)
                         for a, b in self.app.parser.comment_ranges if a < element.end and b > element.start)
        return element.text, folded, comments, self._description_width, self._description_context is None

    def render(self, element):
        if any(a <= element.start and element.end <= b for a, b in self.app.parser.comment_ranges):
            return ""
        if element.kind == "heading" and self._cache_enabled and not IMAGE_LINK.search(element.text):
            key = self._cache_key(element)
            if self._cache_parents:
                self._cache_parents[-1].append(key)
            hit = self._cache_old.get(key) or self._cache_new.get(key)
            if hit is not None:
                self._keep(key, hit)
                markup, layouts, widths, _ = hit
                self.description_layouts.extend(layouts)
                self.image_widths.extend(widths)
                return shift_lines(markup, element.line)
            layouts, widths = len(self.description_layouts), len(self.image_widths)
            children = []
            self._cache_parents.append(children)
            try:
                result = self._render(element)
            finally:
                self._cache_parents.pop()
            self._cache_new[key] = (shift_lines(result, -element.line), self.description_layouts[layouts:],
                                    self.image_widths[widths:], tuple(children))
            return result
        return self._render(element)

    def _keep(self, key, entry):
        """Carry a reused heading and its cached subheadings into the new cache."""
        self._cache_new[key] = entry
        for child in entry[3]:
            found = self._cache_old.get(child)
            if found is not None and child not in self._cache_new:
                self._keep(child, found)

    def _render(self, element):
        if element.kind in self.app.renderers.items:
            result = self.app.renderers.get(element.kind)(element, self)
        else:
            result = self.default(element)
        if element.kind in ("heading", "paragraph", "special_keyword", "planning", "list_item", "table_row"):
            # Place the source anchor inside a real text block: standalone
            # anchors before paragraphs can create spurious blank Qt blocks.
            tag = r"<td\b[^>]*>" if element.kind == "table_row" else r"<(?:h[1-6]|p|pre|li)\b[^>]*>"
            result = re.sub(tag, lambda m: m[0] + self.marker(element.line), result, count=1)
        return result

    @staticmethod
    def marker(line):
        return f'<a name="source-{line}"></a>'

    def numbered_pre(self, text, line):
        return "\n".join(self.marker(line + i) + value for i, value in enumerate(text.split("\n")))

    def children(self, element):
        return self.render_children(element.children)

    def render_children(self, children, inline_first=False):
        if inline_first:
            # The grammar keeps a list item's first-line objects separate
            # from its continuation paragraph. Reunite that one paragraph
            # for display; source offsets and actual block boundaries stay intact.
            children = [c for c in children if not any(
                a <= c.start and c.end <= b for a, b in self.app.parser.comment_ranges)]
            for i, child in enumerate(children):
                if child.kind == "paragraph":
                    if (i and all("\n" not in c.text for c in children[:i]) and
                            re.fullmatch(r"[ \t]*\r?\n[ \t]*", self.visible(children[i-1].end, child.start))):
                        first = children[0]
                        child = replace(child, start=first.start, line=first.line,
                                        text=self.app.document.text[first.start:child.end],
                                        children=children[:i] + child.children)
                        children = [child] + children[i+1:]
                    break
            children = [self.list_paragraph(c) if c.kind == "paragraph" else c for c in children]
        figures, affiliated = self.figures(children)
        out, pending = [], []
        for i, child in enumerate(children):
            if i in affiliated:
                continue
            if i in figures:
                caption, self._image_width = figures[i]
                try:
                    out.append(self.render(child))
                finally:
                    self._image_width = None
                if caption:
                    out.append('<p class="muted">' + esc(caption) + "</p>")
                continue
            if child.kind in ("plain_text", "plain_link", "newline"):
                pending.append(self.visible(child.start, child.end))
                continue
            if pending:
                out.append(linkify("".join(pending))); pending = []
            out.append(self.inline(child) if inline_first and i == 0 and child.kind == "paragraph" else self.render(child))
        if pending:
            out.append(linkify("".join(pending)))
        return "".join(out)

    def image(self, link):
        """(path, width, height) when a link element displays as an image."""
        m = re.match(r"\[\[([^\]]+)\]\]$", link.text)
        path = local_path(m[1], self.app.document.path) if m else None
        size = image_size(path) if path else None
        return (path, *size) if size else None

    def figures(self, children):
        """Captions and widths given by keywords directly above an image.

        Returns {image paragraph index: (caption, width)} and the indexes of
        the keyword lines those paragraphs absorb.
        """
        figures, affiliated = {}, set()
        for i, child in enumerate(children):
            if i == 0 or child.kind != "paragraph":
                continue
            content = [c for c in child.children if c.kind != "newline"]
            if len(content) != 1 or content[0].kind != "regular_link" or not self.image(content[0]):
                continue
            caption, width, used = "", None, []
            for j in range(i - 1, -1, -1):
                text = self.visible(children[j].start, children[j].end)
                m = re.match(r"[ \t]*#\+(CAPTION|NAME|ATTR_\w+):[ \t]*(.*)", text, re.I)
                if not m or children[j].kind not in ("caption_keyword", "special_keyword"):
                    break
                used.append(j)
                if m[1].upper() == "CAPTION":
                    caption = caption or m[2].strip()
                elif m[1].upper() in ("ATTR_ORG", "ATTR_HTML") and width is None:
                    size = re.search(r":width[ \t]+(\d+)(?:px)?(?=\s|$)", m[2])
                    width = int(size[1]) if size and int(size[1]) > 0 else None
            if used:
                figures[i] = (caption, width)
                affiliated.update(used)
        return figures, affiliated

    def list_paragraph(self, element):
        """Recognize inline markup across soft wraps without editing source."""
        from .parser import OrgParser
        # Keep a map back to canonical character offsets so links, comments,
        # custom inline renderers and source anchors still use the real buffer.
        hidden = [(a, b) for a, b in self.app.parser.comment_ranges
                  if a < element.end and b > element.start]
        positions = [i for i in range(element.start, element.end)
                     if not any(a <= i < b for a, b in hidden)]
        text = "".join(self.app.document.text[i] for i in positions)
        if "\n" not in text:
            return element
        folded, offsets, point = [], [], 0
        for match in re.finditer(r"\r?\n[ \t]*", text):
            folded.append(text[point:match.start()])
            offsets.extend(positions[point:match.start()])
            # An explicit Org hard break remains a newline for the grammar.
            folded.append("\n" if text[:match.start()].rstrip(" \t").endswith("\\\\") else " ")
            offsets.append(positions[match.start()])
            point = match.end()
        folded.append(text[point:])
        offsets.extend(positions[point:])
        offsets.append(element.end)
        if not hasattr(self, "_inline_parser"):
            self._inline_parser = OrgParser()
        self._inline_parser.parse("x " + "".join(folded))
        paragraph = next((e for e in self._inline_parser.elements if e.kind == "paragraph"), None)
        if paragraph is None:
            return element

        def mapped(child):
            a, b = offsets[max(2, child.start) - 2], offsets[child.end - 2]
            return replace(child, start=a, end=b, line=element.line + self.app.document.text.count("\n", element.start, a),
                           text=self.app.document.text[a:b],
                           children=[mapped(c) for c in child.children if c.end > 2])

        return replace(element, children=[mapped(c) for c in paragraph.children if c.end > 2])

    def visible(self, start, end):
        return visible_text(self.app.document.text, start, end, self.app.parser.comment_ranges)

    def inline(self, element):
        # Preserve unparsed gaps, render only known structured objects.
        if not element.children:
            return linkify(self.visible(element.start, element.end))
        out, pos = [], element.start
        for child in element.children:
            # Tree-sitter splits balanced parentheses off a plain URL. Keep
            # adjacent plain fragments together before scanning for links.
            if child.kind in ("plain_text", "plain_link", "newline"):
                continue
            out.append(linkify(self.visible(pos, child.start)))
            out.append(self.render(child))
            pos = child.end
        out.append(linkify(self.visible(pos, element.end)))
        return "".join(out)

    def heading(self, e):
        level = min(e.attrs["level"] + 1, 6)
        folded = e.line in self.app.folded
        title_nodes = [c for c in e.children if c.line == e.line and c.kind not in ("stars", "todo_keyword", "tags")]
        title = "".join(self.render(c) for c in title_nodes).strip()
        # Dynamic TODO keywords may be plain text in the static grammar.
        todo = e.attrs["todo"]
        if todo and title.startswith(todo + " "):
            title = title[len(todo):].lstrip()
        state = ""
        reading_size = self.app.area_font("reading").pointSizeF()
        muted = self.app.theme.get("colors.muted")
        # Match the h1-h6 sizes in document(); keyword and tags scale with
        # them. prepare_document stops Qt from overriding these sizes.
        heading_size = reading_size * {2: 19, 3: 15}.get(level, 12.5) / 11
        if todo:
            color = self.app.theme.get("org.done" if todo in self.app.parser.done_states else "org.todo")
            state = (f'<a href="ninemacs:todo:{e.line}"><span style="color:{color}; font-size:{heading_size * 0.72:g}pt; '
                     f'font-weight:700">{esc(todo)}</span></a>&nbsp;&nbsp;')
        tags = "  ".join(t for t in e.attrs["tags"].split(":") if t)
        tag_html = (f'&nbsp;&nbsp;&nbsp;<span style="font-size:{max(reading_size * 0.8, heading_size * 0.55):g}pt; font-weight:400; color:{muted}">'
                    f'{esc(tags)}</span>' if tags else "")
        note = ""
        if folded:
            # Say how much is hidden; the Read pane draws the fold chevrons.
            sections = sum(1 for _ in descendant_headings(e))
            lines = e.text.rstrip("\n").count("\n")
            hidden = (f"{sections} section{'s' * (sections != 1)}" if sections else
                      f"{lines} line{'s' * (lines != 1)}" if lines else "")
            if hidden:
                note = (f'&nbsp;&nbsp;<span style="font-size:{reading_size * 0.85:g}pt; font-weight:400; '
                        f'color:{muted}">· {hidden}</span>')
        # Qt drops an empty heading block, so keep an empty title in place.
        body = f"{state}{title}{tag_html}{note}" or "&nbsp;"
        result = f'<h{level}><a name="line-{e.line}"></a>{body}</h{level}>'
        if not folded:
            result += "".join(self.render(c) for c in e.children if c.line > e.line)
        return result

    def description_parts(self, element):
        if element.start in self._description_parts:
            return self._description_parts[element.start]
        children = [c for c in element.children if c.kind not in
                    ("unordered_bullet", "ordered_bullet", "counter", "checkbox")]
        term = next((c for c in children if c.kind == "item_tag"), None)
        if term is not None:
            result = (term, [c for c in children if c is not term])
        else:
            # Match Write's recovery for item tags omitted by the grammar.
            from .lists import ITEM
            first = element.text.split('\n', 1)[0]
            prefix = ITEM.match(first)
            separators = list(re.finditer(r'[ \t]+::(?=[ \t\r]|$)', first[prefix.end():])) if prefix else []
            result = None
            if separators:
                start = element.start + prefix.end()
                end = start + separators[-1].end()
                if self.app.document.text[start:end-2].strip():
                    def clipped(child, low, high):
                        a, b = max(low, child.start), min(high, child.end)
                        return replace(child, start=a, end=b, text=self.app.document.text[a:b],
                                       children=[clipped(c, a, b) for c in child.children if c.start < b and c.end > a])
                    term = replace(element, kind='item_tag', start=start, end=end,
                                   text=self.app.document.text[start:end],
                                   children=[clipped(c, start, end) for c in children if c.start < end and c.end > start])
                    body_start = end
                    while body_start < element.end and self.app.document.text[body_start] in ' \t':
                        body_start += 1
                    result = (term, [clipped(c, body_start, element.end) for c in children if c.end > body_start])
        self._description_parts[element.start] = result
        return result

    def description_table(self, items, ordered):
        font = QFont(self.app.area_font("reading"))
        font.setBold(True)
        metrics = QFontMetricsF(font)
        terms = [parts[0] for e in items if (parts := self.description_parts(e)) is not None]
        longest = max((metrics.horizontalAdvance(QTextDocumentFragment.fromHtml(self.render(term)).toPlainText().strip())
                       for term in terms), default=0)
        marker_text = str(ordered + len(items) - 1) + '.' if ordered is not None else '☐'
        marker_width = max(22, int(metrics.horizontalAdvance(marker_text) + 8))
        # A plain list nested in a term list has no term column.
        term_width = int(min(longest + 2, metrics.horizontalAdvance("M") * 12)) + 16 if terms else 0
        available = self._description_width
        minimum = marker_width + term_width + metrics.horizontalAdvance("M") * 22
        stacked = available < minimum
        # Native tables resize themselves. Rebuild only when a column layout
        # actually crosses its breakpoint, including nested descriptions.
        self.description_layouts.append((self.app.preview.viewport().width() - available + minimum, stacked))
        prior = self._description_context
        nested = prior is not None
        self._description_context = (stacked, marker_width, term_width, available)
        rows = []
        try:
            for i, item in enumerate(items):
                number = ordered + i if ordered is not None else None
                self._description_number = number
                rows.append(self.render(item))
        finally:
            self._description_context = prior
        # A nested table lines up with its term instead of dropping below it.
        margins = ' style="margin-top:0px; margin-bottom:0px;"' if nested else ''
        return (f'<table class="description-list" width="100%" border="0" cellspacing="0" cellpadding="0"{margins}>'
                + ''.join(rows) + '</table>')

    def description_row(self, element, children, tick):
        stacked, marker_width, term_width, available = self._description_context
        parts = self.description_parts(element)
        term, body_children = parts if parts else (None, children)
        number = self._description_number
        marker = tick or (str(number) + '.' if number is not None else '•')
        tag = self.render(term).rstrip() if term else ''
        prior_width = self._description_width
        self._description_width = max(1, available - marker_width - (0 if stacked else term_width))
        try:
            body = self.render_children(body_children, inline_first=True).lstrip()
        finally:
            self._description_width = prior_width
        size = self.app.area_font("reading").pointSizeF()
        style = f'font-size:{size:g}pt;'
        p = f'<p style="margin-top:0; margin-bottom:0; font-size:{size:g}pt;">'
        mark = (f'<td width="{marker_width}" valign="top" style="{style}">'
                + f'<p style="margin-top:0; margin-bottom:0; font-size:{size:g}pt; -qt-user-state:{DESCRIPTION_BLOCK_STATE};">'
                + marker + '</p></td>')
        body = f'<div style="font-size:{size:g}pt; margin-top:0; margin-bottom:0;">' + body + '</div>'
        if term is None:
            return '<tr>' + mark + f'<td colspan="{1 if stacked else 2}" valign="top" style="{style}">' + body + '</td></tr>'
        if stacked:
            return '<tr>' + mark + f'<td valign="top" style="{style}">' + p + tag + '</p>' + body + '</td></tr>'
        return ('<tr>' + mark + f'<td width="{term_width}" valign="top" style="{style}">'
                + p + tag + '</p></td>' + f'<td valign="top" style="{style}">' + body + '</td></tr>')

    def reading_list(self, element):
        items = [child for child in element.children if child.kind == "list_item"]
        first = items[0] if items else None
        ordered = re.match(r"[ \t]*(\d+)[.)](?:[ \t]|(?=\[))", first.text) if first else None
        tag = "ol" if ordered else "ul"
        start = int(ordered[1]) if ordered else None
        # Lists inside a term list's body are tables too: Qt drops the marker
        # of a list that opens a table cell, and this keeps markers aligned.
        if "list_item" not in self.app.renderers.items and (
                self._description_context is not None or any(self.description_parts(e) for e in items)):
            return self.description_table(items, start)
        attr = f' start="{start}"' if start is not None and start != 1 else ''
        bullets = False
        if not ordered and items and all(any(c.kind == "checkbox" for c in item.children) for item in items):
            # The box is the marker; a bullet beside it is noise.
            attr = ' style="list-style-type:none; margin-left:-14px"'
        elif not ordered:
            # Qt centres its drawn bullet on the whole line box, which sits
            # above the text. A bullet character shares the text's baseline.
            attr = ' style="list-style-type:none; margin-left:-14px"'
            bullets = True
        prior_width, prior_context = self._description_width, self._description_context
        prior_bullets = getattr(self, "_text_bullets", False)
        self._description_width = max(1, prior_width - 40)
        self._description_context = None
        self._text_bullets = bullets
        try:
            return f'<{tag}{attr}>' + self.children(element) + f'</{tag}>'
        finally:
            self._description_width, self._description_context = prior_width, prior_context
            self._text_bullets = prior_bullets

    def bullet_hang(self):
        """Width of the bullet and its gap, for a hanging indent."""
        return QFontMetricsF(self.app.area_font("reading")).horizontalAdvance("•\u00a0\u00a0\u00a0")

    def default(self, e):
        kind = e.kind
        if kind in ("document", "section", "zeroth_section"):
            return self.children(e)
        if kind == "heading":
            return self.heading(e)
        if kind in ("blank_line", "comment", "comment_block", "comment_keyword"):
            return ""
        if kind == "paragraph":
            body = self.inline(e)
            if "<img " in body:
                # Prose line spacing would add 45% of the image height below it.
                return '<p style="line-height:100%;">' + body + "</p>"
            return "<p>" + body + "</p>"
        if kind in ("plain_text", "plain_link"):
            return linkify(self.visible(e.start, e.end))
        if kind in ("code_content", "newline", "link_path", "tag", "completion_counter", "completion_counter_value"):
            return esc(e.text).replace("\n", " ")
        if kind == "line_break":
            return "<br>"
        styles = {"bold": "b", "italic": "i", "underline": "u", "strike_through": "s", "strikethrough": "s", "code": "code", "verbatim": "code"}
        if kind in styles:
            tag = styles[kind]
            return f'<{tag}>' + (esc(e.text[1:-1]) if kind in ("code", "verbatim") else self.children(e)) + f'</{tag}>'
        if kind == "regular_link":
            m = re.match(r"\[\[([^\]]+)\](?:\[([\s\S]*)\])?\]", e.text)
            if not m:
                return esc(e.text)
            image = None if m[2] else self.image(e)
            if image:
                path, width, height = image
                wanted = self._image_width or width
                margin = self.viewport_width - self._description_width if self._description_width > 1 else None
                self.image_widths.append((wanted, margin, height / width))
                shown = fitted(wanted, self._description_width)
                source = QUrl.fromLocalFile(str(path)).toString(QUrl.ComponentFormattingOption.FullyEncoded)
                return (f'<img src="{esc(source, quote=True)}" width="{shown}"'
                        f' height="{max(1, round(height * shown / width))}">')
            # Click handler only opens http(s), mailto, and ordinary file links.
            return f'<a href="{esc(m[1], quote=True)}">{esc(m[2] or m[1])}</a>'
        if kind == "special_keyword":
            text = self.visible(e.start, e.end)
            m = re.match(r"[ \t]*#\+(\w+):[ \t]*(.*)", text, re.S)
            name, value = (m[1].upper(), m[2].strip()) if m else ("", text.strip())
            if name == "TITLE":
                return "<h1>" + esc(value) + "</h1>"
            if name == "SUBTITLE" and value:
                return f'<p style="font-size:{self.app.area_font("reading").pointSizeF() * 13 / 11:g}pt; color:{self.app.theme.get("colors.muted")}">' + esc(value) + "</p>"
            if name in ("AUTHOR", "DATE", "EMAIL") and value:
                return '<p class="muted">' + esc(value) + "</p>"
            if name in SETTING_KEYWORDS or name.startswith(SETTING_PREFIXES):
                return ""
            return '<pre class="muted">' + esc(text) + "</pre>"
        if kind in ("property_drawer", "logbook_drawer", "results_keyword"):
            # Org's export hides properties, logbooks and #+RESULTS: labels.
            return ""
        if kind == "caption_keyword":
            m = re.match(r"[ \t]*#\+CAPTION:[ \t]*(.*)", self.visible(e.start, e.end), re.I | re.S)
            caption = m[1].strip() if m else ""
            return '<p class="muted"><i>' + esc(caption) + "</i></p>" if caption else ""
        if kind in ("drawer", "dynamic_block"):
            return self.render_children([c for c in e.children if c.kind not in ("drawer_name", "dynamic_block_name")])
        if kind == "fixed_width":
            values = [c.text for c in e.children if c.kind == "fixed_width_value"]
            return ("<pre>" + "\n".join(self.marker(e.line + i) + esc(value) for i, value in enumerate(values))
                    + "</pre>")
        if kind in ("quote_block", "special_block"):
            bar = self.app.theme.get("colors.accent", self.app.theme.get("colors.border"))
            label = ""
            if kind == "special_block":
                m = re.match(r"[ \t]*#\+begin_(\S+)", e.text, re.I)
                label = f'<p class="muted">{esc(m[1].upper())}</p>' if m else ""
            body = self.render_children(e.children)
            return (label + '<table width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-top:6px; margin-bottom:10px;">'
                    + f'<tr><td width="3" bgcolor="{bar}"></td><td style="padding-left:14px;">' + body + "</td></tr></table>")
        if kind == "center_block":
            body = self.render_children(e.children)
            return re.sub(r"<p(?=[ >])", '<p align="center"', body)
        if kind == "verse_block":
            lines = e.text.split("\n")[1:]
            while lines and not re.match(r"[ \t]*#\+end_verse", lines[-1], re.I):
                lines.pop()
            rows = []
            for index, line in enumerate(lines[:-1]):
                indent = len(line) - len(line.lstrip(" "))
                rows.append(self.marker(e.line + 1 + index) + "&nbsp;" * indent + esc(line.strip()))
            return "<p>" + "<br>".join(rows) + "</p>"
        if kind == "footnote_reference":
            label = next((c.text for c in e.children if c.kind == "fn_label"), e.text.strip("[]").split(":", 1)[-1])
            return f"<sup>{esc(label)}</sup>"
        if kind == "planning":
            return '<p class="planning">' + esc(planning_text(e.text)) + "</p>"
        if kind == "timestamp":
            return '<span class="muted">' + esc(e.text) + "</span>"
        if kind == "list":
            return self.reading_list(e)
        if kind == "list_item":
            children = [c for c in e.children if c.kind not in ("unordered_bullet", "ordered_bullet", "counter", "checkbox")]
            checkbox = next((c for c in e.children if c.kind == "checkbox"), None)
            tick = ""
            if checkbox:
                checked = "X" in checkbox.text.upper()
                tick = f'<a href="ninemacs:check:{e.line}">{"☑" if checked else "☐"}</a> '
            if self._description_context is not None:
                return self.description_row(e, children, tick)
            body = self.render_children(children, inline_first=True)
            if getattr(self, "_text_bullets", False):
                hang = self.bullet_hang()
                marker = tick or f'<span style="color:{self.app.theme.get("colors.muted")}">•</span>&nbsp;&nbsp;&nbsp;'
                return f'<li style="text-indent:-{hang:.1f}px; margin-left:{hang:.1f}px">' + marker + body + "</li>"
            return "<li>" + tick + body + "</li>"
        if kind == "item_tag":
            separator = e.text.rfind("::")
            term = replace(e, end=e.start + separator, text=e.text[:separator])
            color = self.app.theme.get("reading.description_term", self.app.theme.get("colors.foreground"))
            return f'<b style="color:{color}">' + self.inline(term).rstrip() + '</b> '
        if kind == "indent":
            return "".join(self.render(c) for c in e.children if c.kind != "whitespace")
        if kind == "org_table":
            first_rule = next((i for i, row in enumerate(e.children)
                               if any(c.kind == "table_rule" for c in row.children)), -1)
            rows = [self.render(replace(row, attrs={**row.attrs, "reading_header": i < first_rule}))
                    if row.kind == "table_row" else self.render(row)
                    for i, row in enumerate(e.children)]
            return '<table class="org-table" cellspacing="0" cellpadding="9" border="1">' + "".join(rows) + "</table>"
        if kind == "table_row":
            cells = [c for c in e.children if c.kind == "table_cell"]
            background = self.app.theme.get("reading.table_header_background", self.app.theme.get("colors.panel"))
            attributes = f' bgcolor="{background}"' if e.attrs.get("reading_header") else ""
            return "<tr>" + "".join(f"<td{attributes}>" + self.inline(c).strip() + "</td>" for c in cells) + "</tr>" if cells else ""
        if kind == "horizontal_rule":
            color = self.app.theme.get("reading.rule_color", self.app.theme.get("colors.border"))
            return self.marker(e.line) + f'<hr width="100%" style="background-color:{color};">'
        if kind in ("src_block", "example_block", "export_block"):
            language = next((c.text for c in e.children if c.kind in ("language", "export_backend")), "text")
            body_element = next((c for c in e.children if c.kind in ("src_block_body", "example_block_body",
                                                                     "export_block_body")), e)
            body = body_element.text
            body = re.sub(r"^(\s*),(?=\*|#\+|,\*|,#\+)", r"\1", body, flags=re.M)
            try:
                dark = QColor(self.app.theme.get("colors.background")).lightnessF() < 0.5
                style = self.app.theme.get("reading.syntax_style", "monokai" if dark else "friendly")
                if style == "theme":
                    from .highlighting import reading_style
                    if language not in self._reading_styles:
                        self._reading_styles[language] = reading_style(self.app.theme, language)
                    style = self._reading_styles[language]
                formatted = highlight(body, get_lexer_by_name(language), HtmlFormatter(noclasses=True, nowrap=True, style=style))
            except ClassNotFound:
                formatted = esc(body)
            # Qt ignores CSS padding on <pre>. Import a text frame, then let
            # NumberedBrowser apply native frame padding before mapping lines.
            background = self.app.theme.get("colors.codebg")
            return ('<p class="muted">' + self.marker(e.line) + esc("EXAMPLE" if kind == "example_block" else
                "EXPORT " + next((c.text for c in e.children if c.kind == "export_backend"), "").upper()
                if kind == "export_block" else language.upper())
                    + f'</p><table style="-qt-table-type:frame;" border="0" cellspacing="0" width="100%" bgcolor="{background}">'
                    + f'<tr><td><pre style="margin-top:0; margin-bottom:0; -qt-user-state:{SOURCE_BLOCK_STATE};">'
                    + self.numbered_pre(formatted.rstrip("\n"), body_element.line)
                    + '</pre></td></tr></table>')
        # Unknown structures are visible verbatim. Rendering never executes source blocks.
        rows, offset = [], e.start
        for index, line in enumerate(e.text.split("\n")):
            if not any(a <= offset < b and offset + len(line) <= b for a, b in self.app.parser.comment_ranges):
                rows.append(self.marker(e.line + index) + esc(self.visible(offset, offset + len(line))))
            offset += len(line) + 1
        return "<pre>" + "\n".join(rows) + "</pre>" if rows else ""

    def document(self, root):
        t = self.app.theme
        font = self.app.area_font("reading")
        family = json.dumps(font.family(), ensure_ascii=False)
        size = font.pointSizeF()
        # Code uses the Editor (source) font family, sized to the Read text.
        code_family = json.dumps(self.app.area_font("editor").family(), ensure_ascii=False)
        return f'''<html><head><style>
body {{ color:{t.get('colors.foreground')}; font-family:{family}; font-size:{size:g}pt; }}
h1 {{ font-size:{size*26/11:g}pt; font-weight:600; color:{t.get('colors.foreground')}; margin-top:6px; margin-bottom:6px; }}
h2 {{ font-size:{size*19/11:g}pt; font-weight:600; margin-top:30px; margin-bottom:10px; color:{t.get('org.heading')}; }}
h3 {{ font-size:{size*15/11:g}pt; font-weight:600; margin-top:22px; margin-bottom:8px; color:{t.get('colors.foreground')}; }}
h4,h5,h6 {{ font-size:{size*12.5/11:g}pt; font-weight:600; margin-top:18px; margin-bottom:6px; color:{t.get('colors.foreground')}; }}
p {{ margin-top:0px; margin-bottom:12px; line-height:125%; }}
.planning {{ color:{t.get('colors.muted')}; font-size:{size*9.5/11:g}pt; margin-top:-4px; margin-bottom:10px; }}
a {{ color:{t.get('org.link')}; text-decoration:none; }}
code {{ color:{t.get('org.code')}; font-family:{code_family}, monospace; }}
pre {{ font-family:{code_family}, monospace; background-color:{t.get('colors.codebg')}; font-size:{size*10/11:g}pt; white-space:pre-wrap; }}
.muted {{ color:{t.get('colors.muted')}; font-size:{size*10/11:g}pt; }}
td {{ border-color:{t.get('colors.border')}; }}
.org-table td {{ font-size:{size*10/11:g}pt; }}
li {{ margin-bottom:6px; line-height:120%; }}
</style></head><body>{self.render(root)}</body></html>'''
