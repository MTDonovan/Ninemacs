"""Compatibility alias; new configurations should import ninemacs.theme."""
import sys as _sys
from ninemacs import theme as _implementation

_sys.modules[__name__] = _implementation
