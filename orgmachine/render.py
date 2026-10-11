"""Compatibility alias; new configurations should import ninemacs.render."""
import sys as _sys
from ninemacs import render as _implementation

_sys.modules[__name__] = _implementation
