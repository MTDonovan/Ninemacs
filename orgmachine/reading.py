"""Compatibility alias; new configurations should import ninemacs.reading."""
import sys as _sys
from ninemacs import reading as _implementation

_sys.modules[__name__] = _implementation
