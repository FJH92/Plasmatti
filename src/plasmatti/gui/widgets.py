"""Shared Qt widgets and dialogs of the desktop application."""
from __future__ import annotations

from pathlib import Path
import copy
import re

from PySide6.QtCore import QLocale
from PySide6.QtCore import QTimer
from PySide6.QtCore import Qt
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QButtonGroup
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QDialogButtonBox
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QFormLayout
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QGridLayout
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QInputDialog
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QListWidget
from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtWidgets import QMessageBox
from PySide6.QtWidgets import QPlainTextEdit
from PySide6.QtWidgets import QProgressBar
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QRadioButton
from PySide6.QtWidgets import QScrollArea
from PySide6.QtWidgets import QSpinBox
from PySide6.QtWidgets import QTableWidget
from PySide6.QtWidgets import QTableWidgetItem
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget

from .. import core
from .. import vendor_exports
from .. import methods
from .. import winlab_db
from .. import importers
from .. import preparation
from .. import dissolution_files
from .. import identification
from .. import workbooks


# Plasmatti shared Qt widgets and dialogs.
#
# All dialogs edit a DRAFT (deep copy, or a table that is only read on OK) and
# commit atomically; Cancel or a validation error leaves the active project
# untouched. Message boxes go through ``ui`` so tests can run headless.


# --------------------------------------------------------------------------
# Message boxes (replaceable in tests)
# --------------------------------------------------------------------------

def split_message(text, limit=110):
    """Split a message into (headline, details). The headline is the first line (or
    first sentence if that line is long); the rest is shown only on request."""
    text = str(text).strip()
    first, _, rest = text.partition('\n')
    first = first.strip()
    if len(first) > limit:
        cut = first.rfind('. ', 0, limit + 40)
        if 20 < cut:
            rest = (first[cut + 2:] + ('\n' + rest if rest else '')).strip()
            first = first[:cut + 1]
    return first, rest.strip()


def _box(icon, parent, title, text, buttons=QMessageBox.Ok):
    """The whole message is always shown (no 'Show Details' button)."""
    return QMessageBox(icon, title, str(text).strip(), buttons, parent)


class _UI:
    def info(self, parent, title, text):
        _box(QMessageBox.Information, parent, title, text).exec()

    def warn(self, parent, title, text):
        _box(QMessageBox.Warning, parent, title, text).exec()

    def ask(self, parent, title, text, default_yes=False, yes='Yes', no='No'):
        """A question with buttons that say what they do (yes/no labels); True for the first button."""
        box = _box(QMessageBox.Question, parent, title, text, QMessageBox.NoButton)
        b_yes = box.addButton(yes, QMessageBox.YesRole)
        b_no = box.addButton(no, QMessageBox.NoRole)
        box.setDefaultButton(b_yes if default_yes else b_no)
        box.setEscapeButton(b_no)
        box.exec()
        return box.clickedButton() is b_yes

    def ask3(self, parent, title, text, yes='Yes', no='No'):
        box = _box(QMessageBox.Question, parent, title, text, QMessageBox.NoButton)
        b_yes = box.addButton(yes, QMessageBox.YesRole)
        b_no = box.addButton(no, QMessageBox.NoRole)
        box.addButton('Cancel', QMessageBox.RejectRole)
        box.exec()
        return 'yes' if box.clickedButton() is b_yes else 'no' if box.clickedButton() is b_no else 'cancel'

    def text(self, parent, title, label, default=''):
        value, ok = QInputDialog.getText(parent, title, label, QLineEdit.Normal, default)
        return value if ok else None


ui = _UI()


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

_EXECUTOR = None


def _executor():
    global _EXECUTOR
    if _EXECUTOR is None:
        # Import the submodule directly: in Python 3.15 'concurrent.futures' binds ThreadPoolExecutor as a lazy
        # import, and with PySide6 6.12 loaded 'from concurrent.futures import ThreadPoolExecutor' inside a function
        # returns the unresolved lazy object ("'lazy_import' object is not callable").
        import concurrent.futures.thread as _thread
        _EXECUTOR = _thread.ThreadPoolExecutor(max_workers=1, thread_name_prefix='plasmati-work')
    return _EXECUTOR


def run_task(parent, title, fn):
    """Run file/CPU work off the UI thread while a busy dialog keeps the window responsive.

    The work runs in a plain Python worker thread that never touches Qt; the
    UI thread polls it with a QTimer. (A QThread signalling into a
    nested modal loop; an offscreen stress run showed a native crash there.)
    Exceptions are re-raised on the UI thread; the project is only changed by
    the caller after success.
    """
    from concurrent.futures import wait as _wait
    future = _executor().submit(fn)
    _wait([future], timeout=0.15)          # short jobs finish without flashing a dialog
    if not future.done():
        dialog = QDialog(parent)
        dialog.setWindowTitle(title)
        dialog.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.CustomizeWindowHint)
        dialog.setAttribute(Qt.WA_DeleteOnClose, False)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(title))
        progress = QProgressBar()
        progress.setRange(0, 0)
        layout.addWidget(progress)
        dialog.setMinimumWidth(420)
        dialog.reject = lambda: None        # cannot be closed while the work runs
        timer = QTimer(dialog)
        timer.setInterval(40)
        timer.timeout.connect(lambda: dialog.done(0) if future.done() else None)
        timer.start()
        dialog.exec()
        timer.stop()
        dialog.deleteLater()
    return future.result()


def readonly(text) -> QTableWidgetItem:
    """A table cell that cannot be edited."""
    item = QTableWidgetItem('' if text is None else str(text))
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


def table_setup(table: QTableWidget, stretch_cols=(), minimum_height=200):
    """Common look of a table: alternating rows, whole-row selection, columns sized to their content."""
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.setMinimumHeight(minimum_height)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    for c in range(table.columnCount()):
        table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
    for c in stretch_cols:
        table.horizontalHeader().setSectionResizeMode(c, QHeaderView.Stretch)


def numeric_text(value):
    """A number as text with up to 9 significant digits; empty for None."""
    return '' if value is None else f'{value:.9g}'


def system_decimal_mark():
    """The decimal mark this computer uses (Windows regional settings): ',' or '.'."""
    try:
        mark = QLocale.system().decimalPoint()
    except Exception:
        return '.'
    return ',' if mark == ',' else '.'


class AmbiguousNumber(ValueError):
    """A typed number with two possible meanings, such as "1,125"."""


_ONE_COMMA = re.compile(r'^[+\-]?\d*,\d+$')
_COMMA_GROUPS = re.compile(r'^[+\-]?[1-9]\d{0,2}(?:,\d{3})+$')


def parse_cell(text, name, decimal='auto'):
    """A number typed by hand. On a computer that uses a decimal comma, "1,125" is 1.125;
    on a computer that uses a decimal point it could be 1.125 or 1125, so it is refused."""
    text = (text or '').strip()
    if not text:
        return None
    if decimal == 'auto':
        bare = re.sub(r"[\s'’]", '', text)
        if system_decimal_mark() == ',' and _ONE_COMMA.match(bare):
            text = bare.replace(',', '.')
        elif _COMMA_GROUPS.match(bare):
            a, b = bare.replace(',', '.'), bare.replace(',', '')
            raise AmbiguousNumber(f'{name}: is "{text}" {a} or {b}? Type {a} with a point, or {b} without the comma.')
    try:
        return importers.number(text, decimal=decimal)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{name}: {exc}') from None


def card(title, subtitle=''):
    """A framed box with a title and an optional subtitle; returns (frame, layout)."""
    frame = QFrame()
    frame.setFrameShape(QFrame.StyledPanel)
    v = QVBoxLayout(frame)
    head = QLabel(title)
    head.setWordWrap(True)
    head.setStyleSheet('font-size: 14px; font-weight: 650;')
    v.addWidget(head)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setWordWrap(True)
        sub.setStyleSheet('color: #475569;')
        v.addWidget(sub)
    return frame, v


def banner(text='', tone='info'):
    """A coloured message line; `tone` is info, ok, warn or bad."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    set_tone(label, tone)
    return label


def set_tone(label, tone):
    """Set the colour of a message line: info, ok, warn or bad."""
    colours = {'info': ('#EEF4FB', '#1E3A5F'), 'ok': ('#ECF8F0', '#14532D'),
               'warn': ('#FFF4E5', '#7C2D12'), 'bad': ('#FDECEC', '#7F1D1D')}
    bg, fg = colours.get(tone, colours['info'])
    label.setStyleSheet(f'background:{bg}; color:{fg}; padding:8px 10px; border-radius:5px; font-weight:600;')


def question_text(text):
    """Rich text for a full question: bold headline, then every line of the explanation."""
    import html
    head, _, rest = str(text).strip().partition('\n')
    parts = [f'<p style="font-size:16px; font-weight:650; margin:0 0 6px 0;">{html.escape(head)}</p>']
    for line in [x for x in rest.split('\n') if x.strip()]:
        esc = html.escape(line.strip())
        if esc.startswith('If you answer') or esc.startswith('If you do not want'):
            colon = esc.find(':')
            esc = f'<b>{esc[:colon + 1]}</b>{esc[colon + 1:]}' if colon > 0 else esc
        indent = ('margin:2px 0 2px 18px;' if esc.startswith('\u2022') else 'margin:4px 0;') + ' font-size:14px;'
        parts.append(f'<p style="{indent}">{esc}</p>')
    return ''.join(parts)


def question_banner(parent, text):
    """The whole question with its explanation (no hidden details)."""
    label = QLabel(question_text(text))
    label.setTextFormat(Qt.RichText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    label.setStyleSheet('background:#FFF4E5; color:#1F2937; padding:10px 12px; border-radius:5px;')
    return label


HELP_OVERVIEW = (
    '## How Plasmatti works\n'
    'Plasmatti turns the files exported by the ICP-OES instrument into the results report, in six steps. The steps '
    'are listed on the left. Click a finished step to go back to it; Next brings you forward again.\n'
    '1. Import: choose the files of one measurement session.\n'
    '2. Questions: Plasmatti identifies samples, blanks and standards by itself and asks only what it cannot decide '
    'safely.\n'
    '3. Samples: how the samples were prepared (liquid or solid, dilution, mass and volume) and the unit of the results.\n'
    '4. Calculation rules: how the results are calculated; the defaults are already selected.\n'
    '5. Results: every result, with how it was calculated.\n'
    '6. Export: the results workbook and the explanations are written to a new folder.\n'
    'Every step is always shown. Answers that Plasmatti already knows are filled in; check them and click Next.')

HELP_WORDS = (
    '## Words used\n'
    'Session (run): everything the instrument measured in one go from one autosampler tray.\n'
    'Replicate: one of the repeated readings (usually 3 to 5) of the same solution; the result uses their mean.\n'
    'Blank: a solution without the elements; its reading is subtracted. Sample blanks are measured with the samples, '
    'standard blanks with the standards.\n'
    'Standard: a solution of known concentration (for example 1 and 20 mg/L) used to correct the readings.\n'
    'RSD: relative standard deviation of the replicates, in %.\n'
    'LOQ / DL: limit of quantification / detection limit. A result below it is reported as "<limit".\n'
    'Wavelength (line) and view: each element is measured at several wavelengths, axially or radially; Plasmatti uses '
    'the best one.\n'
    'Dilution factor: how many times a sample was diluted before it was measured (1 mL made up to 10 mL = 10).\n'
    'Extrapolated (↑): above the highest standard; the value is less certain.')


def _help_html(text):
    """'## Heading' lines become headings; other lines become paragraphs."""
    import html as _html
    out = []
    for raw in str(text).split('\n'):
        block = raw.strip()
        if not block:
            continue
        if block.startswith('## '):
            out.append(f'<h3 style="color:#20334B; margin:14px 0 4px 0;">{_html.escape(block[3:])}</h3>')
        elif raw.startswith('    '):          # a formula: own line, indented, upright serif
            out.append(f'<p style="margin:4px 0 4px 28px; font-family:Cambria, \'Times New Roman\', serif; '
                       f'font-size:15px; white-space:pre;">{_html.escape(block)}</p>')
        else:
            out.append(f'<p style="margin:3px 0;">{_html.escape(block)}</p>')
    return ''.join(out)


def show_help(parent, title, text, extras=True):
    """The instructions of a page, followed by the overview of the six steps and the words used."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(820, 680)
    v = QVBoxLayout(dlg)
    from PySide6.QtWidgets import QTextBrowser
    view = QTextBrowser()
    view.setOpenExternalLinks(False)
    view.setStyleSheet('font-size:14px;')
    view.setHtml(_help_html(text + ('\n' + HELP_OVERVIEW + '\n' + HELP_WORDS if extras else '')))
    v.addWidget(view, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dlg.reject)
    v.addWidget(buttons)
    dlg.help_view = view
    if getattr(show_help, 'no_exec', False):          # tests
        return dlg
    dlg.exec()
    dlg.deleteLater()
    return dlg


def help_row(layout, parent, summary_text, help_title, help_text):
    """Compact page header: one bold summary line and a 'Read instructions' button
    that opens the details (same pattern as Elementti)."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    label = QLabel(summary_text)
    label.setWordWrap(True)
    label.setStyleSheet('font-weight: 600;')
    button = QPushButton('Read instructions')
    button.setFixedWidth(130)
    button.setToolTip('Show instructions for this page')
    button.clicked.connect(lambda: show_help(parent, help_title, help_text))
    row.addWidget(label, 1)
    row.addWidget(button)
    layout.addLayout(row)
    return button


def scrolling(widget):
    """Put a widget in a scroll area without a frame."""
    area = QScrollArea()
    area.setFrameShape(QFrame.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(widget)
    return area


def pick_history_run(parent, runs):
    """Searchable list of run folders (separate runs are never pooled)."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Choose one analytical run')
    dialog.resize(940, 600)
    v = QVBoxLayout(dialog)
    v.addWidget(QLabel('Search by date, method or requester. Separate runs are never pooled.'))
    search = QLineEdit()
    search.setPlaceholderText('Filter run folders')
    v.addWidget(search)
    listing = QListWidget()
    v.addWidget(listing)
    for i, run in enumerate(runs):
        item = QListWidgetItem(run.label)
        item.setData(Qt.UserRole, i)
        listing.addItem(item)

    def filter_list(text):
        for i in range(listing.count()):
            listing.item(i).setHidden(text.casefold() not in listing.item(i).text().casefold())
    search.textChanged.connect(filter_list)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    v.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    listing.itemDoubleClicked.connect(lambda *_: dialog.accept())
    if dialog.exec() != QDialog.Accepted or listing.currentItem() is None:
        return None
    return runs[listing.currentItem().data(Qt.UserRole)]

def write_autosampler_file(path, rows, note=''):
    """An autosampler file with number, position and sample name, which Plasmatti
        reads back. rows: [(measurement, position, name)]; a position is written once. Returns the number of
        measurements left out because they have no position (measured by hand)."""
    import openpyxl
    by_pos, no_pos = {}, 0
    for seq, pos, name in rows:
        if pos is None:
            no_pos += 1
            continue
        if pos in by_pos and by_pos[pos] != name:
            raise ValueError(f'Position {pos} has two different names ("{by_pos[pos]}" and "{name}"). An autosampler '
                             'file has one name per position: make the names the same, then save again.')
        by_pos.setdefault(pos, name)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Autosampler'
    ws.append(['No.', 'Position', 'Sample name'])
    for i, pos in enumerate(sorted(by_pos), 1):
        ws.append([i, pos, by_pos[pos]])
    ws.append([])
    if note:
        ws.append([note])
    ws.append([f'How to cite Plasmatti: {core.APP_CITATION_TEXT}'])
    ws.column_dimensions['C'].width = 40
    workbooks.save_workbook(wb, path)
    back, _ = importers.parse_autosampler(path)
    if back != by_pos:
        raise ValueError('The saved file could not be read back with the same names.')
    return no_pos

def edit_sample_names(parent, rows, edits, note=''):
    """The sample names of a database import, in a table the analyst can edit. rows: [(measurement,
        position, instrument name)]; edits: {measurement: name}. Returns (edits, names_file) or None when
        cancelled. Only names that differ from the instrument's are kept as edits."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Sample names')
    dialog.resize(900, 640)
    v = QVBoxLayout(dialog)
    intro = QLabel('The sample names are read from the instrument database. Edit a name in the column "Name used". '
                   'The database is not changed; where a name was edited, the results show both names. Plasmatti '
                   'recognises blanks and standards from their names, so it checks the session again after an edit.')
    intro.setWordWrap(True)
    v.addWidget(intro)
    table = QTableWidget(len(rows), 4)
    table.setHorizontalHeaderLabels(['Measurement', 'Position', 'Instrument name', 'Name used'])
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
    table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
    for i, (seq, pos, name) in enumerate(rows):
        for c, text in enumerate((str(seq), '' if pos is None else str(pos), name)):
            item = QTableWidgetItem(text)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            table.setItem(i, c, item)
        table.setItem(i, 3, QTableWidgetItem(edits.get(seq, name)))
    v.addWidget(table, 1)
    status = QLabel('')
    status.setWordWrap(True)
    v.addWidget(status)
    state = {'file': ''}

    def current():
        out = {}
        for i, (seq, _, name) in enumerate(rows):
            text = (table.item(i, 3).text() if table.item(i, 3) else '').strip()
            if text and text != name:
                out[seq] = text
        return out

    def mark(*_):
        # both name columns: very light green when unchanged, very light orange when edited
        table.blockSignals(True)
        changed = current()
        for i, (seq, _, _) in enumerate(rows):
            colour = QColor('#FFF1E0') if seq in changed else QColor('#F0FBF3')
            for c in (2, 3):
                item = table.item(i, c)
                if item is not None:
                    item.setBackground(colour)
        table.blockSignals(False)
        status.setText(f'{len(changed)} name(s) edited.' if changed else 'All names as in the instrument database.')

    def load_file():
        path, _ = QFileDialog.getOpenFileName(dialog, 'Load names from an autosampler file', '',
                                              'Autosampler file (*.xls *.xlsx *.csv)')
        if not path:
            return
        try:
            mapping, _ = importers.parse_autosampler(path)
        except Exception as exc:
            ui.warn(dialog, 'Names not loaded', exc)
            return
        used = 0
        for i, (seq, pos, _) in enumerate(rows):
            if pos in mapping:
                table.item(i, 3).setText(mapping[pos])
                used += 1
        state['file'] = path
        mark()
        missing = sum(1 for _, pos, _ in rows if pos not in mapping)
        ui.info(dialog, 'Names loaded', f'{used} name(s) taken from {Path(path).name} by tray position.' +
                (f' {missing} measurement(s) have no position in the file and keep their name.' if missing else ''))

    def save_file():
        path, _ = QFileDialog.getSaveFileName(dialog, 'Save as autosampler file', 'Autosampler file.xlsx',
                                              'Excel workbook (*.xlsx)')
        if not path:
            return
        if not path.lower().endswith('.xlsx'):
            path += '.xlsx'
        names = current()
        try:
            left = write_autosampler_file(path, [(seq, pos, names.get(seq, name)) for seq, pos, name in rows], note)
        except Exception as exc:
            ui.warn(dialog, 'Not saved', exc)
            return
        ui.info(dialog, 'Saved', f'Saved as {Path(path).name}.' +
                (f' {left} measurement(s) without a tray position are not in it.' if left else ''))

    def undo():
        for i, (_, _, name) in enumerate(rows):
            table.item(i, 3).setText(name)
        mark()

    row = QHBoxLayout()
    load_btn = QPushButton('Load names from a file')
    save_btn = QPushButton('Save as autosampler file (Excel)')
    undo_btn = QPushButton('Undo all edits')
    for b in (load_btn, save_btn, undo_btn):
        row.addWidget(b)
    row.addStretch(1)
    v.addLayout(row)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText('Use these names')
    v.addWidget(buttons)
    load_btn.clicked.connect(load_file)
    save_btn.clicked.connect(save_file)
    undo_btn.clicked.connect(undo)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    table.itemChanged.connect(mark)
    mark()
    dialog.table = table
    parent._names_dialog = dialog          # reachable for tests
    if dialog.exec() != QDialog.Accepted:
        return None
    return current(), state['file']

def ask_export_unit(parent, path, examples):
    """Asks for the unit of an export that gives none, and shows some of its concentrations. Returns the unit, or
    None when the user cancels. No unit is chosen beforehand, so that it is never taken by accident."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Unit of the concentrations')
    dialog.resize(640, 480)
    v = QVBoxLayout(dialog)
    intro = QLabel(f'{Path(path).name} does not say in which unit its concentrations are. Choose the unit that was used in '
                   'the instrument software. A wrong unit gives wrong results. If you do not know the unit, cancel and '
                   'look it up in the method of the instrument software.')
    intro.setWordWrap(True)
    v.addWidget(intro)
    if examples:
        v.addWidget(QLabel('Some concentrations in the file, without a unit:'))
        table = QTableWidget(len(examples), 3)
        table.setHorizontalHeaderLabels(['Solution', 'Emission line', 'Concentration'])
        table_setup(table, stretch_cols=(0,), minimum_height=150)
        for r, cells in enumerate(examples):
            for c, text in enumerate(cells):
                table.setItem(r, c, readonly(text))
        v.addWidget(table, 1)
    box = QComboBox()
    box.addItem('Choose the unit', None)
    for unit, meaning in vendor_exports.UNITS_TO_CHOOSE:
        box.addItem(f'{unit} ({meaning})' if meaning else unit, unit)
    v.addWidget(box)
    buttons = QHBoxLayout()
    use = QPushButton('Use this unit')
    use.setEnabled(False)
    cancel = QPushButton('Cancel')
    buttons.addStretch(1)
    buttons.addWidget(use)
    buttons.addWidget(cancel)
    v.addLayout(buttons)
    box.currentIndexChanged.connect(lambda *_: use.setEnabled(box.currentData() is not None))
    use.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)
    accepted = dialog.exec() == QDialog.Accepted
    unit = box.currentData() if accepted else None
    dialog.deleteLater()
    return unit


def describe_export(parent, path, rows):
    """The user describes once which rows and columns of another instrument's export hold what. Returns the
        profile (also saved for the next file from the same instrument) or None."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Describe the columns of this export')
    dialog.resize(1180, 780)
    v = QVBoxLayout(dialog)
    intro = QLabel(f'Plasmatti does not know the layout of {Path(path).name}. Tell it once which rows and columns hold '
                   'what. It checks your choice on the whole file and remembers it for the next file with the same '
                   'columns. Row numbers and column letters are as in the preview below (as in Excel).')
    intro.setWordWrap(True)
    v.addWidget(intro)
    shown_rows = rows[:40]
    width = max((len(r) for r in shown_rows), default=0)

    def letter(c):
        text, n = '', c + 1
        while n:
            n, rest = divmod(n - 1, 26)
            text = chr(65 + rest) + text
        return text
    table = QTableWidget(len(shown_rows), width)
    table.setHorizontalHeaderLabels([letter(c) for c in range(width)])
    table.setVerticalHeaderLabels([str(r + 1) for r in range(len(shown_rows))])
    for r, row in enumerate(shown_rows):
        for c, cell in enumerate(row):
            item = QTableWidgetItem(vendor_exports._cell_text(cell))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            table.setItem(r, c, item)
    table.resizeColumnsToContents()
    for c in range(width):
        table.setColumnWidth(c, min(table.columnWidth(c) + 12, 260))
    table.setMinimumHeight(260)
    v.addWidget(table, 1)

    layout_box = QComboBox()
    layout_box.addItem('One row for each solution and emission line (long table)', 'long')
    layout_box.addItem('One row for each solution, the emission lines in columns across (wide table)', 'wide')
    form = QFormLayout()
    form.addRow('How the table is arranged', layout_box)

    def row_spin(minimum=1, value=1):
        s = QSpinBox()
        s.setRange(minimum, max(1, len(rows)))
        s.setValue(value)
        return s

    def column_box(optional=True):
        b = QComboBox()
        if optional:
            b.addItem('(not in the export)', None)
        for c in range(width):
            b.addItem(letter(c), c)
        return b
    header_row = row_spin(1, 1)
    first_row = row_spin(1, 2)
    unit_box = QComboBox()
    unit_box.addItem('(given in the export)', '')
    for unit in ('mg/L', 'ppm', 'µg/L', 'ppb'):
        unit_box.addItem(unit, unit)
    form.addRow('Row with the column names (long) or the emission lines (wide)', header_row)
    form.addRow('First row with measurements', first_row)
    fields = [('label', 'Solution name', False), ('line', 'Emission line (long table only)', True),
              ('mean', 'Concentration, mean (long table only)', True), ('sd', 'Standard deviation', True),
              ('rsd', 'RSD (%)', True), ('replicate', 'Replicate number (one row per replicate)', True),
              ('nominal', 'Standard concentration (nominal)', True), ('sequence', 'Run order (measurement number)', True),
              ('position', 'Autosampler position', True), ('unit', 'Unit of each row', True)]
    boxes = {}
    for key, text, optional in fields:
        boxes[key] = column_box(optional)
        form.addRow(text, boxes[key])
    quantity_row = QSpinBox()
    quantity_row.setRange(0, max(1, len(rows)))
    quantity_row.setSpecialValueText('(none)')
    unit_row = QSpinBox()
    unit_row.setRange(0, max(1, len(rows)))
    unit_row.setSpecialValueText('(none)')
    quantity_names = {k: QComboBox() for k in ('mean', 'sd', 'nominal')}
    form.addRow('Wide table: row naming what each column holds', quantity_row)
    form.addRow('Wide table: row with the units', unit_row)
    for key, text in (('mean', 'Wide table: name of the mean concentration columns'),
                      ('sd', 'Wide table: name of the standard deviation columns'),
                      ('nominal', 'Wide table: name of the standard concentration columns')):
        form.addRow(text, quantity_names[key])
    form.addRow('Unit, if the export does not give it', unit_box)
    join = QCheckBox('Join rows named "name - 1", "name - 2" and so on into one measurement with replicates')
    join.setChecked(True)
    form.addRow('Replicates in the name', join)
    name = QLineEdit(f'Export like {Path(path).name}')
    form.addRow('Name of this layout (to find it again)', name)
    holder = QWidget()
    holder.setLayout(form)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(holder)
    scroll.setMinimumHeight(250)
    v.addWidget(scroll, 1)
    result = QLabel('')
    result.setWordWrap(True)
    v.addWidget(result)

    def fill_quantities():
        r = quantity_row.value() - 1
        texts = sorted({vendor_exports._cell_text(c) for c in rows[r] if vendor_exports._cell_text(c)}) if r >= 0 else []
        for key, box in quantity_names.items():
            keep = box.currentData()
            box.clear()
            box.addItem('(not in the export)' if key != 'mean' else '(every emission line column)', None)
            for t in texts:
                box.addItem(t, t)
            i = box.findData(keep)
            box.setCurrentIndex(max(0, i))

    def guess():
        """Starts from what Plasmatti can tell: the row whose cells look like column names or emission lines."""
        for r, row in enumerate(rows[:12]):
            keys = [vendor_exports._vendor_header_key(c) for c in row]
            lines = sum(vendor_exports.vendor_channel(c) is not None for c in row)
            if lines >= 2:
                layout_box.setCurrentIndex(layout_box.findData('wide'))
                header_row.setValue(r + 1)
                first_row.setValue(min(len(rows), r + 2))
                return
            hits = {f: c for f, aliases in vendor_exports.LONG_ALIASES.items() for c, k in enumerate(keys) if k in aliases}
            if len(hits) >= 2:
                header_row.setValue(r + 1)
                first_row.setValue(min(len(rows), r + 2))
                for f, c in hits.items():
                    if f in boxes:
                        boxes[f].setCurrentIndex(boxes[f].findData(c))
                return
    guess()
    quantity_row.valueChanged.connect(fill_quantities)
    fill_quantities()

    def profile():
        layout = layout_box.currentData()
        p = {'name': name.text().strip() or f'Export like {Path(path).name}', 'version': vendor_exports.VENDOR_PROFILE_VERSION,
             'layout': layout, 'first_data_row': first_row.value() - 1, 'default_unit': unit_box.currentData() or '',
             'join_name_replicates': join.isChecked()}
        if layout == 'long':
            cols = {k: b.currentData() for k, b in boxes.items() if b.currentData() is not None}
            p.update({'header_row': header_row.value() - 1, 'columns': cols,
                      'header_names': {k: vendor_exports._cell_text(rows[header_row.value() - 1][c])
                                       for k, c in cols.items() if c < len(rows[header_row.value() - 1])}})
        else:
            quantities = {k: b.currentData() for k, b in quantity_names.items()
                          if b.currentData() is not None or k == 'mean'}
            p.update({'line_row': header_row.value() - 1,
                      'quantity_row': quantity_row.value() - 1 if quantity_row.value() else None,
                      'unit_row': unit_row.value() - 1 if unit_row.value() else None,
                      'label_col': boxes['label'].currentData(), 'sequence_col': boxes['sequence'].currentData(),
                      'position_col': boxes['position'].currentData(), 'quantities': quantities})
        return p

    state = {}

    def check():
        p = profile()
        if p['layout'] == 'long' and not {'label', 'line', 'mean'} <= set(p['columns']):
            result.setText('A long table needs at least the solution name, the emission line and the mean concentration.')
            return
        if p['layout'] == 'wide' and p.get('label_col') is None:
            result.setText('A wide table needs at least the column of the solution names.')
            return
        try:
            got, standards = vendor_exports.parse_vendor_table(path, p)
        except Exception as exc:
            result.setText(f'Not readable with these choices: {exc}')
            state.pop('profile', None)
            use.setEnabled(False)
            return
        solutions = len({r.sequence for r in got.readings})
        lines = sorted({r.channel for r in got.readings})
        text = (f'Read: {solutions} solutions, {len(lines)} emission lines ({", ".join(lines[:6])}'
                + (' and more' if len(lines) > 6 else '') + f'), {len(standards)} standards with their '
                'concentrations given in the export.')
        if got.warnings:
            text += ' ' + ' '.join(got.warnings[:2])
        result.setText(text)
        state['profile'] = p
        use.setEnabled(True)
    buttons = QHBoxLayout()
    check_btn = QPushButton('Check these choices on the whole file')
    use = QPushButton('Use and remember this layout')
    use.setEnabled(False)
    cancel = QPushButton('Cancel')
    buttons.addWidget(check_btn)
    buttons.addStretch(1)
    buttons.addWidget(use)
    buttons.addWidget(cancel)
    v.addLayout(buttons)
    check_btn.clicked.connect(check)
    use.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)
    join.toggled.connect(lambda *_: (state.pop('profile', None), use.setEnabled(False)))
    for widget in [layout_box, header_row, first_row, unit_box, quantity_row, unit_row, *boxes.values(),
                   *quantity_names.values()]:
        signal = getattr(widget, 'currentIndexChanged', None) or widget.valueChanged
        signal.connect(lambda *_: (state.pop('profile', None), use.setEnabled(False)))
    if dialog.exec() != QDialog.Accepted or 'profile' not in state:
        return None
    try:
        vendor_exports.save_vendor_profile(state['profile'])
    except OSError as exc:
        ui.warn(parent, 'Layout not saved', f'The layout is used now but could not be saved for later: {exc}')
    return state['profile']

def pick_instrument_day(parent, days):
    """The day to import from the instrument database (newest first). Returns one entry of
        instrument_sessions() or None."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Choose the day to import')
    dialog.resize(860, 560)
    v = QVBoxLayout(dialog)
    v.addWidget(QLabel('The instrument database holds every day measured on the instrument. Choose the day of '
                       'this session. The newest day is at the top.'))
    search = QLineEdit()
    search.setPlaceholderText('Filter by date, name or method')
    v.addWidget(search)
    listing = QListWidget()
    v.addWidget(listing, 1)
    shown = QLabel('')
    shown.setWordWrap(True)
    v.addWidget(shown)
    for i, d in enumerate(days):
        item = QListWidgetItem(f'{winlab_db.session_label(d)}   {d["samples"]} measurements')
        item.setData(Qt.UserRole, i)
        item.setToolTip('First measurements: ' + ', '.join(x for x in d['first_samples'] if x))
        listing.addItem(item)

    def filter_list(text):
        for i in range(listing.count()):
            listing.item(i).setHidden(text.casefold() not in listing.item(i).text().casefold())

    def show_first(*_):
        item = listing.currentItem()
        d = days[item.data(Qt.UserRole)] if item is not None else None
        shown.setText(('First measurements of this day: ' + ', '.join(x for x in d['first_samples'] if x))
                      if d and d['first_samples'] else '')
    search.textChanged.connect(filter_list)
    listing.currentItemChanged.connect(show_first)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText('Import this day')
    v.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    listing.itemDoubleClicked.connect(lambda *_: dialog.accept())
    if listing.count():
        listing.setCurrentRow(0)
    if dialog.exec() != QDialog.Accepted or listing.currentItem() is None:
        return None
    return days[listing.currentItem().data(Qt.UserRole)]


# --------------------------------------------------------------------------
# Method (draft dialog)
# --------------------------------------------------------------------------

METHOD_HELP = (
    '## This window\n'
    'The method is the name of the measurement programme. Plasmatti found it from the file names and the measured '
    'wavelengths. Confirm it, or choose another one from the list or import its table.\n\n'
    '## The wavelength table\n'
    'Priority: 1 is the preferred wavelength for an element, 2 is the second choice.\n'
    'View: axial or radial, the two ways the instrument looks at the plasma.\n'
    'LOQ is the limit of quantification and DL is the detection limit. Results below the limit are shown as "<limit".\n'
    'Only the wavelengths that need attention (no priority or no limit) are listed; "Show all wavelengths" shows every '
    'row. "Use only this" forces that wavelength for its element; "Enabled" switched off leaves a wavelength out.\n\n'
    '## Good to know\n'
    'The calculation rules (standard correction, replicates, wavelength choice, limits) are set in step 4 '
    '"Calculation rules"; click it in the list on the left.')


class MethodDialog(QDialog):
    """Edit the method on a DRAFT copy. ``self.project`` is the draft; the
    caller adopts it only if the dialog is accepted."""

    def __init__(self, project, parent=None, question=''):
        super().__init__(parent)
        self.setWindowTitle('Method and wavelengths')
        self.resize(900, 520)
        self.project = copy.deepcopy(project)
        self.library = methods.load_library()
        self.question = question
        v = QVBoxLayout(self)
        head = QLabel('Which method was used?')
        font = head.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        head.setFont(font)
        v.addWidget(head)
        help_row(v, self, 'Confirm the method, or choose another one.', 'Method help', METHOD_HELP)
        self.status = banner('', 'info')
        v.addWidget(self.status)
        self.candidate_box = QWidget()
        cv = QVBoxLayout(self.candidate_box)
        cv.setContentsMargins(0, 0, 0, 0)
        self.candidate_title = QLabel('')
        self.candidate_title.setWordWrap(True)
        cv.addWidget(self.candidate_title)
        self.candidate_layout = QVBoxLayout()
        cv.addLayout(self.candidate_layout)
        self.candidate_group = QButtonGroup(self)
        self.candidate_group.setExclusive(True)
        v.addWidget(self.candidate_box)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search')
        self.methods = QComboBox()
        self.methods.setMinimumWidth(320)
        self.apply_btn = QPushButton('Use this method')
        self.import_btn = QPushButton('Import table')
        self.import_btn.setToolTip('Use your own method table (XLS, XLSX or CSV)')
        self.search.setToolTip('The methods in your method library. Use "Import table" for another one.')
        row.addWidget(QLabel('Other method (library):'))
        row.addWidget(self.search)
        row.addWidget(self.methods, 1)
        row.addWidget(self.apply_btn)
        row.addWidget(self.import_btn)
        v.addLayout(row)
        self.confirm = QCheckBox('I accept these missing wavelengths and want to continue with this method.')
        v.addWidget(self.confirm)
        self.wave_box = QWidget()
        wv = QVBoxLayout(self.wave_box)
        wv.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.wave_label = QLabel('')
        self.wave_label.setStyleSheet('font-weight: 600;')
        self.wave_note = QLabel('Without a limit, results at these wavelengths are flagged "no reporting limit". '
                                'You can enter a priority and limits here.')
        self.wave_note.setWordWrap(True)
        self.show_all_btn = QPushButton('Show all wavelengths')
        top.addWidget(self.wave_label, 1)
        top.addWidget(self.show_all_btn)
        wv.addLayout(top)
        wv.addWidget(self.wave_note)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(['Element', 'Wavelength and view', 'Priority', 'Limit (mg/L)',
                                              'Limit (mg/kg)', 'Limit type', 'Use only this', 'Enabled'])
        self.table.horizontalHeaderItem(2).setToolTip('1 = preferred wavelength, 2 = second choice (from the method table)')
        self.table.horizontalHeaderItem(5).setToolTip('LOQ = limit of quantification, DL = detection limit')
        self.table.horizontalHeaderItem(6).setToolTip('Use this wavelength for the element instead of the automatic choice')
        self.table.horizontalHeaderItem(7).setToolTip('Untick to exclude this wavelength from the automatic choice')
        self.table.setColumnHidden(4, True)      # mg/kg limits are calculated for each sample, not taken from the table
        table_setup(self.table, stretch_cols=(1,), minimum_height=110)
        wv.addWidget(self.table, 1)
        self.show_all = False
        self.problem_count = 0
        v.addWidget(self.wave_box, 1)
        v.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        v.addWidget(buttons)
        buttons.accepted.connect(self.accept_if_valid)
        buttons.rejected.connect(self.reject)
        self.search.textChanged.connect(self.fill_methods)
        self.show_all_btn.clicked.connect(self.toggle_all)
        self.apply_btn.clicked.connect(self.apply_selected)
        self.import_btn.clicked.connect(self.import_file)
        self.fill_methods()
        self.refresh()

    def fill_methods(self, *_):
        text = self.search.text().casefold()
        self.methods.clear()
        self.methods.addItem('Select a method', None)
        cands = [c['label'] for c in (self.project.method_recognition or {}).get('candidates', [])[:3]]
        for m in self.library.get('methods', []):
            if m.get('id') == self.library.get('master_id'):
                continue                     # the built-in limit table is not a method
            if text in m['label'].casefold():
                tag = '  (suggested)' if m['label'] in cands else ''
                self.methods.addItem(methods.describe_method(m['label'], self.library) + tag, m)
        idx = next((i for i in range(1, self.methods.count()) if self.methods.itemData(i)['label'] == self.project.settings.method), -1)
        if idx >= 0:
            self.methods.setCurrentIndex(idx)

    def _candidate_rows(self, rec):
        rows = []
        for c in (rec.get('candidates') or [])[:3]:
            missing = c.get('unmatched_measured_channels') or []
            rows.append((len(missing), -c.get('jaccard', 0), c, missing))
        rows.sort(key=lambda r: (r[0], r[1]))
        return rows

    def refresh_candidates(self, rec, applied):
        for button in list(self.candidate_group.buttons()):
            self.candidate_group.removeButton(button)
            button.setParent(None)
            button.deleteLater()
        rows = [] if applied else self._candidate_rows(rec)
        self.candidate_box.setVisible(bool(rows))
        if not rows:
            return
        self.candidate_title.setText('Closest methods (check the method name in your records):')
        for n_missing, _, c, missing in rows:
            matched, measured = c.get('matched_channels', 0), c.get('measured_channels', 0)
            text = f'{methods.describe_method(c["label"], self.library)}  -  {matched} of {measured} measured wavelengths match'
            if missing:
                shown = ', '.join(missing[:3]) + (f' and {len(missing) - 3} more' if len(missing) > 3 else '')
                text += f' ({len(missing)} missing: {shown})'
            radio = QRadioButton(text)
            radio.setProperty('label', c['label'])
            radio.toggled.connect(lambda on, lab=c['label']: on and self._pick_candidate(lab))
            self.candidate_group.addButton(radio)
            self.candidate_layout.addWidget(radio)

    def _pick_candidate(self, label):
        self.search.clear()
        self.fill_methods()
        for i in range(1, self.methods.count()):
            if self.methods.itemData(i)['label'] == label:
                self.methods.setCurrentIndex(i)
                break

    def refresh(self):
        rec = self.project.method_recognition or {}
        code = rec.get('status', 'UNRESOLVED')
        applied = bool(self.project.settings.method) and code in ('MATCHED', 'REVIEW_APPLIED', 'MANUAL_SELECTED')
        missing = (rec.get('unmatched_channels') or []) if applied else []
        if applied:
            text = f'Method applied: {methods.describe_method(self.project.settings.method, self.library)}'
            if code == 'REVIEW_APPLIED':
                n = len(missing)
                text += f'. {n} wavelength{"" if n == 1 else "s"} {"is" if n == 1 else "are"} not in its table.'
        else:
            text = 'No method applied yet. Choose it below.'
        self.status.setText(text)
        set_tone(self.status, 'ok' if code in ('MATCHED', 'MANUAL_SELECTED') else 'warn')
        self.refresh_candidates(rec, applied)
        self.confirm.setVisible(code == 'REVIEW_APPLIED')
        self.table.setRowCount(0)
        problems = 0
        for ch, cfg in sorted(self.project.channels.items()):
            i = self.table.rowCount()
            self.table.insertRow(i)
            self.table.setItem(i, 0, readonly(core.split_channel(ch)[0]))
            item = readonly(ch)
            item.setToolTip(cfg.limit_source or 'No reference entry')
            self.table.setItem(i, 1, item)
            for c, val in ((2, cfg.preference_order), (3, cfg.dl_mg_l), (4, cfg.dl_mg_kg)):
                self.table.setItem(i, c, QTableWidgetItem(numeric_text(val)))
            kind = QComboBox()
            kind.addItems(['LOQ', 'LOD', 'DL'])
            kind.setCurrentText(cfg.limit_kind)
            self.table.setCellWidget(i, 5, kind)
            for c, val in ((6, cfg.manual_select), (7, cfg.enabled)):
                box = QCheckBox()
                box.setChecked(val)
                self.table.setCellWidget(i, c, box)
            if self._needs_attention(cfg):
                problems += 1
                for c in range(5):
                    cell = self.table.item(i, c)
                    cell.setBackground(QColor('#FFF4E5'))
                    cell.setToolTip('Not in the method table. No priority or reporting limit.')
        self.problem_count = problems
        self.apply_row_filter()

    @staticmethod
    def _needs_attention(cfg):
        return cfg.preference_order is None or (cfg.dl_mg_l is None and cfg.dl_mg_kg is None)

    def apply_row_filter(self):
        """Show only the rows that need attention, unless the user asks for all."""
        total = self.table.rowCount()
        for i in range(total):
            cfg = self.project.channels[self.table.item(i, 1).text()]
            self.table.setRowHidden(i, not self.show_all and not self._needs_attention(cfg))
        n = self.problem_count
        if n:
            self.wave_label.setText(f'{n} wavelength{"" if n == 1 else "s"} need{"s" if n == 1 else ""} attention.')
        else:
            self.wave_label.setText(f'All {total} wavelengths are in the method table.')
        self.show_all_btn.setText('Show only wavelengths that need attention' if self.show_all else f'Show all {total} wavelengths')
        self.show_all_btn.setVisible(total > 0)
        self.table.setVisible(bool(self.show_all or n))
        self.wave_note.setVisible(bool(n) and not self.show_all)
        if self.show_all or not n:
            self.table.setMaximumHeight(16777215)
        else:
            self.table.setMaximumHeight(self.table.horizontalHeader().height() + n * 30 + 8)

    def toggle_all(self):
        self.show_all = not self.show_all
        self.apply_row_filter()
        self.resize(self.width(), 700 if self.show_all else 560)

    def read_table(self):
        """Validate EVERY row first; only then write into the draft."""
        updates = {}
        problems = []
        for i in range(self.table.rowCount()):
            ch = self.table.item(i, 1).text()
            try:
                pref = parse_cell(self.table.item(i, 2).text(), ch + ' preference')
                if pref is not None and (pref < 1 or int(pref) != pref):
                    raise ValueError(f'{ch}: preference must be a positive whole number.')
                lims = [parse_cell(self.table.item(i, c).text(), ch + ' reporting limit') for c in (3, 4)]
                if any(x is not None and x <= 0 for x in lims):
                    raise ValueError(f'{ch}: reporting limits must be positive.')
                updates[ch] = (int(pref) if pref is not None else None, lims[0], lims[1],
                               self.table.cellWidget(i, 5).currentText(), self.table.cellWidget(i, 6).isChecked(),
                               self.table.cellWidget(i, 7).isChecked())
            except ValueError as exc:
                problems.append(str(exc))
        if problems:
            raise ValueError('\n'.join(problems[:20]))
        if not any(u[5] for u in updates.values()):
            raise ValueError('Enable at least one wavelength.')
        manual_per_element = {}
        for ch, u in updates.items():
            if u[4] and u[5]:
                manual_per_element.setdefault(core.split_channel(ch)[0], []).append(ch)
        dup = [el for el, chs in manual_per_element.items() if len(chs) > 1]
        if dup:
            raise ValueError('Choose at most one wavelength per element in "Use only this": ' + ', '.join(dup))
        for ch, (pref, l1, l2, kind, manual, use) in updates.items():
            cfg = self.project.channels[ch]
            if (pref, l1, l2, kind) != (cfg.preference_order, cfg.dl_mg_l, cfg.dl_mg_kg, cfg.limit_kind):
                cfg.limit_source = (cfg.limit_source + ' | analyst-edited').strip(' |')
            cfg.preference_order, cfg.dl_mg_l, cfg.dl_mg_kg, cfg.limit_kind = pref, l1, l2, kind
            cfg.manual_select, cfg.enabled = manual, use

    def apply_selected(self):
        record = self.methods.currentData()
        if not record:
            return
        try:
            draft = copy.deepcopy(self.project)
            methods.apply_method(draft, record, message='Analytical method explicitly selected by the analyst.')
            self.project = draft
            self.refresh()
        except Exception as exc:
            ui.warn(self, 'Method not applied', exc)

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import method table', '', 'Method tables (*.xls *.xlsx *.csv)')
        if not path:
            return
        try:
            draft = copy.deepcopy(self.project)
            summary = methods.import_method_file(draft, path)
            self.project = draft
            self.refresh()
            ui.info(self, 'Method imported', f'{summary["matched"]} measured channels defined by this table; '
                    f'{len(summary["unmatched"])} measured channels have no entry and were reset to unresolved.')
        except Exception as exc:
            ui.warn(self, 'Method not imported', exc)

    def accept_if_valid(self):
        try:
            self.read_table()
            if not self.project.settings.method:
                raise ValueError('No method is applied. Choose one from the library or import its table.')
            if (self.project.method_recognition or {}).get('status') == 'REVIEW_APPLIED':
                if not self.confirm.isChecked():
                    raise ValueError('Tick the box to accept the missing wavelengths, or choose another method.')
                identification.acknowledge_method(self.project, 'Reviewed in the Method dialog.')
            self.accept()
        except Exception as exc:
            ui.warn(self, 'Please check the method settings', exc)


# --------------------------------------------------------------------------
# Calculation rules (step 4, and the "Calculation rules" button on the Results page)
# --------------------------------------------------------------------------

RULE_FIELDS = ('correction_model', 'replicate_rule', 'auto_filter', 'channel_score', 'relative_preference_tolerance',
               'method_source')
# Not a choice: the limit always follows the dilution (and, for solids, each sample's own mass and volume),
# and the mean and SD are the instrument's (from the kept replicates when one is removed). A project saved
# with another rule gets these when its rules are confirmed.
FIXED_RULES = {'dilution_limit_policy': 'scale_with_dilution', 'limit_policy': 'sample_specific',
               'statistics_basis': 'instrument_when_unfiltered'}
DEFAULT_RULES = {f: getattr(core.RunSettings(), f) for f in RULE_FIELDS}

NO_LIMITS_TEXT = ('<b>This run has no limit table.</b> All concentrations are calculated, but the results have no reporting limit, so none of '
                  'them is shown as "&lt;", and the test for outlying replicates is not applied. The limits depend on your '
                  'instrument and method. Add your own table to use them.')

RULES_HELP = (
    '## This page\n'
    'These rules decide how every result is calculated. The defaults are already selected; change a rule only when '
    'you have a reason to. Each option says in one sentence how it works, and the button "How it works" on each '
    'question explains the method in full, with its formulas and a worked example.\n\n'
    '## The questions in short\n'
    '1. Standard correction: whether and how the readings are corrected with the blanks and the standards.\n'
    '2. Outlying replicates: whether one disturbed replicate is removed, and by which rule.\n'
    '3. Wavelength: how the wavelength of each element is chosen, with the calibration standards or with the check '
    'standards.\n\n'
    '## The limits (not a question)\n'
    'The limit of each wavelength (LOQ) comes from your own limit table, in mg/L of the solution that was measured. '
    'Without a limit table, the concentrations are calculated without reporting limits, and the test for outlying '
    'replicates is not applied, because it is used only for results at or above the limit. Plasmatti converts it to the original sample in the same way as the result:\n'
    '    liquid sample:   limit = LOQ × dilution\n'
    '    solid sample:    limit (mg/kg) = LOQ (mg/L) × final volume (mL) ÷ mass (g) × dilution\n'
    'A result below its limit is reported as "<limit". Example: LOQ 0.07 mg/L and a dilution of 10 give "<0.7" mg/L; '
    'for a solid, 0.5 g made up to 50 mL gives 0.07 × 50 ÷ 0.5 = 7 mg/kg.\n\n'
    '## The mean and SD (not a question)\n'
    'The mean and SD of each measurement are the instrument\'s own, calculated from its unrounded readings (the '
    'Mean and SD rows of the instrument file). When a replicate is removed, Plasmatti calculates them from the kept '
    'replicates: x̄ = Σ x / n,  s = √( Σ (x − x̄)² / (n − 1) ).\n\n'
    '## Buttons\n'
    '"Use the defaults" selects the default of every question. A saved project keeps the rules it was made with.\n'
    '"Add your limit table" is shown when a run has no limits. It reads a table (XLS, XLSX or CSV) with one row for each '
    'wavelength and uses it for this run or for every run. "Save an empty table" writes such a table with the '
    'wavelengths of this run, in which you fill in your limits.\n\n'
    '## Good to know\n'
    'The preference order and the limit of every wavelength come from the limit table. Wavelengths within 0.01 nm of '
    'a table entry count as the same line. The demos use a built-in table with example values. These values are not '
    'valid for your instrument, so Plasmatti does not use them for your runs. See docs/method_library.md in the '
    'repository.\n'
    'Every rule is written out with the numbers of this run in "Detailed explanations.docx" in the export.')


def rules_summary(settings):
    """One line for the Results page."""
    corr = {'two_point': 'calibration line', 'single_standard': 'one standard, chosen by the size of the reading',
            'candidates': 'one standard, asking when unclear',
            'instrument': 'instrument results, no correction'}.get(settings.correction_model, settings.correction_model)
    rep = 'all replicates kept' if not settings.auto_filter else core.replicate_test_name(settings.replicate_rule)
    wav = {'calibration': 'wavelength by the calibration standards', 'percent': 'wavelength by the check standards, in %',
           'mg_l': 'wavelength by the check standards, in mg/L'}.get(settings.channel_score, settings.channel_score)
    if settings.relative_preference_tolerance != DEFAULT_RULES['relative_preference_tolerance']:
        wav += f' (margin {100 * settings.relative_preference_tolerance:g} %)'
    src = '' if settings.method_source == 'master' else "  ·  limits from the run's own method table"
    return f'{corr}  ·  {rep}  ·  {wav}{src}  ·  results in {core.report_unit(settings)}'


RULE_DETAILS = {
    'correction_model': ('How the standard correction works', (
        '## Why a correction is needed\n'
        'The instrument does not read a solution exactly, and its reading drifts during a run. Therefore two standards '
        'of known concentration, a low one (L1, for example 1 mg/L) and a high one (L2, for example 20 mg/L), are '
        'measured before and after the samples. Every sample is corrected with them.\n'
        '## Steps done for the two options with a correction\n'
        '1. The mean of the sample\'s replicates is x̄. The sample blank, interpolated at the sample\'s position i between '
        'the sample blanks measured before (a) and after (b) the samples, is subtracted:\n'
        '    B(i) = B(a) + (i − a) / (b − a) × (B(b) − B(a))        y = x̄ − B(i)\n'
        '2. Each standard reading has its standard blank subtracted (S). Because the standard is measured before (p) '
        'and after (q) the samples, its value at the sample\'s position is interpolated the same way. This removes the '
        'drift:\n'
        '    S(i) = S(p) + (i − p) / (q − p) × (S(q) − S(p))\n'
        '## Calibration line through the blank, the low and the high standard (default)\n'
        'The points (0, 0), (L1, S1(i)) and (L2, S2(i)) are joined by straight lines, and y is converted to the '
        'concentration C on these lines:\n'
        '    if y ≤ S1(i):   C = y × L1 / S1(i)                       (line through zero and the low standard)\n'
        '    if y > S1(i):   C = L1 + (y − S1(i)) / a,   a = (S2(i) − S1(i)) / (L2 − L1)\n'
        'The SD is divided by the slope of the part of the line that was used.\n'
        'When the kept replicates lie on both sides of S1(i), each replicate is converted with its own line, and the '
        'mean and SD are taken from these converted replicates (the result notes say so).\n'
        'Example (the demo, Mineral water, Ca 317.933 axial): S1 = 1.0592, S2 = 20.224, y = 9.936. Then '
        'a = (20.224 − 1.0592) / 19 = 1.00867 and C = 1 + (9.936 − 1.0592) / 1.00867 = 9.800 mg/L.\n'
        'Both standards are used, the result changes smoothly with the reading, and nothing has to be decided by hand.\n'
        '## One standard, chosen by the size of the reading\n'
        'Only one standard is used. Its factor f tells how much it reads compared with its known value:\n'
        '    f = S(i) / L        C = y / f\n'
        'The low standard is used if the sample\'s mean reading x̄ is at most half the high standard\'s concentration '
        '(T = 0.5 × L2, here 10 mg/L), otherwise the high one.\n'
        'Same example: x̄ = 9.948 ≤ 10, so the low standard: f = 1.0592 / 1 and C = 9.936 / 1.0592 = 9.381 mg/L. '
        'Spring water is just above: x̄ = 10.42 > 10, so the high standard: f = 20.259 / 20 = 1.0130 and '
        'C = 10.408 / 1.0130 = 10.27 mg/L.\n'
        'The demo made these two waters 9.80 and 10.25 mg/L. The calibration line gives 9.800 and 10.25; one standard '
        'gives 9.381 and 10.27, because the low standard of this line reads 5 % high and the standard changes at '
        '10 mg/L. Two samples on both sides of the switch point can differ by several per cent only because of the '
        'switch. This is the reason the calibration line is the default.\n'
        '## Instrument results with quality check (no correction)\n'
        'The concentration from the instrument\'s own calibration is the result:   C = x̄. No blank is subtracted and no '
        'standard is used for a correction. The blanks and the standards measured with the samples are only checked:\n'
        '    †  a standard reads more than 10 % from its known value\n'
        '    ‡  the sample blank reads more than the limit and more than 10 % of the result\n'
        'A marked result may be biased. Use this option when the calibration is known to be good and stable. Two errors '
        'stay in the results that the correction would remove: an error of the instrument\'s calibration, and what the '
        'acid of the samples contains when it is less clean than the acid of the calibration.')),
    'replicates': ('How outlying replicates are handled', (
        '## Why\n'
        'The instrument measures every solution several times (usually 3 to 5 replicates). Sometimes one reading is '
        'disturbed, for example by a bubble. The result uses the mean of the replicates, so one bad reading can shift '
        'it.\n'
        '## Dixon\'s Q test, 95 %\n'
        '1. The replicates are sorted from the smallest to the largest: x(1) ≤ x(2) ≤ x(3), up to x(n).\n'
        '2. For the smallest and for the largest value, the gap to its nearest neighbour is divided by the total '
        'spread; the one with the larger ratio is tested:\n'
        '    Q = (x(n) − x(n−1)) / (x(n) − x(1))    or    Q = (x(2) − x(1)) / (x(n) − x(1))\n'
        '3. If Q is larger than the 95 % table value, that replicate is an outlier and is removed:\n'
        '    n = 4: 0.829   5: 0.710   6: 0.625   7: 0.568   8: 0.526   9: 0.493   10: 0.466\n'
        '4. Only one test per result, only with 4 or more replicates (at least 3 are always kept), '
        'and only when the result is above the limit (below the limit a removal could not change the reported "<limit").\n'
        'Example (the demo, River water, Fe): 0.8595, 0.8617, 0.9677, 0.8662, 0.8640. Q = (0.9677 − 0.8662) / '
        '(0.9677 − 0.8595) = 0.938 > 0.710, so 0.9677 is removed and the mean of the other four is 0.8629.\n'
        'The table values (Rorabacher, Analytical Chemistry 63 (1991) 139) mean that a normal replicate is removed by '
        'mistake in only about 5 cases out of 100.\n'
        '## Grubbs\' test, 95 % (default)\n'
        '1. The mean x̄ and the standard deviation s of the replicates are calculated.\n'
        '2. The replicate farthest from the mean is the suspect: G = |suspect − x̄| / s.\n'
        '3. If G is larger than the 95 % value, that replicate is an outlier and is removed:\n'
        f'    n = 4: {core.grubbs_critical(4):.3f}   5: {core.grubbs_critical(5):.3f}   6: {core.grubbs_critical(6):.3f}   '
        f'7: {core.grubbs_critical(7):.3f}   8: {core.grubbs_critical(8):.3f}   10: {core.grubbs_critical(10):.3f}\n'
        '4. As for Dixon\'s test: one test per result, only with 4 or more replicates, and only above the limit.\n'
        'Grubbs\' test is the test recommended in place of Dixon\'s by the Analytical Methods Committee '
        '(AMC Technical Brief 69, 2015); the values follow Grubbs, Technometrics 11 (1969) 1.\n'
        '## Keep all replicates\n'
        'No replicate is removed.\n'
        '## In both cases\n'
        'When a replicate was removed, the mean and SD are calculated from the remaining replicates. A result above '
        f'the limit whose RSD after the blank is subtracted is above {core.CORRECTED_RSD_LIMIT:g} % is marked '
        '"needs attention": at the limit of quantification (LOQ = 10 s) the RSD is about 10 %.')),
    'channel_score': ('How the wavelength is chosen', (
        '## Why\n'
        'Every element is measured at several wavelengths, each viewed axially or radially. They do not perform equally '
        'well in every run (interferences, intensity). Plasmatti uses, for each element, the wavelength that read the '
        'standards best in this run. The standards can be the calibration standards or the check standards.\n'
        '## Calibration standards (default)\n'
        'The calibration standards (for example 1, 5 and 20 mg/L) are the ones the instrument made its calibration line '
        'with. Each of them is read back on that line, and the average error is calculated, without the blank:\n'
        '    error = (1/N) × Σ |read back − L| / L × 100\n'
        'The wavelength with the smallest average error is used. Only wavelengths with all the calibration standards of '
        'the element are compared, and wavelengths with a limit come first. A wavelength that has no value for more than '
        'half of the samples (for example saturated) is not used when another one has values. The preference order is '
        'not used.\n'
        'Example: the 1, 5 and 20 mg/L standards are read back as 1.006, 5.027 and 19.993 mg/L. The errors are 0.63, 0.55 '
        'and 0.04 %, and the average is 0.40 %.\n'
        'Only the instrument database (.mdb) holds the calibration standards. For other files the check standards are '
        'used, and the screen and the reports say so. The button "Choice of wavelengths" on the Results page shows '
        'the numbers of every wavelength.\n'
        '## Check standards\n'
        'The check standards are the low and the high standard measured before and after the samples. The score of a '
        'wavelength is calculated from them:\n'
        'For the low and the high standard, before and after the samples (N = 4 readings), the difference between the '
        'reading S (after the standard blank) and the known value L is averaged:\n'
        '    in %:      score = (1/N) × Σ |S − L| / L × 100\n'
        '    in mg/L:   score = (1/N) × Σ |S − L|\n'
        'A smaller score is better. A wavelength without both standards gets no score and is not used.\n'
        '## The choice with the check standards\n'
        'Each wavelength has a preference from the limit table (1 = preferred, 2 = second choice). The best '
        'preference-1 wavelength is used, unless its score is worse than the best preference-2 wavelength by more '
        'than the margin m (default 10 %, set on this page):\n'
        '    preference 2 is used if   score(best 1) > (1 + m/100) × score(best 2)\n'
        'With the default margin, 1 + m/100 = 1.10. A margin of 0 % always takes the wavelength with the better score; '
        'a larger margin keeps the preferred wavelength more often.\n'
        'Example (the demo, Mg, default margin): Mg 285.213 axial (preference 1) 6.385 %, Mg 279.077 axial '
        '(preference 2) 3.635 %. 6.385 > 1.10 × 3.635 = 3.998, so Mg 279.077 axial is used.\n'
        '## Check standards in % or in mg/L\n'
        'A reading 0.05 mg/L off at the 1 mg/L standard is 5 %; 0.4 mg/L off at the 20 mg/L standard is 2 %. In mg/L '
        'the high standard would count eight times more (0.4 against 0.05), although the low one is relatively worse. '
        'In % both standards count equally.\n'
        'In the demo, Mg in mg/L: Mg 285.213 axial 0.265 mg/L, Mg 279.077 axial 0.485 mg/L, so the preferred line '
        'is kept. The preferred line reads the low standard 9 % too high, which in mg/L is only 0.09 mg/L.')),
}


class RulesPanel(QWidget):
    """The calculation rules as questions with the options visible. Nothing in the project changes
    until commit(), which returns a changed copy."""
    changed = Signal()
    limits_added = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.groups = {}
        self.option_buttons = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.status = banner('', 'info')
        outer.addWidget(self.status)
        self.limits_box = QFrame()
        self.limits_box.setObjectName('limitsBox')
        self.limits_box.setStyleSheet('#limitsBox {background:#fff7ed; border:1px solid #fdba74; border-radius:6px;}')
        lv = QHBoxLayout(self.limits_box)
        self.limits_text = QLabel('')
        self.limits_text.setWordWrap(True)
        lv.addWidget(self.limits_text, 1)
        self.limits_btn = QPushButton('Add your limit table')
        self.limits_btn.setToolTip('An XLS, XLSX or CSV table with the limit of each wavelength')
        self.empty_btn = QPushButton('Save an empty table')
        self.empty_btn.setToolTip('A CSV file with the wavelengths of this run, in which you fill in your limits')
        lv.addWidget(self.limits_btn)
        lv.addWidget(self.empty_btn)
        self.limits_btn.clicked.connect(self.add_limits)
        self.empty_btn.clicked.connect(self.save_empty_table)
        outer.addWidget(self.limits_box)
        row = QHBoxLayout()
        self.defaults_btn = QPushButton('Use the defaults')
        row.addWidget(self.defaults_btn)
        row.addStretch(1)
        outer.addLayout(row)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.grid = QGridLayout(body)
        self.grid.setContentsMargins(0, 4, 4, 4)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.cards = {}
        self.defaults_btn.clicked.connect(lambda: self.set_rules(DEFAULT_RULES))

    # -- layout --
    def _options(self, st):
        corr = [('two_point', 'Calibration line through the blank, the low and the high standard',
                 'Default. The blank (zero), the low standard and the high standard are joined by straight lines, and '
                 "each sample's reading is converted to a concentration on these lines."),
                ('single_standard', 'One standard, chosen by the size of the reading',
                 'Each sample is corrected with one standard only: the low standard if the sample reads at most half '
                 "the high standard's concentration, otherwise the high standard. The result is the reading divided by "
                 'how much that standard read compared with its known value.'),
                ('instrument', 'Instrument results with quality check (no correction)',
                 "The instrument's results are used as they are. The blanks and the standards measured with the samples "
                 'are only checked: a result is marked when a standard is more than 10 % off or the sample blank is not '
                 'close to zero.')]
        if st.correction_model == 'candidates':
            corr.append(('candidates', 'One standard, Plasmatti asks when unclear',
                         'The result is calculated with both standards. If both results are in range for their own '
                         'standard, Plasmatti asks you which standard to use.'))
        cards = [
            ('correction_model', 'Are the results corrected with the blanks and standards?', corr),
            ('replicates', 'What happens to outlying replicates?', [
                ('grubbs', "Grubbs' test (95 %), only for results at or above the limit",
                 'Default. The replicate farthest from the mean is tested: its distance from the mean divided by the '
                 'standard deviation of all replicates. If this is larger than the 95 % value, that replicate is '
                 'removed. One test per result.'),
                ('dixon', "Dixon's Q test (95 %), only for results at or above the limit",
                 'The most extreme replicate is tested: its distance to the nearest replicate divided by the spread of '
                 'all replicates. If this is larger than the 95 % table value, that replicate is removed. One test per '
                 'result.'),
                ('off', 'Keep all replicates', 'No replicate is removed.')]),
            ('channel_score', 'How is the wavelength chosen?', [
                ('calibration', 'Calibration standards',
                 'Default. The standards of the instrument\'s calibration are read back on the calibration line of each '
                 'wavelength. The wavelength with the smallest average error in % is used. This needs the instrument '
                 'database (.mdb); for other files the check standards are used.'),
                ('percent', 'Check standards, error in %',
                 'For each wavelength, how far the standards measured before and after the samples read from their known '
                 'values is averaged in percent. The wavelength with the smallest average is used, but the preferred '
                 'wavelength (preference 1) is kept unless it is worse than the best second choice by more than the '
                 'margin below.'),
                ('mg_l', 'Check standards, error in mg/L',
                 'The same, but the errors are averaged in mg/L, so the high standard counts more than the low one.')]),
        ]
        return cards

    def _build(self, st):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.groups, self.option_buttons, self.cards = {}, {}, {}
        self.margin_box = None
        for n, (key, title, options) in enumerate(self._options(st)):
            frame, v, label = PreparationPanel._card()
            label.setText(f'{n + 1}. {title}')
            if key in RULE_DETAILS:                 # "How it works": the method in full, with formulas and an example
                v.removeWidget(label)
                head = QHBoxLayout()
                head.addWidget(label, 1)
                more = QPushButton('How it works')
                more.setStyleSheet('font-size:13px; padding:3px 10px;')
                more.clicked.connect(lambda _=False, k=key: show_help(self, *RULE_DETAILS[k], extras=False))
                head.addWidget(more, 0, Qt.AlignTop)
                v.insertLayout(0, head)
                frame.how_btn = more
            group = QButtonGroup(frame)
            for value, text, note in options:
                radio = QRadioButton(text)
                radio.setProperty('value', value)
                group.addButton(radio)
                v.addWidget(radio)
                if note:
                    hint = QLabel(note)
                    hint.setWordWrap(True)
                    hint.setStyleSheet('color:#475569; font-size:13px; margin-left:24px;')
                    v.addWidget(hint)
                self.option_buttons[(key, value)] = radio
            if key == 'channel_score':              # the margin for keeping the preferred wavelength
                row = QHBoxLayout()
                row.addWidget(QLabel('Margin for keeping the preferred wavelength (check standards):'))
                self.margin_box = QSpinBox()
                self.margin_box.setRange(0, 100)
                self.margin_box.setSingleStep(5)
                self.margin_box.setSuffix(' %')
                self.margin_box.setToolTip('The preferred wavelength is kept unless its score is worse than the best '
                                           'second choice by more than this. Default 10 %.')
                self.margin_box.valueChanged.connect(lambda _=0: self._changed())
                row.addWidget(self.margin_box)
                row.addStretch(1)
                v.addLayout(row)
            v.addStretch(1)
            group.buttonToggled.connect(self._toggled)      # a bound slot: disconnected when the panel is deleted
            self.groups[key] = group
            self.cards[key] = frame
            self.grid.addWidget(frame, n // 2, n % 2)
        self.grid.setRowStretch(self.grid.rowCount(), 1)

    def _toggled(self, button, on):
        if on:
            self._changed()

    # -- values --
    @staticmethod
    def rules_of(settings):
        return {f: getattr(settings, f) for f in RULE_FIELDS}

    def load(self, project):
        self.project = project
        self.limits_box.setVisible(not methods.has_limits(project))
        self.limits_text.setText(NO_LIMITS_TEXT)
        self._build(project.settings)
        self.loaded = self.rules_of(project.settings)
        self.old_limits = any(getattr(project.settings, k) != FIXED_RULES[k]
                              for k in ('dilution_limit_policy', 'limit_policy'))
        self.old_statistics = project.settings.statistics_basis != FIXED_RULES['statistics_basis']
        self.set_rules(dict(self.loaded))

    # -- the limit table of the user --
    def add_limits(self):
        """Read the user's limit table and use it for this run or for every run."""
        path, _ = QFileDialog.getOpenFileName(self, 'Your limit table', '', 'Limit tables (*.csv *.xlsx *.xls)')
        if not path:
            return
        try:
            library = methods.library_of_table(path)
            found = [c for c in methods.master_channels(self.project.channels, methods.master_record(library)).values()
                     if c.dl_mg_l is not None or c.dl_mg_kg is not None]
            if not found:
                raise ValueError('No wavelength of this run has a limit in this table. "Save an empty table" gives a table with the '
                                 'wavelengths of this run, in which you can fill in your limits.')
            text = f'The table has a limit for {len(found)} of the {len(self.project.channels)} wavelengths of this run.'
            every = False
            if not methods.own_library_file().is_file():
                answer = ui.ask3(self, 'Your limit table', text + '\n\nUse this table for every run, or only for this run?',
                                 yes='Every run', no='Only this run')
                if answer == 'cancel':
                    return
                every = answer == 'yes'
            rules = self.rules()
            draft = copy.deepcopy(self.project)
            importers.apply_method_source(draft, library)
            draft.decision_log.append({'action': 'limit_table_added', 'time': core.utc_now(), 'file': Path(path).name,
                                       'sha256': core.checksum(path), 'used_for': 'every run' if every else 'this run'})
            if every:
                methods.make_library(path)
                identification.forget_library()
        except Exception as exc:
            ui.warn(self, 'Limit table not used', exc)
            return
        self.load(draft)
        self.set_rules(rules)
        self.limits_added.emit()

    def save_empty_table(self):
        """A CSV file with the wavelengths of this run and empty limits."""
        path, _ = QFileDialog.getSaveFileName(self, 'Save an empty limit table', 'Limit table.csv', 'CSV files (*.csv)')
        if not path:
            return
        try:
            core.export_method_template(path, {ch: core.ChannelSetting(ch, limit_kind='LOQ') for ch in self.project.channels})
        except OSError as exc:
            ui.warn(self, 'Table not saved', exc)

    def set_rules(self, rules):
        self._loading = True
        for key, group in self.groups.items():
            if key == 'replicates':
                value = 'off' if not rules.get('auto_filter', True) else rules.get('replicate_rule')
            else:
                value = rules.get(key)
            button = self.option_buttons.get((key, value))
            if button is None:          # e.g. 'candidates' offered only for old projects
                button = group.buttons()[0]
            button.setChecked(True)
        if getattr(self, 'margin_box', None) is not None:
            margin = rules.get('relative_preference_tolerance', DEFAULT_RULES['relative_preference_tolerance'])
            self.margin_box.setValue(round(100 * margin))
        self._loading = False
        self._changed()

    def rules(self):
        out = dict(self.loaded)
        for key, group in self.groups.items():
            b = group.checkedButton()
            if b is None:
                continue
            value = b.property('value')
            if key == 'replicates':
                out['auto_filter'] = value != 'off'
                if value != 'off':
                    out['replicate_rule'] = value
            else:
                out[key] = value
        if getattr(self, 'margin_box', None) is not None:
            percent = self.margin_box.value()
            old = out.get('relative_preference_tolerance')
            # keep the saved value when the box shows it (a saved margin that is not a whole percent)
            if old is None or round(100 * old) != percent:
                out['relative_preference_tolerance'] = percent / 100
        return out

    def changed_from_defaults(self):
        rules = self.rules()
        names = {'correction_model': 'standard correction', 'channel_score': 'wavelength choice'}
        out = []
        if (rules['auto_filter'], rules['replicate_rule']) != (DEFAULT_RULES['auto_filter'], DEFAULT_RULES['replicate_rule']):
            out.append('outlying replicates')
        for key, label in names.items():
            if key in self.groups and rules[key] != DEFAULT_RULES[key]:
                out.append(label)
        if rules.get('relative_preference_tolerance') != DEFAULT_RULES['relative_preference_tolerance']:
            out.append('margin for keeping the preferred wavelength')
        return out

    def _changed(self):
        if getattr(self, '_loading', False) or self.project is None:
            return
        diff = self.changed_from_defaults()
        rules = self.rules()
        if not diff:
            text, tone = 'The defaults are selected. Click Next to calculate the results.', 'ok'
        else:
            text, tone = 'Changed from the defaults: ' + ', '.join(diff) + '.', 'info'
        if rules.get('channel_score') == 'calibration' and not (self.project.extra_fields or {}).get(core.READBACK_KEY):
            text += ' This file has no calibration standards, so the wavelengths are chosen with the check standards.'
        if self.loaded != {k: rules[k] for k in self.loaded} and self.loaded != DEFAULT_RULES:
            text += ' (This project was saved with other rules; they were changed here.)'
        if getattr(self, 'old_statistics', False):
            text += (' This project was saved with the mean and SD calculated from the rounded replicates; the '
                     "instrument's own mean and SD are now used.")
        if getattr(self, 'old_limits', False):
            text += (' This project was saved with an older limit rule; the limits are now calculated from the '
                     "dilution (and, for solid samples, from each sample's mass and volume).")
        self.status.setText(text)
        set_tone(self.status, tone)
        self.changed.emit()

    def commit(self):
        """A copy of the project with these rules (the method table is applied again if its source changed)."""
        draft = copy.deepcopy(self.project)
        rules = dict(self.rules(), **FIXED_RULES)
        source_changed = rules['method_source'] != draft.settings.method_source
        for key, value in rules.items():
            setattr(draft.settings, key, value)
        if source_changed:
            pass
            importers.apply_method_source(draft)
        draft.decision_log.append({'action': 'calculation_rules', 'time': core.utc_now(),
                                   'rules': rules, 'reason': 'Calculation rules confirmed by the analyst'})
        self.method_source_changed = source_changed
        return draft


class RulesDialog(QDialog):
    """The calculation rules in a window of their own (the "Calculation rules" button on the Results page)."""
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Calculation rules')
        self.resize(1200, 760)
        v = QVBoxLayout(self)
        help_row(v, self, 'Choose how the results are calculated. The results are calculated again.', 'Calculation rules help',
                 RULES_HELP)
        self.panel = RulesPanel()
        self.panel.load(project)
        v.addWidget(self.panel, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        v.addWidget(buttons)
        buttons.accepted.connect(self.ok)
        buttons.rejected.connect(self.reject)
        self.project = None

    def ok(self):
        try:
            self.project = self.panel.commit()
            self.accept()
        except Exception as exc:
            ui.warn(self, 'Rules not changed', exc)


# --------------------------------------------------------------------------
# Standard composition editor (no JSON)
# --------------------------------------------------------------------------

class CompositionEditor(QWidget):
    """Standard selector + element / expected-concentration table.

    The expected concentration of each element at THIS vial is shown and
    editable; internally it becomes level x multiplier (multiplier =
    expected / prepared level). Elements not listed are not in the standard.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.library = methods.load_library()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        self.group = QComboBox()
        self.group.addItem('Elements listed below (single-element or custom mixture)', None)
        for g in self.library.get('standard_groups', []):
            self.group.addItem(f'{g["name"]} (documented: {len(g["elements"])} elements)', g)
        self.level = QLineEdit()
        self.level.setPlaceholderText('e.g. 1 or 20')
        grid.addWidget(QLabel('Standard / mixture:'), 0, 0)
        grid.addWidget(self.group, 0, 1)
        grid.addWidget(QLabel('Prepared level on the vial label (mg/L):'), 1, 0)
        grid.addWidget(self.level, 1, 1)
        v.addLayout(grid)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(['Element', 'Expected concentration in this vial (mg/L)'])
        table_setup(self.table, stretch_cols=(1,), minimum_height=160)
        v.addWidget(self.table)
        row = QHBoxLayout()
        self.add_btn = QPushButton('Add element')
        self.del_btn = QPushButton('Remove selected')
        row.addWidget(self.add_btn)
        row.addWidget(self.del_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.add_btn.clicked.connect(self.add_row)
        self.del_btn.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()) if self.table.currentRow() >= 0 else None)
        self.group.currentIndexChanged.connect(self.fill_from_group)
        self.level.editingFinished.connect(self.rescale)
        self._last_level = None

    def set_values(self, level, elements_text, multipliers):
        self.level.setText(numeric_text(level))
        self._last_level = level
        self.table.setRowCount(0)
        if elements_text and elements_text not in ('?', '*'):
            for el in [x for x in elements_text.replace('+', ',').replace(';', ',').split(',') if x.strip()]:
                el = el.strip()
                expected = (level or 0) * multipliers.get(el, 1.0) if level else None
                self.add_row(el, expected)

    def select_group_for(self, label):
        """Show the documented mixture matching ``label`` (display only; values unchanged)."""
        pass
        m = importers.STANDARD_LEVEL_RE.search(str(label))
        hits = importers.standard_group_matches(str(label)[:m.start()] if m else str(label), self.library)
        if len(hits) == 1:
            idx = next((i for i in range(self.group.count()) if (self.group.itemData(i) or {}).get('name') == hits[0]['name']), -1)
            if idx >= 0:
                self.group.blockSignals(True)
                self.group.setCurrentIndex(idx)
                self.group.blockSignals(False)

    def add_row(self, element='', expected=None):
        i = self.table.rowCount()
        self.table.insertRow(i)
        self.table.setItem(i, 0, QTableWidgetItem(element if isinstance(element, str) else ''))
        self.table.setItem(i, 1, QTableWidgetItem(numeric_text(expected)))

    def fill_from_group(self, *_):
        g = self.group.currentData()
        if not g:
            return
        try:
            level = parse_cell(self.level.text(), 'Prepared level')
        except ValueError:
            level = None
        self.table.setRowCount(0)
        for el in g['elements']:
            mult = g.get('nominal_multipliers', {}).get(el, 1.0)
            self.add_row(el, level * mult if level else None)

    def rescale(self):
        try:
            new = parse_cell(self.level.text(), 'Prepared level')
        except ValueError:
            return
        old = self._last_level
        if new and old:
            for i in range(self.table.rowCount()):
                item = self.table.item(i, 1)
                try:
                    val = parse_cell(item.text() if item else '', 'expected')
                except ValueError:
                    continue
                if val is not None:
                    item.setText(numeric_text(val * new / old))
        elif new and not old:
            for i in range(self.table.rowCount()):
                item = self.table.item(i, 1)
                if item is not None and not item.text().strip():
                    item.setText(numeric_text(new))
        self._last_level = new

    def values(self):
        """(level, 'Ca,Fe', {element: multiplier}) or ValueError."""
        level = parse_cell(self.level.text(), 'Prepared level')
        if level is None or level <= 0:
            raise ValueError('Enter the prepared level written on the vial (mg/L).')
        elements, mult = [], {}
        for i in range(self.table.rowCount()):
            el = (self.table.item(i, 0).text() if self.table.item(i, 0) else '').strip()
            if not el:
                continue
            el = el[:1].upper() + el[1:].lower()
            if el not in identification.ELEMENTS:
                raise ValueError(f'"{el}" is not a chemical element symbol.')
            if el in elements:
                raise ValueError(f'{el} is listed twice.')
            expected = parse_cell(self.table.item(i, 1).text() if self.table.item(i, 1) else '', f'{el} expected concentration')
            if expected is None or expected <= 0:
                raise ValueError(f'{el}: enter the expected concentration in this vial (mg/L).')
            elements.append(el)
            ratio = expected / level
            if abs(ratio - 1) > 1e-12:
                mult[el] = ratio
        if not elements:
            raise ValueError('List at least one element contained in this standard.')
        return level, ','.join(elements), mult


# --------------------------------------------------------------------------
# Identification dialogs
# --------------------------------------------------------------------------

class IdentifyDialog(QDialog):
    """Confirm or correct ONE measurement. Commits into a draft project copy."""

    def __init__(self, project, sequence, parent=None, question=''):
        super().__init__(parent)
        self.setMinimumWidth(680)
        self.project = copy.deepcopy(project)
        self.sequence = sequence
        a = self.project.assignments[sequence]
        self.setWindowTitle(f'Identify measurement {sequence} (position {a.position})' if a.position is not None else f'Identify measurement {sequence}')
        records = identification.grouped_readings(self.project)[sequence]
        names = list(dict.fromkeys([a.sample_id] + [r.sample_id for r in records]
                                   + [r.mapped_sample_id for r in records if r.mapped_sample_id]))
        v = QVBoxLayout(self)
        if question:
            v.addWidget(question_banner(self, question))
        intro = QLabel(f'Measurement {sequence}, position {a.position}. Your answer is saved with the project.')
        intro.setWordWrap(True)
        v.addWidget(intro)
        grid = QGridLayout()
        self.name = QComboBox()
        self.name.addItems(names)
        self.name.setEditable(True)
        self.role = QComboBox()
        self.role.addItems(core.ROLES)
        self.role.setCurrentText(a.role)
        grid.addWidget(QLabel('Identity to use:'), 0, 0)
        grid.addWidget(self.name, 0, 1)
        grid.addWidget(QLabel('Measurement role:'), 1, 0)
        grid.addWidget(self.role, 1, 1)
        v.addLayout(grid)
        self.composition = CompositionEditor()
        self.composition.set_values(a.standard_level if a.standard_level else self._label_level(a.sample_id),
                                    a.standard_element, a.standard_multipliers)
        self.composition.select_group_for(a.sample_id)
        v.addWidget(self.composition)
        self.known = QPushButton('Fill from library')
        v.addWidget(self.known)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('Note (optional), for example when the standard was prepared')
        v.addWidget(self.reason)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        v.addWidget(buttons)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        self.role.currentTextChanged.connect(self.toggle)
        self.known.clicked.connect(self.fill_known)
        self.toggle()

    @staticmethod
    def _label_level(text):
        m = importers.STANDARD_LEVEL_RE.search(str(text))
        try:
            return importers.label_number(m.group(1)) if m else None
        except ValueError:
            return None

    def toggle(self, *_):
        on = self.role.currentText() == 'Standard'
        self.composition.setVisible(on)
        self.known.setVisible(on)

    def fill_known(self):
        scope, mult, _ = importers.standard_scope(self.name.currentText(), methods.load_library())
        if scope == '?':
            ui.info(self, 'Unknown standard', 'This standard is not in the library. Enter the elements it contains and their concentration.')
            return
        level = self._label_level(self.name.currentText())
        self.composition.set_values(level, scope, mult)

    def apply(self):
        try:
            a = self.project.assignments[self.sequence]
            old_role = a.role
            updated = copy.deepcopy(a)
            updated.sample_id = self.name.currentText().strip()
            updated.role = self.role.currentText()
            updated.standard_level, updated.standard_element, updated.standard_multipliers = None, '?', {}
            updated.scope_source = 'Analyst-confirmed identification'
            if updated.role == 'Standard':
                updated.standard_level, updated.standard_element, updated.standard_multipliers = self.composition.values()
                identification.validate_standard(updated)
            if updated.role == 'Sample':
                if not updated.report_name or updated.report_name == a.sample_id:
                    updated.report_name = updated.sample_id
                if old_role != 'Sample':
                    updated.report = True
            else:
                updated.report = False
            draft = copy.deepcopy(self.project)
            draft.assignments[self.sequence] = updated
            identification.remember_override(draft, updated, self.reason.text())
            self.project = draft
            self.accept()
        except (ValueError, TypeError) as exc:
            ui.warn(self, 'Check identification', exc)


class GroupStandardDialog(QDialog):
    """One composition answer for several measurements of the same unknown standard."""

    def __init__(self, project, sequences, parent=None, question=''):
        super().__init__(parent)
        self.setWindowTitle('Identify a standard')
        self.setMinimumWidth(720)
        self.project = copy.deepcopy(project)
        self.sequences = list(sequences)
        v = QVBoxLayout(self)
        if question:
            v.addWidget(question_banner(self, question))
        listing = QTableWidget(0, 4)
        listing.setHorizontalHeaderLabels(['Sequence', 'Label', 'Prepared level (from label)', 'Position in run'])
        table_setup(listing, stretch_cols=(1,), minimum_height=120)
        samples = sorted(a.sequence for a in self.project.assignments.values() if a.role == 'Sample')
        for s in self.sequences:
            a = self.project.assignments[s]
            i = listing.rowCount()
            listing.insertRow(i)
            where = 'before samples' if samples and s < samples[0] else 'after samples' if samples and s > samples[-1] else ''
            for c, val in enumerate((s, a.sample_id, numeric_text(IdentifyDialog._label_level(a.sample_id)), where)):
                listing.setItem(i, c, readonly(val))
        v.addWidget(QLabel('The same composition is saved for these measurements.'))
        v.addWidget(listing)
        self.composition = CompositionEditor()
        first = self.project.assignments[self.sequences[0]]
        self.composition.set_values(IdentifyDialog._label_level(first.sample_id), '', {})
        self.composition.level.setToolTip('Used to express the expected concentrations below; '
                                          'each measurement then uses the level on its own label.')
        v.addWidget(self.composition)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('Note (optional), for example when the standard was prepared')
        v.addWidget(self.reason)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        v.addWidget(buttons)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)

    def apply(self):
        try:
            level, elements, mult = self.composition.values()
            draft = copy.deepcopy(self.project)
            identification.remember_group_standard(draft, self.sequences, elements, mult, self.reason.text())
            self.project = draft
            self.accept()
        except (ValueError, TypeError) as exc:
            ui.warn(self, 'Check the composition', exc)


class ReplicateExclusionDialog(QDialog):
    """Exclude replicates of one sample result by hand, with a reason. The choice replaces the outlier test for that
    result and is saved with the project and in its decision log."""

    def __init__(self, project, sequence, channel, title='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Exclude replicates by hand')
        self.setMinimumWidth(520)
        self.project = copy.deepcopy(project)
        self.sequence, self.channel = sequence, channel
        reading = core._reading_lookup(self.project.readings).get((sequence, channel))
        values = list(reading.replicates) if reading is not None else []
        current = core.excluded_replicates(self.project.assignments[sequence], channel)
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f'{title}\n{channel}' if title else channel))
        info = QLabel(f'Tick the replicates to exclude. At least {core.MIN_KEPT_REPLICATES} must remain. '
                      "Your choice replaces the outlier test for this result and is saved with the project, "
                      'with the reason.')
        info.setWordWrap(True)
        v.addWidget(info)
        self.boxes = []
        for i, value in enumerate(values, start=1):
            box = QCheckBox(f'Replicate {i}: {numeric_text(value)} mg/L')
            box.setChecked(i in current)
            v.addWidget(box)
            self.boxes.append(box)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('Reason (required), for example "bubble seen in the nebulizer"')
        self.reason.setText(((self.project.assignments[sequence].replicate_exclusions or {}).get(channel) or {})
                            .get('reason', ''))
        v.addWidget(self.reason)
        buttons = QDialogButtonBox()
        self.save_btn = buttons.addButton('Save exclusion', QDialogButtonBox.AcceptRole)
        self.keep_btn = buttons.addButton('Keep all replicates', QDialogButtonBox.ResetRole)
        buttons.addButton('Cancel', QDialogButtonBox.RejectRole)
        self.keep_btn.setEnabled(bool(current))
        v.addWidget(buttons)
        self.save_btn.clicked.connect(self.save)
        self.keep_btn.clicked.connect(self.keep_all)
        buttons.rejected.connect(self.reject)

    def selected(self):
        return [i for i, box in enumerate(self.boxes, start=1) if box.isChecked()]

    def _apply(self, numbers, reason):
        try:
            draft = copy.deepcopy(self.project)
            core.exclude_replicates(draft, self.sequence, self.channel, numbers, reason)
            self.project = draft
            self.accept()
        except ValueError as exc:
            ui.warn(self, 'Exclude replicates by hand', exc)

    def save(self):
        self._apply(self.selected(), self.reason.text())

    def keep_all(self):
        self._apply([], '')


class IdentificationDetailsDialog(QDialog):
    """Optional read-only overview with Edit for a selected measurement."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Identification')
        self.resize(1080, 640)
        self.project = copy.deepcopy(project)
        self.changed = False
        v = QVBoxLayout(self)
        v.addWidget(QLabel('Select a row and click Edit to correct it.'))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(['Measurement', 'Position', 'Identity', 'Role', 'Std mg/L', 'Standard elements', 'Evidence'])
        table_setup(self.table, stretch_cols=(2, 6), minimum_height=380)
        v.addWidget(self.table)
        row = QHBoxLayout()
        edit = QPushButton('Edit')
        close = QPushButton('Close')
        row.addWidget(edit)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        edit.clicked.connect(self.edit_selected)
        close.clicked.connect(self.accept)
        self.table.itemDoubleClicked.connect(lambda *_: self.edit_selected())
        self.populate()

    def populate(self):
        self.table.setRowCount(0)
        for a in sorted(self.project.assignments.values(), key=lambda x: x.sequence):
            i = self.table.rowCount()
            self.table.insertRow(i)
            for c, val in enumerate((a.sequence, a.position, a.sample_id, a.role, numeric_text(a.standard_level),
                                     a.standard_element if a.role == 'Standard' else '', a.scope_source)):
                item = readonly(val)
                item.setToolTip(str(val))
                self.table.setItem(i, c, item)

    def edit_selected(self):
        i = self.table.currentRow()
        if i < 0:
            return
        dlg = IdentifyDialog(self.project, int(self.table.item(i, 0).text()), self)
        if dlg.exec() == QDialog.Accepted:
            self.project = dlg.project
            self.changed = True
            self.populate()


def issue_choices(issue):
    """The answer buttons shown under a question: a list of (key, label) pairs."""
    kind = issue['kind']
    if kind == 'method':
        if issue.get('status') == 'REVIEW_APPLIED':
            return [('yes', 'Yes, it was this method'), ('no', 'No, choose another method')]
        return [('choose', 'Choose the method')]
    if kind == 'method_view':
        return [('axial', 'Axial'), ('radial', 'Radial'), ('unknown', "I don't know")]
    if kind == 'legacy':
        return [('yes', 'Yes, keep the roles'), ('no', 'No, check the roles first')]
    if kind == 'source':
        return [('yes', 'Yes, continue with the main file')]
    if kind == 'blocks':
        return [('yes', 'Yes, these are the blocks'), ('no', 'No, check the roles')]
    if kind == 'standard_group':
        return [('answer', 'Enter the composition')]
    if kind == 'row':
        return [('answer', 'Answer')]
    if kind == 'structure' and issue.get('sequences'):
        return [('answer', 'Correct a role')]
    return []


def answer_issue(parent, project, issue, choice=None):
    """Carry out the answer to one question (``choice`` = a key from issue_choices).

    Returns the (possibly new) project if something was recorded, else None.
    """
    kind = issue['kind']
    seqs = issue.get('sequences', [])
    if kind == 'method_view':
        if choice is None:
            return None
        pass
        draft = copy.deepcopy(project)
        identification.answer_view_column(draft, issue['key'], choice)
        return draft
    if kind == 'method':
        status = issue.get('status', '')
        if status == 'REVIEW_APPLIED':
            if choice is None:
                choice = ui.ask3(parent, 'Question', issue['message'],
                                 yes='Yes, it was this method', no='No, choose another method')
            if choice == 'yes':
                draft = copy.deepcopy(project)
                identification.acknowledge_method(draft, 'Confirmed from the questions list.')
                return draft
            if choice == 'cancel':
                return None
        dlg = MethodDialog(project, parent, question=issue['message'])
        return dlg.project if dlg.exec() == QDialog.Accepted else None
    if kind == 'legacy':
        if choice == 'no':
            dlg = IdentificationDetailsDialog(project, parent)
            dlg.exec()
            return dlg.project if dlg.changed else None
        if choice == 'yes' or ui.ask(parent, 'Question', issue['message'], default_yes=True,
                                     yes='Yes, keep these roles', no='No'):
            draft = copy.deepcopy(project)
            identification.keep_legacy_assignments(draft)
            return draft
        return None
    if kind == 'blocks':
        if choice == 'no':
            dlg = IdentificationDetailsDialog(project, parent)
            dlg.exec()
            return dlg.project if dlg.changed else None
        if choice == 'yes' or ui.ask(parent, 'Question', issue['message'], default_yes=True,
                                     yes='Yes, these are the blocks', no='No'):
            draft = copy.deepcopy(project)
            identification.acknowledge_blocks(draft, identification.blocks_token(draft), 'Confirmed from the questions list.')
            return draft
        return None
    if kind == 'source':
        reason = ui.text(parent, 'Continue with the main file', 'Continue with the main measurement file only?\n'
                         'A note is saved with the project (optional; you can change it).',
                         'Main measurement file kept; the other file was checked.')
        if reason is not None:                       # OK, also with an empty note (Cancel gives None)
            reason = reason.strip() or 'Main measurement file kept; the other file was checked.'
            pass
            draft = copy.deepcopy(project)
            report = identification.inspect_run(draft)
            identification.acknowledge_source(draft, report['source_token'], reason)
            return draft
        return None
    if kind == 'standard_group':
        dlg = GroupStandardDialog(project, seqs, parent, issue['message'])
        return dlg.project if dlg.exec() == QDialog.Accepted else None
    if kind == 'input':
        ui.warn(parent, 'Problem with the files', issue['message'] +
                '\n\nPlasmatti cannot repair the files. Import complete, matching files.')
        return None
    if not seqs:
        return None
    if len(seqs) == 1:
        dlg = IdentifyDialog(project, seqs[0], parent, issue['message'])
        return dlg.project if dlg.exec() == QDialog.Accepted else None
    labels = [f'{s}: {project.assignments[s].sample_id}' for s in seqs]
    chosen, ok = QInputDialog.getItem(parent, 'Choose a measurement', 'Which measurement do you want to correct?', labels, 0, False)
    if not ok:
        return None
    dlg = IdentifyDialog(project, seqs[labels.index(chosen)], parent, issue['message'])
    return dlg.project if dlg.exec() == QDialog.Accepted else None


class QuestionCard(QFrame):
    """One question written out in full, with its answer buttons under it."""
    chosen = Signal(str)

    def __init__(self, issue, number, project, parent=None):
        super().__init__(parent)
        self.issue = issue
        problem = issue.get('type') == 'problem'
        self.setObjectName('questionCard')
        border = '#F2C79B' if problem else '#C9DCF2'
        self.setStyleSheet(f'QFrame#questionCard {{ background:#FFFFFF; border:1px solid {border}; border-radius:6px; }}')
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 14, 10)
        prefix = 'Problem: ' if problem else f'{number}. '
        text = str(issue['message']).strip()
        seqs = issue.get('sequences', [])
        if len(seqs) == 1 and seqs[0] in project.assignments:
            s = seqs[0]
            text += f'\n{identification.where_measured(project.assignments, s)[0].upper()}{identification.where_measured(project.assignments, s)[1:]}: {project.assignments[s].sample_id}'
        self.headline = prefix + text.split('\n', 1)[0]
        self.label = QLabel(question_text(prefix + text))
        self.label.setTextFormat(Qt.RichText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label.setStyleSheet('border:none; background:transparent; color:#1F2937;')
        v.addWidget(self.label)
        row = QHBoxLayout()
        self.buttons = []
        for key, caption in issue_choices(issue):
            btn = QPushButton(caption)
            btn.setProperty('choice', key)
            btn.clicked.connect(self._clicked)
            row.addWidget(btn)
            self.buttons.append(btn)
        row.addStretch(1)
        if self.buttons:
            v.addLayout(row)

    def _clicked(self):
        self.chosen.emit(self.sender().property('choice'))

    def plain_text(self):
        return self.label.text()


class QuestionsPanel(QWidget):
    """Shows every open question in full, each with its own answer buttons."""

    def __init__(self, get_project, set_project, parent=None):
        super().__init__(parent)
        self.get_project = get_project
        self.set_project = set_project
        self.report = None
        self.cards = []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.summary = banner('', 'warn')
        v.addWidget(self.summary)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        holder = QWidget()
        self.cards_layout = QVBoxLayout(holder)
        self.cards_layout.setContentsMargins(0, 4, 4, 4)
        self.cards_layout.setSpacing(10)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(holder)
        v.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        self.details_btn = QPushButton('Identification')
        self.details_btn.setToolTip('See and correct the role of every measurement')
        self.method_btn = QPushButton('Method')
        self.method_btn.setToolTip('See or change the method and its limits')
        row.addStretch(1)
        row.addWidget(self.details_btn)
        row.addWidget(self.method_btn)
        v.addLayout(row)
        self.details_btn.clicked.connect(self.details)
        self.method_btn.clicked.connect(self.method)

    def show_report(self, report):
        self.report = report
        p = self.get_project()
        for c in self.cards:
            self.cards_layout.removeWidget(c)
            c.hide()
            c.deleteLater()
        self.cards = []
        issues = report['issues']
        questions = [i for i in issues if i.get('type', 'question') == 'question']
        problems = [i for i in issues if i.get('type') == 'problem']
        if report['ready']:
            self.summary.setText('No questions to answer: Plasmatti identified all samples, blanks and standards. '
                                 'Click Next.')
            set_tone(self.summary, 'ok')
        else:
            parts = []
            if questions:
                parts.append(f'{len(questions)} question{"" if len(questions) == 1 else "s"} to answer.')
            if problems:
                parts.append(f'{len(problems)} problem{"" if len(problems) == 1 else "s"} to fix.')
            self.summary.setText(' '.join(parts))
            set_tone(self.summary, 'warn')
        for n, issue in enumerate(questions + problems, 1):
            card_ = QuestionCard(issue, n, p)
            card_.chosen.connect(self._card_answer)
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, card_)
            self.cards.append(card_)

    def _recheck(self, project):
        pass
        report = identification.inspect_run(project)
        self.set_project(project, report)
        self.show_report(report)

    def _card_answer(self, choice):
        self.answer(self.sender().issue, choice)

    def answer(self, issue, choice=None):
        try:
            new = answer_issue(self, self.get_project(), issue, choice)
        except ValueError as exc:
            ui.warn(self, 'Not saved', str(exc))
            return
        if new is not None:
            self._recheck(new)

    def details(self):
        dlg = IdentificationDetailsDialog(self.get_project(), self)
        dlg.exec()
        if dlg.changed:
            self._recheck(dlg.project)

    def method(self):
        dlg = MethodDialog(self.get_project(), self)
        if dlg.exec() == QDialog.Accepted:
            self._recheck(dlg.project)


# --------------------------------------------------------------------------
# Preparation editor (draft table; committed by the caller)
# --------------------------------------------------------------------------

class PreparationPanel(QWidget):
    """Step 3 as numbered questions above one table with every value that goes into the calculation.

    Values found in the files (a dilution in a sample name, a saved project, a pasted or imported table)
    are filled in, and the last column says where each came from. Nothing is guessed. Nothing in the
    project changes until commit(); every answer is read from the widgets.
    """
    C_SAMPLE, C_DIL, C_MASS, C_VOL, C_MOIST, C_SRC, C_INCL, C_NAME = range(8)
    COLS = ['Sample', 'Dilution factor', 'Mass (g)', 'Final volume (mL)', 'Moisture (%)', 'Where the values come from',
            'Include in report', 'Name in the report']
    CARD_STYLE = ('QFrame#prepCard {{ background:#FFFFFF; border:{border}; border-radius:6px; }}'
                  'QFrame#prepCard QLabel {{ border:none; background:transparent; font-size:14px; }}'
                  'QFrame#prepCard QRadioButton, QFrame#prepCard QCheckBox {{ font-size:14px; }}')
    NORMAL_BORDER, NEEDED_BORDER = '1px solid #C9DCF2', '2px solid #F59E0B' 
    changed = Signal()

    def __init__(self, parent=None, finish_word='Next'):
        super().__init__(parent)
        self.project = None
        self.finish_word = finish_word
        self._loading = False
        self.cell_problems = {}
        self.name_dilutions, self.sources = {}, {}
        self.fixed_dilutions, self.dilution_conflicts = {}, set()
        self.file_info, self.file_match, self.type_note, self.type_note_choice = None, None, '', None
        self.imported_file = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.reason = banner('', 'warn')
        outer.addWidget(self.reason)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 4, 4, 4)
        v.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # 1. liquid or solid
        self.type_card, tv, self.type_title = self._card()
        self.type_source = QLabel('')
        self.type_source.setWordWrap(True)
        tv.addWidget(self.type_source)
        row = QHBoxLayout()
        self.liquid = QRadioButton('Liquid')
        self.solid = QRadioButton('Solid')
        self.solid_cal = QRadioButton('Solid, calibrated with solid standards (results already in the solid)')
        self.solid_cal.setToolTip('The instrument was calibrated with solid reference materials, so the export gives '
                                  'the concentrations in the solid (%, mg/kg). No mass or volume is applied.')
        self.type_group = QButtonGroup(self)
        self.type_group.addButton(self.liquid)
        self.type_group.addButton(self.solid)
        self.type_group.addButton(self.solid_cal)
        row.addWidget(self.liquid)
        row.addSpacing(16)
        row.addWidget(self.solid)
        row.addSpacing(16)
        row.addWidget(self.solid_cal)
        row.addStretch(1)
        tv.addLayout(row)
        self.dry = QCheckBox('Report the solid results on a dry basis (you enter the measured moisture of each sample)')
        tv.addWidget(self.dry)
        row = QHBoxLayout()
        row.addWidget(QLabel('Report the results in:'))
        self.unit = QComboBox()
        self.unit.setMinimumWidth(140)
        row.addWidget(self.unit)
        self.unit_note = QLabel('')
        self.unit_note.setStyleSheet('color:#475569;')
        row.addWidget(self.unit_note)
        row.addStretch(1)
        tv.addLayout(row)
        v.addWidget(self.type_card)

        # mass and volume are data, not a question: they are entered in the table, with the tools above it
        self.mass_card, _mv, self.mass_title = self._card()      # kept for older code; never shown
        self.mass_card.hide()
        self.paste_btn = QPushButton('Paste from Excel')
        self.paste_btn.setDefault(False)
        self.paste_btn.setToolTip('Paste columns copied from Excel, with their header row')
        self.import_btn = QPushButton('Import a file')
        self.import_btn.setToolTip('A dissolution file or another table with the sample names and their values')
        self.same_volume_label = QLabel('Same volume for all (mL):')
        self.same_volume = QLineEdit()
        self.same_volume.setFixedWidth(70)
        self.same_volume.setPlaceholderText('mL')
        self.same_volume_btn = QPushButton('Fill in')

        # dilution
        self.dil_card, dv, self.dil_title = self._card()
        self.dil_text = QLabel('')
        self.dil_text.setWordWrap(True)
        dv.addWidget(self.dil_text)
        self.dil_none = QRadioButton('No, none were diluted')
        self.dil_same = QRadioButton('Yes, all by the same factor:')
        self.dil_diff = QRadioButton('Yes, by different factors (enter them in the table below)')
        self.dil_group = QButtonGroup(self)
        for b in (self.dil_none, self.dil_same, self.dil_diff):
            self.dil_group.addButton(b)
        dv.addWidget(self.dil_none)
        row = QHBoxLayout()
        row.addWidget(self.dil_same)
        self.same_factor = QLineEdit()
        self.same_factor.setFixedWidth(130)
        self.same_factor.setPlaceholderText('for example 10')
        row.addWidget(self.same_factor)
        self.same_factor_problem = QLabel('')          # why the typed factor cannot be used
        self.same_factor_problem.setStyleSheet('color:#B42318;')
        self.same_factor_problem.setWordWrap(True)
        self.same_factor_problem.hide()
        self._column_from_box = False
        row.addWidget(self.same_factor_problem, 1)
        row.addStretch(1)
        dv.addLayout(row)
        dv.addWidget(self.dil_diff)
        v.addWidget(self.dil_card)

        # optional
        self.optional_btn = QPushButton('Optional: project name, requester, sample names in the report, leave samples out')
        self.optional_btn.setCheckable(True)
        self.optional_btn.hide()                     # not shown; saved projects keep their names and choices
        self.optional_btn.setStyleSheet('text-align:left; padding:6px 10px;')
        v.addWidget(self.optional_btn)
        self.optional_box = QWidget()
        meta = QHBoxLayout(self.optional_box)
        meta.setContentsMargins(0, 0, 0, 0)
        self.run_name = QLineEdit()
        self.requester = QLineEdit()
        meta.addWidget(QLabel('Project name:'))
        meta.addWidget(self.run_name, 1)
        meta.addWidget(QLabel('Requester:'))
        meta.addWidget(self.requester, 1)
        v.addWidget(self.optional_box)

        # table
        self.table_box = QWidget()
        tb = QVBoxLayout(self.table_box)
        tb.setContentsMargins(0, 0, 0, 0)
        self.table_title = QLabel('')
        self.table_title.setStyleSheet('font-size:16px; font-weight:650; margin-top:4px;')
        tb.addWidget(self.table_title)
        self.file_label = QLabel('')          # where the values come from: the dissolution file, or what to do
        self.file_label.setWordWrap(True)
        tb.addWidget(self.file_label)
        tools = QHBoxLayout()
        self.common_btn = QPushButton('Set value for selected rows')
        tools.addWidget(self.import_btn)
        tools.addWidget(self.paste_btn)
        tools.addSpacing(14)
        tools.addWidget(self.same_volume_label)
        tools.addWidget(self.same_volume)
        tools.addWidget(self.same_volume_btn)
        tools.addSpacing(14)
        tools.addWidget(self.common_btn)
        tools.addStretch(1)
        tb.addLayout(tools)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        table_setup(self.table, minimum_height=260)
        header = self.table.horizontalHeader()
        for c in range(len(self.COLS)):
            header.setSectionResizeMode(c, QHeaderView.Interactive)
            self.table.setColumnWidth(c, 140)
        self.table.setColumnWidth(self.C_SAMPLE, 320)
        self.table.setColumnWidth(self.C_NAME, 320)
        header.setSectionResizeMode(self.C_SRC, QHeaderView.Stretch)      # the table fills the page width
        header.setStretchLastSection(False)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        tb.addWidget(self.table, 1)
        self.cell_note = QLabel('')                     # why cells are red, in words
        self.cell_note.setStyleSheet('color:#B42318;')
        self.cell_note.setWordWrap(True)
        self.cell_note.hide()
        tb.addWidget(self.cell_note)
        self.formula_label = QLabel('Solid samples: mg/kg = mg/L × final volume (mL) ÷ mass (g) × dilution. '
                                    'Orange cells still need a value.')
        self.formula_label.setStyleSheet('color:#64748B; font-size:13px;')
        tb.addWidget(self.formula_label)
        v.addWidget(self.table_box, 1)
        v.addStretch(0)
        self.note = self.reason      # compatibility alias

        for b in (self.liquid, self.solid, self.solid_cal, self.dil_none, self.dil_same, self.dil_diff):
            b.toggled.connect(self._answers_changed)
        self.dry.toggled.connect(self._answers_changed)
        self.same_factor.textChanged.connect(self._same_factor_changed)
        self.optional_btn.toggled.connect(self._answers_changed)
        self.table.itemChanged.connect(self._cell_changed)
        self.paste_btn.clicked.connect(self.paste)
        self.import_btn.clicked.connect(self.import_table)
        self.common_btn.clicked.connect(self.common_value)
        self.same_volume_btn.clicked.connect(self.fill_volume)

    @staticmethod
    def _card():
        frame = QFrame()
        frame.setObjectName('prepCard')
        frame.setStyleSheet(PreparationPanel.CARD_STYLE.format(border=PreparationPanel.NORMAL_BORDER))
        v = QVBoxLayout(frame)
        v.setContentsMargins(14, 10, 14, 10)
        title = QLabel('')
        title.setWordWrap(True)
        title.setStyleSheet('font-size:16px; font-weight:650;')
        v.addWidget(title)
        return frame, v, title

    # -- display (never mutates the project) --
    def load(self, project):
        self._loading = True
        self.project = project
        st = project.settings
        for group in (self.type_group, self.dil_group):
            group.setExclusive(False)
            for b in group.buttons():
                b.setChecked(False)
            group.setExclusive(True)
        if st.sample_type_source:
            {'Solid': self.solid, core.SOLID_CALIBRATED: self.solid_cal}.get(st.sample_type, self.liquid).setChecked(True)
        self.type_source.setText(self._type_text())
        self.dry.setChecked(st.reporting_basis == 'dry')
        self._wanted_unit = core.report_unit(st)
        was = self.unit.blockSignals(True)
        self.unit.clear()
        self.unit.blockSignals(was)
        self.run_name.setText(st.project)
        self.requester.setText(st.requester)
        rows = preparation.rows_from_project(project)
        samples = preparation.sample_assignments(project)
        confirmed = bool(samples) and all(a.preparation_source for a in samples)
        self.name_dilutions = preparation.pending_suggestions(project)       # evidence: "1:10" written in the sample name
        self.sources = {}
        self.dilution_conflicts = set()
        self.type_note, self.type_note_choice = '', None
        file_dilutions = self._fill_from_dissolution_file(project, rows, confirmed)
        self.fixed_dilutions = {**self.name_dilutions, **file_dilutions}
        for r in rows:
            if r.sequence in file_dilutions or r.sequence in self.dilution_conflicts:
                continue
            if r.sequence in self.name_dilutions:
                r.dilution = self.name_dilutions[r.sequence]
                self._source(r.sequence, 'dilution', 'from the sample name')
            elif not confirmed:
                r.dilution = None                       # empty until the dilution question is answered
            elif project.assignments[r.sequence].preparation_source:
                self._source(r.sequence, 'dilution', 'saved answer')
                if r.mass_g is not None or r.volume_ml is not None:
                    self._source(r.sequence, 'mass', 'saved answer')
        self.same_factor.setText('')
        if self.type_note_choice == 'Solid':
            self.solid.setChecked(True)
        elif self.type_note and self.type_note_choice is None:      # the folder name and the file disagree: ask
            self.type_group.setExclusive(False)
            self.liquid.setChecked(False)
            self.solid.setChecked(False)
            self.solid_cal.setChecked(False)
            self.type_group.setExclusive(True)
        if confirmed:
            factors = {r.dilution for r in rows if r.sequence not in self.fixed_dilutions}
            if factors == {1.0}:
                self.dil_none.setChecked(True)
            elif len(factors) == 1:
                self.dil_same.setChecked(True)
                self.same_factor.setText(numeric_text(next(iter(factors))))
            else:
                self.dil_diff.setChecked(True)
        self.optional_btn.setChecked(any(not r.report or r.report_name != project.assignments[r.sequence].sample_id
                                         for r in rows) or bool(st.project or st.requester))
        self.fill_rows(rows)
        self._loading = False
        self._answers_changed()

    def _fill_from_dissolution_file(self, project, rows, confirmed):
        """Fill masses, volumes, dilutions and moisture from the dissolution file read in step 1. Saved answers win;
        a dilution that differs from the one in the sample name is left empty, to be entered. Returns the file's
        dilutions {sequence: factor}."""
        info = (project.extra_fields or {}).get(dissolution_files.DISSOLUTION_KEY)
        self.file_info, self.file_match = info, None
        self.imported_file = False
        if not info:
            return {}
        match = dissolution_files.match_dissolution(info, project)
        self.file_match = match
        dilutions = {}
        for r in rows:
            e = match['by_sequence'].get(r.sequence)
            if e is None or project.assignments[r.sequence].preparation_source:
                continue
            where = f'dissolution file, row {e["row"]}'
            r.mass_g = e['mass_g']
            if e.get('volume_ml') is not None:
                r.volume_ml = e['volume_ml']
            elif info.get('volume_ml') is not None:
                r.volume_ml = info['volume_ml']
                where += f' (volume: "{info["volume_text"]}")'
            if e.get('moisture_pct') is not None:
                r.moisture_pct = e['moisture_pct']
            self._source(r.sequence, 'mass', where)
            if e.get('dilution') is not None:
                in_name = self.name_dilutions.get(r.sequence)
                if in_name is not None and abs(in_name - e['dilution']) > 1e-9:
                    r.dilution = None
                    self.name_dilutions.pop(r.sequence, None)
                    self.dilution_conflicts.add(r.sequence)
                    self._source(r.sequence, 'dilution', f'the file says {e["dilution"]:g} but the name says {in_name:g}; '
                                                         'enter the right one')
                else:
                    r.dilution = e['dilution']
                    self.name_dilutions.pop(r.sequence, None)
                    dilutions[r.sequence] = e['dilution']
                    self._source(r.sequence, 'dilution', where)
        st = project.settings
        if match['by_sequence'] and not confirmed:
            label = re.search(r'run folder label "\((\w+)\)"', st.sample_type_source or '')
            if not st.sample_type_source:
                self.type_note = ('Plasmatti chose Solid because the dissolution file gives the weighed masses. '
                                  'Change it if this is wrong.')
                self.type_note_choice = 'Solid'
            elif label and label[1].casefold() == 'liquid':
                self.type_note = ('The folder name says "(liquid)", but the dissolution file gives weighed masses. '
                                  'Choose which is right.')
                self.type_note_choice = None
        return dilutions

    def _source(self, seq, field, text):
        self.sources.setdefault(seq, {})[field] = text

    def _source_text(self, seq):
        src = self.sources.get(seq, {})
        parts = []
        if src.get('dilution'):
            parts.append('Dilution: ' + src['dilution'])
        if src.get('mass') and self.solid.isChecked():
            parts.append(('mass and volume: ' if parts else 'Mass and volume: ') + src['mass'])
        return '; '.join(parts)

    def _show_sources(self):
        was = self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            self.table.item(i, self.C_SRC).setText(self._source_text(self._seq(i)))
        self.table.blockSignals(was)

    def _type_text(self):
        st = self.project.settings
        if self.type_note and self.sample_type() == self.type_note_choice:
            return self.type_note
        src = st.sample_type_source or ''
        chosen = self.sample_type()
        m = re.search(r'run folder label "\((\w+)\)"', src)
        if m and chosen and chosen != st.sample_type:
            return f'You chose {chosen}. The folder name contains "({m[1]})".'
        if m:
            return f'Plasmatti chose {st.sample_type} because the folder name contains "({m[1]})". Change it if this is wrong.'
        if not src:
            return 'Plasmatti could not tell this from the files. Choose one.' if not chosen else f'You chose {chosen}.'
        return f'Saved answer: {chosen or st.sample_type}.'

    def fill_rows(self, rows):
        self._loading, was = True, self._loading
        self.table.setRowCount(0)
        for r in rows:
            a = self.project.assignments[r.sequence]
            i = self.table.rowCount()
            self.table.insertRow(i)
            name = readonly(a.sample_id)
            name.setData(Qt.UserRole, r.sequence)
            name.setToolTip(f'Measurement {r.sequence}, position {a.position}' if a.position is not None else f'Measurement {r.sequence}')
            self.table.setItem(i, self.C_SAMPLE, name)
            self.table.setItem(i, self.C_DIL, QTableWidgetItem(numeric_text(r.dilution)))
            src = readonly('')
            src.setForeground(QColor('#64748B'))
            self.table.setItem(i, self.C_SRC, src)
            self.table.setItem(i, self.C_MASS, QTableWidgetItem(numeric_text(r.mass_g)))
            self.table.setItem(i, self.C_VOL, QTableWidgetItem(numeric_text(r.volume_ml)))
            self.table.setItem(i, self.C_MOIST, QTableWidgetItem(numeric_text(r.moisture_pct)))
            box = QCheckBox()
            box.setChecked(r.report)
            box.toggled.connect(self._answers_changed)
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(8, 0, 0, 0)
            hl.addWidget(box)
            holder.box = box
            self.table.setCellWidget(i, self.C_INCL, holder)
            self.table.setItem(i, self.C_NAME, QTableWidgetItem(r.report_name))
        self._loading = was
        self._show_sources()
        self._check_cells()
        self.update_columns()

    def _include_box(self, i):
        return self.table.cellWidget(i, self.C_INCL).box

    def _seq(self, i):
        return int(self.table.item(i, self.C_SAMPLE).data(Qt.UserRole))

    # -- what is shown depends on the answers --
    def update_columns(self, *_):
        solid = self.solid.isChecked()
        optional = False
        named = self.fixed_dilutions if self.project else {}
        from_names = self.name_dilutions if self.project else {}
        number = 1
        self.type_title.setText(f'{number}. Are the samples liquid or solid?')
        self.type_source.setText(self._type_text())
        self.dry.setVisible(solid)
        self._fill_units()
        self.mass_card.setVisible(False)
        number += 1
        text = 'Plasmatti multiplies each result by its dilution factor (1 = not diluted).'
        if named:
            n = len(named)
            if len(from_names) == n:
                example = self.project.assignments[sorted(named)[0]].sample_id
                text += (f' {n} sample name{"s contain" if n != 1 else " contains"} a dilution, for example "{example}"; ')
            else:
                text += (f' The dilution of {n} sample{"s" if n != 1 else ""} is known from the dissolution file or the '
                         'sample name; ')
            text += (f'{"these are" if n != 1 else "it is"} already filled in the table below (change '
                     f'{"them" if n != 1 else "it"} there if needed). Your answer here is for the other samples.')
            self.dil_title.setText(f'{number}. Were the other samples diluted before they were measured?')
            self.dil_none.setText('No, the other samples were not diluted')
            self.dil_same.setText('Yes, the other samples all by the same factor:')
        else:
            self.dil_title.setText(f'{number}. Were any samples diluted before they were measured?')
            self.dil_none.setText('No, none were diluted')
            self.dil_same.setText('Yes, all by the same factor:')
        self.dil_diff.setText('Yes, by different factors (enter them in the table below)')
        self.dil_text.setText(text)
        self.same_factor.setEnabled(self.dil_same.isChecked())
        self.optional_box.setVisible(optional)
        self.table_box.setVisible(True)                 # every value used in the calculation, in one place
        self.table_title.setText('The samples: mass, final volume and dilution' if solid else 'The samples: dilution')
        if self.file_info and self.file_match:
            note = dissolution_files.describe(self.file_info, self.file_match)
            ok = bool(self.file_match['by_sequence'] and not self.file_info.get('problems')
                      and not self.file_match['unmatched_samples'])
            if ok:
                note = '✓ ' + note + ' Check them in the table.'
            colour = '#1E5631' if ok else '#9A3412'
        elif solid:
            note = ('No dissolution file: import it ("Import a file"), paste the values from Excel, or type them in the '
                    'table.')
            colour = '#475569'
        else:
            note, colour = '', '#475569'
        self.file_label.setText(note)
        self.file_label.setVisible(bool(note))
        self.file_label.setStyleSheet(f'color:{colour}; font-size:14px;')
        for widget in (self.same_volume_label, self.same_volume, self.same_volume_btn, self.formula_label):
            widget.setVisible(solid)
        self.table.setColumnHidden(self.C_DIL, False)
        self.table.setColumnHidden(self.C_MASS, not solid)
        self.table.setColumnHidden(self.C_VOL, not solid)
        self.table.setColumnHidden(self.C_MOIST, not (solid and self.dry.isChecked()))
        self.table.setColumnHidden(self.C_INCL, not optional)
        self.table.setColumnHidden(self.C_NAME, not optional)
        self.common_btn.setVisible(True)
        self._show_sources()

    def _fill_units(self):
        """The unit list follows the sample type; the chosen unit is kept when it still fits."""
        kind = self.sample_type() or 'Liquid'
        units = list(core.unit_choices(kind))
        current = self.unit.currentData() or getattr(self, '_wanted_unit', '')
        if [self.unit.itemData(i) for i in range(self.unit.count())] != units:
            was = self.unit.blockSignals(True)
            self.unit.clear()
            for u in units:
                self.unit.addItem(u + ('  (default)' if u == units[0] else ''), u)
            self.unit.blockSignals(was)
        self.unit.setCurrentIndex(max(0, self.unit.findData(current)))
        self.unit_note.setText('per kg of sample' if kind in ('Solid', core.SOLID_CALIBRATED) else 'of the sample solution')

    def chosen_unit(self):
        return self.unit.currentData() or next(iter(core.unit_choices(self.sample_type() or 'Liquid')))

    def _show_box_problem(self):
        problem = ''
        if self.dil_same.isChecked() and self.same_factor.text().strip():
            try:
                f = parse_cell(self.same_factor.text(), 'Dilution factor')
                if f is not None and f <= 0:
                    problem = 'Dilution factor must be positive.'
            except AmbiguousNumber as exc:
                problem = str(exc)
            except ValueError:
                problem = f'Dilution factor: "{self.same_factor.text().strip()}" is not a number.'
        self.same_factor_problem.setText(problem)
        self.same_factor_problem.setVisible(bool(problem))

    def _same_factor_changed(self, *_):
        if self.same_factor.text().strip() and not self.dil_same.isChecked():
            self.dil_same.setChecked(True)
        self._answers_changed()

    def _answers_changed(self, *_):
        if self._loading or self.project is None:
            return
        self._loading = True
        if self.dil_none.isChecked():
            self._set_column(self.C_DIL, '1', skip=set(self.fixed_dilutions) | self.dilution_conflicts)
        elif self.dil_same.isChecked():
            try:
                f = parse_cell(self.same_factor.text(), 'Dilution factor')
            except ValueError:
                f = None
            if f is not None and f > 0:
                self._set_column(self.C_DIL, numeric_text(f), skip=set(self.fixed_dilutions) | self.dilution_conflicts)
                self._column_from_box = True
            elif self._column_from_box:                 # never keep a factor the box no longer says
                self._set_column(self.C_DIL, '', skip=set(self.fixed_dilutions) | self.dilution_conflicts)
                self._column_from_box = False
        else:
            self._column_from_box = False
        self._loading = False
        self._show_box_problem()
        self._check_cells()
        self.update_columns()
        self.refresh_status()

    def _set_column(self, col, text, skip=()):
        for i in range(self.table.rowCount()):
            if self._seq(i) not in skip:
                self.table.item(i, col).setText(text)

    def fill_volume(self):
        try:
            value = parse_cell(self.same_volume.text(), 'Final volume')
            if value is None or value <= 0:
                raise ValueError('Final volume must be a positive number.')
        except ValueError as exc:
            ui.warn(self, 'Value not filled in', exc)
            return
        self._loading = True
        self._set_column(self.C_VOL, numeric_text(value))
        self._loading = False
        for i in range(self.table.rowCount()):
            self._source(self._seq(i), 'mass', 'typed in the table')
        self._show_sources()
        self._check_cells()
        self.refresh_status()

    def _cell_changed(self, item):
        if self._loading:
            return
        seq = self._seq(item.row())
        if item.column() == self.C_DIL:
            self._source(seq, 'dilution', 'typed in the table')
            if not self.dil_diff.isChecked():           # a typed factor means "different factors"
                self._loading = True
                self.dil_diff.setChecked(True)
                self._loading = False
                self.update_columns()
        elif item.column() in (self.C_MASS, self.C_VOL, self.C_MOIST):
            self._source(seq, 'mass', 'typed in the table')
        self._show_sources()
        self._check_cells()
        self.refresh_status()

    def _check_cells(self):
        """Mark wrong numbers in red at once, with the reason as a tooltip."""
        self.cell_problems = {}
        was = self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            for c, label, positive in ((self.C_DIL, 'Dilution factor', True), (self.C_MASS, 'Mass', True),
                                       (self.C_VOL, 'Final volume', True), (self.C_MOIST, 'Moisture', False)):
                item = self.table.item(i, c)
                problem = ''
                try:
                    value = parse_cell(item.text(), label)
                    if value is not None and positive and value <= 0:
                        problem = f'{label} must be positive.'
                    if value is not None and c == self.C_MOIST and not 0 <= value < 100:
                        problem = 'Moisture must be at least 0 % and below 100 %.'
                except AmbiguousNumber as exc:
                    problem = str(exc)
                except ValueError:
                    problem = f'{label}: "{item.text()}" is not a number.'
                needed = not problem and not item.text().strip() and self._needed(i, c)
                item.setBackground(QColor('#FDE2E2') if problem else QColor('#FDE7C8') if needed else QColor(0, 0, 0, 0))
                item.setToolTip(problem or ('A value is needed here.' if needed else ''))
                if problem:
                    self.cell_problems[(i, c)] = problem
        self.table.blockSignals(was)
        lines = [f'{self.table.item(i, self.C_SAMPLE).text()}: {p}' for (i, c), p in sorted(self.cell_problems.items())]
        if len(lines) > 3:
            lines = lines[:3] + [f'and {len(lines) - 3} more red cells.']
        self.cell_note.setText('\n'.join(lines))
        self.cell_note.setVisible(bool(lines))

    def _needed(self, i, c):
        """Is a value needed in this cell (to be marked orange while it is empty)?"""
        if not self._include_box(i).isChecked():
            return False
        solid = self.solid.isChecked()
        if c in (self.C_MASS, self.C_VOL):
            return solid
        if c == self.C_MOIST:
            return solid and self.dry.isChecked()
        if c == self.C_DIL:
            return self.dil_group.checkedButton() is not None
        return False

    # -- status --
    def missing(self):
        """Everything still needed, in plain words (empty = complete)."""
        out = []
        sample_type = self.sample_type()
        if sample_type is None:
            out.append('Answer whether the samples are liquid or solid.')
        if self.dil_group.checkedButton() is None:
            out.append('Answer whether the samples were diluted.')
        elif self.dil_same.isChecked():
            try:
                f = parse_cell(self.same_factor.text(), 'Dilution factor')
            except ValueError:
                f = None
            if f is None or f <= 0:
                out.append('Enter the dilution factor (a positive number).')
        if self.cell_problems:
            out.append(f'Correct the {len(self.cell_problems)} red cell{"" if len(self.cell_problems) == 1 else "s"} in the table.')
        elif sample_type is not None:
            rows, problems = self.draft_rows()
            if not problems:
                basis = 'dry' if (sample_type == 'Solid' and self.dry.isChecked()) else 'as_weighed'
                problems = preparation.validate_rows(self.project, sample_type, rows, basis)
            if problems:
                if sample_type == 'Solid':
                    no_mass = sum(1 for r in rows if r.report and (r.mass_g is None or r.volume_ml is None))
                    if no_mass:
                        out.append(f'Enter the mass and final volume of {no_mass} sample{"" if no_mass == 1 else "s"}.')
                    no_moist = sum(1 for r in rows if r.report and basis == 'dry' and r.moisture_pct is None)
                    if no_moist:
                        out.append(f'Enter the moisture of {no_moist} sample{"" if no_moist == 1 else "s"}.')
                no_dil = sum(1 for r in rows if r.report and r.dilution is None)
                if no_dil and self.dil_group.checkedButton() is not None:
                    out.append(f'Enter the dilution factor of {no_dil} sample{"" if no_dil == 1 else "s"} in the table.')
                other = [p for p in problems if 'mass' not in p and 'volume' not in p and 'moisture' not in p
                         and 'dilution factor is required' not in p]
                out.extend(other[:3])
        return out

    def complete(self):
        return self.project is not None and not self.missing()

    def refresh_status(self):
        missing = self.missing()
        n = len([r for r in range(self.table.rowCount()) if self._include_box(r).isChecked()])
        self._mark(self.type_card, self.sample_type() is None)
        self._mark(self.dil_card, any(m.startswith(('Answer whether the samples were diluted', 'Enter the dilution'))
                                      for m in missing))
        if missing:
            k = len(missing)
            self.reason.setText(f'{k} {"answer is" if k == 1 else "answers are"} still needed (marked in orange below).')
            self.reason.setToolTip('\n'.join(missing))
            set_tone(self.reason, 'warn')
        else:
            self.reason.setText(f'Everything is filled in for {n} sample{"" if n == 1 else "s"}. '
                                f'Click {self.finish_word} to continue.')
            set_tone(self.reason, 'ok')
        self.changed.emit()

    def _mark(self, card, needed):
        card.setStyleSheet(self.CARD_STYLE.format(border=self.NEEDED_BORDER if needed else self.NORMAL_BORDER))

    def sample_type(self):
        if self.solid_cal.isChecked():
            return core.SOLID_CALIBRATED
        if self.solid.isChecked():
            return 'Solid'
        if self.liquid.isChecked():
            return 'Liquid'
        return None

    def draft_rows(self):
        """Read the table into PreparationRow drafts; collect ALL problems."""
        rows, problems = [], []
        for i in range(self.table.rowCount()):
            seq = self._seq(i)
            name = self.table.item(i, self.C_SAMPLE).text()
            try:
                values = [parse_cell(self.table.item(i, c).text() if self.table.item(i, c) else '', f'{name}: {label}')
                          for c, label in ((self.C_DIL, 'dilution'), (self.C_MASS, 'mass'), (self.C_VOL, 'volume'),
                                           (self.C_MOIST, 'moisture'))]
            except ValueError as exc:
                problems.append(str(exc))
                continue
            rows.append(preparation.PreparationRow(seq, self.table.item(i, self.C_NAME).text().strip(), self._include_box(i).isChecked(),
                                       values[0], values[1], values[2], values[3]))
        return rows, problems

    # -- tools that change only the table (draft) --
    def _apply_rows_to_table(self, rows):
        self.fill_rows(rows)
        known = {r.dilution for r in rows if r.dilution is not None and r.sequence not in self.fixed_dilutions}
        if len(known) > 1 and not self.dil_diff.isChecked():
            self.dil_diff.setChecked(True)
        self.refresh_status()

    def paste(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('Paste from Excel')
        dlg.resize(760, 460)
        v = QVBoxLayout(dlg)
        intro = QLabel('In Excel, select the columns with their header row, copy them (Ctrl+C) and paste them here (Ctrl+V).\n'
                       'Plasmatti finds the sample by its name (a "Sample" column) or by a "Sequence" column.\n'
                       'Recognised headers: Mass (g) or Mass (mg), Volume (mL) or Volume (L), Dilution, Moisture (%), '
                       'Report name, Include.')
        intro.setWordWrap(True)
        v.addWidget(intro)
        text = QPlainTextEdit()
        v.addWidget(text, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel('Decimal separator in the pasted numbers:'))
        dec = QComboBox()
        dec.addItem('Dot (0.5046)', 'dot')
        dec.addItem('Comma (0,5046)', 'comma')
        row.addWidget(dec)
        row.addStretch(1)
        v.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Put in the table')
        v.addWidget(buttons)
        buttons.rejected.connect(dlg.reject)

        def ok():
            self._load_table_source(text.toPlainText(), dec.currentData(), dlg)
        buttons.accepted.connect(ok)
        dlg.exec()

    def _load_table_source(self, source, decimal, dialog=None, label='pasted from Excel'):
        current, problems = self.draft_rows()
        if problems:
            ui.warn(self, 'Correct the table first', '\n'.join(problems))
            return
        draft = copy.deepcopy(self.project)
        for r in current:
            a = draft.assignments[r.sequence]
            a.report_name, a.report, a.dilution, a.mass_g, a.volume_ml, a.moisture_pct = (
                r.report_name, r.report, r.dilution, r.mass_g, r.volume_ml, r.moisture_pct)
        rows, problems = preparation.parse_preparation_table(source, draft, decimal=decimal)
        if problems:
            ui.warn(self, 'Table not used', 'Nothing was changed. Please correct:\n' + '\n'.join(problems[:25]))
            return
        changed = sum(1 for a, b in zip(current, rows) if a != b)
        for a, b in zip(current, rows):
            if a.dilution != b.dilution:
                self._source(b.sequence, 'dilution', label)
            if (a.mass_g, a.volume_ml, a.moisture_pct) != (b.mass_g, b.volume_ml, b.moisture_pct):
                self._source(b.sequence, 'mass', label)
        self._apply_rows_to_table(rows)
        if dialog is not None:
            dialog.accept()
        ui.info(self, 'Values put in the table', f'{changed} sample{"" if changed == 1 else "s"} changed in the table. '
                f'Check them. They are saved when you click {self.finish_word}.')

    def import_table(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import a dissolution file or a table of values', '',
                                              'Tables (*.xlsx *.xls *.csv *.tsv *.txt)')
        if not path:
            return
        if Path(path).suffix.lower() in ('.xlsx', '.xls', '.csv'):
            info = dissolution_files.read_dissolution_file(path)
            if info['entries']:
                self.apply_dissolution_file(info)
                return
        decimal = 'dot'
        if Path(path).suffix.lower() in ('.csv', '.tsv', '.txt'):
            if not ui.ask(self, 'Decimal separator', 'Which decimal separator do the numbers in this file use?',
                          default_yes=True, yes='Dot (0.5046)', no='Comma (0,5046)'):
                decimal = 'comma'
        self._load_table_source(path, decimal, label=f'file "{Path(path).name}"')

    def apply_dissolution_file(self, info):
        """Put the values of a dissolution file in the table (the user chose it here, so it replaces earlier values)."""
        rows, problems = self.draft_rows()
        if problems:
            ui.warn(self, 'Correct the table first', '\n'.join(problems))
            return
        match = dissolution_files.match_dissolution(info, self.project)
        where_file = f'file "{info.get("file_name", "")}"'
        for r in rows:
            e = match['by_sequence'].get(r.sequence)
            if e is None:
                continue
            where = f'{where_file}, row {e["row"]}'
            r.mass_g = e['mass_g']
            if e.get('volume_ml') is not None:
                r.volume_ml = e['volume_ml']
            elif info.get('volume_ml') is not None:
                r.volume_ml = info['volume_ml']
                where += f' (volume: "{info["volume_text"]}")'
            if e.get('moisture_pct') is not None:
                r.moisture_pct = e['moisture_pct']
            self._source(r.sequence, 'mass', where)
            if e.get('dilution') is not None:
                in_name = self.name_dilutions.get(r.sequence)
                if in_name is not None and abs(in_name - e['dilution']) > 1e-9:
                    r.dilution = None
                    self.dilution_conflicts.add(r.sequence)
                    self._source(r.sequence, 'dilution', f'the file says {e["dilution"]:g} but the name says {in_name:g}; '
                                                         'enter the right one')
                else:
                    r.dilution = e['dilution']
                    self.fixed_dilutions[r.sequence] = e['dilution']
                    self._source(r.sequence, 'dilution', where)
        self.file_info, self.file_match, self.imported_file = info, match, True
        if match['by_sequence'] and self.sample_type() is None:
            self.type_note = 'Plasmatti chose Solid because the dissolution file gives the weighed masses. ' \
                             'Change it if this is wrong.'
            self.type_note_choice = 'Solid'
            self.solid.setChecked(True)
        elif match['by_sequence'] and self.sample_type() == 'Liquid':      # masses, but Liquid chosen: ask
            self.type_note = 'Liquid was chosen, but the dissolution file gives weighed masses. Choose which is right.'
            self.type_note_choice = None
            self.type_group.setExclusive(False)
            self.liquid.setChecked(False)
            self.type_group.setExclusive(True)
        self._apply_rows_to_table(rows)
        self.update_columns()

    def common_value(self):
        selected = sorted({i.row() for i in self.table.selectedIndexes()})
        if not selected:
            ui.info(self, 'Select rows', 'Select the sample rows first (Ctrl-click or Shift-click).')
            return
        fields = [('Dilution factor', 'dilution')]
        if self.solid.isChecked():
            fields += [('Final volume (mL)', 'volume_ml'), ('Mass (g)', 'mass_g')]
            if self.dry.isChecked():
                fields.append(('Moisture (%)', 'moisture_pct'))
        if not fields:
            return
        label, ok = QInputDialog.getItem(self, 'Set value for selected rows', 'Which value?', [f[0] for f in fields], 0, False)
        if not ok:
            return
        field_name = dict(fields)[label]
        text = ui.text(self, 'Set value for selected rows', f'{label} for the {len(selected)} selected sample(s):')
        if text is None:
            return
        try:
            value = parse_cell(text, label)
            if value is None or value <= 0 and field_name != 'moisture_pct':
                raise ValueError(f'{label} must be positive.')
            rows, problems = self.draft_rows()
            if problems:
                raise ValueError('\n'.join(problems))
            seqs = [self._seq(i) for i in selected]
            for seq in seqs:
                self._source(seq, 'dilution' if field_name == 'dilution' else 'mass', 'typed in the table')
            if field_name == 'dilution' and not self.dil_diff.isChecked():
                self._loading = True
                self.dil_diff.setChecked(True)
                self._loading = False
            self._apply_rows_to_table(preparation.with_common_value(rows, seqs, field_name, value))
        except ValueError as exc:
            ui.warn(self, 'Value not filled in', exc)

    # -- commit (atomic) --
    def commit(self, source='Analyst (Preparation)'):
        """Validate everything, then apply to the project. Returns True on success."""
        missing = self.missing()
        if missing:
            ui.warn(self, 'Preparation is not complete', 'Nothing was saved. Still needed:\n' + '\n'.join(missing))
            return False
        sample_type = self.sample_type()
        rows, problems = self.draft_rows()
        basis = 'dry' if (sample_type == 'Solid' and self.dry.isChecked()) else 'as_weighed'
        problems = problems or preparation.validate_rows(self.project, sample_type, rows, basis)
        if problems:
            ui.warn(self, 'Please check the preparation values', 'Nothing was saved. Please correct:\n' + '\n'.join(problems[:30]))
            return False
        named = self.name_dilutions
        decision = ''
        if self.file_info and self.file_match and self.file_match['by_sequence']:
            decision = f'values from the dissolution file "{self.file_info.get("file_name", "")}"'
        if named:
            kept = sum(1 for r in rows if r.sequence in named and r.dilution == named[r.sequence])
            decision = '; '.join(x for x in (decision, f'dilutions from the sample names accepted ({kept} of {len(named)})'
                                             if kept else 'dilutions from the sample names changed in the table') if x)
        answer = ('no dilution' if self.dil_none.isChecked() else
                  f'same dilution {self.same_factor.text().strip()}' if self.dil_same.isChecked() else 'dilution per sample')
        draft = copy.deepcopy(self.project)
        if getattr(self, 'imported_file', False) and self.file_info:
            draft.extra_fields[dissolution_files.DISSOLUTION_KEY] = self.file_info
        draft.settings.project = self.run_name.text().strip()
        draft.settings.requester = self.requester.text().strip()
        draft.settings.report_unit = self.chosen_unit()
        type_source = None
        if sample_type != self.project.settings.sample_type or not self.project.settings.sample_type_source:
            type_source = 'Analyst-confirmed'
        note = '; '.join(x for x in (answer, decision) if x)
        try:
            preparation.apply_preparation(draft, sample_type, rows, source=source + f'; {note}',
                              reporting_basis=basis, sample_type_source=type_source, reason=note)
        except ValueError as exc:
            ui.warn(self, 'Please check the preparation values', exc)
            return False
        self.committed_project = draft
        return True


class PreparationDialog(QDialog):
    """The sample preparation in a window of its own (opened from the Results page)."""
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Sample preparation')
        self.resize(1000, 640)
        v = QVBoxLayout(self)
        self.panel = PreparationPanel(finish_word='OK')
        self.panel.load(copy.deepcopy(project))
        v.addWidget(self.panel)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        v.addWidget(buttons)
        buttons.accepted.connect(self.ok)
        buttons.rejected.connect(self.reject)
        self.project = None

    def ok(self):
        if self.panel.commit('Analyst (Preparation dialog)'):
            self.project = self.panel.committed_project
            self.accept()


class WavelengthChoiceDialog(QDialog):
    """Every wavelength of every element with the numbers that decided the choice, best first; a star marks the one
    used. For the calibration standards these are their read-back values and the average error, for the check
    standards the score."""

    def __init__(self, project, analysis, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Choice of wavelengths')
        self.resize(980, 620)
        v = QVBoxLayout(self)
        cal = analysis.calibration_scores
        text = f'Rule: {core.channel_score_words(project, analysis)}.  \u2605 = the wavelength used for the results.'
        note = QLabel(text)
        note.setWordWrap(True)
        v.addWidget(note)
        levels = sorted({level for x in cal.values() for level, _ in x['standards']})
        unit = '%' if project.settings.channel_score != 'mg_l' else 'mg/L'
        heads = (['Element', 'Wavelength', 'Used'] + [f'{level:g} mg/L reads' for level in levels]
                 + (['Average error of the calibration standards (%)'] if cal else [])
                 + [f'Error of the check standards ({unit})', 'Preference', 'Limit (mg/L)'])
        rows = []
        order = [e for e in (project.method_element_order or []) if e in analysis.selected_channels]
        for element in order + sorted(set(analysis.selected_channels) - set(order)):
            used = analysis.selected_channels[element]
            on_cal = analysis.channel_basis.get(element) == 'calibration'
            channels = [c for c, cfg in project.channels.items() if cfg.enabled and core.split_channel(c)[0] == element]

            def rank(c):
                value = cal[c]['score'] if on_cal and c in cal else None if on_cal else analysis.channel_scores.get(c)
                return (value is None, value or 0.0, c)
            for c in sorted(channels, key=rank):
                back = dict(cal[c]['standards']) if c in cal else {}
                score, cfg = analysis.channel_scores.get(c), project.channels[c]
                rows.append((c == used, [element, c, '\u2605' if c == used else '']
                             + [f'{back[x]:.3f}' if x in back else '-' for x in levels]
                             + ([f'{cal[c]["score"]:.2f}' if c in cal else '-'] if cal else [])
                             + ['-' if score is None else f'{score:.3g}', str(cfg.preference_order or '-'),
                                numeric_text(cfg.dl_mg_l) or '-']))
        self.table = QTableWidget(len(rows), len(heads))
        self.table.setHorizontalHeaderLabels(heads)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        for i, (chosen, cells) in enumerate(rows):
            for j, value in enumerate(cells):
                item = readonly(value)
                if j >= 2:
                    item.setTextAlignment(Qt.AlignCenter if j == 2 else Qt.AlignRight | Qt.AlignVCenter)
                if chosen:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setBackground(QColor('#DCFCE7'))
                self.table.setItem(i, j, item)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter | Qt.TextWordWrap)
        self.table.resizeColumnsToContents()
        for j in range(3, len(heads)):
            self.table.setColumnWidth(j, min(130, self.table.columnWidth(j)))
        self.table.horizontalHeader().setMinimumHeight(56)
        v.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
