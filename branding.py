"""Public identity and configuration lookup for ninemacs."""
import os
from pathlib import Path

APP_NAME = "ninemacs"
APP_MEANING = "Ninemacs Is Not Emacs"
APP_TAGLINE = "Emacs-inspired. Python-powered."
APP_ICON = Path(__file__).resolve().parent.parent / "assets" / "app-icon.png"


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
