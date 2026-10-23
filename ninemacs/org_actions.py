"""Undoable Org paragraph filling and context-sensitive entry insertion."""
import re
import unicodedata
from PySide6.QtGui import QTextCursor
from .editing import Text, utf16
from .lists import ITEM

LIST = ITEM


def width(text):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in ('W','F') else 1 for c in text.expandtabs(8))


def wrap(text, column, initial='', subsequent=''):
    # Keep complete Org links/code spans atomic, including spaces in their labels.
    words = re.findall(r'\[\[[^\n]*?\]\]|(?<!\S)[=~][^\n]*?[=~](?=\s|$)|\S+', text)
    lines, line, prefix = [], initial, initial
    for word in words:
        separator = ' ' if line != prefix else ''
        if line != prefix and width(line + separator + word) > column:
            lines.append(line)
            prefix, line = subsequent, subsequent + word
        else:
            line += separator + word
    if line != prefix or not lines:
        lines.append(line)
    return '\n'.join(lines)


def filled(text, column, initial=None, subsequent=None, comment=False):
    ending = '\n' if text.endswith('\n') else ''
    lines = text.rstrip('\n').split('\n')
    if initial is None:
        initial = re.match(r'[ \t]*', lines[0])[0]
    if subsequent is None:
        subsequent = initial
    lines[0] = lines[0][len(initial):]
    if comment:
        lines[1:] = [re.sub(r'^[ \t]*#[ \t]?', '', line) for line in lines[1:]]
    # Explicit Org hard line breaks remain boundaries, rather than ordinary spaces.
    result, group, prefix = [], [], initial
    for line in lines:
        group.append(line.strip())
        if line.rstrip().endswith('\\\\'):
            result.append(wrap(' '.join(group), column, prefix, subsequent))
            group, prefix = [], subsequent
    if group:
        result.append(wrap(' '.join(group), column, prefix, subsequent))
    return '\n'.join(result) + ending


def line_start(text, point):
    return text.rfind('\n', 0, point) + 1


def remap(point, edits, original):
    shift = 0
    for a,b,value in edits:
        if point < a:
            break
        if point >= b:
            shift += len(value) - (b-a)
            continue
        count = sum(not c.isspace() for c in original[a:point])
        mapped = 0
        while mapped < len(value) and count:
            count -= not value[mapped].isspace()
            mapped += 1
        return a + shift + mapped
    return point + shift


def apply_edits(app, edits, caret=None):
    source = Text(app.editor)
    original, anchor, point = source.value, source.anchor, source.position
    edits = sorted((a,b,value) for a,b,value in edits if original[a:b] != value)
    if not edits:
        return
    cursor = app.editor.textCursor()
    cursor.beginEditBlock()
    for a,b,value in reversed(edits):
        cursor.setPosition(utf16(original,a))
        cursor.setPosition(utf16(original,b),QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(value)
    if caret is None:
        source.select(remap(anchor,edits,original), remap(point,edits,original))
    else:
        source.select(caret,caret)
        app.editing.marks.pop(app.editor,None)
    from .lists import statistics
    from .tabs import replace_edits
    replace_edits(app.editor, statistics(app.editor.toPlainText()))
    cursor.endEditBlock()
    app.refresh_document(update_hidden=False)
    app.editor.setFocus()


def align_table(text):
    indent = re.match(r'[ \t]*',text)[0]
    lines = text.rstrip('\n').split('\n')
    rows=[]
    for line in lines:
        body=line.strip().strip('|')
        separator=bool(re.fullmatch(r'[-+:| \t]+',body))
        cells=body.split('+') if separator else body.split('|')
        rows.append((separator,[cell.strip() for cell in cells]))
    count=max(len(cells) for _,cells in rows)
    sizes=[max([width(cells[i]) for sep,cells in rows if not sep and i<len(cells)]+[1]) for i in range(count)]
    result=[]
    for sep,cells in rows:
        cells += ['']*(count-len(cells))
        if sep:
            chunks=[]
            for size,cell in zip(sizes,cells):
                chunk='-'*(size+2)
                if cell.startswith(':'):chunk=':'+chunk[1:]
                if cell.endswith(':'):chunk=chunk[:-1]+':'
                chunks.append(chunk)
            result.append(indent+'|'+'+'.join(chunks)+'|')
        else:
            result.append(indent+'| '+' | '.join(cell+' '*(size-width(cell)) for cell,size in zip(cells,sizes))+' |')
    return '\n'.join(result)+('\n' if text.endswith('\n') else '')


def block_ranges(text, names=None):
    ranges=[]
    for match in re.finditer(r'^[ \t]*#\+BEGIN_([A-Za-z0-9_]+)\b.*$',text,re.M|re.I):
        name=match[1].upper()
        if names is not None and name not in names:
            continue
        end=re.search(r'^[ \t]*#\+END_'+re.escape(name)+r'\b.*(?:\n|$)',text[match.end():],re.M|re.I)
        ranges.append((match.start(),match.end()+end.end() if end else len(text)))
    return ranges


def filled_item(content, column, marker):
    prefix = marker[0]
    description = re.match(r'[^\n]*? :: ', content[len(prefix):])
    if description:
        prefix += description[0]
    # Org continuation lines align after the bullet and its whitespace.
    # Checkboxes, counter overrides and description tags stay on the first line.
    continuation = ' ' * width(content[:marker.end('space')])
    return filled(content, column, prefix, continuation)


def fill_paragraph(app):
    if app.editor.isReadOnly():
        return
    app._ensure_org_parsed()
    source=Text(app.editor);text=source.value
    column=max(20,int(app.editor.fill_column))
    candidates=[]
    elements=app.parser.elements
    protected=block_ranges(text,{'SRC','EXPORT','VERSE'})
    for element in elements:
        if any(a<=element.start<b for a,b in protected):
            continue
        a,b=element.start,element.end
        start=line_start(text,a)
        if not text[start:a].strip():a=start
        if element.kind=='list_item':
            # Fill the item's first paragraph without absorbing its nested list.
            end=next((line_start(text,c.start) for c in element.children if c.kind=='list'),b)
            blank=re.search(r'\n[ \t]*\n',text[a:end])
            if blank:end=a+blank.start()+1
            content=text[a:end];match=LIST.match(content)
            if match:
                candidates.append((a,end,filled_item(content,column,match)))
        elif element.kind=='paragraph':
            candidates.append((a,b,filled(text[a:b],column)))
        elif element.kind=='org_table':
            candidates.append((a,b,align_table(text[a:b])))
        elif element.kind=='comment':
            # Adjacent comment lines form one fillable comment paragraph.
            if candidates and candidates[-1][3:] == ('comment',) and candidates[-1][1]==a:
                prior=candidates.pop();a=prior[0]
            prefix=re.match(r'[ \t]*#[ \t]?',text[a:b])[0]
            candidates.append((a,b,filled(text[a:b],column,prefix,prefix,comment=True),'comment'))
        elif element.kind in ('example_block_body','comment_block_body'):
            for match in re.finditer(r'[^\n]+(?:\n(?![ \t]*\n)[^\n]+)*\n?',text[a:b]):
                c,d=a+match.start(),a+match.end()
                candidates.append((c,d,filled(text[c:d],column)))
    # Recover valid nested items omitted by the grammar at an incomplete EOF.
    rows=text.splitlines(keepends=True);offset=0
    item_lines={e.line for e in elements if e.kind=='list_item'}
    for row,line in enumerate(rows):
        match=LIST.match(line)
        if match and row not in item_lines and not re.match(r'^\*+\s',line) and not any(a<=offset<b for a,b in protected):
            end=offset+len(line)
            for continuation in rows[row+1:]:
                indentation=width(re.match(r'[ \t]*',continuation)[0])
                if not continuation.strip() or LIST.match(continuation) or indentation<=width(match['indent']):
                    break
                end+=len(continuation)
            content=text[offset:end]
            candidates.append((offset,end,filled_item(content,column,match)))
        offset+=len(line)
    # Prefer the complete list paragraph to overlapping continuation paragraphs.
    candidates.sort(key=lambda e:(e[0],-e[1]))
    disjoint=[]
    for candidate in candidates:
        a,b,value=candidate[:3]
        if not disjoint or a>=disjoint[-1][1]:disjoint.append((a,b,value))
    low,high=source.selection
    edits=[e for e in disjoint if e[0]<high and e[1]>low] if low!=high else [e for e in disjoint if e[0]<=source.position<e[1] or source.position==len(text)==e[1]]
    apply_edits(app,edits)


def meta_return(app, todo=False):
    if app.editor.isReadOnly():
        return
    app._ensure_org_parsed()
    source=Text(app.editor);text=source.value;point=source.position
    # Never interpret example/code contents as actual Org headings or list items.
    if any(a<=point<b for a,b in block_ranges(text)) or any(e.start<=point<e.end and (e.kind.endswith('_block') or e.kind in ('org_table','property_drawer')) for e in app.parser.elements):
        return
    block=app.editor.textCursor().block();a=line_start(text,point)
    b=text.find('\n',a);b=len(text) if b<0 else b
    line=text[a:b];column=point-a
    heading=next((h for h in app.parser.headings if h.line==block.blockNumber()),None)
    item=next((e for e in reversed(app.parser.elements) if e.kind=='list_item' and (e.start<=point<e.end or point==len(text)==e.end)),None)
    match=LIST.match(line) if not heading else None
    if not match and item:
        item_start=line_start(text,item.start)
        match=LIST.match(text[item_start:])
    if not match and not heading:
        # Incomplete final items can be absent from the incremental grammar.
        indentation=width(re.match(r'[ \t]*',line)[0])
        if indentation:
            for prior in reversed(text[:a].splitlines()):
                if not prior.strip() or re.match(r'^\*+\s',prior):
                    break
                candidate=LIST.match(prior)
                if candidate and width(candidate['indent'])<indentation:
                    match=candidate
                    break
    above=column==0
    renumber=[]
    if match:
        bullet=match['bullet'];indent=match['indent']
        numeric=re.match(r'(\d+)([.)])$',bullet)
        first_line=LIST.match(line)
        # A cursor in the marker is also safely treated as insertion above.
        above=above or bool(first_line and column<len(first_line[0]))
        if numeric:
            number=int(numeric[1]);bullet=str(number+(0 if above else 1))+numeric[2]
            current_item=item or next((e for e in app.parser.elements if e.kind=='list_item' and e.line==block.blockNumber()),None)
            parent=next((e for e in app.parser.elements if e.kind=='list' and any(c is current_item for c in e.children)),None)
            if parent:
                for sibling in parent.children:
                    if sibling.kind!='list_item' or sibling.start<= (current_item.start if current_item else point):continue
                    sibling_start=line_start(text,sibling.start)
                    marker=LIST.match(text[sibling_start:])
                    if marker and re.fullmatch(r'\d+[.)]',marker['bullet']):
                        start=sibling_start+marker.start('bullet');end=sibling_start+marker.end('bullet')
                        renumber.append((start,end,str(int(marker['bullet'][:-1])+1)+marker['bullet'][-1]))
            if above and first_line:
                x,y=first_line.span('bullet')
                line=line[:x]+str(number+1)+numeric[2]+line[y:]
        prefix=indent+bullet+' '+('[ ] ' if todo or match['checkbox'] else '')
        content_start=len(first_line[0]) if first_line else len(re.match(r'[ \t]*',line)[0])
    else:
        level=heading.attrs['level'] if heading else (app.heading_at(block.blockNumber()).attrs['level'] if app.heading_at(block.blockNumber()) else 1)
        state=next((s for s in app.parser.todo_states if s not in app.parser.done_states),'TODO')
        state = state if todo else (heading.attrs['todo'] if heading else '')
        prefix='*'*level+' '+(state+' ' if state else '')
        content_start=len(re.match(r'^\*+[ \t]+',line)[0]) if heading else 0
        if heading and heading.attrs['todo']:content_start+=len(heading.attrs['todo'])+1
        above=above or bool(heading and column<content_start)
    if above:
        value=prefix+'\n'+line;caret=a+len(prefix)
    elif column>=len(text[a:b]):
        value=line+'\n'+prefix;caret=a+len(line)+1+len(prefix)
    else:
        left=line[:column].rstrip();tail=line[column:].lstrip()
        value=left+'\n'+prefix+tail;caret=a+len(left)+1+len(prefix)
    apply_edits(app,[(a,b,value)]+renumber,caret)
