"""Compatibility alias; new configurations should import ninemacs.urls."""
import sys as _sys
from ninemacs import urls as _implementation

_sys.modules[__name__] = _implementation
