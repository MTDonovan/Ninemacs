"""Compatibility alias; new configurations should import ninemacs.theme_dialog."""
import sys as _sys
from ninemacs import theme_dialog as _implementation

_sys.modules[__name__] = _implementation
