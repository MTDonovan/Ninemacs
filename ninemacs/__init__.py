"""Ninemacs editor and configuration API.

Import configuration helpers directly from this package and its submodules.
"""
__version__ = "0.11.15"


def main():
    """Launch the editor, loading Qt only when needed."""
    import sys
    if "--lsp-server" in sys.argv[1:]:
        from .lsp_host import run
        return run()
    from .app import main as run
    return run()
