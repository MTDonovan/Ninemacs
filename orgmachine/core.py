"""Compatibility alias; new configurations should import ninemacs.core."""
import sys as _sys
from ninemacs import core as _implementation

_sys.modules[__name__] = _implementation
