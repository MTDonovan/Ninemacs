"""Loaded as trusted Python after built-ins. Reload from the command palette.

Available: app, app.editor, app.document, app.commands, app.hooks,
app.services, app.renderers, app.theme, app.command, app.bind, app.message,
app.load_script, app.console_command, app.console_commands, app.clear_console,
app.current_editor, app.insert_text, app.key_menu, app.show_key_menu, app.babel.
"""
from datetime import date

# Public helpers for editor commands: from ninemacs.editing import Text

# Hide Sidebar, Write/Split/Read and Save buttons beside the menus.
# Menu commands and keyboard shortcuts remain available.
# app.topbar_buttons_visible = False

# Show project files in the sidebar instead of the Org heading hierarchy.
# Uses the current file's Git root, or its directory outside Git projects.
# app.project_tree_enabled = True
# Optional: pin a root instead of following the current buffer.
# app.project_directory = "~/Projects/my-project"

# Stop adding "CLOSED: [date time]" below headings marked DONE.
# app.org_log_done = False

# Center document columns in any language (View > Novelist Mode).
# app.set_novelist_mode("write", True, width=80, margin=32)
# app.set_novelist_mode("read", True, width=90, margin=32)

# Shared fallback directory for Find file, Browse and unsaved-document Save As.
# An open file's directory still takes precedence.
# app.default_directory = r"C:\Users\YourName\Documents\Notes"
# app.default_directory = "~/Notes"


@app.command("insert-today", title="Insert today's Org date")
def insert_today(app):
    app.insert_text(date.today().strftime("<%Y-%m-%d %a>"))


app.bind("Ctrl+Alt+D", "insert-today")

# Reuse the structure-template menu layout for any commands or callbacks.
# app.key_menu("notes-menu", {
#     "d": ("Insert date", "insert-today"),
#     "f": ("Find file", "file-open"),
#     "p": ("Live Python", lambda app: app.show_console()),
# }, title="Notes")
# app.bind("Ctrl+C, N", "notes-menu")

# Replace a built-in with precisely the same API:
# @app.command("org-next-heading", replace=True, title="Next heading, my way")
# def next_heading(app):
#     app.goto_heading(1)
#     app.message("You are the boss.")

# Semantic styles (the separate custom.qss file styles widgets):
# app.theme.set("org.heading", "#ac7045")

# Before-save hooks can edit the canonical source through the editor:
# def before_save(app):
#     app.message("Saving " + str(app.document.path or "new note"))
# app.hooks.add("before-save", before_save)

# Renderers receive (Element, Renderer); register with replace=True to override.
# app.renderers.register("heading", my_heading_renderer, replace=True)

# Tab policies apply to existing and future editors on configuration reload.
# app.configure_tabs("python", width=4, insert_spaces=True)
# app.configure_tabs("toml", width=4, insert_spaces=True)
# app.configure_tabs("qss", width=4, insert_spaces=True)
# app.configure_tabs("org", width=2, insert_spaces=True)
# app.configure_tabs("text", width=4, insert_spaces=True)
# Use insert_spaces=False for literal tabs in a code editor.

# Indentation guides follow each language's Tab width.
# app.set_indent_guides(False)
# app.theme.set("editor.indent_guide_color", "#353535")

# Split configuration into scripts relative to this configuration directory.
# The scripts can use app directly; no imports or __init__.py are required.
# app.load_script("scripts/hotkeys.py")
# app.load_script("scripts/commands.py")

# Functions registered here are callable directly in Live Python.
# Arguments and return values work like ordinary Python functions; app is
# available from this config's namespace, rather than injected as an argument.
# @app.console_command("current_file")
# def current_file():
#     return app.document.path
# Then run: print(current_file())
# Live Python also includes clear() to clear output without losing variables.

# Optional shortcut for the built-in region replacement command:
# app.bind("Ctrl+Alt+H", "replace-string")

# Shared Org/Python suggestions (Ctrl+Alt+I); F1 docs, Ctrl+Shift+Space
# signatures, Alt+. definition. Ctrl+Space remains the mark command.
# The packaged app includes its Python language server.
# app.intelligence.configure(automatic=True, delay=220)
# app.languages.configure("org", automatic=False)
# app.languages.configure("python", settings={
#     "pylsp": {"plugins": {"jedi": {"environment": r"C:\project\.venv\Scripts\python.exe"}}}
# })
# Future languages can use any separately installed stdio LSP server:
# app.languages.register("javascript", extensions=[".js"],
#                        lsp=["typescript-language-server", "--stdio"])

# Per-block project venv: #+begin_src python :venv ".venv"
# Paths are relative to the Org file; Windows/Linux Python is selected automatically.
# Python source blocks: C-c C-c executes and updates #+RESULTS output.
# The default finds an installed Python in packaged builds. Optional override:
# app.babel.configure(python="python3", timeout=30)
# app.babel.configure(python=r"C:\venvs\notes\Scripts\python.exe", timeout=60)
