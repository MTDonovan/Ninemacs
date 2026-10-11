"""Public identity and configuration lookup for ninemacs."""
import os
import sys
from pathlib import Path

APP_NAME = "ninemacs"
APP_MEANING = "Ninemacs Is Not Emacs"
APP_TAGLINE = "Emacs-inspired. Python-powered."
APP_ICON = Path(__file__).resolve().parent.parent / "assets" / "app-icon.png"
# Keep this independent of release numbers so pinned shortcuts survive upgrades.
APP_USER_MODEL_ID = "ninemacs.Desktop"


def configure_windows_taskbar():
    """Identify this process to Windows before Qt creates any windows.

    The installer applies this same identity to its shortcuts. Without it,
    Windows may group development launches under the Python host's icon.
    """
    if sys.platform != "win32":
        return False
    import ctypes
    shell = ctypes.WinDLL("shell32")
    set_id = shell.SetCurrentProcessExplicitAppUserModelID
    set_id.argtypes = [ctypes.c_wchar_p]
    set_id.restype = ctypes.c_long  # HRESULT is a signed 32-bit long on Windows.
    result = set_id(APP_USER_MODEL_ID)
    if result < 0:
        raise OSError(f"Cannot set Windows taskbar identity (HRESULT 0x{result & 0xffffffff:08X}).")
    return True


def configuration_directory(explicit=None):
    """Prefer explicit settings, then new settings, then an existing legacy home."""
    if explicit is not None:
        return Path(explicit)
    for variable in ("NINEMACS_CONFIG", "ORGMACHINE_CONFIG"):
        if os.environ.get(variable):
            return Path(os.environ[variable])
    home = Path.home()
    current, legacy = home / ".ninemacs", home / ".orgmachine"
    if current.is_dir() or not legacy.is_dir():
        return current
    return legacy
