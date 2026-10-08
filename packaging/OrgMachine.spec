"""Bundle Qt, the native Org grammar, and the app's disk-based resources."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

project = Path(SPECPATH).parent
grammar_data, grammar_binaries, grammar_imports = collect_all("tree_sitter_org")

analysis = Analysis(
    [str(project / "packaging" / "desktop_entry.py")],
    pathex=[str(project)],
    binaries=grammar_binaries,
    datas=grammar_data + [(str(project / folder), folder)
                          for folder in ("themes", "config", "examples")],
    hiddenimports=grammar_imports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
python_archive = PYZ(analysis.pure)
executable = EXE(
    python_archive, analysis.scripts, [],
    exclude_binaries=True,
    name="OrgMachine",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
bundle = COLLECT(
    executable, analysis.binaries, analysis.datas,
    strip=False, upx=False, name="OrgMachine",
)
