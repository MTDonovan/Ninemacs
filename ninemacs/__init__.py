"""Ninemacs editor and configuration API.

Import configuration helpers directly from this package and its submodules.
"""
__version__ = "0.10.43"


def main():
    """Launch the editor, loading Qt only when needed."""
    from .app import main as run
    return run()
