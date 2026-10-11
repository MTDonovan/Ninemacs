"""Compatibility alias; new configurations should import ninemacs.buffers."""
import sys as _sys
from ninemacs import buffers as _implementation

_sys.modules[__name__] = _implementation
