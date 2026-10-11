"""Compatibility alias; new configurations should import ninemacs.text_widgets."""
import sys as _sys
from ninemacs import text_widgets as _implementation

_sys.modules[__name__] = _implementation
