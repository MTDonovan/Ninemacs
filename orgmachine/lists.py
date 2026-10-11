"""Compatibility alias; new configurations should import ninemacs.lists."""
import sys as _sys
from ninemacs import lists as _implementation

_sys.modules[__name__] = _implementation
