"""Compatibility alias; new configurations should import ninemacs.indent_guides."""
import sys as _sys
from ninemacs import indent_guides as _implementation

_sys.modules[__name__] = _implementation
