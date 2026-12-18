"""Building the self-contained Windows program with PyInstaller."""
from __future__ import annotations

from pathlib import Path
import glob
import importlib.util
import os
import shutil
import struct
import subprocess
import sys
import tempfile

from . import resources


# Create a self-contained Plasmatti program (Plasmatti.exe on Windows) in a folder the user chooses.
#
# The program needs no Python on the computer where it runs. It is built with PyInstaller, which is
# installed with pip the first time (internet needed once). If a code-signing certificate is installed
# on the building computer (Windows), the program is signed automatically; otherwise it is left unsigned.
#
#     plasmatti --make-exe

EXE_BASENAME = 'Plasmatti'
TIMESTAMP_URL = 'http://timestamp.digicert.com'
SIGN_CERT_ENV = 'PLASMATTI_SIGN_CERT'          # optional: SHA-1 thumbprint of the certificate to use


def is_windows():
    """True when running on Windows."""
    return sys.platform.startswith('win')


def is_frozen():
    """True inside the built program (there is nothing to build from)."""
    return bool(getattr(sys, 'frozen', False))


def main_script():
    """The package's __main__.py, which the program is built from. None inside the built program."""
    if is_frozen():
        return None
    return Path(__file__).resolve().parent / '__main__.py'


def exe_path(script, out_dir=None):
    """Where the program is saved: out_dir, or the current folder."""
    folder = Path(out_dir).resolve() if out_dir else Path.cwd()
    return folder / (EXE_BASENAME + ('.exe' if is_windows() else ''))


def needs_internet():
    """True when PyInstaller still has to be downloaded (only the first time)."""
    return importlib.util.find_spec('PyInstaller') is None


def icon_bytes():
    """The Plasmatti logo as a Windows icon (.ico), made from the logo with Qt: PNG images of 16 to 256 pixels
    (an icon file may hold PNG images; Windows Vista and later read them). b'' when Qt or the logo is missing."""
    if not resources.has_data('plasmatti_logo.png'):
        return b''
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtGui import QImage
    except ImportError:
        return b''
    image = QImage.fromData(resources.data_file('plasmatti_logo.png'))
    if image.isNull():
        return b''
    images = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        scaled = image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        scaled.save(buffer, 'PNG')
        buffer.close()
        images.append((size, bytes(data)))
    head = struct.pack('<HHH', 0, 1, len(images))
    entries, body, start = b'', b'', 6 + 16 * len(images)
    for size, png in images:
        entries += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(png), start + len(body))
        body += png
    return head + entries + body


def _build_run(cmd, log, cwd=None):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if is_windows() else 0
    log(' '.join(f'"{c}"' if ' ' in str(c) else str(c) for c in cmd))
    proc = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, creationflags=flags)
    out = (proc.stdout or '') + (proc.stderr or '')
    for line in out.splitlines():
        log(line)
    return proc.returncode, out


def ensure_pyinstaller(log):
    """Install PyInstaller with pip when it is missing (needs an internet connection once)."""
    if not needs_internet():
        return
    log('Installing PyInstaller (once)')
    code, out = _build_run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', 'pyinstaller'], log)
    importlib.invalidate_caches()
    if code != 0 or importlib.util.find_spec('PyInstaller') is None:
        tail = '\n'.join(out.strip().splitlines()[-8:])
        raise RuntimeError('PyInstaller could not be installed (an internet connection is needed once).\n\n' + tail)


def find_signtool():
    """Path of the Windows SDK signtool, or None when it is not installed."""
    tool = shutil.which('signtool')
    if tool:
        return tool
    roots = [os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), os.environ.get('ProgramFiles', r'C:\Program Files')]
    found = []
    for root in roots:
        found += glob.glob(os.path.join(root, 'Windows Kits', '10', 'bin', '*', 'x64', 'signtool.exe'))
    return sorted(found)[-1] if found else None


def has_code_signing_certificate(log):
    """True when a code-signing certificate is available (the environment setting or the Windows certificate
    store), so that Plasmatti.exe can be signed."""
    if os.environ.get(SIGN_CERT_ENV):
        return True
    code, out = _build_run(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                      '(Get-ChildItem Cert:\\CurrentUser\\My -CodeSigningCert | Measure-Object).Count'], log)
    try:
        return code == 0 and int(out.strip().splitlines()[-1]) > 0
    except (ValueError, IndexError):
        return False


def sign_exe(exe, log):
    """Sign with an installed code-signing certificate. Returns a sentence for the user."""
    if not is_windows():
        return 'Not signed (signing is done on Windows only).'
    tool = find_signtool()
    if not tool or not has_code_signing_certificate(log):
        return ('Not signed: no code-signing certificate is installed on this computer. Windows will show '
                '"Windows protected your PC" the first time; click "More info" and "Run anyway".')
    cert = os.environ.get(SIGN_CERT_ENV)
    cmd = [tool, 'sign', '/fd', 'SHA256', '/tr', TIMESTAMP_URL, '/td', 'SHA256']
    cmd += ['/sha1', cert] if cert else ['/a']
    code, out = _build_run(cmd + [str(exe)], log)
    if code != 0:
        return 'Not signed: signing failed (' + (out.strip().splitlines() or ['unknown error'])[-1] + ').'
    return 'Signed with the code-signing certificate of this computer.'


def build_exe(script=None, log=None, icon=None, out_dir=None):
    """Build the self-contained program in `out_dir` (default: the current folder). Returns (path, signing sentence)."""
    lines = []

    def say(text):
        lines.append(str(text))
        if log:
            log(str(text))
    if is_frozen():
        raise RuntimeError('This is already the built program; build it from Plasmatti started with Python.')
    script = Path(script).resolve() if script else main_script()
    if script is None or not script.is_file():
        raise RuntimeError('The Plasmatti package was not found.')
    target = exe_path(script, out_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    ensure_pyinstaller(say)
    with tempfile.TemporaryDirectory(prefix='plasmatti_build_') as tmp:
        tmp = Path(tmp)
        cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
               '--name', EXE_BASENAME, '--distpath', tmp / 'dist', '--workpath', tmp / 'work', '--specpath', tmp]
        ico = icon if icon is not None else icon_bytes()
        if ico:
            (tmp / 'plasmatti.ico').write_bytes(ico)
            cmd += ['--icon', tmp / 'plasmatti.ico']
        for module in ('openpyxl', 'pymupdf', 'fitz', 'xlrd'):
            if importlib.util.find_spec(module) is not None:
                cmd += ['--hidden-import', module]
        # a small starting file, and the package with its data files collected
        launcher = tmp / 'Plasmatti.py'
        launcher.write_text('from plasmatti.app import main\nraise SystemExit(main())\n', encoding='utf-8')
        cmd += ['--paths', script.parent.parent, '--collect-submodules', 'plasmatti', '--collect-data', 'plasmatti']
        script = launcher
        for unused in ('tkinter', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.Qt3DCore',
                       'PySide6.QtMultimedia', 'PySide6.QtQuick', 'PySide6.QtQml'):
            cmd += ['--exclude-module', unused]
        code, out = _build_run(cmd + [script], say, cwd=tmp)
        built = tmp / 'dist' / target.name
        if code != 0 or not built.is_file():
            tail = '\n'.join(out.strip().splitlines()[-12:])
            raise RuntimeError('The program could not be built.\n\n' + tail)
        note = sign_exe(built, say)
        if target.exists():
            target.unlink()
        shutil.move(str(built), str(target))
    say(f'Created {target} ({target.stat().st_size / 1e6:.0f} MB). {note}')
    return target, note


def make_exe_cli():
    """`plasmatti --make-exe`: build with progress printed to the console."""
    path, note = build_exe(log=lambda text: print(text, flush=True))
    print(f'\nDone: {path}\n{note}')
    return 0
