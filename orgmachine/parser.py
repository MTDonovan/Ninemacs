"""Compatibility alias; new configurations should import ninemacs.parser."""
import sys as _sys
from ninemacs import parser as _implementation

_sys.modules[__name__] = _implementation
