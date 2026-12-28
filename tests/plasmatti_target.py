"""The tests run the package in src/.

    python -m unittest discover -s tests
"""
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = Path(__file__).resolve().parent / 'files'          # invented files in the layouts of different instruments
PERKINELMER = [str(FILES / 'perkinelmer' / n) for n in ('Demo session replicates as csv.csv', 'Autosampler file.csv')]

HAVE_QT = importlib.util.find_spec('PySide6') is not None      # the tests of the window are skipped without it


def load():
    """(module with every name of Plasmatti, command that starts it, environment for that command)."""
    src = str(ROOT / 'src')
    if src not in sys.path:
        sys.path.insert(0, src)
    import plasmatti.everything as everything
    env = dict(os.environ, PYTHONPATH=src + os.pathsep + os.environ.get('PYTHONPATH', ''))
    return everything, [sys.executable, '-m', 'plasmatti'], env
