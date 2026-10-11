"""Compatibility alias; new configurations should import ninemacs.find_file."""
import sys as _sys
from ninemacs import find_file as _implementation

_sys.modules[__name__] = _implementation
