"""Qt rich text renderer. Override any element renderer through app.renderers."""
import html
import re
import json
from dataclasses import replace
from pygments import highlight
from pygments.lexers import get_lexer_by_name
from pygments.formatters import HtmlFormatter
from pygments.util import ClassNotFound
from PySide6.QtGui import QColor
from .urls import linkify
from .comments import visible_text
from .reading import SOURCE_BLOCK_STATE

esc = html.escape


class Renderer:
    def __init__(self, app):
        self.app = app
        self._reading_styles = {}

    def render(self, element):
        if any(a <= element.start and element.end <= b for a, b in self.app.parser.comment_ranges):
            return ""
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
        out, pending = [], []
        for i, child in enumerate(children):
            if child.kind in ("plain_text", "plain_link", "newline"):
                pending.append(self.visible(child.start, child.end))
                continue
            if pending:
                out.append(linkify("".join(pending))); pending = []
            out.append(self.inline(child) if inline_first and i == 0 and child.kind == "paragraph" else self.render(child))
        if pending:
            out.append(linkify("".join(pending)))
        return "".join(out)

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
        arrow = "▸" if folded else "▾"
        title_nodes = [c for c in e.children if c.line == e.line and c.kind not in ("stars", "todo_keyword", "tags")]
        title = "".join(self.render(c) for c in title_nodes).strip()
        # Dynamic TODO keywords may be plain text in the static grammar.
        todo = e.attrs["todo"]
        if todo and title.startswith(todo + " "):
            title = title[len(todo):].lstrip()
        state = ""
        reading_size = self.app.area_font("reading").pointSizeF()
        if todo:
            color = self.app.theme.get("org.done" if todo in self.app.parser.done_states else "org.todo")
            state = f'&nbsp;<a href="ninemacs:todo:{e.line}" style="color:{color}; font-size:{reading_size:g}pt">{esc(todo)}</a>'
        tags = e.attrs["tags"].strip(":").replace(":", " · ")
        tag_html = f'&nbsp;<span style="font-size:{reading_size * 10 / 11:g}pt; color:{self.app.theme.get("colors.muted")}">{esc(tags)}</span>' if tags else ""
        result = f'<h{level}><a name="line-{e.line}"></a><a href="ninemacs:fold:{e.line}">{arrow}</a> {title}{state}{tag_html}</h{level}>'
        if not folded:
            result += "".join(self.render(c) for c in e.children if c.line > e.line)
        return result

    def default(self, e):
        kind = e.kind
        if kind in ("document", "section", "zeroth_section"):
            return self.children(e)
        if kind == "heading":
            return self.heading(e)
        if kind in ("blank_line", "comment", "comment_block", "comment_keyword"):
            return ""
        if kind == "paragraph":
            return "<p>" + self.inline(e) + "</p>"
        if kind in ("plain_text", "plain_link"):
            return linkify(self.visible(e.start, e.end))
        if kind in ("code_content", "newline", "link_path", "tag", "completion_counter", "completion_counter_value"):
            return esc(e.text).replace("\n", " ")
        styles = {"bold": "b", "italic": "i", "underline": "u", "strike_through": "s", "strikethrough": "s", "code": "code", "verbatim": "code"}
        if kind in styles:
            tag = styles[kind]
            return f'<{tag}>' + (esc(e.text[1:-1]) if kind in ("code", "verbatim") else self.children(e)) + f'</{tag}>'
        if kind == "regular_link":
            m = re.match(r"\[\[([^\]]+)\](?:\[([\s\S]*)\])?\]", e.text)
            if not m:
                return esc(e.text)
            # Click handler only opens http(s), mailto, and ordinary file links.
            return f'<a href="{esc(m[1], quote=True)}">{esc(m[2] or m[1])}</a>'
        if kind == "special_keyword":
            text = self.visible(e.start, e.end)
            m = re.match(r"#\+TITLE:\s*(.*)", text, re.I)
            if m:
                return "<h1>" + esc(m[1]) + "</h1>"
            m = re.match(r"#\+AUTHOR:\s*(.*)", text, re.I)
            if m:
                return '<p class="muted">' + esc(m[1]) + "</p>"
            return '<pre class="muted">' + esc(text) + "</pre>"
        if kind == "planning":
            return '<p class="muted">' + esc(e.text.strip()) + "</p>"
        if kind == "timestamp":
            return '<span class="muted">' + esc(e.text) + "</span>"
        if kind == "list":
            first = next((child for child in e.children if child.kind == "list_item"), None)
            ordered = re.match(r"[ \t]*(\d+)[.)](?:[ \t]|(?=\[))", first.text) if first else None
            tag = "ol" if ordered else "ul"
            start = f' start="{int(ordered[1])}"' if ordered and int(ordered[1]) != 1 else ""
            return f"<{tag}{start}>" + self.children(e) + f"</{tag}>"
        if kind == "list_item":
            children = [c for c in e.children if c.kind not in ("unordered_bullet", "ordered_bullet", "counter", "checkbox")]
            checkbox = next((c for c in e.children if c.kind == "checkbox"), None)
            tick = ""
            if checkbox:
                checked = "X" in checkbox.text.upper()
                tick = f'<a href="ninemacs:check:{e.line}">{"☑" if checked else "☐"}</a> '
            return "<li>" + tick + self.render_children(children, inline_first=True) + "</li>"
        if kind == "item_tag":
            separator = e.text.rfind("::")
            term = replace(e, end=e.start + separator, text=e.text[:separator])
            color = self.app.theme.get("org.description_term", self.app.theme.get("org.heading"))
            punctuation = self.app.theme.get("org.description_separator", self.app.theme.get("colors.muted"))
            return f'<b style="color:{color}">' + self.inline(term).rstrip() + f'</b> <span style="color:{punctuation}">::</span> '
        if kind == "indent":
            return "".join(self.render(c) for c in e.children if c.kind != "whitespace")
        if kind == "org_table":
            first_rule = next((i for i, row in enumerate(e.children)
                               if any(c.kind == "table_rule" for c in row.children)), -1)
            rows = [self.render(replace(row, attrs={**row.attrs, "reading_header": i < first_rule}))
                    if row.kind == "table_row" else self.render(row)
                    for i, row in enumerate(e.children)]
            return '<table cellspacing="0" cellpadding="9" border="1">' + "".join(rows) + "</table>"
        if kind == "table_row":
            cells = [c for c in e.children if c.kind == "table_cell"]
            background = self.app.theme.get("reading.table_header_background", self.app.theme.get("colors.panel"))
            attributes = f' bgcolor="{background}"' if e.attrs.get("reading_header") else ""
            return "<tr>" + "".join(f"<td{attributes}>" + self.inline(c).strip() + "</td>" for c in cells) + "</tr>" if cells else ""
        if kind == "horizontal_rule":
            color = self.app.theme.get("reading.rule_color", self.app.theme.get("colors.border"))
            return self.marker(e.line) + f'<hr width="100%" style="background-color:{color};">'
        if kind == "src_block":
            language = next((c.text for c in e.children if c.kind == "language"), "text")
            body_element = next((c for c in e.children if c.kind == "src_block_body"), e)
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
            return ('<p class="muted">' + self.marker(e.line) + esc(language.upper())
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
        return f'''<html><head><style>
body {{ color:{t.get('colors.foreground')}; font-family:{family}; font-size:{size:g}pt; }}
h1 {{ font-size:{size*26/11:g}pt; font-weight:600; color:{t.get('colors.foreground')}; margin-bottom:8px; }}
h2 {{ font-size:{size*18/11:g}pt; margin-top:24px; color:{t.get('org.heading')}; }}
h3,h4,h5,h6 {{ font-size:{size*13/11:g}pt; margin-top:20px; color:{t.get('org.heading')}; }}
p {{ margin-top:10px; margin-bottom:12px; line-height:145%; }}
a {{ color:{t.get('org.link')}; text-decoration:none; }}
code {{ color:{t.get('org.code')}; font-family:monospace; }}
pre {{ background-color:{t.get('colors.codebg')}; font-size:{size*10/11:g}pt; white-space:pre-wrap; }}
.muted {{ color:{t.get('colors.muted')}; font-size:{size*10/11:g}pt; }}
td {{ border-color:{t.get('colors.border')}; font-size:{size*10/11:g}pt; }}
li {{ margin-bottom:8px; }}
</style></head><body>{self.render(root)}</body></html>'''
