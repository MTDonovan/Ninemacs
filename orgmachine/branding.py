"""Compatibility alias; new configurations should import ninemacs.branding."""
import sys as _sys
from ninemacs import branding as _implementation

_sys.modules[__name__] = _implementation
