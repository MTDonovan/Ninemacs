"""Resizable sidebar boundary with a quiet, theme-aware drag affordance."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSplitter, QSplitterHandle


class SidebarHandle(QSplitterHandle):
    def __init__(self, orientation, splitter):
        super().__init__(orientation, splitter)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setToolTip("Drag to resize sidebar")
        self.setAccessibleName("Resize sidebar")
        self.dragging = False

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.dragging = False
        self.update()

    def paintEvent(self, event):
        theme = self.splitter().app.theme
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.get("colors.panel")))
        active = self.underMouse() or self.dragging
        line = QColor(theme.get("colors.accent" if active else "colors.border"))
        line.setAlpha(150 if active else 100)
        painter.setPen(QPen(line, 1))
        x = self.width() / 2
        painter.drawLine(int(x), 0, int(x), self.height())
        grip = QColor(theme.get("colors.accent" if active else "colors.muted"))
        grip.setAlpha(210 if active else 95)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grip)
        height = min(36, self.height())
        painter.drawRoundedRect(QRectF(x - 1, (self.height() - height) / 2, 2, height), 1, 1)


class SidebarSplitter(QSplitter):
    def __init__(self, app):
        super().__init__(Qt.Orientation.Horizontal, app)
        self.app = app
        self.setObjectName("sidebarSplitter")
        self.setHandleWidth(8)
        self.setChildrenCollapsible(False)
        self.setOpaqueResize(True)

    def createHandle(self):
        return SidebarHandle(self.orientation(), self)
