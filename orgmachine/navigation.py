"""Compatibility alias; new configurations should import ninemacs.navigation."""
import sys as _sys
from ninemacs import navigation as _implementation

_sys.modules[__name__] = _implementation
