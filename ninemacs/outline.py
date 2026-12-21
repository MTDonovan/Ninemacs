"""The sidebar outline: heading rows with the state and title in theme colours."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QTreeView, QTreeWidget)

from .theme import mix

TODO_ROLE = Qt.ItemDataRole.UserRole + 1    # (keyword, done?) or None
LEVEL_ROLE = Qt.ItemDataRole.UserRole + 2


class OutlineDelegate(QStyledItemDelegate):
    """Draw "KEYWORD  Title" with the keyword in the TODO or done colour.

    Only the keyword is coloured, so a state never looks like a title.
    Titles use the normal text colour (bold at the top level) and are
    muted once finished.
    """

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        # Background, selection and focus come from the stylesheet.
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        theme = self.app.theme
        todo = index.data(TODO_ROLE)
        level = index.data(LEVEL_ROLE) or 1
        rect = QRectF(style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, widget))
        painter.save()
        font = QFont(opt.font)
        title = text
        x = rect.left()
        if todo:
            keyword, done = todo
            title = text[len(keyword):].lstrip()
            bold = QFont(font)
            bold.setWeight(QFont.Weight.Bold)
            bold.setPointSizeF(font.pointSizeF() * 0.85)
            painter.setFont(bold)
            painter.setPen(QColor(theme.get("org.done" if done else "org.todo")))
            painter.drawText(QRectF(x, rect.top(), rect.width(), rect.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, keyword)
            x += QFontMetrics(bold).horizontalAdvance(keyword) + QFontMetrics(font).horizontalAdvance("  ")
        colour = theme.get("colors.foreground")
        if level == 1:
            font.setWeight(QFont.Weight.DemiBold)
        if todo and todo[1]:
            colour = theme.get("colors.muted")   # finished work steps back
        painter.setFont(font)
        painter.setPen(QColor(colour))
        room = QRectF(x, rect.top(), max(0.0, rect.right() - x), rect.height())
        elided = QFontMetrics(font).elidedText(title, Qt.TextElideMode.ElideRight, int(room.width()))
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        painter.restore()


def row_colours(view):
    """(selection, hover) backgrounds, matching the stylesheet's tree rows."""
    theme = getattr(view.window(), "theme", None)
    if theme is None:
        palette = view.palette()
        return palette.highlight().color(), palette.alternateBase().color()
    selection = theme.get("colors.selection", "#808080")
    hover = theme.get("colors.hover") or mix(theme.get("colors.panel"), selection) or selection
    return QColor(selection), QColor(hover)


def paint_branches(view, painter, rect, index):
    """Fill the indentation like the row and draw a thin chevron.

    The stylesheet cannot colour the branch area without Qt dropping its
    arrow, so the tree paints that area itself.
    """
    selection, hover = row_colours(view)
    selected = view.selectionModel() is not None and view.selectionModel().isSelected(index)
    hovered = (view.viewport().underMouse()
               and view.indexAt(view.viewport().mapFromGlobal(QCursor.pos())).row() == index.row()
               and view.indexAt(view.viewport().mapFromGlobal(QCursor.pos())).parent() == index.parent())
    if selected or hovered:
        painter.fillRect(rect, selection if selected else hover)
    if not view.model().hasChildren(index):
        return
    theme = getattr(view.window(), "theme", None)
    colour = QColor(theme.get("colors.muted")) if theme else view.palette().text().color()
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(colour, 1.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    x = rect.right() - view.indentation() / 2 + 1
    y = rect.center().y() + 0.5
    s = 3.5
    if view.isExpanded(index):
        points = [QPointF(x - s, y - s / 2), QPointF(x, y + s / 2), QPointF(x + s, y - s / 2)]
    else:
        points = [QPointF(x - s / 2, y - s), QPointF(x + s / 2, y), QPointF(x - s / 2, y + s)]
    painter.drawPolyline(points)
    painter.restore()


class OutlineTree(QTreeWidget):
    def drawBranches(self, painter, rect, index):
        paint_branches(self, painter, rect, index)


class FileTree(QTreeView):
    def drawBranches(self, painter, rect, index):
        paint_branches(self, painter, rect, index)
