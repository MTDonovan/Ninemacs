"""Compatibility alias; new configurations should import ninemacs.config_dialog."""
import sys as _sys
from ninemacs import config_dialog as _implementation

_sys.modules[__name__] = _implementation
