"""Generate static configuration-API stubs without importing or running the app."""
import ast
import copy
from pathlib import Path


ATTRIBUTES = {
    "Ninemacs": {"editor": "Editor", "document": "Document", "editing": "Editing",
                 "current_editor": "QPlainTextEdit | QTextEdit | QLineEdit | None",
                 "commands": "Commands", "hooks": "Hooks", "services": "Registry",
                 "renderers": "Registry", "theme": "Theme", "languages": "Languages",
                 "intelligence": "Intelligence", "babel": "Babel", "config_dir": "Path", "default_directory": "Path",
                 "mode": "str", "topbar_buttons_visible": "bool", "org_log_done": "bool", "project_tree_enabled": "bool",
                 "project_directory": "Path | None", "tab_settings": "dict[str, Any]"},
    "Document": {"path": "Path | None", "text": "str", "saved_text": "str", "encoding": "str", "dirty": "bool"},
    "Text": {"value": "str", "position": "int", "anchor": "int", "selection": "tuple[int, int]"},
    "Editing": {"keymap": "dict[str, Any]", "marks": "dict[Any, Any]"},
    "Intelligence": {"automatic": "bool", "delay": "int"},
    "Babel": {"python": "list[str] | None", "timeout": "float", "last_output": "str"},
}
HEADER = "from typing import Any, Callable\nfrom pathlib import Path\nfrom dataclasses import dataclass\n"
EDITOR = '''
class Editor:
    def toPlainText(self) -> str: ...
    def setPlainText(self, text: str) -> None: ...
    def insertPlainText(self, text: str) -> None: ...
    def textCursor(self) -> Any: ...
    def setTextCursor(self, cursor: Any) -> None: ...
    def paste(self) -> None: ...
    def copy(self) -> None: ...
    def cut(self) -> None: ...
    def undo(self) -> None: ...
    def redo(self) -> None: ...
    def setFocus(self) -> None: ...
    def ensureCursorVisible(self) -> None: ...
'''


def generate(project):
    project = Path(project)
    destination = project / "config" / "typing" / "ninemacs"
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "__init__.pyi").write_text("__version__: str\ndef main() -> int: ...\n", encoding="utf-8")
    for module in ("app", "editing", "core", "theme", "languages", "intelligence", "babel"):
        tree = ast.parse((project / "ninemacs" / (module + ".py")).read_text(encoding="utf-8"))
        lines = [HEADER]
        if module == "app":
            lines += ["from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QLineEdit\n",
                      "from .editing import Editing\nfrom .core import Commands, Hooks, Registry, Document\n",
                      "from .theme import Theme\nfrom .languages import Languages\nfrom .intelligence import Intelligence\nfrom .babel import Babel\n", EDITOR]
        for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            if cls.name.startswith("_") or module == "app" and cls.name != "Ninemacs":
                continue
            if any(isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dataclass" or
                   isinstance(value, ast.Name) and value.id == "dataclass" for value in cls.decorator_list):
                lines.append("@dataclass\n")
            lines.append(f"class {cls.name}:\n")
            attributes = ATTRIBUTES.get(cls.name, {})
            for name, value in attributes.items():
                lines.append(f"    {name}: {value}\n")
            count = len(attributes)
            for original in cls.body:
                if isinstance(original, ast.AnnAssign) and isinstance(original.target, ast.Name) and original.target.id not in attributes:
                    count += 1
                    default = " = ..." if original.value is not None else ""
                    lines.append(f"    {original.target.id}: {ast.unparse(original.annotation)}{default}\n")
                if not isinstance(original, ast.FunctionDef) or original.name in attributes:
                    continue
                if original.name.startswith("_") and original.name != "__init__":
                    continue
                count += 1
                node = copy.deepcopy(original)
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                    arg.annotation = None
                node.args.defaults = [ast.Constant(Ellipsis) for _ in node.args.defaults]
                node.args.kw_defaults = [ast.Constant(Ellipsis) if value is not None else None for value in node.args.kw_defaults]
                node.returns = ast.Name(id="Any", ctx=ast.Load())
                doc = ast.get_docstring(original)
                node.body = ([ast.Expr(value=ast.Constant(doc))] if doc else []) + [ast.Expr(value=ast.Constant(Ellipsis))]
                node.decorator_list = [value for value in node.decorator_list if isinstance(value, ast.Name) and value.id in ("property", "staticmethod", "classmethod")]
                lines.extend("    " + line + "\n" for line in ast.unparse(ast.fix_missing_locations(node)).splitlines())
            if not count:
                lines.append("    ...\n")
        (destination / (module + ".pyi")).write_text("".join(lines), encoding="utf-8")
    return destination


if __name__ == "__main__":
    generate(Path(__file__).resolve().parent.parent)
