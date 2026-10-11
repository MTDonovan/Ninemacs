"""Compatibility entry point; new builds use ninemacs.spec."""
from pathlib import Path

canonical = Path(SPECPATH) / "ninemacs.spec"
exec(compile(canonical.read_text(encoding="utf-8"), str(canonical), "exec"))
