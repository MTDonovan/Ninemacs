"""stdio Python language-server entry point, shared by source and frozen builds."""
import logging
import sys


def run():
    logging.basicConfig(level=logging.ERROR, stream=sys.stderr)
    # The server already runs separately from the UI. Use that interpreter
    # directly for the default environment in source and frozen launches,
    # avoiding an unnecessary Jedi child that can outlive a killed server.
    # Explicit project/virtualenv interpreters still use Jedi's subprocesses.
    import jedi.api.environment
    jedi.api.environment.get_default_environment = jedi.api.environment.InterpreterEnvironment
    from pylsp.python_lsp import PythonLSPServer, start_io_lang_server
    start_io_lang_server(sys.stdin.buffer, sys.stdout.buffer, False, PythonLSPServer)
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
