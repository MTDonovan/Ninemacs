from pathlib import Path
import copy
import tomllib

ROOT = Path(__file__).resolve().parent.parent
# The theme used until someone picks one in Customize > Switch theme.
DEFAULT_THEME = "gruvbox-dark-hard"



def mix(first, second, amount=0.5):
    """Blend two #rrggbb colours; None if either is not one."""
    try:
        a, b = (str(c).lstrip("#") for c in (first, second))
        if len(a) != 6 or len(b) != 6:
            return None
        parts = [round(int(a[i:i + 2], 16) * (1 - amount) + int(b[i:i + 2], 16) * amount) for i in (0, 2, 4)]
    except (TypeError, ValueError):
        return None
    return "#" + "".join(f"{p:02x}" for p in parts)

class Theme:
    def __init__(self, directories=None):
        self.directories = [Path(p) for p in (directories or [ROOT / "themes"])]
        self.values = {}
        self.qss = ""
        self.name = "paper"
        self.load("paper")

    def available(self):
        themes = {}
        for root in self.directories:
            if root.is_dir():
                for directory in root.iterdir():
                    if directory.is_dir() and (directory / "theme.toml").is_file():
                        themes[directory.name] = directory
        # Midnight is the old spelling of Monokai, not a separate choice.
        if "monokai" in themes:
            themes.pop("midnight", None)
        return dict(sorted(themes.items(), key=lambda item: item[0].casefold()))

    def load(self, name):
        # Older init.py files may still request the former dark theme name.
        name = "monokai" if name == "midnight" else name
        directory = self.available().get(name)
        if directory is None:
            raise FileNotFoundError("Unknown theme: " + str(name))
        values = tomllib.loads((directory / "theme.toml").read_text(encoding="utf-8"))
        qss = (ROOT / "themes" / "base.qss").read_text(encoding="utf-8")
        if (directory / "theme.qss").is_file():
            qss += "\n" + (directory / "theme.qss").read_text(encoding="utf-8")
        self.values, self.qss = values, qss
        self.name = name

    def get(self, key, default=None):
        value = self.values
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def set(self, key, value):
        parts = key.split(".")
        scope = self.values
        for part in parts[:-1]:
            scope = scope.setdefault(part, {})
        scope[parts[-1]] = value

    def stylesheet(self, custom=""):
        qss = self.qss
        colors = dict(self.values.get("colors", {}))
        if "hover" not in colors:
            # A row under the mouse: halfway between the panel and selection.
            colors["hover"] = mix(colors.get("panel"), colors.get("selection")) or colors.get("selection", "transparent")
        # Longest names first, so "@panel" never eats part of "@panelx".
        for key in sorted(colors, key=len, reverse=True):
            qss = qss.replace("@" + key, str(colors[key]))
        return qss + "\n" + custom

    def snapshot(self):
        return copy.deepcopy((self.values, self.qss, self.name))

    def restore(self, snapshot):
        self.values, self.qss, self.name = snapshot
