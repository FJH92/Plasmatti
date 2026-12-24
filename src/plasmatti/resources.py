"""The data files of Plasmatti (method library, demo sessions, logo) in plasmatti/data, and whether the desktop
can run."""
from __future__ import annotations

import hashlib as _hashlib
import tempfile as _tempfile
from pathlib import Path as _Path

DATA = _Path(__file__).resolve().parent / 'data'
_DEMO_SUMS = None


def data_names():
    """The names of the data files, as 'demo/Autosampler file.csv'."""
    return sorted(p.relative_to(DATA).as_posix() for p in DATA.rglob('*') if p.is_file())


def has_data(name):
    """True when the data file `name` (a path inside plasmatti/data) exists."""
    return (DATA / name).is_file()


def data_file(name):
    """The bytes of one data file."""
    return (DATA / name).read_bytes()


def demo_checksums():
    """SHA-256 of every file of the packaged demos, so that a demo file is known wherever it lies."""
    global _DEMO_SUMS
    if _DEMO_SUMS is None:
        _DEMO_SUMS = {_hashlib.sha256(data_file(n)).hexdigest() for n in data_names() if n.startswith('demo')}
    return _DEMO_SUMS


def demo_folder(kind='liquid'):
    """The temporary folder in which a demo session of `kind` (liquid, solid or vendor) is written."""
    return _Path(_tempfile.gettempdir()) / 'Plasmatti_demo' / ('Demo session (' + kind + ')')


def extract_demo(kind='liquid'):
    """Write a demo session to a temporary folder (only files that are missing or differ).
    The solid demo uses the same measurement file as the liquid one."""
    folder = demo_folder(kind)
    folder.mkdir(parents=True, exist_ok=True)
    prefix = 'demo/' if kind == 'liquid' else 'demo_' + kind + '/'
    wanted = {key[len(prefix):]: key for key in data_names() if key.startswith(prefix)}
    if kind == 'solid':
        wanted.setdefault('Demo session replicates as csv.csv', 'demo/Demo session replicates as csv.csv')
    for name, key in wanted.items():
        target = folder / name
        raw = data_file(key)
        if not target.is_file() or target.read_bytes() != raw:
            target.write_bytes(raw)
    return folder


try:                                    # the desktop needs PySide6; the rest does not
    import PySide6.QtWidgets as _qt_probe  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
