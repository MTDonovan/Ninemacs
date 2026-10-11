"""Compatibility alias; new configurations should import ninemacs.comments."""
import sys as _sys
from ninemacs import comments as _implementation

_sys.modules[__name__] = _implementation
