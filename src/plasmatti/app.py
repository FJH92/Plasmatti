"""The entry point: desktop application, command line or the demo check."""
from __future__ import annotations

import sys as _sys

from . import resources
from . import identification
from . import build
from . import cli


# Start

CLI_COMMANDS = ('analyze', 'history', 'methods', 'library')


def main(argv=None):
    """Start Plasmatti: the desktop application, or the command line when `argv` starts with a command.

    Also handles --check-demo (check the installation with the demo session) and --make-exe (build
    Plasmatti.exe). Returns the exit code."""
    argv = list(_sys.argv[1:] if argv is None else argv)
    if _sys.version_info < (3, 10):
        raise RuntimeError('Plasmatti needs Python 3.10 or newer.')
    if '--check-demo' in argv:
        return identification.check_real_demo()
    if '--make-exe' in argv:
        return build.make_exe_cli()
    if argv and argv[0] in CLI_COMMANDS:
        return cli.cli_main(argv)
    if not resources.HAVE_QT:
        raise RuntimeError('The desktop needs PySide6. Run: python -m pip install PySide6 PyMuPDF openpyxl')
    from .gui import wizard          # PySide6 is needed only here
    return wizard.gui_main()


def run():
    """The "plasmatti" command (installed with pip): the same as python -m plasmatti."""
    try:
        return main()
    except Exception as exc:                       # a short message, not a traceback
        print('Plasmatti error: ' + str(exc), file=_sys.stderr)
        return 1
