"""Compatibility alias; new configurations should import ninemacs.editing."""
import sys as _sys
from ninemacs import editing as _implementation

_sys.modules[__name__] = _implementation
