"""Compatibility alias; new configurations should import ninemacs.highlighting."""
import sys as _sys
from ninemacs import highlighting as _implementation

_sys.modules[__name__] = _implementation
