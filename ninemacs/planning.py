"""CLOSED timestamps for headings that reach a done state, as with Emacs's
org-log-done set to 'time."""
import re
from datetime import datetime
from PySide6.QtGui import QTextCursor

# English day names, as Org writes them regardless of locale.
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
# A planning line holds only CLOSED/DEADLINE/SCHEDULED timestamps.
PLANNING = re.compile(r"^[ \t]*(?:(?:CLOSED|DEADLINE|SCHEDULED):[ \t]*[\[<][^\]>\n]*[\]>][ \t]*)+$")
CLOSED = re.compile(r"CLOSED:[ \t]*\[[^\]\n]*\][ \t]*")


def now():
    return datetime.now()


def closed_stamp(moment=None):
    moment = moment or now()
    return f"CLOSED: [{moment:%Y-%m-%d} {DAYS[moment.weekday()]} {moment:%H:%M}]"


def _line_cursor(block):
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
    return cursor


def update_closed(editor, heading, closed):
    """Add a fresh CLOSED stamp under a heading, or remove it.

    The stamp joins an existing planning line (CLOSED goes first, as in
    Emacs); otherwise it gets its own line right below the heading. Call this
    inside the caller's edit block so one undo reverts the state change too.
    """
    following = heading.next()
    planning = following if following.isValid() and PLANNING.match(following.text()) else None
    if closed:
        stamp = closed_stamp()
        if planning is not None:
            text = planning.text()
            indent = text[:len(text) - len(text.lstrip(" \t"))]
            rest = CLOSED.sub("", text).strip()
            _line_cursor(planning).insertText(indent + stamp + (" " + rest if rest else ""))
        elif following.isValid():
            # Inserting at the next line's start keeps a caret there with its text.
            QTextCursor(following).insertText(stamp + "\n")
        else:
            # The heading ends the document. Keep a caret at its end in place.
            view = editor.textCursor()
            anchor, position = view.anchor(), view.position()
            edit = QTextCursor(heading)
            edit.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            edit.insertText("\n" + stamp)
            view.setPosition(anchor)
            view.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
            editor.setTextCursor(view)
        return
    if planning is None or not CLOSED.search(planning.text()):
        return
    text = planning.text()
    rest = CLOSED.sub("", text).strip()
    if rest:
        _line_cursor(planning).insertText(text[:len(text) - len(text.lstrip(" \t"))] + rest)
        return
    edit = QTextCursor(planning)
    if planning.next().isValid():
        edit.setPosition(planning.next().position(), QTextCursor.MoveMode.KeepAnchor)
    else:
        # Last line: remove the newline before it instead.
        end = _line_cursor(planning).position()
        edit.movePosition(QTextCursor.MoveOperation.PreviousCharacter)
        edit.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    edit.removeSelectedText()
