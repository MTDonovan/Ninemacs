from typing import Any, Callable
from pathlib import Path
from dataclasses import dataclass
@dataclass
class SourceBlock:
    start: int
    end: int
    line: int
    header: str
    body: str
    indent: str
class Babel:
    python: list[str] | None
    timeout: float
    last_output: str
    def __init__(self, app) -> Any:
        ...
    def configure(self, *, python=..., timeout=...) -> Any:
        """Set a Python executable/argument list and execution timeout in seconds."""
        ...
    def snapshot(self) -> Any:
        ...
    def execute_current(self, *, quiet=...) -> Any:
        """Run the current Python block; True means the source context was handled."""
        ...
    def cancel(self, buffer=...) -> Any:
        """Cancel execution in the current buffer without inserting partial results."""
        ...
    def stop(self) -> Any:
        ...
