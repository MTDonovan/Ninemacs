"""Compatibility alias; new configurations should import ninemacs.completion."""
import sys as _sys
from ninemacs import completion as _implementation

_sys.modules[__name__] = _implementation
