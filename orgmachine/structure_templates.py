"""Compatibility alias; new configurations should import ninemacs.structure_templates."""
import sys as _sys
from ninemacs import structure_templates as _implementation

_sys.modules[__name__] = _implementation
