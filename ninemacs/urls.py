"""Plain web URLs shared by source highlighting, hit testing, and rendering."""
import html
import re

URL = re.compile(r"(?<![\w@])(?:https?://|www\.)[^\s<>\[\]\"']+", re.I)


def protected_ranges(text):
    from .org_actions import block_ranges
    ranges = block_ranges(text)
    ranges += [(m.start(), m.end()) for m in re.finditer(r"\[\[[^\n]*?\]\]|(?<!\S)([~=])[^\n]*?\1(?=\s|[.,;:!?)]|$)", text)]
    return ranges


def urls(text, protected=()):
    for match in URL.finditer(text):
        start, end = match.span()
        # Sentence punctuation is not part of the link. Keep balanced URL
        # parentheses, such as Wikipedia article names.
        while end > start:
            char = text[end - 1]
            value = text[start:end]
            if char in ".,;:!?" or char in ")}" and value.count(char) > value.count({")": "(", "}": "{"}[char]):
                end -= 1
            else:
                break
        if end > start and not any(a < end and start < b for a, b in protected):
            yield start, end, text[start:end]


def target(value):
    return "https://" + value if value.lower().startswith("www.") else value


def linkify(text):
    result, position = [], 0
    for start, end, value in urls(text):
        result.append(html.escape(text[position:start]).replace("\n", " "))
        result.append(f'<a href="{html.escape(target(value), quote=True)}">{html.escape(value)}</a>')
        position = end
    result.append(html.escape(text[position:]).replace("\n", " "))
    return "".join(result)
