"""Shared Qt widgets and dialogs of the desktop application."""
from __future__ import annotations

from pathlib import Path
import copy
import html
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
from PySide6.QtGui import QPainter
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

from .. import calibration
from .. import core
from .. import vendor_exports
from .. import wording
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


class HintList(QListWidget):
    """A list that shows a gray hint while it is empty."""
    def __init__(self, hint, parent=None):
        super().__init__(parent)
        self.hint = hint

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(QColor('#94A3B8'))
            painter.drawText(self.viewport().rect().adjusted(5, 2, -5, -2), Qt.AlignTop | Qt.AlignLeft, self.hint)
            painter.end()


def banner(text='', tone='info'):
    """A colored message line; `tone` is info, ok, warn or bad."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    set_tone(label, tone)
    return label


def set_tone(label, tone):
    """Set the color of a message line: info, ok, warn or bad."""
    colors = {'info': ('#EEF4FB', '#1E3A5F'), 'ok': ('#ECF8F0', '#14532D'),
               'warn': ('#FFF4E5', '#7C2D12'), 'bad': ('#FDECEC', '#7F1D1D')}
    bg, fg = colors.get(tone, colors['info'])
    label.setStyleSheet(f'background:{bg}; color:{fg}; padding:8px 10px; border-radius:5px; font-weight:600;')


def question_text(text, table=None):
    """Rich text for a full question: bold headline, then every line of the explanation. `table` (rows of cells, the first
    one with the headings) stands in place of the lines that start with "Block"."""
    import html
    head, _, rest = str(text).strip().partition('\n')
    parts = [f'<p style="font-size:16px; font-weight:650; margin:0 0 6px 0;">{html.escape(head)}</p>']
    shown = False
    for line in [x for x in rest.split('\n') if x.strip()]:
        if table and line.startswith('Block '):
            if not shown:
                cells = ''.join('<tr>' + ''.join(f'<{"td" if n else "th"} align="left" style="padding:3px 14px 3px 0; font-size:14px;">'
                                                 f'{html.escape(x)}</{"td" if n else "th"}>' for x in row) + '</tr>'
                                for n, row in enumerate(table))
                parts.append(f'<table cellspacing="0">{cells}</table>')
                shown = True
            continue
        esc = html.escape(line.strip())
        if esc.startswith('If you answer'):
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
    'Plasmatti calculates your results in six steps. The steps are listed on the left. Click a finished step to go back to '
    'it.\n'
    '1. Import: Choose the files of one measurement session.\n'
    '2. Questions: Plasmatti finds the samples, blanks and standards. It asks you when it is not sure.\n'
    '3. Samples: Tell Plasmatti how the samples were prepared.\n'
    '4. Calculation rules: Check how the results are calculated. The defaults are already selected.\n'
    '5. Results: Check the results and see how each one was calculated.\n'
    '6. Export: Save the results in Excel and Word files.')

HELP_WORDS = (
    '## Words used\n'
    '| Measurement session | All measurements that belong together, usually from one day and one autosampler tray.\n'
    '| Replicate | One of the repeated measurements of the same solution, usually 3 to 5.\n'
    '| Sample blank | A solution prepared like the samples, but without a sample. Its value is subtracted from the samples.\n'
    '| Standard | A solution with a known concentration. Plasmatti uses it to correct the results.\n'
    '| Standard blank | The blank that belongs to the standards. Its value is subtracted from the standards.\n'
    '| SD and RSD | They show how much the replicates differ from each other. RSD is the SD in % of the mean.\n'
    '| Limit (LOQ or LOD) | The lowest concentration that can be measured (LOQ) or detected (LOD) reliably. A lower result '
    'is shown as, for example, <0.013.\n'
    '| Wavelength | Each element gives light at several wavelengths. Plasmatti chooses one of them for each element.\n'
    '| Axial and radial | The two directions from which the instrument looks at the plasma.\n'
    '| Dilution factor | How many times the sample was diluted. If 1 mL is made up to 10 mL, the factor is 10.')


def _help_html(text):
    """'## Heading' lines become headings, '| word | meaning' lines a table, and other lines paragraphs."""
    import html as _html
    out, rows = [], []

    def table():
        if rows:
            out.append('<table cellspacing="0">' + ''.join(
                f'<tr><td style="padding:3px 18px 3px 0;"><b>{first}</b></td>'
                + ''.join(f'<td style="padding:3px 14px 3px 0;">{x}</td>' for x in rest) + '</tr>' for first, *rest in rows)
                + '</table>')
            rows.clear()
    for raw in str(text).split('\n'):
        block = raw.strip()
        if not block:
            continue
        if block.startswith('| '):
            rows.append([_html.escape(x) for x in block[2:].split(' | ')])
            continue
        table()
        if block.startswith('## '):
            out.append(f'<h3 style="color:#20334B; margin:14px 0 4px 0;">{_html.escape(block[3:])}</h3>')
        elif raw.startswith('    '):          # a formula: own line, indented, upright serif
            out.append(f'<p style="margin:4px 0 4px 28px; font-family:Cambria, \'Times New Roman\', serif; '
                       f'font-size:15px; white-space:pre;">{_html.escape(block)}</p>')
        else:
            out.append(f'<p style="margin:3px 0;">{_html.escape(block)}</p>')
    table()
    return ''.join(out)


def show_help(parent, title, text, extras=False):
    """The instructions of a page (with extras=True, for Step 1, followed by how Plasmatti works and the words used)."""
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


def help_row(layout, parent, summary_text, help_title, help_text, extras=False):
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
    button.setToolTip('Show the instructions')
    button.clicked.connect(lambda: show_help(parent, help_title, help_text, extras))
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
        canceled. Only names that differ from the instrument's are kept as edits."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Sample names')
    dialog.resize(900, 640)
    v = QVBoxLayout(dialog)
    intro = QLabel('Check the sample names. To change a name, edit it in the last column. The database itself is not changed. '
                   'Plasmatti recognizes the blanks and standards by their names.')
    intro.setWordWrap(True)
    v.addWidget(intro)
    table = QTableWidget(len(rows), 4)
    table.setHorizontalHeaderLabels(['Measurement', 'Tray position', 'Name in the database', 'Name in Plasmatti'])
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
            color = QColor('#FFF1E0') if seq in changed else QColor('#F0FBF3')
            for c in (2, 3):
                item = table.item(i, c)
                if item is not None:
                    item.setBackground(color)
        table.blockSignals(False)
        n = len(changed)
        status.setText(f'{n} name{"" if n == 1 else "s"} changed.' if n else 'No names changed.')

    def load_file():
        path, _ = QFileDialog.getOpenFileName(dialog, 'Load names from an autosampler file', '',
                                              'Autosampler file (*.xls *.xlsx *.csv)')
        if not path:
            return
        try:
            mapping, _ = importers.parse_autosampler(path)
        except Exception as exc:
            ui.warn(dialog, 'The names were not loaded', exc)
            return
        used = 0
        for i, (seq, pos, _) in enumerate(rows):
            if pos in mapping:
                table.item(i, 3).setText(mapping[pos])
                used += 1
        state['file'] = path
        mark()
        missing = sum(1 for _, pos, _ in rows if pos not in mapping)
        text = f'{used} name{" was" if used == 1 else "s were"} loaded from {Path(path).name}.'
        if missing:
            text += (f' {missing} measurement{" is" if missing == 1 else "s are"} not in the file and keep{"s its name" if missing == 1 else " their names"}.')
        ui.info(dialog, 'Names loaded', text)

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
            ui.warn(dialog, 'The names were not saved', exc)
            return
        ui.info(dialog, 'Names saved', f'The names were saved in {Path(path).name}.' + (
            f' {left} measurement{" has" if left == 1 else "s have"} no tray position and {"is" if left == 1 else "are"} not in the file.' if left else ''))

    def undo():
        for i, (_, _, name) in enumerate(rows):
            table.item(i, 3).setText(name)
        mark()

    row = QHBoxLayout()
    load_btn = QPushButton('Load names from an autosampler file')
    save_btn = QPushButton('Save as autosampler file (Excel)')
    undo_btn = QPushButton('Undo all changes')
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
    dialog.setWindowTitle('Choose the unit')
    dialog.resize(640, 480)
    v = QVBoxLayout(dialog)
    intro = QLabel(f'The file {Path(path).name} does not give the unit of the concentrations. Choose the unit that you used in the '
                   'instrument software. A wrong unit gives wrong results. If you are not sure, click Cancel and check it in the '
                   'instrument software.')
    intro.setWordWrap(True)
    v.addWidget(intro)
    if examples:
        v.addWidget(QLabel('Some values from your file'))
        table = QTableWidget(len(examples), 3)
        table.setHorizontalHeaderLabels(['Name', 'Wavelength', 'Concentration'])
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
    """The user tells once what each column of an unknown file means. Returns the profile (also saved for the next file
    with the same columns) or None."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('What do the columns mean?')
    dialog.resize(1000, 760)
    v = QVBoxLayout(dialog)
    intro = QLabel(f'Plasmatti does not know the layout of {Path(path).name}. Tell it what each column means. You do this only once, '
                   'because Plasmatti remembers it for the next file with the same columns.')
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
    table.setMinimumHeight(200)
    v.addWidget(table, 1)
    frame, fv = card('How is your table arranged?')
    long_btn, wide_btn = QRadioButton('Each wavelength has its own row'), QRadioButton('Each wavelength has its own column')
    long_btn.setChecked(True)
    line = QHBoxLayout()
    line.addWidget(long_btn)
    line.addSpacing(24)
    line.addWidget(wide_btn)
    line.addStretch(1)
    fv.addLayout(line)
    v.addWidget(frame)

    def row_spin(minimum, value, none=''):
        spin = QSpinBox()
        spin.setRange(minimum, max(1, len(rows)))
        spin.setValue(value)
        if none:
            spin.setSpecialValueText(none)
        return spin
    header_row, first_row = row_spin(1, 1), row_spin(1, 2)
    quantity_row, unit_row = row_spin(0, 0, '(not in my file)'), row_spin(0, 0, '(not in my file)')
    fields = [('label', 'Sample name', False), ('line', 'Wavelength', False), ('mean', 'Concentration', False),
              ('sd', 'Standard deviation', True), ('rsd', 'RSD (%)', True), ('replicate', 'Replicate number', True),
              ('nominal', 'Known concentration of the standards', True), ('sequence', 'Measurement order', True),
              ('position', 'Tray position', True), ('unit', 'Unit', True)]
    boxes = {key: QComboBox() for key, _, _ in fields}
    quantity_names = {k: QComboBox() for k in ('mean', 'sd', 'nominal')}

    def fill_columns(*_):
        """The lists show the letter and the name of each column: "A, Probe"."""
        r = header_row.value() - 1
        for key, _, optional in fields:
            box, keep = boxes[key], boxes[key].currentData()
            box.blockSignals(True)
            box.clear()
            box.addItem('(not in my file)' if optional else 'Choose the column', None)
            for c in range(width):
                name = vendor_exports._cell_text(rows[r][c]) if r < len(rows) and c < len(rows[r]) else ''
                box.addItem(f'{letter(c)}, {name}' if name else letter(c), c)
            box.setCurrentIndex(max(0, box.findData(keep)))
            box.blockSignals(False)

    def fill_quantities(*_):
        r = quantity_row.value() - 1
        texts = sorted({vendor_exports._cell_text(c) for c in rows[r] if vendor_exports._cell_text(c)}) if r >= 0 else []
        for key, box in quantity_names.items():
            keep = box.currentData()
            box.blockSignals(True)
            box.clear()
            box.addItem('(not in my file)' if key != 'mean' else '(all columns with a wavelength)', None)
            for t in texts:
                box.addItem(t, t)
            box.setCurrentIndex(max(0, box.findData(keep)))
            box.blockSignals(False)
    sides = QHBoxLayout()
    needed, nv = card('Necessary')
    extra, ev = card('Optional')
    left, right = QFormLayout(), QFormLayout()
    nv.addLayout(left)
    nv.addStretch(1)
    join = QCheckBox('Rows named "Sample - 1" and "Sample - 2" are replicates')
    join.setChecked(vendor_exports.names_are_numbered(rows))
    left.addRow('Row with the column names', header_row)
    left.addRow('First row with measurements', first_row)
    for key, text, optional in fields:
        (right if optional else left).addRow(text, boxes[key])
    right.addRow('Row with the names of the values', quantity_row)
    right.addRow('Name of the concentrations', quantity_names['mean'])
    right.addRow('Name of the standard deviations', quantity_names['sd'])
    right.addRow('Name of the known concentrations', quantity_names['nominal'])
    right.addRow('Row with the units', unit_row)
    right.addRow(join)
    area = scrolling(QWidget())
    area.widget().setLayout(right)
    ev.addWidget(area)
    sides.addWidget(needed, 1)
    sides.addWidget(extra, 1)
    v.addLayout(sides, 1)
    result = QLabel('')
    result.setWordWrap(True)
    v.addWidget(result)

    def arrange(*_):
        wide = wide_btn.isChecked()
        left.labelForField(header_row).setText('Row with the wavelengths' if wide else 'Row with the column names')
        for form, widget, on in ([(left, boxes[k], not wide) for k in ('line', 'mean')]
                                 + [(right, boxes[k], not wide) for k in ('sd', 'rsd', 'replicate', 'nominal', 'unit')]
                                 + [(right, x, wide) for x in (quantity_row, *quantity_names.values(), unit_row)]):
            widget.setVisible(on)
            form.labelForField(widget).setVisible(on)

    def guess():
        """Starts from what Plasmatti can tell: the row whose cells look like column names or wavelengths."""
        for r, row in enumerate(rows[:12]):
            keys = [vendor_exports._vendor_header_key(c) for c in row]
            if sum(vendor_exports.vendor_channel(c) is not None for c in row) >= 2:
                wide_btn.setChecked(True)
                header_row.setValue(r + 1)
                first_row.setValue(min(len(rows), r + 2))
                fill_columns()
                return
            hits = {f: c for f, aliases in vendor_exports.LONG_ALIASES.items() for c, k in enumerate(keys) if k in aliases}
            if len(hits) >= 2:
                header_row.setValue(r + 1)
                first_row.setValue(min(len(rows), r + 2))
                fill_columns()
                for f, c in hits.items():
                    if f in boxes:
                        boxes[f].setCurrentIndex(boxes[f].findData(c))
                return
        fill_columns()
    guess()
    fill_quantities()
    arrange()
    header_row.valueChanged.connect(fill_columns)
    quantity_row.valueChanged.connect(fill_quantities)
    wide_btn.toggled.connect(arrange)

    def profile():
        p = {'name': f'Export like {Path(path).name}', 'version': vendor_exports.VENDOR_PROFILE_VERSION,
             'layout': 'wide' if wide_btn.isChecked() else 'long', 'first_data_row': first_row.value() - 1,
             'default_unit': state.get('unit', ''), 'decimal': state.get('decimal'), 'join_name_replicates': join.isChecked()}
        if p['layout'] == 'long':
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

    def changed(*_):
        state.pop('profile', None)
        use.setEnabled(False)

    def check():
        p = profile()
        missing = ([text for key, text, optional in fields if not optional and key not in p['columns']] if p['layout'] == 'long'
                   else ['Sample name'] if p.get('label_col') is None else [])
        if missing:
            result.setText('Choose the column for ' + wording.names(missing) + '.')
            return
        try:
            got, standards = vendor_exports.parse_vendor_table(path, p)
        except vendor_exports.VendorUnitMissing as exc:
            unit = ask_export_unit(dialog, path, exc.examples)
            if unit is None:
                result.setText('The file does not give the unit of the concentrations. Click "Check the whole file" again to choose it.')
                return
            state['unit'] = unit
            check()
            return
        except vendor_exports.VendorDecimalUnclear as exc:
            state['decimal'] = ask_export_decimal(dialog, path, exc.example)
            if state['decimal'] is None:
                result.setText('The decimal mark is not clear. Click "Check the whole file" again to choose it.')
                return
            check()
            return
        except Exception as exc:
            result.setText(f'Plasmatti cannot read the file with these columns. {exc}')
            changed()
            return
        solutions = len({r.sequence for r in got.readings})
        lines = sorted({r.channel for r in got.readings})
        text = (f'Plasmatti found {solutions} solutions and {len(lines)} wavelength{"" if len(lines) == 1 else "s"} '
                f'({", ".join(lines[:6])}' + (' and more' if len(lines) > 6 else '') + ').')
        if standards:
            text += f' The file gives the concentrations of {len(standards)} standards.'
        if got.warnings:
            text += ' ' + ' '.join(got.warnings[:2])
        result.setText(text)
        state['profile'] = p
        use.setEnabled(True)
    buttons = QHBoxLayout()
    check_btn = QPushButton('Check the whole file')
    use = QPushButton('Use and remember')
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
    join.toggled.connect(changed)
    wide_btn.toggled.connect(changed)
    for widget in [header_row, first_row, quantity_row, unit_row, *boxes.values(), *quantity_names.values()]:
        signal = getattr(widget, 'currentIndexChanged', None) or widget.valueChanged
        signal.connect(changed)
    if dialog.exec() != QDialog.Accepted or 'profile' not in state:
        return None
    try:
        # the unit and the decimal mark that the user gave belong to this file only: they are asked again for the next one
        vendor_exports.save_vendor_profile({**state['profile'], 'default_unit': '', 'decimal': None})
    except OSError as exc:
        ui.warn(parent, 'The columns were not remembered', f'Plasmatti uses them now, but it could not save them for the next file. {exc}')
    return state['profile']


def pick_instrument_day(parent, days):
    """The measurement session to open from an instrument file that holds several (newest first). Returns one entry of
    instrument_sessions() or None."""
    dialog = QDialog(parent)
    dialog.setWindowTitle('Choose a measurement session')
    dialog.resize(860, 560)
    v = QVBoxLayout(dialog)
    v.addWidget(QLabel('This file contains several sessions. Select the one you want to process. The newest is at the top.'))
    search = QLineEdit()
    search.setPlaceholderText('Search by date, name or method')
    v.addWidget(search)
    table = QTableWidget(len(days), 4)
    table.setHorizontalHeaderLabels(['Date', 'Name', 'Method', 'Measurements'])
    table_setup(table, stretch_cols=(1, 2), minimum_height=300)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    for i, d in enumerate(days):
        when = d.get('date')
        cells = (f'{when.day} {when.strftime("%b %Y")}' if when else '', d.get('name', ''), ', '.join(d.get('methods') or []), str(d['samples']))
        for c, text in enumerate(cells):
            table.setItem(i, c, readonly(text))
    v.addWidget(table, 1)
    shown = QLabel('')
    shown.setWordWrap(True)
    v.addWidget(shown)
    buttons = _save_buttons('Open this session')
    ok = buttons.buttons()[0] if buttons.buttonRole(buttons.buttons()[0]) == QDialogButtonBox.AcceptRole else buttons.buttons()[1]

    def chosen():
        """The selected row, only when it is shown (a row that the search hides cannot be opened)."""
        rows = [i.row() for i in table.selectionModel().selectedRows()]
        return rows[0] if rows and not table.isRowHidden(rows[0]) else None

    def show_first(*_):
        i = chosen()
        ok.setEnabled(i is not None)
        names = [x for x in days[i]['first_samples'] if x] if i is not None else []
        shown.setText('First measurements in this session: ' + ', '.join(names) if names else '')

    def search_list(text):
        first = None
        for i in range(table.rowCount()):
            words = ' '.join(table.item(i, c).text() for c in range(4)).casefold()
            hidden = not all(w in words for w in text.casefold().split())
            table.setRowHidden(i, hidden)
            if first is None and not hidden:
                first = i
        if chosen() is None:                          # the first session that the search shows
            table.clearSelection()
            if first is not None:
                table.selectRow(first)
        show_first()
    search.textChanged.connect(search_list)
    table.itemSelectionChanged.connect(show_first)
    v.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    table.itemDoubleClicked.connect(lambda *_: dialog.accept() if chosen() is not None else None)
    if days:
        table.selectRow(0)
    show_first()
    if dialog.exec() != QDialog.Accepted or chosen() is None:
        return None
    return days[chosen()]


# --------------------------------------------------------------------------
# Method (draft dialog)
# --------------------------------------------------------------------------

METHOD_HELP = (
    '## What to do here\n'
    'Usually you do not need to change anything. If you know the limits of your wavelengths, enter them here. You can also '
    'add a table with all your limits.\n'
    '## The columns\n'
    'Priority: 1 is your preferred wavelength of an element, and 2 is the second choice.\n'
    'Limit: a result below it is shown as, for example, <0.013.\n'
    'Limit type: LOQ is the limit of quantification, and LOD is the limit of detection.\n'
    'Always use this: Plasmatti uses this wavelength for the element and does not choose another one.\n'
    'Can be used: remove the check mark if Plasmatti must not use this wavelength.')


class MethodDialog(QDialog):
    """The wavelengths of the session with their priorities and limits (and, when the user has saved methods, the choice
    of the method). ``self.project`` is a draft; the caller adopts it only if the dialog is accepted."""

    def __init__(self, project, parent=None, question=''):
        super().__init__(parent)
        self.setWindowTitle('Wavelengths and limits')
        self.resize(900, 520)
        self.project = copy.deepcopy(project)
        self.library = methods.load_library()
        self.question = question
        v = QVBoxLayout(self)
        # a method is asked only when the user has saved methods (the built-in limit table is not a method)
        self.has_methods = any(m.get('id') != self.library.get('master_id') for m in self.library.get('methods', []))
        if self.has_methods:
            head = QLabel('Which method was used?')
            font = head.font()
            font.setBold(True)
            font.setPointSize(font.pointSize() + 2)
            head.setFont(font)
            v.addWidget(head)
        help_row(v, self, 'Choose which wavelengths Plasmatti can use. If you know their limits, enter them here.',
                 'Instructions for wavelengths and limits', METHOD_HELP)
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
        self.import_btn = QPushButton('Add my limit table')
        self.import_btn.setToolTip('A table with your wavelengths and limits (XLSX, XLS or CSV)')
        self.method_label = QLabel('Saved methods')
        row.addWidget(self.method_label)
        row.addWidget(self.search)
        row.addWidget(self.methods, 1)
        row.addWidget(self.apply_btn)
        row.addWidget(self.import_btn)
        if not self.has_methods:
            row.addStretch(1)
        for x in (self.method_label, self.search, self.methods, self.apply_btn, self.status):
            x.setVisible(self.has_methods)
        v.addLayout(row)
        self.confirm = QCheckBox('Continue with this method, although some wavelengths are not in it')
        v.addWidget(self.confirm)
        self.wave_box = QWidget()
        wv = QVBoxLayout(self.wave_box)
        wv.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.wave_label = QLabel('')
        self.wave_label.setStyleSheet('font-weight: 600;')
        self.wave_note = QLabel('')
        self.wave_note.setWordWrap(True)
        self.show_all_btn = QPushButton('Show all wavelengths')
        top.addWidget(self.wave_label, 1)
        top.addWidget(self.show_all_btn)
        wv.addLayout(top)
        wv.addWidget(self.wave_note)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(['Element', 'Wavelength', 'Priority', 'Limit (mg/L)',
                                              'Limit (mg/kg)', 'Limit type', 'Always use this', 'Can be used'])
        self.table.horizontalHeaderItem(2).setToolTip('1 is your preferred wavelength, and 2 is the second choice')
        self.table.horizontalHeaderItem(5).setToolTip('LOQ is the limit of quantification, and LOD is the limit of detection')
        self.table.horizontalHeaderItem(6).setToolTip('Plasmatti uses this wavelength and does not choose another one')
        self.table.horizontalHeaderItem(7).setToolTip('Remove the check mark if Plasmatti must not use this wavelength')
        self.table.setColumnHidden(4, True)      # mg/kg limits are calculated for each sample, not taken from the table
        table_setup(self.table, stretch_cols=(1,), minimum_height=110)
        wv.addWidget(self.table, 1)
        self.show_all = False
        self.problem_count = 0
        v.addWidget(self.wave_box, 1)
        v.addStretch(1)
        buttons = _save_buttons('Save')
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
            kind.addItems(['LOQ', 'LOD'])
            # DL is the word of older projects; without a limit the usual kind is offered
            kind.setCurrentText('LOQ' if self._needs_attention(cfg) else 'LOD' if cfg.limit_kind == 'DL' else cfg.limit_kind)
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
                    cell.setToolTip('This wavelength has no limit')
        self.problem_count = problems
        self.apply_row_filter()

    @staticmethod
    def _needs_attention(cfg):
        return cfg.dl_mg_l is None and cfg.dl_mg_kg is None

    def apply_row_filter(self):
        """Show only the rows that need attention, unless the user asks for all."""
        total = self.table.rowCount()
        for i in range(total):
            cfg = self.project.channels[self.table.item(i, 1).text()]
            self.table.setRowHidden(i, not self.show_all and not self._needs_attention(cfg))
        n = self.problem_count
        if n == 0:
            self.wave_label.setText(f'All {total} wavelengths have a limit.')
        else:
            self.wave_label.setText(f'{n} wavelength{"" if n == 1 else "s"} {"has" if n == 1 else "have"} no limit. '
                                    f'{"Its" if n == 1 else "Their"} results are marked "No limit".')
        self.show_all_btn.setText('Show only wavelengths without a limit' if self.show_all else f'Show all {total} wavelengths')
        self.show_all_btn.setVisible(total > 0 and n < total)        # nothing more to show when all are listed
        self.table.setVisible(bool(self.show_all or n))
        self.wave_note.hide()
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
                    raise ValueError(f'{ch}: the priority must be 1, 2 or another whole number.')
                lims = [parse_cell(self.table.item(i, c).text(), ch + ' reporting limit') for c in (3, 4)]
                if any(x is not None and x <= 0 for x in lims):
                    raise ValueError(f'{ch}: the limit must be larger than zero.')
                updates[ch] = (int(pref) if pref is not None else None, lims[0], lims[1],
                               self.table.cellWidget(i, 5).currentText(), self.table.cellWidget(i, 6).isChecked(),
                               self.table.cellWidget(i, 7).isChecked())
            except ValueError as exc:
                problems.append(str(exc))
        if problems:
            raise ValueError('\n'.join(problems[:20]))
        if not any(u[5] for u in updates.values()):
            raise ValueError('At least one wavelength must have a check mark under "Can be used".')
        manual_per_element = {}
        for ch, u in updates.items():
            if u[4] and u[5]:
                manual_per_element.setdefault(core.split_channel(ch)[0], []).append(ch)
        dup = [el for el, chs in manual_per_element.items() if len(chs) > 1]
        if dup:
            raise ValueError('Choose only one wavelength of each element under "Always use this": ' + ', '.join(dup))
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
            ui.warn(self, 'The method was not used', exc)

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Add my limit table', '', 'Tables (*.xlsx *.xls *.csv)')
        if not path:
            return
        try:
            draft = copy.deepcopy(self.project)
            summary = methods.import_method_file(draft, path)
            self.project = draft
            self.refresh()
            total = summary['matched'] + len(summary['unmatched'])
            ui.info(self, 'The table was added', f'The table has limits for {summary["matched"]} of the {total} wavelengths in this session.')
        except Exception as exc:
            ui.warn(self, 'The table was not added', exc)

    def accept_if_valid(self):
        try:
            self.read_table()
            if self.has_methods and not self.project.settings.method:
                raise ValueError('Choose one of your saved methods, or add your limit table.')
            if (self.project.method_recognition or {}).get('status') == 'REVIEW_APPLIED':
                if not self.confirm.isChecked():
                    raise ValueError('Some wavelengths are not in this method. Confirm this with the check mark, or choose another method.')
                identification.acknowledge_method(self.project, 'Reviewed in the Method dialog.')
            self.accept()
        except Exception as exc:
            ui.warn(self, 'Please check the table', exc)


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

NO_LIMITS_TEXT = ('<b>You have not added any limits.</b> Plasmatti calculates all results, but it cannot show which ones are below the '
                  'limit.')

RULES_HELP = (
    '## What to do here\n'
    '1. Add your limit table if you have one.\n'
    '2. Check the three questions. The defaults are already selected. Change them only if you have a reason.\n'
    '3. Click Next.\n'
    'Click "Explain these choices" to read more about the choices, with an example and the formulas.\n'
    '## The limits\n'
    'The limit (LOQ) is the lowest concentration that you can measure well. It is different for each instrument and wavelength, so '
    'Plasmatti does not know it. Your table needs one row for each wavelength, with the limit in mg/L of the measured solution. '
    '"Save an empty table" makes a table with the wavelengths of this session. Fill in your limits and add the table with "Add my '
    'limit table".\n'
    'Plasmatti calculates the limit of each result in the same way as the result.\n'
    '| liquid sample | limit = LOQ × dilution factor\n'
    '| solid sample | limit (mg/kg) = LOQ (mg/L) × final volume (mL) / mass (g) × dilution factor\n'
    'For example, the LOQ is 0.07 mg/L and the dilution factor is 10. The limit is 0.7 mg/L, and a lower result is written as <0.7.\n'
    'Without limits, Plasmatti still calculates all results.\n'
    '## The other buttons\n'
    '| Change table | Use another limit table.\n'
    '| Remove | Calculate without limits.\n'
    '| Back to the defaults | Select the default answer of each question again.')


_G = {n: f'{core.grubbs_critical(n):.3f}' for n in (4, 5, 6, 7, 8, 9, 10)}
_Q = {n: f'{core.DIXON_Q95[n]:.3f}' for n in (4, 5, 6, 7, 8, 9, 10)}
RULE_DETAILS = {
    'correction_model': ('How do you want to correct the results?', (
        'An instrument does not measure perfectly, and it changes a little during a session. Therefore, blanks and standards are '
        'measured with the samples. A standard is a solution with a known concentration. Plasmatti uses them to correct the '
        'samples.\n'
        '## An example\n'
        'The low standard contains 1 mg/L, and the instrument measures 1.10 mg/L. The high standard contains 20 mg/L, and the '
        'instrument measures 21.0 mg/L. For a sample, the instrument measures 10.0 mg/L. The blank is zero.\n'
        '## With the blank and both standards (default)\n'
        'Plasmatti draws a line through the blank, the low standard and the high standard. It uses this line to correct the sample. '
        'The result of the example is 9.50 mg/L. The results have no jump between low and high concentrations. If there are more '
        'than two concentrations, Plasmatti uses the lowest and the highest one, and only checks the others.\n'
        '## With the blank and one standard\n'
        'Plasmatti uses only one standard for each result. If the instrument measured at most half of the high standard, it uses the '
        'low standard. Otherwise, it uses the high standard. In the example, the low standard reads 10 % too high, so the result is '
        '10.0 / 1.10 = 9.09 mg/L. Results just below and just above this border are corrected with different standards, so they can '
        'differ if the two standards do not agree.\n'
        '## No correction\n'
        'The result is the value of the instrument, 10.0 mg/L. The blank is not subtracted. Plasmatti still checks the blanks and the '
        'standards, and it marks a result if a standard is more than 10 % wrong or if the sample blank is not close to zero.\n'
        '## If the calibration of the instrument is wrong\n'
        'Without a correction, a wrong calibration of the instrument can give wrong results. Plasmatti shows this below "No correction" '
        'when a standard differs by more than 10 % from its known concentration. You can then correct the results with the standards, or you can '
        'correct the calibration. For this, Plasmatti proposes which calibration standards to leave out, and you decide. This is possible '
        'only if the file contains the calibration of the instrument, for example a WinLab32 database.\n'
        '## Changes during the session\n'
        'If the blanks and standards were measured before and after the samples, Plasmatti also corrects the changes between them. A '
        'sample close to the first standards is corrected mostly with the first standards. If they were measured only on one side of '
        'the samples, Plasmatti uses these values for all samples and cannot correct the changes. Plasmatti calculates with the number of the '
        'measurement and not with the clock time, so a long pause during the session is not corrected exactly.\n'
        'If there is only one standard concentration, the line goes through the blank and this standard.\n'
        '## Formulas\n'
        'i is the place of the sample in the session, a and b are the places of the blanks or standards before and after it, x̄ is the '
        'mean of the replicates, L1 and L2 are the known concentrations of the low and the high standard.\n'
        '| Sample blank at the sample | B(i) = B(a) + (i − a) / (b − a) × (B(b) − B(a))\n'
        '| Sample without the blank | y = x̄ − B(i)\n'
        '| Standard at the sample | S(i) = S(a) + (i − a) / (b − a) × (S(b) − S(a))\n'
        'S is the reading of a standard after its own blank is subtracted. S1 belongs to L1, and S2 belongs to L2.\n'
        '| Both standards, y ≤ S1(i) | C = y × L1 / S1(i)\n'
        '| Both standards, y > S1(i) | C = L1 + (y − S1(i)) / m,   m = (S2(i) − S1(i)) / (L2 − L1)\n'
        '| One standard | C = y × L / S(i),   with L1 if x̄ ≤ L2 / 2, otherwise with L2\n'
        '| No correction | C = x̄\n'
        'The standard deviation (SD) is corrected with the same line or standard. If the replicates of one sample lie on both sides of '
        'S1(i), each replicate is corrected first, and then the mean and the SD are calculated.')),
    'replicates': ('What should Plasmatti do with outlying replicates?', (
        'The instrument measures each solution several times. These measurements are called replicates. Sometimes one of them is '
        'wrong, for example because of a bubble. A test can find such a replicate, and Plasmatti removes it.\n'
        '## An example\n'
        'The replicates are 5.0, 5.1, 4.9, 5.0 and 5.8 mg/L. The mean is 5.16 mg/L. The last replicate is far from the others.\n'
        "## Grubbs' test (default)\n"
        'The test compares the distance from the mean with the standard deviation. For 5.8, the value is G = 1.75. The limit for 5 '
        f'replicates is {_G[5]}, so 5.8 is removed. The mean of the others is 5.00 mg/L.\n'
        "## Dixon's Q test\n"
        'The test compares the distance to the nearest replicate with the distance between the smallest and the largest replicate. For '
        f'5.8, the value is Q = 0.78. The limit for 5 replicates is {_Q[5]}, so 5.8 is removed.\n'
        '## Keep all replicates\n'
        'No replicate is removed. The mean of the example stays 5.16 mg/L.\n'
        '## Rules for both tests\n'
        "At most one replicate is removed from a result. Grubbs' test is used with 4 to 30 replicates, and Dixon's Q test with 4 to "
        '10. If you added limits, only '
        'results at or above the limit are tested, because a smaller result is written as "<" and its limit.\n'
        'You can also choose the replicates of a result yourself in Step 5.\n'
        '## Formulas\n'
        'x̄ is the mean, s is the standard deviation (SD), and n is the number of replicates.\n'
        '| Mean | x̄ = Σ x / n\n'
        '| Standard deviation | s = √( Σ (x − x̄)² / (n − 1) )\n'
        "| Grubbs' test | G = |x − x̄| / s,   for the replicate with the largest distance from the mean\n"
        "| Dixon's Q test | Q = distance to the nearest replicate / (largest − smallest)\n"
        'The replicate is removed if G or Q is larger than the value in the table (95 % confidence, two-sided).\n'
        '| n | ' + ' | '.join(map(str, _G)) + '\n'
        '| G | ' + ' | '.join(_G.values()) + '\n'
        '| Q | ' + ' | '.join(_Q.values()) + '\n'
        'If no replicate is removed, Plasmatti uses the mean and the SD of the instrument if the file contains them.\n'
        "References: Grubbs' test, Grubbs, Technometrics 11 (1969) 1; Dixon's Q test, Rorabacher, Analytical Chemistry 63 (1991) 139.")),
    'channel_score': ('How should Plasmatti choose the wavelength of each element?', (
        'The instrument measures an element at one or more wavelengths. Plasmatti calculates how wrong the standards are at each '
        'wavelength, and it uses the wavelength with the smallest average error for the results.\n'
        '## An example\n'
        'The standards contain 1, 5 and 20 mg/L. Wavelength A reads 1.02, 5.05 and 20.1 mg/L. The errors are 2, 1 and 0.5 %, and the '
        'average is 1.2 %. Wavelength B reads 1.06, 5.10 and 20.2 mg/L, and its average error is 3.0 %. Plasmatti uses wavelength A.\n'
        '## With the calibration standards of the instrument (default)\n'
        'These are the standards that the instrument used for its own calibration. Only some files contain them, for example the '
        'database of WinLab32. For other files, Plasmatti uses the standards measured with the samples and tells you.\n'
        '## With the standards measured with your samples, error in %\n'
        'These are the standards before and after the samples. The low and the high standard have the same weight.\n'
        '## With the standards measured with your samples, error in mg/L\n'
        'The same standards are used, but the error is not divided by the concentration. Therefore, the high standard has more weight '
        'than the low standard.\n'
        '## Preferred wavelength\n'
        'Your limit table can give each wavelength a priority. 1 is the preferred wavelength, and 2 is the second choice. When the '
        'standards measured with the samples are used, Plasmatti keeps the preferred wavelength, unless its error is higher than '
        'the error of the second choice by more than the percentage on the page. The default is 10 %.\n'
        '## Which wavelengths can be used?\n'
        'A wavelength is used only if the instrument measured its standards. A wavelength without a value for more than half of the samples is '
        'not used if another one has values.\n'
        'You can also choose a wavelength yourself. Click "2. Questions" on the left and then "Wavelengths and limits".\n'
        '## Formulas\n'
        'L is the known concentration of a standard, S is its reading, and N is the number of readings.\n'
        '| Error in % | (1 / N) × Σ |S − L| / L × 100\n'
        '| Error in mg/L | (1 / N) × Σ |S − L|\n'
        '| The second choice is used if | error(preferred) > (1 + p / 100) × error(second choice), p = percentage on the page\n'
        'For the standards measured with the samples, the reading of the standard blank is subtracted from S.')),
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
        self.status = banner('', 'info')               # only for a project that was saved with older rules
        outer.addWidget(self.status)
        self.limits_box = QFrame()
        self.limits_box.setObjectName('limitsBox')
        lv = QHBoxLayout(self.limits_box)
        self.limits_text = QLabel('')
        self.limits_text.setWordWrap(True)
        lv.addWidget(self.limits_text, 1)
        self.limits_btn = QPushButton('Add my limit table')
        self.limits_btn.setToolTip('An Excel or CSV table with the limit of each wavelength')
        self.empty_btn = QPushButton('Save an empty table')
        self.empty_btn.setToolTip('A table with the wavelengths of this session, in which you fill in your limits')
        self.remove_btn = QPushButton('Remove')
        self.remove_btn.setToolTip('Calculate without limits')
        for b in (self.limits_btn, self.empty_btn, self.remove_btn):
            lv.addWidget(b)
        self.limits_btn.clicked.connect(self.add_limits)
        self.empty_btn.clicked.connect(self.save_empty_table)
        self.remove_btn.clicked.connect(self.remove_limits)
        outer.addWidget(self.limits_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(0, 2, 4, 4)
        self.grid = QVBoxLayout()                       # one question below the other
        self.grid.setSpacing(9)
        bv.addLayout(self.grid)
        row = QHBoxLayout()
        self.defaults_btn = QPushButton('Back to the defaults')
        row.addWidget(self.defaults_btn)
        row.addStretch(1)
        bv.addLayout(row)
        bv.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.cards = {}
        self._wrong = {}                                # the wrong standards, for each way to choose the wavelength
        self.defaults_btn.clicked.connect(lambda: self.set_rules(DEFAULT_RULES))

    # -- layout --
    def _options(self, st):
        corr = [('two_point', 'With the blank and both standards (default)',
                 'Plasmatti draws a line through the blank, the low standard and the high standard, and corrects each result with it.'),
                ('single_standard', 'With the blank and one standard',
                 'Low results are corrected with the low standard, and high results with the high standard.'),
                ('instrument', 'No correction',
                 'The results are not corrected. The blanks and standards only show if the results may be wrong.')]
        if st.correction_model == 'candidates':
            corr.append(('candidates', 'With the blank and one standard, and Plasmatti asks you', 'Plasmatti asks which standard to use when both are possible.'))
        return [
            ('correction_model', 'How do you want to correct the results?', corr),
            ('replicates', 'What should Plasmatti do with outlying replicates?', [
                ('grubbs', "Remove them with Grubbs' test (default)", 'A replicate is removed if it is too far from the mean of all replicates.'),
                ('dixon', "Remove them with Dixon's Q test", 'A replicate is removed if it is too far from the nearest replicate.'),
                ('off', 'Keep all replicates', 'The mean is calculated from all replicates.')]),
            ('channel_score', 'How should Plasmatti choose the wavelength of each element?', [
                ('calibration', 'With the calibration standards of the instrument (default)',
                 'These standards were used to calibrate the instrument. The wavelength with the smallest error in % is used.'),
                ('percent', 'With the standards measured with your samples, error in %',
                 'The wavelength with the smallest error in % is used. The low and the high standard count the same.'),
                ('mg_l', 'With the standards measured with your samples, error in mg/L',
                 'The wavelength with the smallest error in mg/L is used. The high standard counts more than the low one.')]),
        ]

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
            if key in RULE_DETAILS:                 # "Explain these choices": the method in full, with formulas and an example
                v.removeWidget(label)
                head = QHBoxLayout()
                head.addWidget(label, 1)
                more = QPushButton('Explain these choices')
                more.setStyleSheet('font-size:13px; padding:3px 10px;')
                more.clicked.connect(lambda _=False, k=key: show_help(self, *RULE_DETAILS[k], extras=False))
                head.addWidget(more, 0, Qt.AlignTop)
                v.insertLayout(0, head)
                frame.how_btn = more
            note_label = QLabel('')
            note_label.setWordWrap(True)
            note_label.hide()
            v.addWidget(note_label)
            if key == 'replicates':
                note_label.setText('The tests are used only for results at or above the limit.' if methods.has_limits(self.project) else
                                   'With limits, the tests are used only for results at or above the limit.')
                note_label.show()
            elif key == 'channel_score':
                note_label.setText('This file has no calibration standards, so Plasmatti uses the standards measured with the samples '
                                   '(error in %).')
                note_label.setStyleSheet('color:#8A4B08;')
                self.wavelength_note = note_label
            group = QButtonGroup(frame)
            grid = QGridLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(1)
            grid.setColumnStretch(0, 1)
            for line, (value, text, note) in enumerate(options):
                radio = QRadioButton(text)
                radio.setProperty('value', value)
                group.addButton(radio)
                hint = QLabel(note)
                hint.setWordWrap(True)
                hint.setStyleSheet('color:#475569;')
                grid.addWidget(radio, 2 * line, 0)
                hint.setContentsMargins(25, 0, 0, 5)
                grid.addWidget(hint, 2 * line + 1, 0)
                self.option_buttons[(key, value)] = radio
            v.addLayout(grid)
            if key == 'correction_model':
                self._build_alarm(v)
            if key == 'channel_score':              # only when the limit table gives priorities
                self.margin_row = QWidget()
                row = QHBoxLayout(self.margin_row)
                row.setContentsMargins(0, 0, 0, 0)
                row.addWidget(QLabel('Keep the preferred wavelength, unless its error is higher than that of the second choice by more than'))
                self.margin_box = QSpinBox()
                self.margin_box.setRange(0, 100)
                self.margin_box.setSingleStep(5)
                self.margin_box.setSuffix(' %')
                self.margin_box.valueChanged.connect(lambda _=0: self._changed())
                row.addWidget(self.margin_box)
                row.addStretch(1)
                v.addWidget(self.margin_row)
            group.buttonToggled.connect(self._toggled)      # a bound slot: disconnected when the panel is deleted
            self.groups[key] = group
            self.cards[key] = frame
            self.grid.addWidget(frame)

    def _toggled(self, button, on):
        if on:
            self._changed()

    # -- the calibration of the instrument --
    def _build_alarm(self, layout):
        """Below the question about the correction: the alarm for "No correction", and which calibrations were corrected."""
        self.alarm = QFrame()
        self.alarm.setObjectName('calibrationAlarm')
        self.alarm.setStyleSheet('#calibrationAlarm {background:#FFF4E5; border:1px solid #FDBA74; border-radius:6px;}')
        av = QVBoxLayout(self.alarm)
        self.alarm_text = QLabel('')
        self.alarm_text.setWordWrap(True)
        self.alarm_text.setTextFormat(Qt.RichText)
        self.alarm_text.setStyleSheet('color:#7C2D12;')
        av.addWidget(self.alarm_text)
        row = QHBoxLayout()
        self.use_line_btn = QPushButton('Correct with the standards')
        self.use_line_btn.clicked.connect(lambda: self.option_buttons[('correction_model', 'two_point')].setChecked(True))
        self.correct_btn = QPushButton('Correct the calibration of the instrument')
        self.correct_btn.clicked.connect(self.correct_calibration)
        row.addWidget(self.use_line_btn)
        row.addWidget(self.correct_btn)
        row.addStretch(1)
        av.addLayout(row)
        layout.addWidget(self.alarm)
        self.corrected = QFrame()
        self.corrected.setObjectName('calibrationCorrected')
        self.corrected.setStyleSheet('#calibrationCorrected {background:#ECF8F0; border:1px solid #86C79B; border-radius:6px;}')
        ch = QHBoxLayout(self.corrected)
        self.corrected_text = QLabel('')
        self.corrected_text.setWordWrap(True)
        self.corrected_text.setStyleSheet('color:#14532D;')
        ch.addWidget(self.corrected_text, 1)
        change = QPushButton('Change')
        change.clicked.connect(self.correct_calibration)
        ch.addWidget(change)
        layout.addWidget(self.corrected)

    def wrong_standards(self):
        """calibration.wrong_standards() with the way to choose the wavelength that is selected now."""
        rule = self.rules().get('channel_score')
        if rule not in self._wrong:
            draft = copy.copy(self.project)
            draft.settings = copy.copy(self.project.settings)
            draft.settings.channel_score = rule
            try:
                self._wrong[rule] = calibration.wrong_standards(draft)
            except ValueError:                          # the run cannot be calculated; Step 5 says why
                self._wrong[rule] = []
        return self._wrong[rule]

    def _show_alarm(self):
        wrong = self.wrong_standards() if self.rules().get('correction_model') == 'instrument' else []
        self.alarm.setVisible(bool(wrong))
        self.correct_btn.setVisible(calibration.available(self.project))
        if wrong:
            self.alarm_text.setText(core.own_unit(self.project, wording.alarm_html(wrong, calibration.available(self.project))))
        done = calibration.corrections(self.project)
        self.corrected.setVisible(bool(done))
        self.corrected_text.setText(' '.join(wording.calibration_sentence(done[e]) for e in sorted(done)).replace('mg/L', 'mg/\u2060L'))

    def correct_calibration(self):
        """Open the window in which wrong calibration standards are left out."""
        from .calibration_dialog import CalibrationDialog
        rules = self.rules()
        try:
            curves = run_task(self, 'Reading the calibration', lambda: calibration.read_curves(self.project))
        except Exception as exc:
            ui.warn(self, 'The calibration cannot be read', exc)
            return
        dialog = CalibrationDialog(self.project, curves, self.wrong_standards(), self)
        if not dialog.element_box.count():
            ui.info(self, 'Correct the calibration', 'The file does not contain a calibration line for these elements.')
            return
        if dialog.exec() != QDialog.Accepted:
            return
        self.load(dialog.project)
        self.set_rules(rules)
        self.limits_added.emit()

    # -- values --
    @staticmethod
    def rules_of(settings):
        return {f: getattr(settings, f) for f in RULE_FIELDS}

    def load(self, project):
        self.project = project
        self._wrong = {}
        self._show_limits()
        self._build(project.settings)
        self.loaded = self.rules_of(project.settings)
        self.old_limits = any(getattr(project.settings, k) != FIXED_RULES[k]
                              for k in ('dilution_limit_policy', 'limit_policy'))
        self.old_statistics = project.settings.statistics_basis != FIXED_RULES['statistics_basis']
        self.set_rules(dict(self.loaded))

    # -- the limit table of the user --
    def _show_limits(self):
        """The box above the questions: no limits yet, or the table that they come from."""
        limits, table = methods.has_limits(self.project), methods.limit_table_file(self.project)
        self.limits_box.setHidden(limits and methods.of_demo(self.project))
        if not limits:
            text = NO_LIMITS_TEXT
        elif table:
            text = f'Your limits come from the table {html.escape(table)}.'
        elif self.project.settings.method_source != 'master':
            text = 'The limits come from the method of this session.'
        else:
            text = 'Your limits come from your own table.'
        self.limits_text.setText(text)
        self.limits_btn.setText('Change table' if limits else 'Add my limit table')
        self.empty_btn.setVisible(not limits)
        self.remove_btn.setVisible(limits)
        self.limits_box.setStyleSheet('#limitsBox {background:%s; border:1px solid %s; border-radius:6px;}'
                                      % (('#ffffff', '#cfe0f0') if limits else ('#fff7ed', '#fdba74')))

    def add_limits(self):
        """Read the user's limit table and use it for this session or always."""
        path, _ = QFileDialog.getOpenFileName(self, 'Add my limit table', '', 'Tables (*.csv *.xlsx *.xls)')
        if not path:
            return
        try:
            library = methods.library_of_table(path)
            found = [c for c in methods.master_channels(self.project.channels, methods.master_record(library)).values()
                     if c.dl_mg_l is not None or c.dl_mg_kg is not None]
            if not found:
                raise ValueError('None of the wavelengths in this session is in the table. Click "Save an empty table" to get a table with '
                                 'the right wavelengths.')
            answer = ui.ask3(self, 'Your limit table', f'The table has limits for {len(found)} of the {len(self.project.channels)} '
                             'wavelengths in this session. Do you want to use it only now or always?', yes='Only for this session', no='Always')
            if answer == 'cancel':
                return
            always = answer == 'no'
            rules = self.rules()
            draft = copy.deepcopy(self.project)
            importers.apply_method_source(draft, library)
            draft.decision_log.append({'action': 'limit_table_added', 'time': core.utc_now(), 'file': Path(path).name,
                                       'sha256': core.checksum(path), 'used_for': 'every run' if always else 'this run'})
            if always:
                methods.put_away_library()
                methods.make_library(path)
                identification.forget_library()
        except Exception as exc:
            ui.warn(self, f'Plasmatti cannot use {Path(path).name}', exc)
            return
        self.load(draft)
        self.set_rules(rules)
        self.limits_added.emit()

    def remove_limits(self):
        """Calculate this session, or every session, without limits. The table of the user itself is not changed."""
        always = False
        if methods.own_library_file().is_file():
            answer = ui.ask3(self, 'Remove the limits', 'Do you want to remove the limits only now or always?',
                             yes='Only for this session', no='Always')
            if answer == 'cancel':
                return
            always = answer == 'no'
        rules = self.rules()
        draft = copy.deepcopy(self.project)
        methods.apply_no_table(draft, draft.method_recognition, {'label': core.method_name(draft.settings)})
        draft.decision_log.append({'action': 'limit_table_removed', 'time': core.utc_now(), 'used_for': 'every run' if always else 'this run'})
        if always:
            try:
                methods.put_away_library()
            except OSError as exc:
                ui.warn(self, 'The table was not removed', exc)
                return
            identification.forget_library()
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
            ui.warn(self, 'The table was not saved', exc)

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
        names = {'correction_model': 'correction', 'channel_score': 'choice of the wavelength'}
        out = []
        if (rules['auto_filter'], rules['replicate_rule']) != (DEFAULT_RULES['auto_filter'], DEFAULT_RULES['replicate_rule']):
            out.append('outlying replicates')
        for key, label in names.items():
            if key in self.groups and rules[key] != DEFAULT_RULES[key]:
                out.append(label)
        if rules.get('relative_preference_tolerance') != DEFAULT_RULES['relative_preference_tolerance']:
            out.append('preferred wavelength')
        return out

    def _changed(self):
        if getattr(self, '_loading', False) or self.project is None:
            return
        self.defaults_btn.setEnabled(bool(self.changed_from_defaults()))
        rules = self.rules()
        readback = bool((self.project.extra_fields or {}).get(core.READBACK_KEY))
        on_calibration = rules.get('channel_score') == 'calibration'
        self.wavelength_note.setVisible(on_calibration and not readback)
        orders = {c.preference_order for c in self.project.channels.values()}
        self.margin_row.setVisible({1, 2} <= orders and not (on_calibration and readback))
        self._show_alarm()
        text = []
        if self.loaded != {k: rules[k] for k in self.loaded} and self.loaded != DEFAULT_RULES:
            text.append('This project was saved with other rules, and you changed them now.')
        if getattr(self, 'old_statistics', False):
            text.append('This project was saved with the mean and SD of the rounded replicates. Now the mean and SD of the instrument are used.')
        if getattr(self, 'old_limits', False):
            text.append('This project was saved with an older rule for the limits. Now each limit is calculated in the same way as the result.')
        self.status.setText(' '.join(text))
        self.status.setVisible(bool(text))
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


# --------------------------------------------------------------------------
# Standard composition editor (no JSON)
# --------------------------------------------------------------------------

class CompositionEditor(QWidget):
    """What a standard contains: a table with the elements and their concentrations in this solution. The box above the
    table fills in the same concentration for all elements. A saved standard fills in the whole table."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.library = methods.load_library()
        self.default = None                 # filled in for a new element (the concentration in the name), if any
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        self.group = QComboBox()
        self.group.addItem('Not one of my saved standards', None)
        for g in self.library.get('standard_groups', []):
            self.group.addItem(g['name'], g)
        self.group_label = QLabel('Saved standard')
        saved = self.group.count() > 1
        self.group.setVisible(saved)
        self.group_label.setVisible(saved)
        self.level = QLineEdit()
        self.level.setPlaceholderText('Optional, for example 1')
        grid.addWidget(self.group_label, 0, 0)
        grid.addWidget(self.group, 0, 1)
        grid.addWidget(QLabel('Same concentration for all elements (mg/L)'), 1, 0)
        grid.addWidget(self.level, 1, 1)
        v.addLayout(grid)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(['Element', 'Concentration (mg/L)'])
        table_setup(self.table, stretch_cols=(1,), minimum_height=160)
        v.addWidget(self.table)
        row = QHBoxLayout()
        self.add_btn = QPushButton('Add element')
        self.del_btn = QPushButton('Remove selected')
        row.addWidget(self.add_btn)
        row.addWidget(self.del_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.add_btn.clicked.connect(lambda *_: self.add_row())
        self.del_btn.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()) if self.table.currentRow() >= 0 else None)
        self.group.currentIndexChanged.connect(self.fill_from_group)
        self.level.editingFinished.connect(self.fill_all)

    def set_values(self, level, elements_text, multipliers):
        """Show a standard: its elements with their real concentrations. Without elements, `level` (the concentration in
        the name) is filled in for every element that is added."""
        self.default = level
        self.level.clear()
        self.table.setRowCount(0)
        if elements_text and elements_text not in ('?', '*'):
            for el in [x for x in elements_text.replace('+', ',').replace(';', ',').split(',') if x.strip()]:
                el = el.strip()
                self.add_row(el, level * multipliers.get(el, 1.0) if level else None)

    def select_group_for(self, label):
        """Show the saved standard that fits ``label`` (display only; the values do not change)."""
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
        self.table.setItem(i, 1, QTableWidgetItem(numeric_text(expected if expected is not None else self.default)))

    def fill_from_group(self, *_):
        g = self.group.currentData()
        if not g:
            return
        self.table.setRowCount(0)
        for el in g['elements']:
            mult = g.get('nominal_multipliers', {}).get(el, 1.0)
            self.add_row(el, self.default * mult if self.default else None)

    def fill_all(self):
        """The same concentration for all elements in the table, and for the ones that are added later."""
        try:
            value = parse_cell(self.level.text(), 'The concentration')
        except ValueError:
            return
        if not value:
            return
        self.default = value
        for i in range(self.table.rowCount()):
            self.table.setItem(i, 1, QTableWidgetItem(numeric_text(value)))

    def concentrations(self):
        """{element: concentration in mg/L} or ValueError."""
        out = {}
        for i in range(self.table.rowCount()):
            el = (self.table.item(i, 0).text() if self.table.item(i, 0) else '').strip()
            if not el:
                continue
            el = el[:1].upper() + el[1:].lower()
            if el not in identification.ELEMENTS:
                raise ValueError(f'"{el}" is not the symbol of an element.')
            if el in out:
                raise ValueError(f'{el} is in the table twice.')
            value = parse_cell(self.table.item(i, 1).text() if self.table.item(i, 1) else '', f'The concentration of {el}')
            if value is None or value <= 0:
                raise ValueError(f'Enter the concentration of {el}.')
            out[el] = value
        if not out:
            raise ValueError('Add at least one element of this standard.')
        return out

    def values(self, base=None):
        """(level, 'Ca,Fe', {element: multiplier}) or ValueError; level x multiplier is the concentration. `base` is the
        concentration in the name when the answer is used for several concentrations of the same standard."""
        found = self.concentrations()
        if base is None:
            same = set(found.values())
            base = same.pop() if len(same) == 1 else 1.0          # 1.0: the multipliers are the concentrations, exactly
        return base, ','.join(found), {el: c / base for el, c in found.items() if abs(c / base - 1) > 1e-12}


# --------------------------------------------------------------------------
# Identification dialogs
# --------------------------------------------------------------------------

def _save_buttons(save, cancel='Cancel'):
    """The two buttons of a window: the first one says what it saves."""
    buttons = QDialogButtonBox()
    buttons.addButton(save, QDialogButtonBox.AcceptRole).setDefault(True)
    buttons.addButton(cancel, QDialogButtonBox.RejectRole)
    return buttons


class IdentifyDialog(QDialog):
    """Confirm or correct ONE measurement. Commits into a draft project copy."""

    def __init__(self, project, sequence, parent=None, question=''):
        super().__init__(parent)
        self.setMinimumWidth(680)
        self.project = copy.deepcopy(project)
        self.sequence = sequence
        a = self.project.assignments[sequence]
        self.setWindowTitle(identification.question_with_name(self.project, sequence, 'What is this solution?'))
        records = identification.grouped_readings(self.project)[sequence]
        names = list(dict.fromkeys([a.sample_id] + [r.sample_id for r in records]
                                   + [r.mapped_sample_id for r in records if r.mapped_sample_id]))
        v = QVBoxLayout(self)
        if question:
            v.addWidget(question_banner(self, question))
        grid = QGridLayout()
        self.name = QComboBox()
        self.name.addItems(names)
        self.name.setEditable(True)
        self.role = QComboBox()
        for role in core.ROLES:
            self.role.addItem(role_name(role), role)
        self.role.setCurrentIndex(self.role.findData(a.role))
        grid.addWidget(QLabel('Name'), 0, 0)
        grid.addWidget(self.name, 0, 1)
        grid.addWidget(QLabel('Type of solution'), 1, 0)
        grid.addWidget(self.role, 1, 1)
        v.addLayout(grid)
        self.composition = CompositionEditor()
        self.composition.set_values(a.standard_level if a.standard_level else self._label_level(a.sample_id),
                                    a.standard_element, a.standard_multipliers)
        self.composition.select_group_for(a.sample_id)
        v.addWidget(self.composition)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('Note (optional)')
        v.addWidget(self.reason)
        buttons = _save_buttons('Save answer')
        v.addWidget(buttons)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        self.role.currentIndexChanged.connect(self.toggle)
        self.toggle()

    @staticmethod
    def _label_level(text):
        m = importers.STANDARD_LEVEL_RE.search(str(text))
        try:
            return importers.label_number(m.group(1)) if m else None
        except ValueError:
            return None

    def toggle(self, *_):
        self.composition.setVisible(self.role.currentData() == 'Standard')

    def apply(self):
        try:
            a = self.project.assignments[self.sequence]
            old_role = a.role
            updated = copy.deepcopy(a)
            updated.sample_id = self.name.currentText().strip()
            updated.role = self.role.currentData()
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
            ui.warn(self, 'Please check your answer', exc)


class GroupStandardDialog(QDialog):
    """One composition answer for several measurements of the same unknown standard."""

    def __init__(self, project, sequences, parent=None, question=''):
        super().__init__(parent)
        self.setWindowTitle(question.split('\n', 1)[0] or 'What does this standard contain?')
        self.setMinimumWidth(720)
        self.project = copy.deepcopy(project)
        self.sequences = list(sequences)
        v = QVBoxLayout(self)
        if question:
            v.addWidget(question_banner(self, question.split('\n', 1)[0] + '\nYour answer is used for these measurements.'))
        listing = QTableWidget(0, 4)
        listing.setHorizontalHeaderLabels(['Measurement', 'Name', 'Concentration (mg/L)', 'Measured'])
        table_setup(listing, stretch_cols=(1,), minimum_height=120)
        samples = sorted(a.sequence for a in self.project.assignments.values() if a.role == 'Sample')
        for s in self.sequences:
            a = self.project.assignments[s]
            i = listing.rowCount()
            listing.insertRow(i)
            where = 'before the samples' if samples and s < samples[0] else 'after the samples' if samples and s > samples[-1] else ''
            for c, val in enumerate((s, a.sample_id, numeric_text(IdentifyDialog._label_level(a.sample_id)), where)):
                listing.setItem(i, c, readonly(val))
        v.addWidget(listing)
        self.composition = CompositionEditor()
        first = self.project.assignments[self.sequences[0]]
        self.base = IdentifyDialog._label_level(first.sample_id)
        self.composition.set_values(self.base, '', {})
        line = QLabel(f'Enter the elements and their concentrations in "{first.sample_id}". Plasmatti calculates the other '
                      'concentrations from the names.')
        line.setWordWrap(True)
        v.addWidget(line)
        v.addWidget(self.composition)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('Note (optional)')
        v.addWidget(self.reason)
        buttons = _save_buttons('Save answer')
        v.addWidget(buttons)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)

    def apply(self):
        try:
            _, elements, mult = self.composition.values(self.base)
            draft = copy.deepcopy(self.project)
            identification.remember_group_standard(draft, self.sequences, elements, mult, self.reason.text())
            self.project = draft
            self.accept()
        except (ValueError, TypeError) as exc:
            ui.warn(self, 'Please check your answer', exc)


class ReplicateExclusionDialog(QDialog):
    """Choose the replicates of one sample result by hand, with a reason. The choice replaces the outlier test for that
    result and is saved with the project and in its decision log."""

    def __init__(self, project, sequence, channel, title='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Choose the replicates')
        self.setMinimumWidth(560)
        self.project = copy.deepcopy(project)
        self.sequence, self.channel = sequence, channel
        reading = core._reading_lookup(self.project.readings).get((sequence, channel))
        values = list(reading.replicates) if reading is not None else []
        assignment = self.project.assignments[sequence]
        chosen = core.replicates_by_hand(assignment, channel)
        self.automatic = self._automatic()                       # the replicates that the test removes
        removed = core.excluded_replicates(assignment, channel) if chosen is not None else self.automatic
        v = QVBoxLayout(self)
        head = QLabel(f'{title}, {channel}' if title else channel)
        head.setStyleSheet('font-weight:650;')
        v.addWidget(head)
        info = QLabel('Plasmatti uses the replicates with a check mark. Remove the check mark if you do not want to use a replicate. '
                      f'At least {core.MIN_KEPT_REPLICATES} must stay.')
        info.setWordWrap(True)
        v.addWidget(info)
        digits = max((len(numeric_text(x).partition('.')[2]) for x in values if 'e' not in numeric_text(x)), default=0)
        test = core.replicate_test_name(self.project.settings.replicate_rule)
        self.boxes = []
        for i, value in enumerate(values, start=1):
            box = QCheckBox(f'Replicate {i}:  {value:.{digits}f} mg/L' + (f'   (removed by {test})' if i in self.automatic else ''))
            box.setChecked(i not in removed)
            box.toggled.connect(self._show_state)
            v.addWidget(box)
            self.boxes.append(box)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText('Reason, for example a bubble in the nebulizer')
        self.reason.setText((chosen or {}).get('reason', ''))
        v.addWidget(self.reason)
        self.save_btn, self.automatic_btn, cancel = QPushButton('Save'), QPushButton('Back to automatic'), QPushButton('Cancel')
        row = QHBoxLayout()
        row.addWidget(self.automatic_btn)
        row.addStretch(1)
        row.addWidget(self.save_btn)
        row.addWidget(cancel)
        v.addLayout(row)
        self.automatic_btn.setEnabled(chosen is not None)
        self.save_btn.clicked.connect(self.save)
        self.automatic_btn.clicked.connect(self.back_to_automatic)
        cancel.clicked.connect(self.reject)
        self._show_state()

    def _automatic(self):
        """The replicates that the outlier test removes from this result when nothing is chosen by hand."""
        draft = copy.deepcopy(self.project)
        draft.assignments[self.sequence].replicate_exclusions.pop(self.channel, None)
        values = core._reading_lookup(draft.readings).get((self.sequence, self.channel))
        draft.readings = [r for r in draft.readings if core.split_channel(r.channel)[0] == core.split_channel(self.channel)[0]]
        draft.channels = {c: s for c, s in draft.channels.items() if core.split_channel(c)[0] == core.split_channel(self.channel)[0]}
        for c, s in draft.channels.items():
            s.manual_select = c == self.channel
        try:
            result = next((r for r in core.analyze(draft).results if r.sequence == self.sequence and r.channel == self.channel), None)
        except ValueError:
            result = None
        return list(result.rejected_indices) if result is not None and values is not None else []

    def selected(self):
        """The replicates without a check mark: they are not used."""
        return [i for i, box in enumerate(self.boxes, start=1) if not box.isChecked()]

    def _show_state(self, *_):
        self.reason.setEnabled(self.selected() != self.automatic)
        self.save_btn.setEnabled(len(self.boxes) - len(self.selected()) >= core.MIN_KEPT_REPLICATES)

    def _apply(self, numbers, reason):
        try:
            draft = copy.deepcopy(self.project)
            core.exclude_replicates(draft, self.sequence, self.channel, numbers, reason)
            self.project = draft
            self.accept()
        except ValueError as exc:
            ui.warn(self, 'Choose the replicates', exc)

    def save(self):
        if self.selected() == self.automatic:
            if self.automatic_btn.isEnabled():
                self.back_to_automatic()
            else:
                self.reject()                                    # nothing was changed
        elif not self.reason.text().strip():
            ui.warn(self, 'Choose the replicates', 'Write the reason.')
        else:
            self._apply(self.selected(), self.reason.text())

    def back_to_automatic(self):
        self._apply([], '')


class IdentificationDetailsDialog(QDialog):
    """All solutions of the session with their type; a selected one can be changed."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle('All measurements')
        self.resize(1080, 640)
        self.project = copy.deepcopy(project)
        self.changed = False
        v = QVBoxLayout(self)
        v.addWidget(QLabel('Plasmatti recognized these solutions. To change one, select it and click "Change".'))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['Measurement', 'Tray position', 'Name', 'Type', 'What the standard contains (mg/L)',
                                              'How Plasmatti recognized it'])
        table_setup(self.table, stretch_cols=(2, 4, 5), minimum_height=380)
        v.addWidget(self.table)
        row = QHBoxLayout()
        edit = QPushButton('Change')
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
            for c, val in enumerate((a.sequence, a.position, a.sample_id, role_name(a.role), core.standard_contents(a),
                                     identification.how_recognized(self.project, a))):
                item = readonly(val)
                item.setToolTip(str(val) if c != 5 else a.scope_source)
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


ROLE_NAMES = {'Both blanks': 'Blank for samples and standards', 'Ignore': 'Do not use'}


def role_name(role):
    """The type of a solution as it is shown on the screen."""
    return ROLE_NAMES.get(role, role)


def issue_choices(issue):
    """The answer buttons shown under a question: a list of (key, label) pairs."""
    kind = issue['kind']
    if kind == 'method':
        if issue.get('status') == 'REVIEW_APPLIED':
            return [('yes', 'Yes, it was this method'), ('no', 'No, choose another method')]
        return [('choose', 'Choose the method')]
    if kind == 'method_view':
        return [('axial', 'Axial'), ('radial', 'Radial'), ('unknown', "I don't know")]
    if kind == 'design':
        yes = ('Yes, continue without ' + ('it' if 'without it?' in issue['message'] else 'them')
               if issue['key'].startswith('missing_standards') else
               'Yes, continue with one blank' if issue['key'] == 'one_blank' else
               'Yes, use the sample blank' if issue['key'] == 'shared_blank' else 'Yes, this is correct')
        return [('yes', yes), ('no', 'No, I want to change it')]
    if kind == 'blank':
        return [('yes', 'Yes, use it'), ('no', 'No, leave it out')]
    if kind == 'source':
        return [('yes', 'Yes, continue')]
    if kind == 'blocks':
        return [('yes', 'Yes, this is correct'), ('no', 'No, I want to change it')]
    if kind == 'standard_group':
        return [('answer', 'Answer')]
    if kind == 'row':
        return [('answer', 'Answer')]
    if kind == 'structure' and issue.get('sequences'):
        return [('answer', 'Change a measurement')]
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
    if kind == 'design':
        if choice == 'no':
            dlg = IdentificationDetailsDialog(project, parent)
            dlg.exec()
            return dlg.project if dlg.changed else None
        if choice != 'yes':
            return None
        draft = copy.deepcopy(project)
        identification.acknowledge_design(draft, issue['key'], issue['token'])
        return draft
    if kind == 'blocks':
        if choice == 'no':
            dlg = IdentificationDetailsDialog(project, parent)
            dlg.exec()
            return dlg.project if dlg.changed else None
        if choice == 'yes' or ui.ask(parent, 'Question', issue['message'], default_yes=True,
                                     yes='Yes, this is correct', no='No'):
            draft = copy.deepcopy(project)
            identification.acknowledge_blocks(draft, identification.blocks_token(draft), 'Confirmed from the questions list.')
            return draft
        return None
    if kind == 'blank':
        if choice not in ('yes', 'no'):
            return None
        draft = copy.deepcopy(project)
        identification.answer_blank(draft, seqs[0], issue['token'], use=choice == 'yes')
        return draft
    if kind == 'source':
        draft = copy.deepcopy(project)
        report = identification.inspect_run(draft)
        identification.acknowledge_source(draft, report['source_token'], 'Only the measurement file is used.')
        return draft
    if kind == 'standard_group':
        dlg = GroupStandardDialog(project, seqs, parent, issue['message'])
        return dlg.project if dlg.exec() == QDialog.Accepted else None
    if kind == 'input':
        ui.warn(parent, 'Problem with the files', issue['message'])
        return None
    if not seqs:
        return None
    if len(seqs) == 1:
        dlg = IdentifyDialog(project, seqs[0], parent, issue['message'])
        return dlg.project if dlg.exec() == QDialog.Accepted else None
    labels = [f'{s}: {project.assignments[s].sample_id}' for s in seqs]
    chosen, ok = QInputDialog.getItem(parent, 'Change a measurement', 'Which measurement do you want to change?', labels, 0, False)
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
        self.headline = prefix + text.split('\n', 1)[0]
        self.label = QLabel(question_text(prefix + text, issue.get('table')))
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
        self.details_btn = QPushButton('Show all measurements')
        self.details_btn.setToolTip('See or change what each solution is')
        self.method_btn = QPushButton('Wavelengths and limits')
        self.method_btn.setToolTip('Choose the wavelengths that Plasmatti can use, and enter their limits')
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
            self.summary.setText('There are no questions. Click "Show all measurements" to see what each solution is, or click Next.')
            set_tone(self.summary, 'ok')
        else:
            parts = []
            if questions:
                parts.append(f'{len(questions)} question{"" if len(questions) == 1 else "s"} left.')
            if problems:
                parts.append(f'{len(problems)} problem{"" if len(problems) == 1 else "s"} to solve.')
            self.summary.setText(' '.join(parts) if len(parts) > 1 else parts[0].rstrip('.'))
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
            ui.warn(self, 'Your answer was not saved', str(exc))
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

CHOSE_SOLID = 'Plasmatti chose Solid because the dissolution file contains masses. Change it if this is wrong.'


def ask_decimal_mark(parent, path):
    """'auto', or the user's answer when a number such as 1,000 in the file can mean two things; None when canceled."""
    text = dissolution_files.unclear_number(path)
    if not text:
        return 'auto'
    small, large = f'{float(text.replace(",", ".")):g}', text.replace(',', '')
    answer = ui.ask3(parent, 'A number is not clear', f'Does the number {text} in {Path(path).name} mean {small} or {large}?', yes=small, no=large)
    return {'yes': 'comma', 'no': 'dot'}.get(answer)


def ask_export_decimal(parent, path, text):
    """The decimal mark of an export whose numbers can mean two things: 'comma', 'dot' or None when canceled."""
    small, large = text.replace(',', '.'), text.replace(',', '')
    answer = ui.ask3(parent, 'A number is not clear', f'Does the number {text} in {Path(path).name} mean {small} or {large}?', yes=small, no=large)
    return {'yes': 'comma', 'no': 'dot'}.get(answer)


class PreparationPanel(QWidget):
    """Step 3 as numbered questions above one table with every value that goes into the calculation.

    Values found in the files (a dilution in a sample name, a saved project, an imported table)
    are filled in, and the last column says where each came from. Nothing is guessed. Nothing in the
    project changes until commit(); every answer is read from the widgets.
    """
    C_SAMPLE, C_DIL, C_MASS, C_VOL, C_MOIST, C_SRC, C_INCL, C_NAME = range(8)
    COLS = ['Sample', 'Dilution factor', 'Mass (g)', 'Final volume (mL)', 'Moisture (%)', 'Source of the value',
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
        self.type_source = QLabel('')                  # only when Plasmatti chose the answer itself
        self.type_source.setWordWrap(True)
        tv.addWidget(self.type_source)
        row = QHBoxLayout()
        self.liquid = QRadioButton('Liquid')
        self.solid = QRadioButton('Solid')
        self.solid_cal = QRadioButton('Solid, and the file already gives the results in the solid (% or mg/kg)')
        self.solid_cal.setToolTip('The instrument was calibrated with solid standards, so no mass and volume are needed.')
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
        self.dry = QCheckBox('Report the results on a dry basis (you need the moisture of each sample)')
        tv.addWidget(self.dry)
        row = QHBoxLayout()
        row.addWidget(QLabel('Unit of the results'))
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
        self.import_btn = QPushButton('Import a file')
        self.import_btn.setToolTip('A table with the sample names and their values, for example your dissolution file')
        self.same_volume_label = QLabel('Same volume for all (mL)')
        self.same_volume = QLineEdit()
        self.same_volume.setFixedWidth(70)
        self.same_volume.setPlaceholderText('mL')
        self.same_volume_btn = QPushButton('Fill in')

        # dilution
        self.dil_card, dv, self.dil_title = self._card()
        self.dil_text = QLabel('')
        self.dil_text.setWordWrap(True)
        dv.addWidget(self.dil_text)
        self.dil_none = QRadioButton('No')
        self.dil_same = QRadioButton('Yes, all with the same factor')
        self.dil_diff = QRadioButton('Yes, with different factors (enter them in the table)')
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
        self.basis_note = QLabel('Did you already enter the dilution in the instrument software? Then choose No, or it is used twice.')
        self.basis_note.setWordWrap(True)              # only when the file does not show this
        self.basis_note.setStyleSheet('color:#8A4B08;')
        dv.addWidget(self.basis_note)
        v.addWidget(self.dil_card)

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
            self.table.setColumnWidth(c, 120)
        self.table.setColumnWidth(self.C_SAMPLE, 230)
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
        self.formula_label = QLabel('mg/kg = mg/L × final volume (mL) / mass (g) × dilution factor. Fill in all orange cells.')
        self.formula_label.setStyleSheet('color:#64748B; font-size:13px;')
        tb.addWidget(self.formula_label)
        v.addWidget(self.table_box, 1)
        v.addStretch(0)

        for b in (self.liquid, self.solid, self.solid_cal, self.dil_none, self.dil_same, self.dil_diff):
            b.toggled.connect(self._answers_changed)
        self.dry.toggled.connect(self._answers_changed)
        self.same_factor.textChanged.connect(self._same_factor_changed)
        self.table.itemChanged.connect(self._cell_changed)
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
                self._source(r.sequence, 'dilution', 'from the name')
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
            if e.get('moisture_pct') is not None:
                r.moisture_pct = e['moisture_pct']
            self._source(r.sequence, 'mass', where)
            if e.get('dilution') is not None:
                in_name = self.name_dilutions.get(r.sequence)
                if in_name is not None and abs(in_name - e['dilution']) > 1e-9:
                    r.dilution = None
                    self.name_dilutions.pop(r.sequence, None)
                    self.dilution_conflicts.add(r.sequence)
                    self._source(r.sequence, 'dilution', f'the file says {e["dilution"]:g}, but the name says {in_name:g}. '
                                                         'Enter the right one.')
                else:
                    r.dilution = e['dilution']
                    self.name_dilutions.pop(r.sequence, None)
                    dilutions[r.sequence] = e['dilution']
                    self._source(r.sequence, 'dilution', where)
        st = project.settings
        if match['by_sequence'] and not confirmed:
            label = re.search(r'run folder label "\((\w+)\)"', st.sample_type_source or '')
            if not st.sample_type_source:
                self.type_note = CHOSE_SOLID
                self.type_note_choice = 'Solid'
            elif label and label[1].casefold() == 'liquid':
                self.type_note = 'The folder name says "(liquid)", but the dissolution file contains masses. Choose the right answer.'
                self.type_note_choice = None
        return dilutions

    def _source(self, seq, field, text):
        self.sources.setdefault(seq, {})[field] = text

    def _source_text(self, seq):
        src = self.sources.get(seq, {})
        dilution, mass = src.get('dilution', ''), src.get('mass', '') if self.solid.isChecked() else ''
        if not dilution and self.project and preparation.unclear_dilution(self.project.assignments[seq].sample_id):
            dilution = 'the name may show a dilution. Check the factor.'
        if not dilution or not mass or dilution == mass:
            text = mass or dilution
        else:
            text = f'{mass}, dilution {dilution}'
        return text[:1].upper() + text[1:]

    def _show_sources(self):
        was = self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            text = self._source_text(self._seq(i))
            self.table.item(i, self.C_SRC).setText(text)
            self.table.item(i, self.C_SRC).setToolTip(text)
        self.table.blockSignals(was)

    def _type_text(self):
        st = self.project.settings
        if self.type_note and self.sample_type() == self.type_note_choice:
            return self.type_note
        src = st.sample_type_source or ''
        chosen = self.sample_type()
        m = re.search(r'run folder label "\((\w+)\)"', src)
        if m and chosen == st.sample_type:
            return f'Plasmatti chose {st.sample_type} because the folder name contains "({m[1]})". Change it if this is wrong.'
        return ''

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
        named = self.fixed_dilutions if self.project else {}
        from_names = self.name_dilutions if self.project else {}
        self.type_title.setText('1. Are the samples liquid or solid?')
        self.type_source.setText(self._type_text())
        self.dry.setVisible(solid)
        self._fill_units()
        note = self._type_text()
        self.type_source.setVisible(bool(note))
        if named:
            n, total = len(named), self.table.rowCount()
            example = self.project.assignments[sorted(named)[0]].sample_id
            where = f'from the name{"s" if n != 1 else ""}, for example "{example}"' if len(from_names) == n and n > 1 else (
                f'from the name "{example}"' if len(from_names) == n else 'from your file or from the names')
            self.dil_title.setText('2. Were the other samples diluted before the measurement?')
            self.dil_text.setText(f'The dilution{"s" if n != 1 else ""} of {n} of the {total} samples {"are" if n != 1 else "is"} already in the '
                                  f'table ({where}). Your answer is for the other samples.')
        else:
            self.dil_title.setText('2. Were the samples diluted before the measurement?')
            self.dil_text.setText('For example, if you filled up 1 mL to 10 mL, the dilution factor is 10. Plasmatti multiplies the result by '
                                  'this factor.')
        self.basis_note.setVisible(any(str(w).startswith(importers.BASIS_NOTE_START) for w in self.project.source_warnings) if self.project else False)
        self.same_factor.setEnabled(self.dil_same.isChecked())
        self.table_box.setVisible(True)                 # every value used in the calculation, in one place
        self.table_title.setText('Mass, volume and dilution of each sample' if solid else 'Dilution of each sample')
        if self.file_info and self.file_match:
            note = dissolution_files.describe(self.file_info, self.file_match)
            ok = bool(self.file_match['by_sequence'] and not self.file_info.get('problems')
                      and not self.file_match['unmatched_samples'])
            color = '#1E5631' if ok else '#9A3412'
        elif solid:
            note = 'Import your dissolution file, or type the values in the table.'
            color = '#475569'
        else:
            note, color = '', '#475569'
        self.file_label.setText(note)
        self.file_label.setVisible(bool(note))
        self.file_label.setStyleSheet(f'color:{color}; font-size:14px;')
        for widget in (self.same_volume_label, self.same_volume, self.same_volume_btn, self.formula_label):
            widget.setVisible(solid)
        self.table.setColumnHidden(self.C_DIL, False)
        self.table.setColumnHidden(self.C_MASS, not solid)
        self.table.setColumnHidden(self.C_VOL, not solid)
        self.table.setColumnHidden(self.C_MOIST, not (solid and self.dry.isChecked()))
        self.table.setColumnHidden(self.C_INCL, True)          # kept for saved projects
        self.table.setColumnHidden(self.C_NAME, True)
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
        self.unit_note.setText('in the original sample')

    def chosen_unit(self):
        return self.unit.currentData() or next(iter(core.unit_choices(self.sample_type() or 'Liquid')))

    def _show_box_problem(self):
        problem = ''
        if self.dil_same.isChecked() and self.same_factor.text().strip():
            try:
                f = parse_cell(self.same_factor.text(), 'Dilution factor')
                if f is not None and f <= 0:
                    problem = 'The dilution factor must be larger than 0.'
            except AmbiguousNumber as exc:
                problem = str(exc)
            except ValueError:
                problem = f'"{self.same_factor.text().strip()}" is not a number.'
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
                raise ValueError('The volume must be larger than 0.')
        except ValueError as exc:
            ui.warn(self, 'The value was not filled in', exc)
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
                        problem = f'{label} must be larger than 0.'
                    if value is not None and c == self.C_MOIST and not 0 <= value < 100:
                        problem = 'Moisture must be between 0 % and 100 %.'
                except AmbiguousNumber as exc:
                    problem = str(exc)
                except ValueError:
                    problem = f'{label}: "{item.text()}" is not a number.'
                needed = not problem and not item.text().strip() and self._needed(i, c)
                item.setBackground(QColor('#FDE2E2') if problem else QColor('#FDE7C8') if needed else QColor(0, 0, 0, 0))
                item.setToolTip(problem or ('Fill in this cell.' if needed else ''))
                if problem:
                    self.cell_problems[(i, c)] = problem
        self.table.blockSignals(was)
        lines = [f'{self.table.item(i, self.C_SAMPLE).text()}: {p}' for (i, c), p in sorted(self.cell_problems.items())]
        if len(lines) > 3:
            lines = lines[:3] + [f'There {"is" if len(lines) == 4 else "are"} {len(lines) - 3} more red cell{"" if len(lines) == 4 else "s"}.']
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
    def _open_questions(self):
        """How many of the two questions still need an answer."""
        n = int(self.sample_type() is None) + int(self.dil_group.checkedButton() is None)
        if self.dil_same.isChecked():
            try:
                f = parse_cell(self.same_factor.text(), 'Dilution factor')
            except ValueError:
                f = None
            n += int(f is None or f <= 0)
        return n

    def missing(self):
        """Everything that is still needed, as sentences (empty = complete)."""
        out = []
        sample_type = self.sample_type()
        k = self._open_questions()
        if k:
            out.append(f'{k} question{"" if k == 1 else "s"} left.')
        if self.cell_problems:
            n = len(self.cell_problems)
            out.append(f'Correct the red cell{"" if n == 1 else "s"} in the table.')
            return out
        if sample_type is None:
            return out
        rows, problems = self.draft_rows()
        basis = 'dry' if (sample_type == 'Solid' and self.dry.isChecked()) else 'as_weighed'
        problems = problems or preparation.validate_rows(self.project, sample_type, rows, basis)
        used = [r for r in rows if r.report]
        if sample_type == 'Solid':
            groups = {}                                    # what is missing: number of samples
            for r in used:
                what = [word for word, value in (('mass', r.mass_g), ('volume', r.volume_ml),
                                                 ('moisture', r.moisture_pct if basis == 'dry' else 0)) if value is None]
                if what:
                    groups[tuple(what)] = groups.get(tuple(what), 0) + 1
            for what, n in sorted(groups.items()):
                words = ['the ' + w for w in what]
                text = words[0] if len(words) == 1 else ', '.join(words[:-1]) + ' and ' + words[-1]
                out.append(f'{text[0].upper()}{text[1:]} of {n} sample{"" if n == 1 else "s"} {"is" if len(words) == 1 else "are"} missing.')
        no_dilution = sum(r.dilution is None for r in used)
        if no_dilution and self.dil_group.checkedButton() is not None and not (self.dil_same.isChecked() and k):
            out.append(f'The dilution factor of {no_dilution} sample{"" if no_dilution == 1 else "s"} is missing.')
        if not out:
            out.extend(problems[:3])
        return out

    def complete(self):
        return self.project is not None and not self.missing()

    def refresh_status(self):
        missing = self.missing()
        n = len([r for r in range(self.table.rowCount()) if self._include_box(r).isChecked()])
        self._mark(self.type_card, self.sample_type() is None)
        self._mark(self.dil_card, self._open_questions() - int(self.sample_type() is None) > 0)
        self.reason.setText(' '.join(missing) or f'Everything is filled in for {n} sample{"" if n == 1 else "s"}. Click {self.finish_word}.')
        set_tone(self.reason, 'warn' if missing else 'ok')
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

    def _load_table_source(self, source, decimal, label):
        """Put a table with only dilutions, or another table without masses, in the table of the page."""
        current, problems = self.draft_rows()
        if problems:
            ui.warn(self, 'Correct the red cells first', '\n'.join(problems))
            return
        draft = copy.deepcopy(self.project)
        for r in current:
            a = draft.assignments[r.sequence]
            a.report_name, a.report, a.dilution, a.mass_g, a.volume_ml, a.moisture_pct = (
                r.report_name, r.report, r.dilution, r.mass_g, r.volume_ml, r.moisture_pct)
        unused = []
        rows, problems = preparation.parse_preparation_table(source, draft, decimal=decimal, unused=unused)
        if problems:
            ui.warn(self, 'Nothing was changed', 'Correct the file and import it again.\n' + '\n'.join(problems[:25]))
            return
        changed = sum(1 for a, b in zip(current, rows) if a != b)
        for a, b in zip(current, rows):
            if a.dilution != b.dilution:
                self._source(b.sequence, 'dilution', label)
            if (a.mass_g, a.volume_ml, a.moisture_pct) != (b.mass_g, b.volume_ml, b.moisture_pct):
                self._source(b.sequence, 'mass', label)
        self._apply_rows_to_table(rows)
        ui.info(self, 'The file was imported', (f'{changed} sample{" was" if changed == 1 else "s were"} filled in. Please check '
                                                f'{"it" if changed == 1 else "them"}.' if changed else 'The table already had these values.')
                + (f'\nNot used: column{"" if len(unused) == 1 else "s"} ' + ', '.join(f'"{u}"' for u in unused) + '.' if unused else ''))

    def import_table(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import a file', '', 'Tables (*.xlsx *.xlsm *.xls *.csv *.tsv *.txt)')
        if path:
            self.import_file(path)

    def import_file(self, path):
        """Import a dissolution file, or another table with the sample names (for example only the dilutions)."""
        try:
            decimal = ask_decimal_mark(self, path)
            if decimal is None:
                return
            info = dissolution_files.read_dissolution_file(path, decimal=decimal)
            if info['entries']:
                self.apply_dissolution_file(info)
                n = len(self.file_match['by_sequence'])
                ui.info(self, 'The file was imported' if n else 'Nothing was changed', dissolution_files.describe(info, self.file_match))
                return
            self._load_table_source(path, decimal, f'file "{Path(path).name}"')
        except (OSError, ValueError) as exc:
            ui.warn(self, f'Plasmatti cannot open {Path(path).name}', exc)

    def apply_dissolution_file(self, info):
        """Put the values of a dissolution file in the table (the user chose it here, so it replaces earlier values)."""
        rows, problems = self.draft_rows()
        if problems:
            ui.warn(self, 'Correct the red cells first', '\n'.join(problems))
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
            if e.get('moisture_pct') is not None:
                r.moisture_pct = e['moisture_pct']
            self._source(r.sequence, 'mass', where)
            if e.get('dilution') is not None:
                in_name = self.name_dilutions.get(r.sequence)
                if in_name is not None and abs(in_name - e['dilution']) > 1e-9:
                    r.dilution = None
                    self.dilution_conflicts.add(r.sequence)
                    self._source(r.sequence, 'dilution', f'the file says {e["dilution"]:g}, but the name says {in_name:g}. '
                                                         'Enter the right one.')
                else:
                    r.dilution = e['dilution']
                    self.fixed_dilutions[r.sequence] = e['dilution']
                    self._source(r.sequence, 'dilution', where)
        self.file_info, self.file_match, self.imported_file = info, match, True
        if match['by_sequence'] and self.sample_type() is None:
            self.type_note = CHOSE_SOLID
            self.type_note_choice = 'Solid'
            self.solid.setChecked(True)
        elif match['by_sequence'] and self.sample_type() == 'Liquid':      # masses, but Liquid chosen: ask
            self.type_note = 'You chose Liquid, but the file contains masses. Choose the right answer.'
            self.type_note_choice = None
            self.type_group.setExclusive(False)
            self.liquid.setChecked(False)
            self.type_group.setExclusive(True)
        self._apply_rows_to_table(rows)
        self.update_columns()

    def common_value(self):
        selected = sorted({i.row() for i in self.table.selectedIndexes()})
        if not selected:
            ui.info(self, 'Set value for selected rows', 'Select one or more samples in the table first.')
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
        text = ui.text(self, 'Set value for selected rows', f'{label} for {len(selected)} sample{"" if len(selected) == 1 else "s"}')
        if text is None:
            return
        try:
            value = parse_cell(text, label)
            if value is None or value <= 0 and field_name != 'moisture_pct':
                raise ValueError(f'{label} must be larger than 0.')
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
            ui.warn(self, 'The value was not filled in', exc)

    # -- commit (atomic) --
    def commit(self, source='Analyst (Preparation)'):
        """Validate everything, then apply to the project. Returns True on success."""
        missing = self.missing()
        if missing:
            ui.warn(self, 'Something is missing', '\n'.join(missing))
            return False
        sample_type = self.sample_type()
        rows, problems = self.draft_rows()
        basis = 'dry' if (sample_type == 'Solid' and self.dry.isChecked()) else 'as_weighed'
        problems = problems or preparation.validate_rows(self.project, sample_type, rows, basis)
        if problems:
            ui.warn(self, 'Please correct these values', '\n'.join(problems[:30]))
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
        draft.settings.report_unit = self.chosen_unit()
        type_source = None
        if sample_type != self.project.settings.sample_type or not self.project.settings.sample_type_source:
            type_source = 'Analyst-confirmed'
        note = '; '.join(x for x in (answer, decision) if x)
        try:
            preparation.apply_preparation(draft, sample_type, rows, source=source + f'; {note}',
                              reporting_basis=basis, sample_type_source=type_source, reason=note)
        except ValueError as exc:
            ui.warn(self, 'Please correct these values', exc)
            return False
        self.committed_project = draft
        return True


class WavelengthChoiceDialog(QDialog):
    """Every wavelength of every element with its average error, the one that is used, and why (the same words as the
    sheet "Wavelengths" of the detailed calculations)."""

    def __init__(self, project, analysis, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Choice of wavelengths')
        self.resize(980, 620)
        v = QVBoxLayout(self)
        note = QLabel('Plasmatti calculated the average error of the standards at each wavelength. The green wavelength is used '
                      'for the results.')
        note.setWordWrap(True)
        v.addWidget(note)
        unit = '%' if project.settings.channel_score != 'mg_l' else 'mg/L'
        solid = project.settings.sample_type == core.SOLID_CALIBRATED
        limits = {c: (cfg.dl_mg_kg if solid else cfg.dl_mg_l) for c, cfg in project.channels.items()}
        priorities = any(cfg.preference_order is not None for cfg in project.channels.values())
        heads = ['Element', 'Wavelength', 'Used', f'Average error ({unit})', 'Why']
        heads += ['Limit (mg/kg)' if solid else 'Limit (mg/L)'] if any(x is not None for x in limits.values()) else []
        heads += ['Priority'] if priorities else []
        rows = []
        order = [e for e in (project.method_element_order or []) if e in analysis.selected_channels]
        for element in order + sorted(set(analysis.selected_channels) - set(order)):
            used = analysis.selected_channels[element]
            channels = [c for c in project.channels if core.split_channel(c)[0] == element]

            def rank(c):
                value = wording.wavelength_error(project, analysis, element, c)
                return (c != used, value is None, value or 0.0, c)
            for c in sorted(channels, key=rank):
                error = wording.wavelength_error(project, analysis, element, c)
                cells = [element, c, '\u2713' if c == used else '', '' if error is None else f'{error:.2f}' if unit == '%' else f'{error:.4f}',
                         wording.why_wavelength(project, analysis, element, c)]
                if any(h.startswith('Limit') for h in heads):
                    cells.append(numeric_text(limits[c]))
                if priorities:
                    cells.append(str(project.channels[c].preference_order or ''))
                rows.append((c == used, cells))
        self.table = QTableWidget(len(rows), len(heads))
        self.table.setHorizontalHeaderLabels(heads)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        for i, (chosen, cells) in enumerate(rows):
            for j, value in enumerate(cells):
                item = readonly(value)
                if j in (2, 3) or j > 4:
                    item.setTextAlignment(Qt.AlignCenter if j == 2 else Qt.AlignRight | Qt.AlignVCenter)
                if chosen:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                    item.setBackground(QColor('#DCFCE7'))
                self.table.setItem(i, j, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        v.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)