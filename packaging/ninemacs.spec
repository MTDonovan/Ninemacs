"""Bundle Qt, the native Org grammar, and the app's disk-based resources."""
from pathlib import Path
import sys
import runpy
from PyInstaller.utils.hooks import collect_all, collect_submodules, collect_data_files, copy_metadata

project = Path(SPECPATH).parent
runpy.run_path(str(project / "packaging" / "make_api_stubs.py"))["generate"](project)
sys.path.insert(0, str(project))
from ninemacs import __version__
from ninemacs.branding import APP_NAME

# Keep direct PyInstaller builds in sync with the replaceable source artwork.
make_icon = runpy.run_path(str(project / "packaging" / "make_icon.py"))["make_icon"]
icon_path = make_icon() if sys.platform == "win32" else None

version_resource = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct,
        VarFileInfo, VarStruct,
    )
    version = tuple(map(int, __version__.split("."))) + (0,)
    version_resource = VSVersionInfo(
        ffi=FixedFileInfo(filevers=version, prodvers=version, mask=0x3f,
                          flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
        kids=[StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", APP_NAME),
            StringStruct("FileVersion", __version__),
            StringStruct("InternalName", "ninemacs"),
            StringStruct("OriginalFilename", "ninemacs.exe"),
            StringStruct("ProductName", APP_NAME),
            StringStruct("ProductVersion", __version__),
        ])]), VarFileInfo([VarStruct("Translation", [0x0409, 1200])])],
    )
grammar_data, grammar_binaries, grammar_imports = collect_all("tree_sitter_org")

analysis = Analysis(
    [str(project / "packaging" / "desktop_entry.py")],
    pathex=[str(project)],
    binaries=grammar_binaries,
    datas=grammar_data + copy_metadata("python-lsp-server", recursive=True) + collect_data_files("jedi") + collect_data_files("parso") + [(str(project / folder), folder)
                          for folder in ("themes", "config", "examples", "assets")],
    # User init.py imports are evaluated at runtime, outside build analysis.
    hiddenimports=grammar_imports + collect_submodules("ninemacs") + collect_submodules("pylsp") + ["platform"],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
python_archive = PYZ(analysis.pure)
executable = EXE(
    python_archive, analysis.scripts, [],
    exclude_binaries=True,
    name="ninemacs",
    version=version_resource,
    icon=str(icon_path) if sys.platform == "win32" else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
# Console-subsystem helper keeps real stdio pipes on Windows. QProcess
# launches it in the background; it shares the desktop bundle's libraries.
language_server = EXE(
    python_archive, analysis.scripts, [],
    exclude_binaries=True, name="ninemacs-lsp", console=True,
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
)
bundle = COLLECT(
    executable, language_server, analysis.binaries, analysis.datas,
    strip=False, upx=False, name="ninemacs",
)
