"""Compatibility alias; new configurations should import ninemacs.org_actions."""
import sys as _sys
from ninemacs import org_actions as _implementation

_sys.modules[__name__] = _implementation
