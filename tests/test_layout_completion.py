import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QTreeWidget, QDialog, QDialogButtonBox
from ninemacs.app import Ninemacs
from ninemacs.config_dialog import ConfigDialog
from ninemacs.editing import Text
from ninemacs.theme import ROOT, DEFAULT_THEME
from ninemacs.theme_dialog import ThemeDialog


class LayoutCompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name).resolve()
        self.app = Ninemacs(self.directory / 'config')
        self.app.show(); self.app.activateWindow(); self.app.editor.setFocus()
        self.windows = []
        self.events()

    def events(self):
        for _ in range(5):
            self.qt.processEvents()

    def tearDown(self):
        for window in self.windows:
            if isinstance(window, Ninemacs):
                window.document.saved_text = window.document.text; window.close()
            elif isinstance(window, ConfigDialog):
                window.document.saved_text = window.editor.toPlainText(); window.reject()
            else:
                window.reject()
            window.deleteLater()
        self.app.document.saved_text = self.app.document.text
        self.app.close(); self.app.deleteLater(); self.events(); self.temp.cleanup()

    def test_sidebar_contains_only_outline_and_gutter_is_flush_in_each_mode(self):
        self.app.set_buffer("* Heading\n")
        self.assertEqual(self.app.sidebar.findChildren(QPushButton), [])
        self.assertEqual(self.app.sidebar.findChildren(QTreeWidget), [self.app.outline])
        for visible in (True, False):
            self.app.sidebar.setVisible(visible)
            for mode in ('source', 'split', 'read'):
                self.app.set_mode(mode); self.events()
                widget = self.app.preview if mode == 'read' else self.app.editor
                x = (widget if mode == 'read' else widget.gutter).mapTo(self.app, QPoint(0, 0)).x()
                # The only gap is the sidebar's draggable boundary.
                expected = self.app.sidebar_splitter.handle(1).geometry().right() + 1 if visible else 0
                self.assertEqual(x, expected, (visible, mode, x))

    def test_line_number_command_preserves_text_region_and_persists_through_reload_restart(self):
        self.app.set_buffer('* Heading\nCafé 🐈 body\n'); Text(self.app.editor).select(3, 14)
        before = (self.app.editor.toPlainText(), Text(self.app.editor).anchor, Text(self.app.editor).position)
        self.app.execute('view-toggle-line-numbers'); self.events()
        for w in (self.app.editor, self.app.preview):
            # No gutter: Read keeps only its centred column, equal on both sides.
            self.assertFalse(w.gutter.isVisible()); self.assertEqual(w.viewportMargins().left(), w.viewportMargins().right())
        self.assertFalse(json.loads((self.app.config_dir / 'view.json').read_text(encoding="utf-8"))['line_numbers'])
        self.app.reload_config(show_message=False)
        self.assertFalse(self.app.line_numbers)
        self.assertEqual((self.app.editor.toPlainText(), Text(self.app.editor).anchor, Text(self.app.editor).position), before)
        other = Ninemacs(self.app.config_dir); self.windows.append(other)
        self.assertFalse(other.editor.line_numbers); self.assertFalse(other.preview.line_numbers)
        dialog = ConfigDialog(self.app, 'init.py'); self.windows.append(dialog)
        self.assertFalse(dialog.editor.line_numbers)
        self.app.execute('view-toggle-line-numbers'); self.events()
        self.assertTrue(self.app.editor.gutter.isVisible()); self.assertTrue(dialog.editor.line_numbers)
        self.assertFalse(self.app.preview.gutter.isVisible())

    def test_line_numbers_can_be_configured_in_toml_python_and_safe_mode(self):
        (self.app.config_dir / 'theme.toml').write_text('[editor]\nline_numbers = false\n', encoding="utf-8")
        self.app.reload_config(show_message=False); self.assertFalse(self.app.line_numbers)
        (self.app.config_dir / 'init.py').write_text('app.set_line_numbers(True)\n', encoding="utf-8")
        self.app.reload_config(show_message=False); self.assertTrue(self.app.line_numbers)
        safe = Ninemacs(self.app.config_dir, safe_mode=True); self.windows.append(safe)
        self.assertTrue(safe.line_numbers)

    def test_meta_return_keeps_each_configured_heading_state_above_below_and_split(self):
        for state in ('NEXT', 'WAIT', 'FINISHED'):
            for where in ('above', 'below', 'middle'):
                text = f'#+TODO: NEXT WAIT | FINISHED\n** {state} Café 🐈 more\nBody\n'
                self.app.set_buffer(text)
                heading = text.index('**')
                point = heading if where == 'above' else text.index('\n', heading) if where == 'below' else text.index(' more')
                Text(self.app.editor).select(point, point)
                QTest.keyClick(self.app.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
                after = self.app.editor.toPlainText()
                self.assertEqual(after.count('** ' + state + ' '), 2)
                self.assertIn('Café 🐈', after); self.assertTrue(after.endswith('Body\n'))
                self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def test_meta_return_keeps_checked_partial_and_numeric_checkbox_items_unchecked(self):
        for marker in ('- [X] ', '- [-] ', '  + [ ] ', '3. [x] '):
            text = marker + 'Task 🐈\n'
            self.app.set_buffer(text); Text(self.app.editor).select(len(text) - 1, len(text) - 1)
            QTest.keyClick(self.app.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
            self.assertIn('\n' + ('4. ' if marker.startswith('3.') else marker.split('[')[0]) + '[ ] ', self.app.editor.toPlainText())
            self.app.editor.undo(); self.assertEqual(self.app.editor.toPlainText(), text)

    def completions(self, count=120):
        directory = self.directory / 'notes'
        directory.mkdir()
        for i in range(count):
            (directory / f'file-{i:03}.org').write_text('* File\n', encoding="utf-8")
        f = self.app.file_finder; f.start(); f.base = directory
        f.input.setText(''); f.complete(); self.events()
        # The common prefix may first be expanded, then choices are shown.
        if not f.completions.isVisible():
            f.complete(); self.events()
        return f

    def test_compact_completions_count_plain_text_and_resize_keep_every_name(self):
        f = self.completions(45)
        self.assertIn('45 possible completions', f.count.text())
        self.assertGreater(f.completions.columns, 1)
        self.assertTrue(any('\t' in row for row in f.completions.toPlainText().splitlines()))
        self.assertEqual(f.completions.toPlainText().split(), f.completions.names)
        self.app.resize(900, 620); self.events()
        self.assertEqual(f.completions.toPlainText().split(), f.completions.names)
        self.assertTrue(f.input.hasFocus())

    def test_repeated_tab_pages_to_bottom_and_wraps_without_editing_path(self):
        f = self.completions()
        bar = f.completions.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        original = f.input.text(); positions = [bar.value()]
        for _ in range(40):
            QTest.keyClick(f.input, Qt.Key.Key_Tab); self.events(); positions.append(bar.value())
            if positions[-2] == bar.maximum() and positions[-1] == 0:
                break
        self.assertIn(bar.maximum(), positions); self.assertEqual(positions[-1], 0)
        self.assertGreater(len(set(positions)), 2)
        self.assertEqual(f.input.text(), original); self.assertTrue(f.input.hasFocus())
        QTest.keyClicks(f.input, '0'); self.events()
        self.assertFalse(f.completions.isVisible()); self.assertFalse(f.count.isVisible())

    def test_completion_handles_long_unicode_names_and_zero_matches(self):
        name = 'Café 🐈 ' + 'long-' * 38 + '.org'
        directory = self.directory / 'notes'; directory.mkdir()
        (directory / name).write_text('* Long\n', encoding="utf-8")
        f = self.app.file_finder; f.start(); f.base = directory
        f.input.setText(''); f.complete(); f.complete(); self.events()
        self.assertEqual(f.completions.names, [name])
        self.assertIn(name, f.completions.toPlainText())
        self.assertEqual(f.count.text(), '1 possible completion:')
        f.input.setText('no-match'); f.complete()
        self.assertEqual(f.count.text(), '0 possible completions:')

    def test_completion_arrow_selection_and_meta_return_open_visible_page_file(self):
        f = self.completions(80)
        f.complete(); self.events()
        self.assertGreater(f.completions.verticalScrollBar().value(), 0)
        QTest.keyClick(f.input, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier); self.events()
        index = f.completions.selected_index
        self.assertGreater(index, 0)
        name = f.completions.names[index]
        QTest.keyClick(f.input, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(f.completions.selected_index, index + 1)
        QTest.keyClick(f.input, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(f.completions.selected_index, index)
        self.assertTrue(f.input.hasFocus()); self.assertEqual(len(f.completions.extraSelections()), 1)
        QTest.keyClick(f.input, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier); self.events()
        self.assertEqual(self.app.document.path.name, name)
        self.assertFalse(f.isVisible()); self.assertTrue(self.app.editor.hasFocus())

    def test_click_completion_opens_unicode_file_and_meta_return_enters_directory(self):
        directory = self.directory / 'notes'; directory.mkdir()
        nested = directory / 'archive'; nested.mkdir()
        (directory / 'z-other').mkdir()
        name = 'Café 🐈.org'; (nested / name).write_text('* Unicode\n', encoding='utf-8')
        f = self.app.file_finder; f.start(); f.base = directory; f.input.setText('')
        f.complete(); f.complete(); self.events()
        QTest.keyClick(f.input, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier); self.events()
        self.assertEqual(f.input.text(), 'archive' + os.sep); self.assertTrue(f.isVisible())
        f.complete(); f.complete(); self.events()
        QTest.mouseClick(f.completions.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(5, f.completions.viewport().height() - 2))
        self.assertTrue(f.isVisible())
        point = QPoint(round(f.completions.document().documentMargin() + 5), f.completions.fontMetrics().height() // 2 + 4)
        QTest.mouseClick(f.completions.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point); self.events()
        self.assertEqual(self.app.document.path.name, name); self.assertFalse(f.isVisible())

    def add_theme(self, name):
        directory = self.app.config_dir / 'themes' / name
        directory.mkdir(parents=True)
        shutil.copy2(ROOT / 'themes/paper/theme.toml', directory / 'theme.toml')
        return directory

    def test_theme_dialog_lists_more_than_two_themes_selects_persists_and_cancel_keeps_choice(self):
        self.add_theme('warm-paper'); self.add_theme('cool-paper')
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show()
        names = [dialog.themes.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dialog.themes.count())]
        self.assertEqual(names, ['cool-paper', 'gruvbox-dark-hard', 'monokai', 'paper', 'serenity', 'tron-legacy', 'warm-paper'])
        dialog.themes.setCurrentRow(names.index('warm-paper')); dialog.accept()
        self.assertEqual(self.app.theme.name, 'warm-paper'); self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        other = Ninemacs(self.app.config_dir); self.windows.append(other)
        self.assertEqual(other.theme.name, 'warm-paper')
        cancel = ThemeDialog(self.app); self.windows.append(cancel)
        cancel.themes.setCurrentRow(0); cancel.reject()
        self.assertEqual(self.app.theme.name, 'warm-paper')
        # A third-party dark theme must not receive light-mode code colors
        # merely because its name is different from Monokai.
        path = self.app.config_dir / 'themes/cool-paper/theme.toml'
        path.write_text((ROOT / 'themes/monokai/theme.toml').read_text(encoding="utf-8"), encoding="utf-8")
        self.app.set_buffer('* Code\n#+BEGIN_SRC python\nprint("hello")\n#+END_SRC\n')
        self.app.select_theme('cool-paper')
        self.assertIn('#e6db74', self.app.preview.toHtml().lower())

    def test_theme_search_filters_labels_ids_and_words_without_changing_theme(self):
        self.add_theme('warm-paper'); self.add_theme('cool-paper')
        # The chooser highlights the current theme among the matches.
        self.app.theme.load('paper')
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show(); self.events()
        self.assertTrue(dialog.query.hasFocus())
        dialog.query.setText('PaPeR')
        self.assertEqual([item.text() for item in dialog.visible_themes()], ['Cool Paper', 'Paper', 'Warm Paper'])
        self.assertEqual(dialog.themes.currentItem().data(Qt.ItemDataRole.UserRole), 'paper')
        dialog.query.setText('PAPER warm')
        self.assertEqual([item.text() for item in dialog.visible_themes()], ['Warm Paper'])
        dialog.query.setText('warm-p')
        self.assertEqual([item.text() for item in dialog.visible_themes()], ['Warm Paper'])
        self.assertEqual(self.app.theme.name, 'paper')

    def test_theme_search_keyboard_navigation_and_enter_select_once(self):
        self.add_theme('warm-paper'); self.add_theme('cool-paper')
        self.app.theme.load('paper')
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show(); self.events()
        QTest.keyClicks(dialog.query, 'paper')
        QTest.keyClick(dialog.query, Qt.Key.Key_Down)
        self.assertEqual(dialog.themes.currentItem().text(), 'Warm Paper')
        QTest.keyClick(dialog.query, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dialog.themes.currentItem().text(), 'Paper')
        QTest.keyClick(dialog.query, Qt.Key.Key_Up)
        self.assertEqual(dialog.themes.currentItem().text(), 'Cool Paper')
        QTest.keyClick(dialog.query, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dialog.themes.currentItem().text(), 'Paper')
        self.assertTrue(dialog.query.hasFocus()); self.assertEqual(dialog.query.text(), 'paper')
        with patch.object(self.app, 'select_theme', wraps=self.app.select_theme) as select:
            QTest.keyClick(dialog.query, Qt.Key.Key_Return); self.events()
            select.assert_called_once_with('paper')
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_theme_search_empty_results_cannot_apply_hidden_theme_and_clear_recovers(self):
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show(); self.events()
        dialog.query.setText('no such theme')
        self.assertEqual(dialog.visible_themes(), [])
        self.assertFalse(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        self.assertIsNone(dialog.themes.currentItem()); self.assertIn('No themes match', dialog.status.text())
        QTest.keyClick(dialog.query, Qt.Key.Key_Return)
        dialog.themes.setCurrentRow(0); dialog.accept()
        self.assertTrue(dialog.isVisible()); self.assertEqual(self.app.theme.name, DEFAULT_THEME)
        dialog.query.clear()
        self.assertEqual(len(dialog.visible_themes()), len(self.app.theme.available()))
        self.assertTrue(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        self.assertEqual(dialog.status.text(), '')

    def test_theme_search_cancel_and_filtered_list_keyboard_activation(self):
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show(); self.events()
        QTest.keyClicks(dialog.query, 'mon')
        QTest.keyClick(dialog.query, Qt.Key.Key_Escape); self.events()
        self.assertEqual(self.app.theme.name, DEFAULT_THEME); self.assertFalse(dialog.isVisible())
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show(); self.events()
        dialog.query.setText('mon'); dialog.themes.setFocus()
        QTest.keyClick(dialog.themes, Qt.Key.Key_Return); self.events()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.app.theme.name, 'monokai')

    def test_theme_menu_command_opens_dialog_and_font_label_has_literal_ampersand(self):
        menu_actions = self.app.menuBar().actions()
        menus = {action.text(): action.menu() for action in menu_actions}
        actions = menus['Customize'].actions()
        labels = [action.text().replace('&&', '&') for action in actions]
        self.assertIn('Font & sizes', labels)
        seen = []
        def close():
            dialog = self.qt.activeModalWidget()
            seen.append(isinstance(dialog, ThemeDialog)); dialog.reject()
        QTimer.singleShot(0, close)
        self.app.execute('theme-toggle'); self.assertEqual(seen, [True])

    def test_invalid_theme_or_failed_reload_preserves_previous_theme(self):
        directory = self.add_theme('broken')
        (directory / 'theme.toml').write_text('invalid = [', encoding="utf-8")
        dialog = ThemeDialog(self.app); self.windows.append(dialog); dialog.show()
        for row in range(dialog.themes.count()):
            if dialog.themes.item(row).data(Qt.ItemDataRole.UserRole) == 'broken':
                dialog.themes.setCurrentRow(row)
        dialog.accept(); self.assertTrue(dialog.isVisible())
        self.assertIn('Unable to select', dialog.status.text()); self.assertEqual(self.app.theme.name, DEFAULT_THEME)
        with patch.object(self.app, 'reload_config', return_value=False):
            self.assertFalse(self.app.select_theme('monokai'))
        self.assertEqual(self.app.theme.name, DEFAULT_THEME)

    def test_directives_and_tables_use_title_tone_but_code_keeps_syntax_colors(self):
        text = '#+TITLE: Tone\n#+BEGIN_SRC python\nprint("hello", 42)\n#+END_SRC\n\n| *Bold* | [[https://example.com][Link]] |\n|---+---|\n| 1 | 2 |\n\n#+BEGIN_EXAMPLE\nExample\n#+END_EXAMPLE\n'
        self.app.set_buffer(text)
        for theme in ('paper', 'monokai'):
            self.app.theme.load(theme); self.app.apply_theme()
            color = self.app.theme.get('colors.muted')
            for row in (0, 1, 3, 5, 6, 7, 9, 11):
                ranges = self.app.editor.document().findBlockByNumber(row).layout().formats()
                self.assertTrue(ranges, (theme, row))
                self.assertEqual({r.format.foreground().color().name() for r in ranges}, {color})
            ranges = self.app.editor.document().findBlockByNumber(2).layout().formats()
            self.assertGreater(len({r.format.foreground().color().name() for r in ranges}), 1)
        self.assertEqual(self.app.editor.toPlainText(), text)


if __name__ == '__main__':
    unittest.main()
