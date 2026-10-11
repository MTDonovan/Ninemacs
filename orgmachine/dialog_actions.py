"""Compatibility alias; new configurations should import ninemacs.dialog_actions."""
import sys as _sys
from ninemacs import dialog_actions as _implementation

_sys.modules[__name__] = _implementation
