"""Independent, centered document writing and reading columns."""
from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget, QDialog, QVBoxLayout, QLabel, QGridLayout, QCheckBox, QSpinBox, QDialogButtonBox
from .appearance import save_preferences


VIEWS = ("write", "read")
DEFAULTS = {"enabled": False, "width": 80, "margin": 24}


def settings(values=None, *, strict=False):
    values = values if isinstance(values, dict) else {}
    result = {}
    for view in VIEWS:
        supplied = values.get(view, {})
        supplied = supplied if isinstance(supplied, dict) else {}
        result[view] = DEFAULTS.copy()
        for key, value in supplied.items():
            valid = (isinstance(value, bool) if key == "enabled" else
                     type(value) is int and (20 <= value <= 240 if key == "width" else
                                            0 <= value <= 1000 if key == "margin" else False))
            if valid:
                result[view][key] = value
            elif strict:
                raise ValueError(f"Invalid Novelist Mode {view} {key}: {value!r}")
    return result


# Org Read keeps a readable line length even without the novelist column.
READING_COLUMN = {"enabled": True, "width": 80, "margin": 24}


def side_margin(widget, gutter=0):
    options = getattr(widget, "_novelist_options", None)
    if not options or not options["enabled"]:
        if not getattr(widget, "reading_column", False):
            return 0
        options = READING_COLUMN
    # The viewport can temporarily have zero width after a large shrink.
    # Its old margins then overestimate the available space; use the pane.
    scrollbar = widget.verticalScrollBar()
    available = max(1, widget.contentsRect().width() - gutter -
                    (scrollbar.width() if scrollbar.isVisible() else 0))
    char_width = max(1, widget.fontMetrics().averageCharWidth())
    body = options["width"] * char_width + 2 * widget.document().documentMargin()
    # Give space back to the text on small panes instead of squeezing it out.
    limit = max(0, int((available - min(available, char_width * 20)) / 2))
    return min(limit, max(options["margin"], int((available - body) / 2)))


def configure_widget(widget, options):
    if getattr(widget, "_novelist_options", None) != options:
        widget._novelist_options = options.copy()
        widget.update_gutter_width()
    else:
        # Theme changes need a repaint even when column settings are unchanged.
        update_border(widget)


class ColumnBorder(QWidget):
    """A decorative outline that leaves text, selections and clicks untouched."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("novelist-column-border")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):
        widget = self.parentWidget()
        theme = getattr(widget, "theme", None)
        color = QColor(theme.get("colors.border")) if theme else widget.palette().mid().color()
        painter = QPainter(self)
        painter.setPen(color)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


def update_border(widget):
    options = getattr(widget, "_novelist_options", None)
    border = getattr(widget, "_novelist_border", None)
    if not options or not options["enabled"]:
        if border is not None:
            border.hide()
        return
    if border is None:
        border = widget._novelist_border = ColumnBorder(widget)
    viewport = widget.viewport().geometry()
    left = widget.contentsRect().left() + widget.viewportMargins().right()
    border.setGeometry(QRect(left, viewport.top(), max(0, viewport.right() - left + 1), viewport.height()))
    border.show()
    border.raise_()
    border.update()


def configure(app, values, *, persist=False):
    values = settings(values, strict=True)
    if persist and not app.safe_mode:
        preferences = {**app.view_preferences, "novelist": values}
        try:
            save_preferences(app.config_dir / "view.json", preferences)
        except OSError:
            app.apply_novelist_layout()
            raise
        app.view_preferences = preferences
    app.novelist_settings = values
    app.apply_novelist_layout(all_buffers=True)


class NovelistDialog(QDialog):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.previous = settings(app.novelist_settings)
        self.committed = False
        self.setWindowTitle("Novelist Mode · margins and width")
        self.resize(570, 260)
        layout = QVBoxLayout(self)
        label = QLabel("Center document text in each pane. Changes preview immediately.")
        label.setWordWrap(True)
        layout.addWidget(label)
        grid = QGridLayout()
        for column, title in enumerate(("View", "Enabled", "Body width (characters)", "Minimum side margin (px)")):
            grid.addWidget(QLabel(title), 0, column)
        self.controls = {}
        for row, view in enumerate(VIEWS, 1):
            options = app.novelist_settings[view]
            enabled = QCheckBox()
            enabled.setAccessibleName(f"Novelist Mode in {view.title()}")
            enabled.setChecked(options["enabled"])
            width, margin = QSpinBox(), QSpinBox()
            width.setRange(20, 240)
            width.setValue(options["width"])
            width.setAccessibleName(f"{view.title()} body width")
            margin.setRange(0, 1000)
            margin.setValue(options["margin"])
            margin.setAccessibleName(f"{view.title()} minimum side margin")
            self.controls[view] = enabled, width, margin
            grid.addWidget(QLabel(view.title()), row, 0)
            for column, control in enumerate((enabled, width, margin), 1):
                grid.addWidget(control, row, column)
            enabled.toggled.connect(self.preview)
            width.valueChanged.connect(self.preview)
            margin.valueChanged.connect(self.preview)
        layout.addLayout(grid)
        hint = QLabel("Margins balance automatically as the pane resizes. Narrow panes reduce margins to keep text usable. Width follows each view's font.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.orgmachine_save = self.accept

    def values(self):
        return {view: {"enabled": enabled.isChecked(), "width": width.value(), "margin": margin.value()}
                for view, (enabled, width, margin) in self.controls.items()}

    def preview(self, *_):
        configure(self.app, self.values())

    def accept(self):
        try:
            configure(self.app, self.values(), persist=True)
        except OSError as error:
            self.app.error("Unable to save Novelist Mode preferences", str(error))
            return
        self.committed = True
        super().accept()

    def reject(self):
        if not self.committed:
            configure(self.app, self.previous)
        super().reject()
