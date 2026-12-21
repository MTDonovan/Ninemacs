"""Debounced large-Org analysis; only immutable snapshots leave the GUI thread."""
import copy
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot, QTimer
from .parser import OrgParser
from .theme import Theme
from .editor import prepare_org_highlights
from .text_index import text_index
from .urls import urls, protected_ranges


def preview_delay(render_ms):
    """Debounce before re-rendering Read after an edit.

    A slow render that starts during a short pause freezes the next
    keystrokes, so documents that render slowly wait longer.
    """
    return 350 if render_ms < 120 else int(min(1200, 350 + 2 * render_ms))


class _Signals(QObject):
    ready = Signal(object)


class _Job(QRunnable):
    def __init__(self, key, text, todo, done, theme, font_size):
        super().__init__()
        self.key, self.text = key, text
        self.todo, self.done, self.theme, self.font_size = todo, done, theme, font_size
        self.signals = _Signals()

    def run(self):
        try:
            parser = OrgParser(self.todo, self.done)
            root = parser.parse(self.text)
            links = list(urls(self.text, protected_ranges(self.text) + parser.comment_ranges))
            formats = prepare_org_highlights(parser, self.text, self.theme, self.font_size, links)
            result = parser, root, links, formats
        except Exception:
            result = None
        self.signals.ready.emit((self.key, result))


class OrgAnalysis(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app, self.job = app, None
        self.epoch, self.closed = 0, False
        self.command_pending = False
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(350)
        self.preview_timer.timeout.connect(self.render_preview)

    def invalidate(self):
        self.epoch += 1
        self.preview_timer.stop()

    def key(self):
        app = self.app
        return (app.editor, text_index(app.editor).generation, app.parser,
                tuple(app.parser.default_todo_states), tuple(app.parser.default_done_states), self.epoch)

    def refresh(self):
        app = self.app
        app.timer.stop()
        text = text_index(app.editor).text
        # Custom parser/theme/highlighter implementations retain their existing
        # synchronous callbacks. Never execute extension callbacks on workers.
        from .editor import OrgHighlighter
        if (self.closed or app.editor.editor_language != "org" or len(text) < 32768
                or type(app.parser) is not OrgParser or "parse" in app.parser.__dict__
                or type(app.theme) is not Theme or type(app.highlighter) is not OrgHighlighter):
            if not self.closed:
                app.refresh_document(update_hidden=False)
            return
        if self.job is not None:
            return
        theme = copy.copy(app.theme)
        theme.values = copy.deepcopy(app.theme.values)
        self.job = _Job(self.key(), text, app.parser.default_todo_states[:],
                        app.parser.default_done_states[:], theme, app.area_font("editor").pointSizeF())
        self.job.signals.ready.connect(self.ready)
        QThreadPool.globalInstance().start(self.job)

    @Slot(object)
    def ready(self, result):
        self.job = None
        key, data = result
        app = self.app
        if self.closed:
            return
        if app.editor.editor_language != "org" or type(app.parser) is not OrgParser:
            return
        if key != self.key():
            # A newer edit or tab/command invalidated this snapshot. Let the
            # edit debounce request the latest source, with only one job live.
            if (app.editor.editor_language == "org"
                    and (app.document.text != app.parser.text or self.command_pending)):
                app.timer.start()
            return
        if data is None:
            app.refresh_document(update_hidden=False)
            return
        parser, root, links, formats = data
        # Preserve the registered parser object's identity and public API.
        app.parser.__dict__.update(parser.__dict__)
        app.root = root
        app.editor._url_text = (text_index(app.editor).generation, tuple(parser.todo_states))
        app.editor._url_spans = links
        app.highlighter.apply_prepared(formats)
        self.command_pending = False
        app.build_outline()
        app.apply_folds()
        app.preview._source_dirty = True
        if app.mode != "source":
            self.preview_timer.setInterval(preview_delay(getattr(app, "last_render_ms", 0)))
            self.preview_timer.start()
        app.update_status()

    def render_preview(self):
        app = self.app
        if (not self.closed and app.mode != "source" and not app.timer.isActive()
                and app.document.text == app.parser.text):
            app.render_preview()

    def stop(self):
        self.closed = True
        self.invalidate()
