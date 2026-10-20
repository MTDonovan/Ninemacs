"""Org comments as source ranges; literal blocks keep their original contents."""
import re


def comment_ranges(text, todo_states=()):
    ranges, blocks, headings = [], [], []
    block = None
    offset = 0
    for line in text.splitlines(keepends=True):
        value = line.rstrip("\r\n")
        if block:
            name, start = block
            if value.strip(" \t").upper() == "#+END_" + name:
                if name == "COMMENT":
                    ranges.append((start, offset + len(line)))
                    blocks.append((start, offset + len(line)))
                block = None
        else:
            stripped = value.lstrip(" \t")
            begin = re.match(r"^[ \t]*#\+BEGIN_(SRC|EXAMPLE|EXPORT|COMMENT)\b", value, re.I) if stripped.startswith("#+") else None
            if begin:
                block = (begin[1].upper(), offset)
            else:
                if stripped.startswith("#") and (len(stripped) == 1 or stripped[1] in " \t"):
                    ranges.append((offset, offset + len(line)))
                heading = re.match(r"^(\*+)[ \t]+(.*)$", value) if value.startswith("*") else None
                if heading:
                    title = heading[2]
                    # TODO keywords may be separated by tabs as well as spaces.
                    words = title.split(None, 1)
                    if words and words[0] in todo_states:
                        title = words[1] if len(words) > 1 else ""
                    title = re.sub(r"^\[#[A-Z0-9]+\][ \t]*", "", title)
                    commented = bool(re.match(r"COMMENT(?:[ \t]|$)", title))
                    headings.append((offset, len(heading[1]), commented))
                if "@@comment:" in value:
                    literal = [m.span() for m in re.finditer(r"(?<!\S)([~=])[^\n]*?\1(?=\s|[.,;:!?)]|$)", value)]
                    ranges.extend((offset + m.start(), offset + m.end())
                                  for m in re.finditer(r"@@comment:.*?@@", value)
                                  if not any(a <= m.start() < b for a, b in literal))
        offset += len(line)
    if block and block[0] == "COMMENT":
        ranges.append((block[1], len(text)))
        blocks.append((block[1], len(text)))
    for index, (start, level, commented) in enumerate(headings):
        if commented:
            end = next((point for point, depth, _ in headings[index + 1:] if depth <= level), len(text))
            ranges.append((start, end))
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged, blocks


def visible_text(text, start, end, ranges):
    out, point = [], start
    for a, b in ranges:
        if b <= point:
            continue
        if a >= end:
            break
        out.append(text[point:min(a, end)])
        point = min(end, b)
    out.append(text[point:end])
    return "".join(out)
