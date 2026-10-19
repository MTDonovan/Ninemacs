"""Public language-provider API. Text offsets are Python character positions."""
from dataclasses import dataclass, field
from pathlib import Path
import copy
import json
import os
import re


@dataclass(frozen=True)
class CompletionContext:
    text: str
    position: int
    path: Path | None
    language: str
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class CompletionItem:
    label: str
    insert_text: str
    start: int
    end: int
    detail: str = ""
    documentation: str = ""
    additional_edits: tuple = ()


@dataclass(frozen=True)
class Language:
    name: str
    extensions: tuple = ()
    filenames: tuple = ()
    lsp: tuple | None = None
    provider: object = None
    settings: dict = field(default_factory=dict)
    root_markers: tuple = (".git", "pyproject.toml", "setup.cfg", "package.json")
    automatic: bool = True
    trigger_characters: tuple = (".",)


class Languages:
    def __init__(self):
        self.items = {}
        self.generation = 0
        self.register("org", extensions=[".org"], provider=OrgProvider(), trigger_characters=[":", "#", "/"])
        self.register("python", extensions=[".py", ".pyi"], lsp=["@bundled-python"])
        self.register("text", provider=WordProvider(), automatic=False)
        self.defaults = self.snapshot()

    def register(self, name, *, extensions=(), filenames=(), lsp=None, provider=None,
                 settings=None, root_markers=(".git", "pyproject.toml", "setup.cfg", "package.json"),
                 automatic=True, trigger_characters=(".",)):
        """Register or replace a language, using an LSP command or a native provider.

        A native provider is a callable (context -> iterable of CompletionItem),
        or an object with complete(context). Registration order breaks ties.
        """
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
            raise ValueError("Language names use lowercase letters, numbers, underscores and hyphens")
        for values in (extensions, filenames, root_markers, trigger_characters):
            if isinstance(values, str) or not all(isinstance(value, str) for value in values):
                raise TypeError("Language filename, extension, marker and trigger lists must contain strings")
        if any(not value.startswith(".") for value in extensions):
            raise ValueError("Extensions must start with a dot")
        if lsp is not None and (isinstance(lsp, str) or not lsp or not all(isinstance(x, str) and x for x in lsp)):
            raise ValueError("lsp must be a nonempty command list, not a shell string")
        if provider is not None and not (callable(provider) or callable(getattr(provider, "complete", None))):
            raise TypeError("A provider must be callable or implement complete(context)")
        if lsp is not None and provider is not None:
            raise ValueError("Choose an LSP server or a native provider")
        if not isinstance(automatic, bool) or settings is not None and not isinstance(settings, dict):
            raise TypeError("automatic must be a bool and settings must be a dict")
        json.dumps(settings or {})
        language = Language(name, tuple(x.lower() for x in extensions), tuple(filenames),
                            tuple(lsp) if lsp is not None else None, provider, copy.deepcopy(settings or {}),
                            tuple(root_markers), automatic, tuple(trigger_characters))
        self.items.pop(name, None)
        self.items[name] = language
        self.generation += 1
        return language

    def resolve(self, path, fallback="text"):
        if path:
            path = Path(path)
            for language in reversed(tuple(self.items.values())):
                if path.name in language.filenames or path.suffix.lower() in language.extensions:
                    return language
        return self.items.get(fallback, self.items["text"])

    def configure(self, name, **options):
        """Change an existing language without repeating its command or extensions."""
        previous = self.items[name]
        values = {key: getattr(previous, key) for key in Language.__dataclass_fields__ if key != "name"}
        values.update(options)
        if options.get("lsp") is not None:
            values["provider"] = None
        elif options.get("provider") is not None:
            values["lsp"] = None
        return self.register(name, **values)

    def snapshot(self):
        return self.items.copy()

    def restore(self, snapshot):
        self.items = snapshot.copy()
        self.generation += 1


def token_range(context):
    match = re.search(r"[\w-]*$", context.text[:context.position])
    start = match.start()
    end = context.position + len(re.match(r"[\w-]*", context.text[context.position:])[0])
    return start, end


class WordProvider:
    def complete(self, context):
        start, end = token_range(context)
        prefix = context.text[start:context.position]
        values = dict.fromkeys(re.findall(r"[^\W\d][\w'-]*", context.text))
        return [CompletionItem(value, value, start, end, "Document word") for value in values
                if prefix and value.casefold().startswith(prefix.casefold()) and value != context.text[start:end]]


class OrgProvider:
    def complete(self, context):
        from .completion import candidates
        text, point = context.text, context.position
        line = text[text.rfind("\n", 0, point) + 1:point]
        states = context.metadata.get("todo_states", ("TODO", "DONE"))
        start, end, values = candidates(text, point, states)
        detail = "Org"
        drawer = re.fullmatch(r"\s*(:[\w]*)", line)
        if drawer:
            properties = re.findall(r"^\s*:([\w]+):", text, re.M)
            properties += re.findall(r"^#\+PROPERTY:\s+(\w+)", text, re.M | re.I)
            values += [":" + name + ":" for name in properties if (":" + name).casefold().startswith(drawer[1].casefold())]
        link = re.search(r"\[\[(file:|id:|#|\*)([^\]\n]*)$", line)
        if link:
            kind, prefix = link.groups()
            start, end = point - len(prefix), point
            if kind == "file:":
                raw = os.path.expanduser(os.path.expandvars(prefix))
                base = context.path.parent if context.path else Path(context.metadata.get("directory", Path.home()))
                target = Path(raw)
                target = target if target.is_absolute() else base / target
                directory, partial = (target, "") if prefix.endswith(("/", os.sep)) else (target.parent, target.name)
                stem = prefix[:len(prefix) - len(partial)] if partial else prefix
                try:
                    values = [stem + child.name + ("/" if child.is_dir() else "")
                              for child in sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
                              if child.name.casefold().startswith(partial.casefold())]
                except OSError:
                    values = []
            elif kind == "*":
                values = [re.sub(r"^(?:" + "|".join(map(re.escape, states)) + r")\s+", "", title)
                          for title in re.findall(r"^\*+\s+(.+?)(?:\s+:[\w:@#%+-]+:)?$", text, re.M)]
            else:
                key = "ID" if kind == "id:" else "CUSTOM_ID"
                values = re.findall(r"^\s*:" + key + r":\s*(\S+)", text, re.M | re.I)
            values = [value for value in values if value.casefold().startswith(prefix.casefold())]
            detail = "File path" if kind == "file:" else "Org link target"
        elif re.match(r"^\s*#\+begin_src\s+", line, re.I):
            start, end = token_range(context)
            prefix = text[start:point]
            values = [value for value in context.metadata.get("languages", ("python", "sh", "emacs-lisp", "json"))
                      if value.startswith(prefix)]
            detail = "Source-block language"
        elif re.match(r"^\*+\s+.*:[\w@#%+-]*$", line):
            match = re.search(r"[\w@#%+-]*$", line)
            start, end = point - len(match[0]), point
            values = sorted(set(re.findall(r":([\w@#%+-]+)(?=:)", text)))
            values = [value for value in values if value.casefold().startswith(match[0].casefold())]
            detail = "Org tag"
        return [CompletionItem(value, value, start, end, detail) for value in dict.fromkeys(values)]
