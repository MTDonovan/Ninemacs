"""Compatibility alias; new configurations should import ninemacs.app."""
import sys as _sys
from ninemacs import app as _implementation

_sys.modules[__name__] = _implementation
