"""Compatibility alias; new configurations should import ninemacs.tabs."""
import sys as _sys
from ninemacs import tabs as _implementation

_sys.modules[__name__] = _implementation
