"""Taskbar process identity, startup order, and installer shortcut integration."""
import ctypes
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import Mock, patch

from ninemacs import branding
from ninemacs import app as application

ROOT = Path(__file__).resolve().parent.parent


class WindowsTaskbarTests(unittest.TestCase):
    def test_other_platforms_do_not_load_windows_shell(self):
        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform), patch.object(branding.sys, "platform", platform), \
                    patch.object(ctypes, "WinDLL", create=True) as load:
                self.assertFalse(branding.configure_windows_taskbar())
                load.assert_not_called()

    def test_windows_passes_unicode_identity_with_signed_hresult(self):
        shell = Mock()
        function = shell.SetCurrentProcessExplicitAppUserModelID
        function.return_value = 0
        with patch.object(branding.sys, "platform", "win32"), \
                patch.object(ctypes, "WinDLL", return_value=shell, create=True) as load:
            self.assertTrue(branding.configure_windows_taskbar())
        load.assert_called_once_with("shell32")
        function.assert_called_once_with(branding.APP_USER_MODEL_ID)
        self.assertEqual(function.argtypes, [ctypes.c_wchar_p])
        self.assertIs(function.restype, ctypes.c_long)

    def test_failed_windows_identity_reports_hresult(self):
        shell = Mock()
        shell.SetCurrentProcessExplicitAppUserModelID.return_value = -2147467259
        with patch.object(branding.sys, "platform", "win32"), \
                patch.object(ctypes, "WinDLL", return_value=shell, create=True):
            with self.assertRaisesRegex(OSError, "HRESULT 0x80004005"):
                branding.configure_windows_taskbar()

    def test_startup_identifies_process_before_qt_and_applies_logo(self):
        events = []
        qt = Mock()
        qt.exec.return_value = 0
        window = Mock()
        icon = object()

        def create_qt(arguments):
            self.assertEqual(events, ["identity"])
            events.append("qt")
            return qt

        def create_window(*args, **kwargs):
            self.assertEqual(events, ["identity", "qt"])
            self.assertEqual(qt.setWindowIcon.call_args.args, (icon,))
            events.append("window")
            return window

        with patch.object(application.sys, "argv", ["ninemacs", "--safe-mode"]), \
                patch.object(application, "configure_windows_taskbar", side_effect=lambda: events.append("identity")), \
                patch.object(application, "QApplication", side_effect=create_qt), \
                patch.object(application, "Ninemacs", side_effect=create_window), \
                patch.object(application, "QIcon", return_value=icon) as icon_factory:
            self.assertEqual(application.main(), 0)
        self.assertEqual(events, ["identity", "qt", "window"])
        qt.setApplicationName.assert_called_once_with("Ninemacs")
        qt.setApplicationDisplayName.assert_called_once_with("Ninemacs")
        icon_factory.assert_called_once_with(str(branding.APP_ICON))
        window.show.assert_called_once_with()

    def test_installer_uses_runtime_identity_and_embedded_logo_for_both_shortcuts(self):
        build = (ROOT / "build-windows.ps1").read_text(encoding="utf-8")
        installer = (ROOT / "packaging/ninemacs.iss").read_text(encoding="utf-8")
        self.assertIn("from ninemacs.branding import APP_USER_MODEL_ID", build)
        self.assertIn('"/DAppUserModelID=$appUserModelId"', build)
        section = installer.split("[Icons]", 1)[1].split("[Run]", 1)[0]
        shortcuts = [line for line in section.splitlines() if line.startswith("Name:")]
        self.assertEqual(len(shortcuts), 2)
        for shortcut in shortcuts:
            self.assertIn('AppUserModelID: "{#AppUserModelID}"', shortcut)
            self.assertIn('IconFilename: "{app}\\ninemacs.exe"; IconIndex: 0', shortcut)
        self.assertLessEqual(len(branding.APP_USER_MODEL_ID), 128)
        self.assertTrue(re.fullmatch(r"[A-Za-z0-9.]+", branding.APP_USER_MODEL_ID))

    @unittest.skipUnless(sys.platform == "win32", "Native taskbar identity check requires Windows")
    def test_native_windows_process_identity_can_be_read_back(self):
        self.assertTrue(branding.configure_windows_taskbar())
        shell = ctypes.WinDLL("shell32")
        get_id = shell.GetCurrentProcessExplicitAppUserModelID
        get_id.argtypes = [ctypes.POINTER(ctypes.c_wchar_p)]
        get_id.restype = ctypes.c_long
        identity = ctypes.c_wchar_p()
        self.assertEqual(get_id(ctypes.byref(identity)), 0)
        try:
            self.assertEqual(identity.value, branding.APP_USER_MODEL_ID)
        finally:
            free = ctypes.WinDLL("ole32").CoTaskMemFree
            free.argtypes = [ctypes.c_void_p]
            free.restype = None
            free(ctypes.cast(identity, ctypes.c_void_p))


if __name__ == "__main__":
    unittest.main()
