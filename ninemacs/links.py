"""Org link targets: parse a link and find the line it points to.

Pure text functions, shared by Read-view clicks, Ctrl+click in Write view and
C-c C-o. They cover the internal link forms Org users rely on:

  [[*Heading]]                 heading by title
  [[#custom-id]]               heading by :CUSTOM_ID:
  [[id:UUID]]                  heading by :ID: (this file, open buffers, siblings)
  [[file:x.org::*Heading]]     any of the searches below in another file
  [[file:x.org::42]]           line number
  [[file:x.org::/regexp/]]     regular expression
  [[file:x.org::text]]         <<target>>, #+NAME:, heading title, then text
  [[target]]                   <<target>>, #+NAME: or heading title here,
                               else a file of that name
"""
from dataclasses import dataclass
import re

EXTERNAL = ("http", "https", "mailto", "ftp", "news")
SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]+):(?!:)")
BRACKET = re.compile(r"\[\[((?:[^\]\\]|\\.)+)\](?:\[([^\]]*)\])?\]")
HEADING = re.compile(r"^(\*+)[ \t]+(.*?)[ \t]*$")
TODO_LINE = re.compile(r"^[ \t]*#\+(?:SEQ_|TYP_)?TODO:[ \t]*(.*)$", re.I | re.M)


@dataclass
class Link:
    kind: str           # external, file, heading, custom_id, id, fuzzy, unsupported
    target: str = ""    # URL, path, heading title, id, or fuzzy text
    search: str = ""    # file links: text after ::


def parse(raw):
    raw = raw.strip()
    scheme = SCHEME.match(raw)
    name = scheme[1].lower() if scheme else ""
    if name == "file" or name.startswith("file+"):
        rest = raw[scheme.end():]
        path, _, search = rest.partition("::")
        return Link("file", path, search)
    if name == "id":
        return Link("id", raw[scheme.end():])
    if name in EXTERNAL:
        return Link("external", raw)
    if name and not re.match(r"^[A-Za-z]:[\\/]", raw):
        return Link("unsupported", name)
    if raw.startswith("*"):
        return Link("heading", raw[1:])
    if raw.startswith("#"):
        return Link("custom_id", raw[1:])
    if "::" in raw:
        path, _, search = raw.partition("::")
        return Link("file", path, search)
    if re.match(r"^(?:[A-Za-z]:[\\/]|[\\/]|\.\.?[\\/]|~)", raw):
        return Link("file", raw)
    return Link("fuzzy", raw)


def todo_words(text, defaults=()):
    words = set(defaults) | {"TODO", "DONE"}
    for match in TODO_LINE.finditer(text):
        words.update(part.split("(", 1)[0] for part in match[1].split() if part != "|")
    return words


def heading_title(line, todo):
    """A heading's title as Org compares it: no TODO, priority, cookies or tags."""
    match = HEADING.match(line)
    if not match:
        return None
    title = match[2]
    title = re.sub(r"[ \t]+:[^ \t:]+(?::[^ \t:]+)*:$", "", title)
    first, _, rest = title.partition(" ")
    if first in todo:
        title = rest
    if title.startswith("COMMENT ") or title == "COMMENT":
        title = title[7:].lstrip()
    title = re.sub(r"^\[#.\][ \t]*", "", title)
    title = re.sub(r"[ \t]*\[(?:\d*/\d*|\d*%)\]", "", title)
    return " ".join(title.split())


def _heading_above(lines, row):
    while row >= 0:
        if HEADING.match(lines[row]):
            return row
        row -= 1
    return None


def find_heading(text, title, todo=()):
    want = " ".join(title.split())
    words = todo_words(text, todo)
    rows = [row for row, line in enumerate(text.split("\n")) if heading_title(line, words) == want]
    if rows:
        return rows[0]
    folded = want.casefold()
    return next((row for row, line in enumerate(text.split("\n"))
                 if (heading_title(line, words) or "\0").casefold() == folded), None)


def find_property(text, name, value):
    """The heading row owning a :NAME: value property (or row 0 for a file property)."""
    lines = text.split("\n")
    pattern = re.compile(r"^[ \t]*:" + re.escape(name) + r":[ \t]+" + re.escape(value.strip()) + r"[ \t]*$", re.I)
    for row, line in enumerate(lines):
        if pattern.match(line):
            heading = _heading_above(lines, row)
            return 0 if heading is None else heading
    return None


def find_fuzzy(text, search, todo=(), *, text_search=False):
    """Org's search order for [[text]] and file::text links."""
    lines = text.split("\n")
    target = re.compile(r"<<" + re.escape(search) + r">>", re.I)
    for row, line in enumerate(lines):
        if target.search(line) and not line.lstrip().startswith("#"):
            return row
    name = re.compile(r"^[ \t]*#\+NAME:[ \t]*" + re.escape(search) + r"[ \t]*$", re.I)
    for row, line in enumerate(lines):
        if name.match(line):
            return row
    row = find_heading(text, search, todo)
    if row is not None or not text_search:
        return row
    words = re.compile(r"\s+".join(re.escape(word) for word in search.split()), re.I)
    return next((row for row, line in enumerate(lines) if words.search(line)), None)


def find(text, search, todo=()):
    """Resolve the part of a file link after ::."""
    search = search.strip()
    if not search:
        return 0
    if search.isdigit():
        return max(0, min(int(search) - 1, text.count("\n")))
    if search.startswith("*"):
        return find_heading(text, search[1:], todo)
    if search.startswith("#"):
        return find_property(text, "CUSTOM_ID", search[1:])
    if len(search) > 1 and search.startswith("/") and search.endswith("/"):
        try:
            pattern = re.compile(search[1:-1], re.M)
        except re.error:
            return None
        match = pattern.search(text)
        return text.count("\n", 0, match.start()) if match else None
    return find_fuzzy(text, search, todo, text_search=True)


def bracket_at(text, position):
    """The raw target of the [[link]] containing position, or None."""
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    line = text[start:len(text) if end < 0 else end]
    for match in BRACKET.finditer(line):
        if match.start() <= position - start <= match.end():
            return match[1].replace("\\]", "]").replace("\\[", "[")
    return None
