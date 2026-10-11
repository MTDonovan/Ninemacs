"""Compatibility alias; new configurations should import ninemacs.editor."""
import sys as _sys
from ninemacs import editor as _implementation

_sys.modules[__name__] = _implementation
