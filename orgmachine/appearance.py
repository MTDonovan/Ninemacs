"""Compatibility alias; new configurations should import ninemacs.appearance."""
import sys as _sys
from ninemacs import appearance as _implementation

_sys.modules[__name__] = _implementation
