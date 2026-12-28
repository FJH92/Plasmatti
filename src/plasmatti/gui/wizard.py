"""The desktop application: the six steps from import to export."""
from __future__ import annotations

from collections import Counter
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
import copy
import datetime as _dt
import math
import os
import re
import sys

from PySide6.QtCore import QPointF
from PySide6.QtCore import QRectF
from PySide6.QtCore import QStandardPaths
from PySide6.QtCore import QTimer
from PySide6.QtCore import QUrl
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush
from PySide6.QtGui import QColor
from PySide6.QtGui import QDesktopServices
from PySide6.QtGui import QFont
from PySide6.QtGui import QFontMetrics
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QIcon
from PySide6.QtGui import QPainter
from PySide6.QtGui import QPainterPath
from PySide6.QtGui import QPen
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QButtonGroup
from PySide6.QtWidgets import QCheckBox
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QDialogButtonBox
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QHeaderView
from PySide6.QtWidgets import QInputDialog
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QLayout
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QListWidget
from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtWidgets import QPlainTextEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QScrollArea
from PySide6.QtWidgets import QSplitter
from PySide6.QtWidgets import QTabWidget
from PySide6.QtWidgets import QTableWidget
from PySide6.QtWidgets import QTableWidgetItem
from PySide6.QtWidgets import QTextBrowser
from PySide6.QtWidgets import QToolTip
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget
from PySide6.QtWidgets import QWizard
from PySide6.QtWidgets import QWizardPage

from .. import resources
from .. import calibration
from .. import core
from .. import vendor_exports
from .. import wording
from .. import word_report
from .. import winlab_db
from .. import spectra
from .. import importers
from .. import preparation
from .. import dissolution_files
from .. import identification
from .. import history
from .. import workbooks
from .. import explanations
from .. import build
from . import widgets


# Plasmatti desktop application (PySide6 QWizard, Elementti style).
#
# Six steps, numbered the same every time and listed on the left:
#
#     1 Import -> 2 Questions -> 3 Samples -> 4 Calculation rules -> 5 Results -> 6 Export
#
# Questions appear only when something is genuinely unresolved, and Samples only when the
# preparation is missing or unconfirmed; skipped steps are shown as done in the step list.
# The checks themselves always run.

IMPORT, QUESTIONS, PREPARATION, RESULTS, EXPORT, WELCOME, RULES = range(7)
STEPS = ((IMPORT, 'Import'), (QUESTIONS, 'Questions'), (PREPARATION, 'Samples'), (RULES, 'Calculation rules'),
         (RESULTS, 'Results'), (EXPORT, 'Export'))
STEP_NUMBER = {page: n + 1 for n, (page, _) in enumerate(STEPS)}


def step_title(page):
    """The title of a step, for example "Step 2 of 6: Questions"."""
    name = dict(STEPS)[page]
    return f'Step {STEP_NUMBER[page]} of {len(STEPS)}: {name}'
INSTRUMENT_FILTER = 'Instrument files (*.mdb *.esws)'
EXPORT_FILTER = 'Exported files (*.csv *.txt *.xlsx *.xlsm *.xls *.xml *.pdf)'
PROJECT_FILTER = 'Plasmatti projects (*.plasmatti.json *.plasmati.json)'       # the second name is that of version 1.0.0
QWIDGETSIZE_MAX = 16777215          # Qt's 'no maximum size'

IMPORT_HELP = (
    '## What to do here\n'
    '1. Add the file with the measurements of one session. Do not mix files of different sessions.\n'
    '2. Add the dissolution file if your samples are solid.\n'
    '3. Click Next.\n'
    '## Which button should I use?\n'
    '| Open instrument file | The file of the instrument software itself, for example results.mdb of WinLab32 or a worksheet '
    '(.esws) of ICP Expert. If the file contains several sessions, you choose one.\n'
    '| Open other formats | A file that you exported from the instrument software, as CSV, TXT, Excel or PDF.\n'
    '| Remove selected | Remove the file that is selected in the list.\n'
    '## What must the file contain?\n'
    'The concentrations of the measured solutions, with the blanks and the standards. The instrument software must not have used '
    'a dilution, a volume or a mass before, because you enter them in Step 3.\n'
    'A file with every replicate is best. If the file contains only averages, Plasmatti cannot look for outlying replicates.\n'
    'A PDF works only if it is a PerkinElmer replicate report and you can select its text. For other instruments, export a CSV or '
    'Excel file.\n'
    'If Plasmatti does not know the layout of your file, it asks you what the columns mean. It remembers your answer.\n'
    '## Autosampler file\n'
    'You need it only if the measurement file shows positions, for example "Position 5", and no sample names. It is a table with the '
    'tray positions and the names.\n'
    '## Dissolution file\n'
    'A table with the name and the mass of each solid sample. It can also contain the volume, the dilution and the moisture.\n'
    'If the autosampler file or the dissolution file is in the same folder as the measurement file, Plasmatti finds it. For an '
    'instrument file with several sessions, add the dissolution file yourself.\n'
    '## The other buttons\n'
    '| Liquid demo, Solid demo | Try Plasmatti with invented data.\n'
    '| Open saved project | Continue with a project that you saved before.\n'
    '| Remove all files | Start again.')

QUESTIONS_HELP = (
    '## What to do here\n'
    'Plasmatti recognizes the samples, blanks and standards by their names. It asks you only when it is not sure. Answer all '
    'questions, then click Next.\n'
    '## Which type should I choose?\n'
    '| Sample | Your own solution. Its results are shown at the end.\n'
    '| Sample blank | Prepared like the samples, but without a sample. It is subtracted from the samples.\n'
    '| Standard | A solution with a known concentration, measured to correct the results.\n'
    '| Standard blank | The blank of the standards. It is subtracted from the standards.\n'
    '| Blank for samples and standards | One blank that is used for both.\n'
    '| Drift solution | A solution that is measured again and again to follow changes of the instrument.\n'
    '| Do not use | Everything else, for example a rinse.\n'
    '## Why does Plasmatti ask about a blank?\n'
    'It asks when a blank has no values, or when it is very different from the other blanks. One wrong blank gives wrong '
    'results for the samples near it. Leave it out if the measurement failed or the blank was contaminated. Plasmatti can '
    'compare the blanks only when there are three or more.\n'
    '## What if there is a problem?\n'
    'A problem means that something is missing. Click "Change a measurement" if Plasmatti recognized a solution wrongly. '
    'Otherwise, go back to Step 1 and add the right file.\n'
    '## The two buttons at the bottom\n'
    '| Show all measurements | A list of all solutions. You can change each one.\n'
    '| Wavelengths and limits | Choose the wavelengths that Plasmatti can use, and enter their limits.')

PREPARATION_HELP = (
    '## What to do here\n'
    '1. Choose if the samples are liquid or solid, and the unit of the results.\n'
    '2. Answer the question about the dilution.\n'
    '3. Check the table and fill in the orange cells. Then click Next.\n'
    'The instrument file usually does not contain this information, and Plasmatti never guesses it.\n'
    '## Liquid samples\n'
    'The results are given for one liter of the original sample, for example in mg/L. You need only the dilution factor. If you filled up '
    '1 mL to 10 mL, the factor is 10. If you did not dilute the sample, it is 1.\n'
    '## Solid samples\n'
    'The results are given for one kilogram of the original sample, for example in mg/kg. You need the mass of each sample and the '
    'final volume of its solution. If you diluted this solution again before the measurement, you also need the dilution factor.\n'
    'mg/kg = mg/L × final volume (mL) / mass (g) × dilution factor\n'
    'For example, 0.5 g is dissolved and filled up to 50 mL. The instrument measures 2 mg/L. The result is 2 × 50 / 0.5 = 200 mg/kg.\n'
    'Dry basis means that the water in the sample is not counted in the mass. For this, you also need the moisture of each sample.\n'
    'If the instrument was calibrated with solid standards, the file already gives the results in the solid. Then no mass and volume '
    'are needed.\n'
    '## Dilution in the name\n'
    'If a sample name contains the dilution, for example "River water 1:10", Plasmatti fills in this factor. Check it in the table. '
    'You can change it.\n'
    '## How to fill in the table\n'
    '| Import a file | Reads your dissolution file, or another table with the sample names and the values. The names must be the '
    'same as in the session.\n'
    '| Same volume for all | Writes one volume for all samples.\n'
    '| Set value for selected rows | Writes one value for the rows that you selected.\n'
    'You can also type in the cells. The last column shows where each value comes from.')

# Selected rows use a light blue with dark text everywhere (the system highlight is too dark to read).
SELECTION_STYLE = (
    'QListView, QTableView, QTreeView, QComboBox QAbstractItemView '
    '{ selection-background-color: #DCEBFA; selection-color: #0F172A; }'
    'QListView::item:selected, QTableView::item:selected '
    '{ background: #DCEBFA; color: #0F172A; }'
    'QListView::item:selected:!active, QTableView::item:selected:!active '
    '{ background: #E8F1FB; color: #0F172A; }'
    'QPushButton:checked { background: #DCEBFA; color: #0F172A; }')

MEASUREMENT_TYPES = ('.csv', '.txt', '.pdf', '.xls', '.xlsx', '.xlsm', '.xml', '.esws')

def logo_bytes():
    """The Plasmatti logo (PNG), or b'' if the package has none."""
    return resources.data_file('plasmatti_logo.png') if resources.has_data('plasmatti_logo.png') else b''


def app_icon():
    """The program icon, made from the logo."""
    data = logo_bytes()
    if not data:
        return QIcon()
    pix = QPixmap()
    pix.loadFromData(data)
    return QIcon(pix)


def set_windows_app_user_model_id():
    """Let Windows show Plasmatti's own icon on the taskbar instead of the Python icon."""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f'AboAkademi.Plasmatti.{core.APP_VERSION}')
    except Exception:
        pass


def file_contents(paths):
    """What tells whether the files changed since the user answered a question about them: name, size and time."""
    out = []
    for p in paths or []:
        try:
            st = Path(str(p)).stat()
            out.append((str(p), st.st_size, st.st_mtime_ns))
        except OSError:
            out.append((str(p), None, None))
    return out


class StepList(QFrame):
    """The six steps on the left: done, current, still to come (or not needed)."""

    def __init__(self):
        super().__init__()
        self.setObjectName('stepList')
        self.setFixedWidth(210)
        self.setStyleSheet('QFrame#stepList { background:#20334B; } QLabel { color:#C9D6E5; background:transparent; }')
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 18, 12, 18)
        v.setSpacing(4)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        pix = QPixmap()
        if pix.loadFromData(logo_bytes()):
            logo.setPixmap(pix.scaledToWidth(150, Qt.SmoothTransformation))
        v.addWidget(logo)
        name = QLabel(core.APP_NAME)
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet('color:#FFFFFF; font-weight:700; font-size:17px;')
        v.addWidget(name)
        v.addSpacing(18)
        self.labels = {}
        self.on_click = None                 # set by the wizard: go to an earlier step
        for page, title in STEPS:
            label = QLabel()
            label.setTextFormat(Qt.RichText)
            label.setWordWrap(True)
            label.setOpenExternalLinks(False)
            label.linkActivated.connect(self._clicked)
            v.addWidget(label)
            self.labels[page] = label
        v.addStretch(1)

    def _clicked(self, link):
        if self.on_click and link.startswith('step:'):
            self.on_click(int(link[5:]))

    def show_state(self, current, visited, notes=None):
        order = [p for p, _ in STEPS]
        pos = order.index(current) if current in order else -1
        for page, title in STEPS:
            n = STEP_NUMBER[page]
            i = order.index(page)
            if page == current:
                text = f'<span style="color:#FFFFFF; font-size:15px; font-weight:700;">&#9654;&nbsp; {n}. {title}</span>'
                tip = ''
            elif i < pos:
                # a finished step: click it to go back there (Next returns step by step)
                text = (f'<a href="step:{page}" style="color:#9FD6A8; font-size:14px; text-decoration:none;">'
                        f'&#10003;&nbsp; {n}. {title}</a>')
                tip = f'Go back to {title}'
            else:
                text = f'<span style="color:#8DA2BA; font-size:14px;">&nbsp;&nbsp;&nbsp;&nbsp;{n}. {title}</span>'
                tip = ''
            self.labels[page].setText(text)
            self.labels[page].setToolTip(tip)
            self.labels[page].setCursor(Qt.PointingHandCursor if tip else Qt.ArrowCursor)


class Page(QWizardPage):
    """A step of the wizard, with access to the wizard and its project."""
    @property
    def host(self):
        return self.wizard()

    @property
    def project(self):
        return self.host.project


# --------------------------------------------------------------------------
# 0. Welcome
# --------------------------------------------------------------------------

APP_TAGLINE = core.APP_PAPER_TITLE.split(': ', 1)[1]          # the words of the article's title
class AboutDialog(QDialog):
    """About Plasmatti: the version, the developer, the citation, the license and the source code."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('About Plasmatti')
        self.resize(620, 340)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 14)
        web = core.APP_WEB.split('//', 1)[1]
        text = QLabel(f'<p style="font-size:20px; font-weight:700; color:#20334B; margin:0;">{core.APP_NAME} {core.APP_VERSION}</p>'
                      f'<p style="margin:4px 0 14px 0;">{APP_TAGLINE}</p>'
                      f'<p style="margin:0 0 14px 0;">{core.APP_DEVELOPER_TEXT}</p>'
                      f'<p style="margin:0 0 14px 0;"><b>If you use Plasmatti in your work, please cite</b><br>{core.APP_CITATION_TEXT}</p>'
                      '<p style="margin:0 0 14px 0;"><b>License</b><br>GNU General Public License v3.0 (GPL-3.0)</p>'
                      f'<p style="margin:0;"><b>Source code</b><br><a href="{core.APP_WEB}">{web}</a></p>')
        text.setTextFormat(Qt.RichText)
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        text.setOpenExternalLinks(True)
        v.addWidget(text)
        v.addStretch(1)
        row = QHBoxLayout()
        self.copy_btn = QPushButton('Copy citation')
        close = QPushButton('Close')
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        self.copy_btn.clicked.connect(self.copy)
        close.clicked.connect(self.accept)

    def copy(self):
        QGuiApplication.clipboard().setText(core.APP_CITATION_TEXT)
        self.copy_btn.setText('Copied')


class WelcomePage(Page):
    """The first page: the logo, the name and the developer ("About Plasmatti" stands at the bottom left)."""
    def __init__(self):
        super().__init__()
        self.setTitle(f'Welcome to {core.APP_NAME}')
        self.setSubTitle(f'Version {core.APP_VERSION}')
        self.setButtonText(QWizard.NextButton, 'Start >')
        outer = QVBoxLayout(self)
        row = QHBoxLayout()
        column = QWidget()
        column.setMaximumWidth(860)
        v = QVBoxLayout(column)
        v.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        row.addWidget(column, 100)
        row.addStretch(1)
        outer.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)
        self.logo = QLabel()
        self.logo.setAlignment(Qt.AlignCenter)
        pix = QPixmap()
        if pix.loadFromData(logo_bytes()):
            self.logo.setPixmap(pix.scaled(380, 380, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.logo.setText(core.APP_NAME)
            f = QFont()
            f.setPointSize(34)
            f.setBold(True)
            self.logo.setFont(f)
        v.addWidget(self.logo)
        v.addSpacing(10)

        def label(text, rich=False, style=''):
            lab = QLabel(text)
            lab.setWordWrap(True)
            lab.setAlignment(Qt.AlignCenter)
            if rich:
                lab.setTextFormat(Qt.RichText)
                lab.setTextInteractionFlags(Qt.TextBrowserInteraction)
                lab.setOpenExternalLinks(True)
            if style:
                lab.setStyleSheet(style)
            v.addWidget(lab)
            return lab

        self.name = label(core.APP_NAME, style='font-size:44px; font-weight:700; color:#20334B; letter-spacing:1px;')
        self.tagline = label(APP_TAGLINE, style='font-size:20px; color:#64748B; font-style:italic;')
        v.addSpacing(18)
        self.credits = label(core.APP_DEVELOPER_TEXT.replace(' at \u00c5bo', '\nat \u00c5bo'), style='color:#334155; font-size:16px;')

    def nextId(self):
        return IMPORT


# --------------------------------------------------------------------------
# 1. Import
# --------------------------------------------------------------------------

class ImportPage(Page):
    """Step 1: choose the files of one instrument session and import them."""
    def __init__(self):
        super().__init__()
        self.setTitle(step_title(IMPORT))
        self.setSubTitle('Choose the files of one measurement session.')
        v = QVBoxLayout(self)
        self.help_btn = widgets.help_row(v, self, 'Add the results file from your ICP-OES instrument.', 'Instructions for Step 1',
                                         IMPORT_HELP, extras=True)
        rep, r = widgets.card('1   Measurement file')
        row = QHBoxLayout()
        self.db_btn = QPushButton('Open instrument file')
        self.db_btn.setToolTip('The file of the instrument software itself, for example .mdb or .esws')
        self.rep_btn = QPushButton('Open other formats (CSV, PDF, Excel)')
        self.rep_btn.setToolTip('A file that you exported from the instrument software')
        self.demo_btn = QPushButton('Liquid demo')
        self.demo_btn.setToolTip('Invented water samples, to try Plasmatti')
        self.solid_demo_btn = QPushButton('Solid demo')
        self.solid_demo_btn.setToolTip('Invented solid samples with a dissolution file, to try Plasmatti')
        self.rem_btn = QPushButton('Remove selected')
        for button in (self.db_btn, self.rep_btn, self.demo_btn, self.solid_demo_btn, self.rem_btn):
            row.addWidget(button)
        row.addStretch(1)
        r.addLayout(row)
        self.replicates = widgets.HintList('No measurement file yet')
        self.replicates.setMaximumHeight(80)
        r.addWidget(self.replicates)
        v.addWidget(rep)
        amap, m = widgets.card('2   Autosampler file (optional)', 'Needed only if the measurement file has no sample names.')
        self.map_title, self.map_hint = amap.findChildren(QLabel)[:2]
        row = QHBoxLayout()
        self.map_line = QLineEdit()
        self.map_line.setReadOnly(True)
        self.map_line.setPlaceholderText('No file chosen')
        self.map_btn = QPushButton('Choose file')
        row.addWidget(self.map_line, 1)
        row.addWidget(self.map_btn)
        m.addLayout(row)
        row = QHBoxLayout()
        self.names_label = QLabel('')
        self.names_label.setWordWrap(True)
        self.names_btn = QPushButton('Show and edit sample names')
        row.addWidget(self.names_label, 1)
        row.addWidget(self.names_btn)
        m.addLayout(row)
        self.names_label.setVisible(False)
        self.names_btn.setVisible(False)
        v.addWidget(amap)
        diss, d = widgets.card('3   Dissolution file (only for solid samples)', 'The sheet with the weighed mass of each sample.')
        row = QHBoxLayout()
        self.diss_line = QLineEdit()
        self.diss_line.setReadOnly(True)
        self.diss_line.setPlaceholderText('No file chosen')
        self.diss_btn = QPushButton('Choose file')
        self.diss_clear_btn = QPushButton('Remove')
        row.addWidget(self.diss_line, 1)
        row.addWidget(self.diss_btn)
        row.addWidget(self.diss_clear_btn)
        d.addLayout(row)
        v.addWidget(diss)
        self.found_label = QLabel('')
        self.found_label.setWordWrap(True)
        v.addWidget(self.found_label)
        self.found_notes = []
        row = QHBoxLayout()
        self.open_btn = QPushButton('Open saved project')
        self.clear_btn = QPushButton('Remove all files')
        row.addStretch(1)
        row.addWidget(self.open_btn)
        row.addWidget(self.clear_btn)
        v.addLayout(row)
        self.status = widgets.banner('', 'info')
        v.addWidget(self.status)
        v.addStretch(1)
        self.db_btn.clicked.connect(lambda *_: self.pick_files(INSTRUMENT_FILTER))
        self.rep_btn.clicked.connect(lambda *_: self.pick_files(EXPORT_FILTER))
        self.rem_btn.clicked.connect(self.remove_replicate)
        self.map_btn.clicked.connect(self.pick_autosampler)
        self.names_btn.clicked.connect(self.edit_names)
        self.diss_btn.clicked.connect(self.pick_dissolution)
        self.diss_clear_btn.clicked.connect(lambda: self.set_sources(self.host.replicate_paths, self.host.autosampler_path,
                                                                     summary=self.host.summary_path,
                                                                     notes=self.found_notes, dissolution=''))
        self.demo_btn.clicked.connect(self.demo)
        self.solid_demo_btn.clicked.connect(self.solid_demo)
        self.open_btn.clicked.connect(self.open_saved)
        self.clear_btn.clicked.connect(lambda *_: self.set_sources([], '', dissolution=''))

    def initializePage(self):
        self.refresh()

    def set_sources(self, replicates, autosampler, demo=False, summary='', notes=(), dissolution=None, day=None):
        """dissolution: a path, '' for none, or None to keep the current one (or find one next to the measurements).
            day: the day chosen in the instrument database, when the measurements are the database."""
        h = self.host

        def database(paths):
            found = [p for p in paths if winlab_db.is_instrument_database(p)]
            try:
                return str(Path(str(found[0])).resolve()) if found else ''
            except OSError:
                return str(found[0])
        same_file = database(h.replicate_paths or []) == database(replicates)
        same_measurements = [str(p) for p in (h.replicate_paths or [])] == [str(p) for p in replicates]
        if day is None and any(winlab_db.is_instrument_database(p) for p in replicates):
            day = h.instrument_day
        if dissolution is None:
            dissolution = h.dissolution_path
            if not dissolution and replicates and not demo and not day:
                folder = Path(str(replicates[0])).parent
                try:
                    dissolution = dissolution_files.find_dissolution_file([str(x) for x in folder.iterdir() if x.is_file()]) or ''
                except OSError:
                    dissolution = ''
        h.reset_project()
        h.replicate_paths = list(replicates)
        h.autosampler_path = str(autosampler or '')
        h.summary_path = str(summary or '')
        h.dissolution_path = str(dissolution or '')
        h.paths = list(replicates) + ([str(autosampler)] if autosampler else []) + ([h.summary_path] if h.summary_path else []) \
            + ([h.dissolution_path] if h.dissolution_path else [])
        h.is_demo = bool(demo)
        # name edits and windows belong to one day of one database file (F5)
        if not day or not same_file or (h.instrument_day or {}).get('key') != day.get('key'):
            h.name_edits, h.names_file, h.spectral_windows, h.calibration_choices = {}, '', {}, {}
        if not same_measurements:
            h.forget_export_answers()
        h.instrument_day = day
        self.found_notes = list(notes)
        self.session_line = ''
        self.refresh()

    @staticmethod
    def _needs_action(note):
        return 'More than one autosampler file' in note

    def refresh(self):
        h = self.host
        self.replicates.clear()
        for p in h.replicate_paths:
            if winlab_db.is_instrument_database(p):
                day = h.instrument_day or {}
                item = QListWidgetItem(f'{Path(p).name}   (session {day.get("label", "not chosen")})')
            else:
                item = QListWidgetItem(Path(p).name)
            item.setToolTip(p)
            item.setData(Qt.UserRole, 'measurement')
            self.replicates.addItem(item)
        if h.summary_path and not h.is_demo:
            item = QListWidgetItem(f'{Path(h.summary_path).name}   (averages, used only for a check)')
            item.setToolTip(h.summary_path)
            item.setData(Qt.UserRole, 'summary')
            self.replicates.addItem(item)
        self.map_line.setText(h.autosampler_path)
        database = bool(h.instrument_day) and any(winlab_db.is_instrument_database(p) for p in h.replicate_paths)
        for widget in (self.map_line, self.map_btn):
            widget.setVisible(not database)
        for widget in (self.names_label, self.names_btn):
            widget.setVisible(database)
        if database:
            self.map_title.setText('2   Sample names')
            n = (h.instrument_day or {}).get('samples')
            edited = len(h.name_edits)
            self.map_hint.setText('The sample names come from the instrument file.')
            self.names_label.setText((f'{n} measurements. ' if n else '') + (f'{edited} name{" was" if edited == 1 else "s were"} changed.' if edited
                                                                             else 'No names changed.'))
        else:
            self.map_title.setText('2   Autosampler file (optional)')
            self.map_hint.setText('Needed only if the measurement file has no sample names.')
        self.diss_line.setText(h.dissolution_path)
        self.diss_clear_btn.setEnabled(bool(h.dissolution_path))
        self.clear_btn.setEnabled(bool(h.paths))
        hints = [getattr(self, 'session_line', '')] if getattr(self, 'session_line', '') else []
        if any(self._needs_action(n) for n in self.found_notes) and not h.autosampler_path:
            hints.append('There is more than one autosampler file in this folder. Choose the right one in box 2.')
        self.found_label.setText('\n'.join(hints))
        self.found_label.setVisible(bool(hints))
        if h.is_demo:
            text = f'{"Solid" if h.dissolution_path else "Liquid"} demo loaded. The data are invented. Click Next.'
        elif h.project is not None and h.loaded_paths == h.paths:
            text = 'Saved project opened. Click Next.'
        elif h.replicate_paths:
            text = 'Measurement file added. Click Next to check it.'
        else:
            text = 'Add a measurement file to continue.'
        self.status.setText(text)
        widgets.set_tone(self.status, 'ok' if h.is_demo or text.startswith('Saved') else 'info')
        self.completeChanged.emit()

    def isComplete(self):
        h = self.host
        return bool(h.project is not None and h.loaded_paths == h.paths) or bool(h.replicate_paths)

    def pick_files(self, first_filter):
        """Both buttons open every kind of file; they differ only in the files that the window shows first."""
        paths, _ = QFileDialog.getOpenFileNames(self, 'Add a measurement file', '', ';;'.join(
            [first_filter] + [f for f in (INSTRUMENT_FILTER, EXPORT_FILTER) if f != first_filter] + ['All files (*)']))
        if paths:
            self.add_files(paths)

    def add_files(self, paths):
        """Add the chosen measurement file(s): an instrument file with several sessions, or the files of one session."""
        databases = [p for p in paths if winlab_db.is_instrument_database(p)]
        if databases:
            if len(paths) > 1:
                widgets.ui.warn(self, 'Add a measurement file', 'Choose one instrument file.')
                return
            self.open_database(paths[0])
            return
        unknown = [p for p in paths if Path(p).suffix.lower() not in MEASUREMENT_TYPES]
        if unknown:
            name, suffix = Path(unknown[0]).name, Path(unknown[0]).suffix
            widgets.ui.warn(self, f'Plasmatti cannot open {name}',
                            (f'It cannot read files of the type {suffix}. ' if suffix else 'The file has no type. ')
                            + 'Export a CSV or Excel file from the instrument software, and add this file.')
            return
        if len({Path(p).suffix.lower() for p in paths}) != len(paths):
            widgets.ui.warn(self, 'Add a measurement file', 'Choose the file of one session. Plasmatti processes one session at a time.')
            return
        h = self.host
        folder = Path(paths[0]).resolve().parent
        # The new file replaces the previous one. Files that were chosen before any measurement file are kept.
        had_previous = bool(h.replicate_paths) and not h.is_demo
        first = not h.replicate_paths
        kept_autosampler, kept_dissolution = (h.autosampler_path, h.dissolution_path) if first else ('', '')
        chosen = [p for k in MEASUREMENT_TYPES for p in paths if Path(p).suffix.lower() == k]
        found = importers.discover_run_files(chosen)
        try:
            others = [str(x) for x in folder.iterdir() if x.is_file() and str(x) not in chosen]
        except OSError:
            others = []
        dissolution = dissolution_files.find_dissolution_file([p for p in others if p != found['autosampler'] and p != found['summary']]) or ''
        self.set_sources(found['replicates'] or chosen, kept_autosampler or found['autosampler'], summary=found['summary'],
                         notes=found['notes'], dissolution=kept_dissolution or dissolution)
        taken = [x for x, value in (('autosampler file', found['autosampler'] and not kept_autosampler),
                                       ('dissolution file', dissolution and not kept_dissolution)) if value]
        lines = []
        if taken:
            lines.append(f'The {taken[0]} was found in the same folder and added.' if len(taken) == 1 else
                         'The autosampler file and the dissolution file were found in the same folder and added.')
        if had_previous:
            lines.append('The previous file was removed from the list.')
        self.session_line = ' '.join(lines)
        self.refresh()

    def open_database(self, path):
        """The database of an instrument: the user chooses the session. The dissolution file is chosen by the user, because it
        is not kept beside the database."""
        try:
            days = widgets.run_task(self, 'Reading the sessions in the file', lambda: winlab_db.instrument_sessions(path))
        except Exception as exc:
            widgets.ui.warn(self, f'Plasmatti cannot open {Path(path).name}', f'The file cannot be read as an instrument file. {exc}')
            return
        days = [d for d in days if d['samples']]
        if not days:
            widgets.ui.warn(self, f'Plasmatti cannot use {Path(path).name}', 'The file contains no measured samples.')
            return
        d = widgets.pick_instrument_day(self, days)
        if d is None:
            return
        h = self.host
        had_previous = bool(h.paths) and not h.is_demo
        day = {'key': d['key'], 'name': d['name'], 'label': winlab_db.session_label(d), 'samples': d['samples']}
        self.set_sources([path], '', dissolution='', day=day)
        self.session_line = ('The sample names come from the database. For solid samples, add the dissolution file.'
                             + (' The previous file was removed from the list.' if had_previous else ''))
        self.refresh()

    def edit_names(self):
        h = self.host
        day = h.instrument_day or {}
        db = next((p for p in h.replicate_paths if winlab_db.is_instrument_database(p)), '')
        if not db or not Path(db).is_file():
            widgets.ui.warn(self, 'Sample names', 'Plasmatti cannot find the instrument file any more. Add it again.')
            return
        try:
            rows = widgets.run_task(self, 'Reading the sample names', lambda: winlab_db.instrument_samples(db, day['key']))
        except Exception as exc:
            widgets.ui.warn(self, 'Sample names', exc)
            return
        got = widgets.edit_sample_names(self, rows, dict(h.name_edits),
                                  note=f'Made with Plasmatti {core.APP_VERSION} from {Path(db).name}, session {day.get("label", "")}.')
        if got is None:
            return
        edits, names_file = got
        if edits == h.name_edits and (names_file or h.names_file) == h.names_file:
            return
        keep = (list(h.replicate_paths), h.dissolution_path, h.instrument_day)
        h.reset_project()
        h.replicate_paths, h.dissolution_path, h.instrument_day = keep
        h.name_edits, h.names_file = edits, names_file or h.names_file
        self.refresh()

    def remove_replicate(self):
        row = self.replicates.currentRow()
        if row < 0:
            return
        kind = self.replicates.item(row).data(Qt.UserRole)
        if kind == 'summary':
            self.set_sources(self.host.replicate_paths, self.host.autosampler_path, summary='', notes=self.found_notes)
            return
        self.set_sources([p for i, p in enumerate(self.host.replicate_paths) if i != row], self.host.autosampler_path,
                         summary=self.host.summary_path, notes=self.found_notes)

    def pick_autosampler(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose autosampler file', '', 'Autosampler (*.xls *.xlsx *.csv)')
        if not path:
            return
        try:
            mapping, _ = widgets.run_task(self, 'Checking autosampler file', lambda: importers.parse_autosampler(path))
            if not mapping:
                raise ValueError('The file is empty.')
            self.set_sources(self.host.replicate_paths, path, summary=self.host.summary_path, notes=self.found_notes)
        except Exception as exc:
            widgets.ui.warn(self, f'Plasmatti cannot use {Path(path).name}',
                            f'An autosampler file needs one column with the tray positions and one with the sample names. {exc}')

    def pick_dissolution(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose the dissolution file', '', 'Dissolution file (*.xls *.xlsx *.csv)')
        if not path:
            return
        try:
            decimal = widgets.ask_decimal_mark(self, path)
        except (OSError, ValueError) as exc:
            widgets.ui.warn(self, f'Plasmatti cannot open {Path(path).name}', exc)
            return
        if decimal is None:
            return
        info = widgets.run_task(self, 'Reading the file', lambda: dissolution_files.read_dissolution_file(path, decimal=decimal))
        if not info['entries']:
            widgets.ui.warn(self, f'No masses were found in {Path(path).name}', 'A dissolution file needs one column with the sample names and one '
                            'with the masses, for example "Mass (g)". ' + ' '.join(info['problems']) + ' You can also enter the masses in Step 3.')
        self.set_sources(self.host.replicate_paths, self.host.autosampler_path, summary=self.host.summary_path,
                         notes=self.found_notes, dissolution=path)
        self.host.dissolution_decimal = (path, decimal)

    def demo(self):
        self.set_sources([identification.demo_path()], '', demo=True, dissolution='')

    def solid_demo(self):
        measured, dissolution = identification.solid_demo_paths()
        self.set_sources([measured], '', demo=True, dissolution=dissolution)

    def open_saved(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open saved project', '', PROJECT_FILTER + ';;All files (*)')
        if path:
            self.load_saved(path)

    def load_saved(self, path):
        try:
            project = widgets.run_task(self, 'Opening the project', lambda: history.load_project(path))
        except Exception as exc:
            widgets.ui.warn(self, f'Plasmatti cannot open {Path(path).name}', exc)
            return False
        h = self.host
        h.reset_project()
        h.paths = list(project.source_paths)
        h.dissolution_path = str((project.extra_fields.get(dissolution_files.DISSOLUTION_KEY) or {}).get('path', ''))
        h.replicate_paths = [p for p in h.paths if Path(p).suffix.lower() in ('.csv', '.pdf', '.mdb', '.xml', '.esws') and p != h.dissolution_path
                             and 'autosampler' not in Path(p).stem.casefold()]
        saved_day = (project.source_comparison or {}).get('instrument_session') or {}
        h.instrument_day = ({'key': saved_day.get('key'), 'name': saved_day.get('name', ''),
                             'label': f'"{saved_day.get("name", "")}"'} if saved_day.get('key') is not None else None)
        h.name_edits = {int(k): v for k, v in ((project.source_comparison or {}).get('sample_names') or {}).items()}
        h.names_file = ''
        h.spectral_windows = {c: dict(x['window']) for c, x in ((project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).items()}
        h.calibration_choices = calibration.choices(project)
        h.autosampler_path = next((p for p in h.paths if 'autosampler' in Path(p).stem.casefold()), '')
        if h.dissolution_path:
            h.paths = [x for x in h.paths if x != h.dissolution_path] + [h.dissolution_path]
        h.summary_path = next((p for p in h.paths if Path(p).suffix.lower() in ('.xls', '.xlsx') and p != h.dissolution_path
                               and p != h.autosampler_path and 'autosampler' not in Path(p).stem.casefold()), '')
        h.loaded_paths = list(h.paths)
        h.is_demo = project.demo
        h.saved_project_path = str(path)
        h.set_project(project)
        h.fresh_project = False
        self.refresh()
        if project.migration_notes:
            widgets.ui.info(self, 'Project of an older version', '\n\n'.join(project.migration_notes))
        return True

    def validatePage(self):
        h = self.host
        if not self.isComplete():
            widgets.ui.warn(self, 'Import', 'Add a measurement file to continue.')
            return False
        try:
            if h.project is None or h.loaded_paths != h.paths:
                if h.is_demo and h.dissolution_path:
                    project = widgets.run_task(self, 'Opening the demo', identification.load_solid_demo)
                elif h.is_demo:
                    project = widgets.run_task(self, 'Opening the demo', identification.load_demo)
                else:
                    if h.dissolution_path and h.dissolution_decimal[0] != h.dissolution_path:
                        decimal = widgets.ask_decimal_mark(self, h.dissolution_path)     # a file found beside the measurement file
                        if decimal is None:
                            return False
                        h.dissolution_decimal = (h.dissolution_path, decimal)

                    if h.export_contents and h.export_contents != file_contents(h.replicate_paths):
                        h.forget_export_answers()        # the same name, but another content

                    def work(paths=list(h.paths), amap=h.autosampler_path, diss=h.dissolution_path, diss_decimal=h.dissolution_decimal[1],
                             session=(h.instrument_day or {}).get('key'), names=dict(h.name_edits),
                             windows=dict(h.spectral_windows), left_out=dict(h.calibration_choices)):
                        details = {}
                        measured = [x for x in paths if x != diss]
                        readings, notes = importers.load_files(measured, autosampler_path=amap, details=details,
                                                          session=session, names=names, profile=h.export_profile,
                                                          unit=h.export_unit, decimal=h.export_decimal)
                        importers.check_sample_names(readings, bool(amap))
                        project = core.make_project(readings, measured, warnings=notes,
                                                    source_comparison=details)
                        if diss:
                            project.extra_fields[dissolution_files.DISSOLUTION_KEY] = dissolution_files.read_dissolution_file(diss, decimal=diss_decimal)
                        db = next((x for x in measured if winlab_db.is_instrument_database(x)), None)
                        if windows and db and session is not None:
                            spectra.reapply_spectral_windows(project, db, session, windows)
                        if db and session is not None:
                            calibration.reapply(project, left_out)
                        return project
                    project = widgets.run_task(self, 'Reading the file', work)
                if h.is_demo:
                    calibration.reapply(project, h.calibration_choices)
                if h.is_demo and h.spectral_windows:
                    grids = spectra.demo_instrument_data(project)[1]
                    for channel, window in h.spectral_windows.items():
                        if channel in grids:
                            spectra.apply_spectral_window(project, grids[channel], channel, window)
                h.set_project(project)
                h.fresh_project = True
                h.loaded_paths = list(h.paths)
            h.check_identification(self)
            return True
        except vendor_exports.VendorLayoutUnknown as exc:
            described = widgets.describe_export(self, exc.path, exc.rows)
            if described is None:
                return False
            h.export_profile = described
            h.export_contents = file_contents(h.replicate_paths)
            return self.validatePage()
        except vendor_exports.VendorUnitMissing as exc:
            unit = widgets.ask_export_unit(self, exc.path, exc.examples)
            if unit is None:
                return False
            h.export_unit = unit
            h.export_contents = file_contents(h.replicate_paths)
            return self.validatePage()
        except vendor_exports.VendorDecimalUnclear as exc:
            mark = widgets.ask_export_decimal(self, exc.path, exc.example)
            if mark is None:
                return False
            h.export_decimal = mark
            h.export_contents = file_contents(h.replicate_paths)
            return self.validatePage()
        except Exception as exc:
            name = Path(h.replicate_paths[0]).name if h.replicate_paths else 'this file'
            widgets.ui.warn(self, f'Plasmatti cannot use {name}', exc)
            return False

    def nextId(self):
        return self.host.route(after=IMPORT)


# --------------------------------------------------------------------------
# 2. Questions (only when needed)
# --------------------------------------------------------------------------

class QuestionsPage(Page):
    """Step 2: the questions Plasmatti needs answered about the measurements of the run."""
    def __init__(self):
        super().__init__()
        self.setTitle(step_title(QUESTIONS))
        self.setSubTitle('Plasmatti needs your answer.')
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Answer the questions, then click Next.', 'Instructions for Step 2', QUESTIONS_HELP)
        self.panel = widgets.QuestionsPanel(lambda: self.project, self._set_project)
        v.addWidget(self.panel, 1)

    def _set_project(self, project, report):
        self.host.set_project(project, report)
        self.completeChanged.emit()

    def initializePage(self):
        self.panel.show_report(self.host.report)
        self._subtitle()

    def _subtitle(self):
        ready = bool(self.host.report and self.host.report['ready'])
        self.setSubTitle('There are no questions. Click Next.' if ready else 'Plasmatti needs your answer.')

    def isComplete(self):
        self._subtitle()
        return bool(self.host.report and self.host.report['ready'])

    def nextId(self):
        return self.host.route(after=QUESTIONS)


# --------------------------------------------------------------------------
# 3. Preparation (only when needed)
# --------------------------------------------------------------------------

class PreparationPage(Page):
    """Step 3: how the samples were prepared (dilution, mass, volume) and the reporting unit."""
    def __init__(self):
        super().__init__()
        self.setTitle(step_title(PREPARATION))
        self.setSubTitle('Tell Plasmatti how the samples were prepared and in which unit to report them.')
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Answer the questions, then click Next.', 'Instructions for Step 3', PREPARATION_HELP)
        self.panel = widgets.PreparationPanel()
        self.panel.changed.connect(self.completeChanged.emit)
        v.addWidget(self.panel, 1)

    def initializePage(self):
        # Display only: nothing in the project changes until validatePage.
        self.panel.load(self.project)

    def isComplete(self):
        return self.panel.complete()

    def validatePage(self):
        if not self.panel.commit('Analyst (Preparation page)'):
            return False
        self.host.set_project(self.panel.committed_project)
        return True

    def nextId(self):
        return RULES


# --------------------------------------------------------------------------
# 4. Calculation rules
# --------------------------------------------------------------------------

class RulesPage(Page):
    """Step 4: the calculation rules."""
    def __init__(self):
        super().__init__()
        self.setTitle(step_title(RULES))
        self.setSubTitle('How the results are calculated. The defaults are already selected.')
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Check the rules, then click Next.', 'Instructions for Step 4', widgets.RULES_HELP)
        self.panel = widgets.RulesPanel()
        self.panel.limits_added.connect(self.panel_changed)
        v.addWidget(self.panel, 1)

    def panel_changed(self):
        """The limits or the calibration were changed in this step."""
        self.host.set_project(self.panel.project)
        self.host.calibration_choices = calibration.choices(self.panel.project)

    def initializePage(self):
        h = self.host
        self.panel.load(self.project)

    def validatePage(self):
        h = self.host
        try:
            draft = self.panel.commit()
        except Exception as exc:
            widgets.ui.warn(self, 'The rules cannot be used', exc)
            return False
        h.set_project(draft)
        h.fresh_project = False
        if self.panel.method_source_changed:
            h.check_identification(self)
        return True

    def nextId(self):
        return RESULTS


# --------------------------------------------------------------------------
# 5. Results
# --------------------------------------------------------------------------

def _esc(text):
    import html as _html
    return _html.escape(str(text))


screen_category = core.screen_category
SCREEN_LABELS = core.SCREEN_LABELS
CATEGORY_COLORS = core.CATEGORY_COLORS


def grouped_standard_checks(checks, tolerance=None, group_from=3):
    """Plain lines (HTML-escaped) for the standard checks. When one standard reading is off for several
    elements at once (the same vial: same level, same measurement), that is one line with the elements listed."""
    import html as _html
    tol = 100 * (core.STANDARD_CHECK_TOLERANCE if tolerance is None else tolerance)
    groups = defaultdict(list)
    for c in checks:
        for k, when in enumerate(('before', 'after')):
            pct = c[when + '_pct']
            if abs(pct) > tol:
                seq = (c.get('sequences') or [None, None])[k]
                groups[(c['level'], when, seq)].append((c['element'], pct))
    lines, covered = [], set()
    for (level, when, seq), items in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0][0], kv[0][1])):
        if len(items) < group_from:
            continue
        lo, hi = min(p for _, p in items), max(p for _, p in items)
        size = (f'{abs(hi):.0f} to {abs(lo):.0f} % too low' if hi < 0 else f'{lo:.0f} to {hi:.0f} % too high' if lo > 0 else
                f'between {lo:+.0f} and {hi:+.0f} % wrong')
        where = f' (measurement {seq})' if seq is not None else ''
        lines.append(f'The {level:g} mg/L standard {when} the samples{where} was {size} for {len(items)} elements: '
                     f'{_html.escape(wording.names(sorted(e for e, _ in items)))}. Probably there was one problem with this solution.')
        covered.update((e, level, when) for e, _ in items)
    for c in checks:
        rest = [when for when in ('before', 'after') if abs(c[when + '_pct']) > tol
                and (c['element'], c['level'], when) not in covered]
        if rest:
            lines.append(_html.escape(f'{c["channel"]}: {wording.standard_check_sentence(c)}'))
    return lines


def plain_block_reason(r, analysis):
    """One plain sentence for why a result was not calculated (None for a low/high decision)."""
    notes = ' '.join(r.notes)
    if 'BOUNDARY_REVIEW' in notes:
        return None
    if 'Instrument value/units unavailable' in notes:
        reason = f'The measurement file has no values for {r.channel}'
    elif 'not measured for this sample' in notes:
        reason = f'{r.channel} was not measured for this sample'
    else:
        reason = (r.notes[-1] if r.notes else 'The calculation could not be completed').rstrip('.')
    other = next((n for n in r.notes if n.startswith('Another wavelength was not used') or
                  n.startswith(f'No other wavelength of {r.element} has usable standards')), '')
    if other and other.rstrip('.') != reason:
        reason += '. ' + other.rstrip('.')
    if any(w_.startswith(f'{r.element}: no complete valid standard pairs') for w_ in getattr(analysis, 'warnings', []) or []) \
            or any(n.startswith(f'{r.element}: no complete valid standard pairs') for n in analysis.notes):
        reason += f'. No wavelength of {r.element} has a usable standard'
    return reason


def lim_text(r):
    """The limit as shown: a limit calculated for one solid sample is rounded like the results."""
    if r.dl is None:
        return '-'
    if r.limit_policy == 'sample_specific' and r.mass_used_g is not None:
        try:
            uf = core.unit_choices('Solid').get(r.units, 1.0)
        except Exception:
            uf = 1.0
        return core.format_sample_limit(r.dl, uf)
    return widgets.numeric_text(r.dl)


def _enough_digits(numbers, calculate, target, at_least=4):
    """The numbers as texts with so many digits that a reader who puts them into `calculate` gets `target` (a text made
    by the second function of `target`)."""
    want, show = target
    for n in range(at_least, 13):
        texts = [f'{x:.{n}g}' for x in numbers]
        try:
            if show(calculate(*[float(t) for t in texts])) == want:
                return texts
        except (ValueError, ZeroDivisionError, OverflowError):
            break
    return [f'{x:.10g}' for x in numbers]


def explanation_steps(r):
    """How one result was calculated: a list of short sentences. A reader with a calculator gets the same numbers."""
    def tidy(x, n=4):
        return f'{x:.{n}g}'
    steps = []
    reps = r.raw_replicates or []
    ok = 'BLOCKED' not in r.flags and r.report_value is not None
    kept = [reps[i - 1] for i in r.kept_indices] if reps and r.kept_indices else reps
    removed = list(r.rejected_indices)
    mean_used = sum(kept) / len(kept) if removed and kept else r.original_mean
    has_mean = isinstance(mean_used, (int, float)) and math.isfinite(mean_used)
    if not ok:
        if reps:
            steps.append(f'The instrument measured {wording.names([tidy(x) for x in reps])} mg/L.')
        return steps
    drift = any(n.startswith(core.DRIFT_NOTE_START) for n in r.notes)
    both = any('both sides of the low standard' in n for n in r.notes)
    c = r.solution_mg_l if r.solution_mg_l is not None else r.corrected_mean_mg_l
    factor = r.applied_dilution * (r.volume_ml / r.mass_used_g if r.mass_used_g else 1)
    unit_factor = r.report_value / (c * factor) if c * factor else 1.0

    def shown(x):
        return core.format_report(x, uf=unit_factor if unit_factor else 1.0)
    want = shown(r.report_value)
    line, first = r.cal_slope is not None, r.blank is not None
    # one set of digits for every number of the calculation
    numbers = [mean_used, r.blank or 0.0, r.cal_intercept or 0.0, r.cal_slope if line else (r.standard_factor or 1.0)]
    if drift:
        def solution(m, b, a, f):
            return m / f - b
    else:
        def solution(m, b, a, f):
            return (m - b - a) / f
    if has_mean and not both:
        m, b, a, f = _enough_digits(numbers, lambda *x: solution(*x) * factor * unit_factor, (want, shown))
        for n in range(4, 13):                 # the value after the blank and the solution, with enough digits as well
            y = f'{float(m) - float(b):.{n}g}'
            if drift or shown((float(y) - float(a)) / float(f) * factor * unit_factor) == want:
                break
        for n in range(4, 13):
            cc = f'{c:.{n}g}'
            if shown(float(cc) * factor * unit_factor) == want:
                break
    else:
        m, b, a, f, y, cc = tidy(mean_used) if has_mean else '', tidy(r.blank or 0), '', '', '', tidy(c, 6)
    if reps:
        text = f'The instrument measured {wording.names([tidy(x) for x in reps])} mg/L.'
        steps.append(text + ('' if removed or not has_mean else f' The mean is {m} mg/L.'))
        if removed:
            who = f'Replicate{"" if len(removed) == 1 else "s"} {wording.names(removed)} {"was" if len(removed) == 1 else "were"} removed'
            by_hand = next((n for n in r.notes if n.startswith('Excluded by the analyst')), '')
            reason = re.search(r'\((.+)\); ', by_hand)
            how = (' by hand' + (f' ({reason[1]})' if reason else '')) if by_hand else f' by {core.replicate_test_name(r.replicate_rule)}'
            steps.append(f'{who}{how}. The mean of the others is {m} mg/L.')
        else:
            by_hand = next((n for n in r.notes if n.startswith('All replicates used by the analyst')), '')
            reason = re.search(r'\((.+)\); ', by_hand)
            steps.append(f'All replicates are used, chosen by hand ({reason[1]}).' if reason else 'No replicate was removed.')
    elif has_mean:
        steps.append(f'The file gives only the average, {m} mg/L.')
    if r.correction_model == 'instrument':
        steps.append('The result of the instrument is used without a correction.')
    elif drift:
        steps.append(f'There is no standard of {r.element}, so the value was corrected with the drift solution, and the sample blank '
                     f'was subtracted. {m} \u00f7 {f} \u2212 {b} = {cc} mg/L')
    elif both:
        if first:
            steps.append(f'The sample blank, {b} mg/L, was subtracted from each replicate.')
        steps.append('The replicates lie on both sides of the low standard, so each one was corrected separately. The mean of the '
                     f'corrected values is {cc} mg/L.')
    else:
        if first:
            steps.append(f'The sample blank, {b} mg/L, was subtracted. This gives {y} mg/L.')
        what = 'with the standards' if line else f'with the {r.standard_level:g} mg/L standard' if r.standard_level else 'with the standard'
        top = f'({y} \u2212 {a})' if float(a) > 0 else f'({y} + {a.lstrip("-")})' if float(a) < 0 else y
        steps.append(f'The value was corrected {what}. {top} \u00f7 {f} = {cc} mg/L')
    if r.mass_used_g:
        steps.append(f'The sample was solid. {cc} mg/L \u00d7 {r.volume_ml:g} mL \u00f7 {r.mass_used_g:.6g} g'
                     + (f' \u00d7 {r.applied_dilution:g} (dilution factor)' if r.applied_dilution != 1 else '')
                     + f' = {want} {r.units}')
    elif r.applied_dilution != 1:
        steps.append(f'The sample was diluted, and the dilution factor is {r.applied_dilution:g}. {cc} \u00d7 {r.applied_dilution:g} = {want} {r.units}')
    else:
        steps.append('The sample was not diluted, so this is the result.')
    if r.units.startswith(('mg/kg', 'g/kg', '%', '\u00b5g/kg', 'mg/100')) and not r.mass_used_g:
        steps = [x.replace('mg/L', 'mg/kg') for x in steps]           # calibrated with solid standards
        steps.append('The instrument was calibrated with solid standards, so no mass or volume is needed.')
    return steps


def explanation_notes(r):
    """What a reader must know about a result besides its calculation."""
    out = []
    for n in r.notes:
        if n.startswith('Calculated on '):
            out.append(word_report._other_wavelength_text(r))
        elif n.startswith('The run has a sample blank on one side'):
            out.append('There was only one sample blank, so the same value was subtracted from all samples.' if 'one side of the samples only'
                       in n else '')
        elif n.startswith('Standards were measured on one side'):
            out.append('The standards were measured on one side of this sample only, so changes during the run were not corrected.')
        elif n.startswith('The standard blank ') and 'were corrected with' in n:
            out.append(n)
        elif n.startswith('The dilutions differ'):
            out.append(n)
    if r.dilution_note:
        out.append(r.dilution_note)
    return [x for x in dict.fromkeys(out) if x]


def result_explanation(r, rsd_limit=3.0):
    """How one result was calculated, in short numbered steps (HTML)."""
    import html
    e = html.escape
    element, wavelength, view = core.split_channel(r.channel) if r.channel else (r.element, '', '')
    head = (f'<p style="font-size:16px; font-weight:700; margin:0;">{e(r.report_name)}, {e(r.element)}</p>'
            f'<p style="margin:2px 0 8px 0; color:#475569;">Wavelength {e(wavelength)} nm'
            + (f', {e(view)}' if view and not view.startswith('unknown') else '') + '</p>')
    blocked = 'BLOCKED' in r.flags
    sd = '' if r.sd_display in ('', core.NO_SD) else f' (SD {e(r.sd_display)})'
    head += f'<p style="font-size:15px; margin:0;"><b>{"Not calculated" if blocked else e(r.reported) + " " + e(r.units)}</b>{sd}</p>'
    if blocked:
        status = (plain_block_reason(r, type('A', (), {'notes': []})()) or 'Choose the low or the high standard above.').rstrip('.') + '.'
    else:
        status = wording.status_text(r) + '.'
        if status == 'No limit.':
            status = 'You have not added a limit for this wavelength.'
        elif status.startswith('Below the limit (') and status.endswith(').'):
            status = status[:-1] + f', so it is shown as {r.reported}.'
    head += f'<p style="margin:3px 0 8px 0;">{e(status)}</p>'
    steps = explanation_steps(r)
    body = ('<p style="font-weight:700; margin:0;">How it was calculated</p><ol style="margin:4px 0 8px -18px;">'
            + ''.join(f'<li style="margin:3px 0;">{e(x)}</li>' for x in steps) + '</ol>') if steps and not blocked else ''
    notes = ''.join(f'<p style="color:#475569; margin:4px 0;">{e(x)}</p>' for x in explanation_notes(r))
    place = f'Measurement {r.sequence}' + (f', tray position {r.position}' if r.position is not None else '')
    if r.sample_id != r.report_name:
        place += f', name in the file "{r.sample_id}"'
    if r.source:
        place += f', file "{Path(r.source).name}"'
    return head + body + notes + f'<p style="color:#475569; margin:8px 0 0 0;">{e(place)}</p>'


RESULTS_HELP = (
    '## What to do here\n'
    'Click a result to see how it was calculated. If there is an orange line at the top, click it and read what to check. Then '
    'click Next.\n'
    '## The colors\n'
    '| White | The result is above the limit, or there is no limit.\n'
    '| Gray | The result is below the limit.\n'
    '| Orange | The result needs attention.\n'
    '| Red | The result was not calculated.\n'
    '## The marks\n'
    '| \u2191 | The result is above the highest standard. If you have no other dilution of the sample, dilute it and measure it again.\n'
    '| \u2020 | A standard was more than 10 % wrong, so the result may be less accurate.\n'
    '| \u2021 | The sample blank was not close to zero (without correction), or the sample blanks before and after the sample were '
    'different. The result may be less accurate.\n'
    '| \u2605 | The sample was measured with several dilutions, and Plasmatti recommends this one.\n'
    '## How can I change something?\n'
    'Click a step on the left, for example "3. Samples", and change your answer. To choose the replicates of one result, click the '
    'result and then "Choose the replicates".\n'
    '## The buttons at the bottom\n'
    '| Save project | Save everything and continue later.\n'
    '| Choice of wavelengths | See which wavelength was used for each element, and why.\n'
    '| Plots | See the replicates and the standards as plots.')
EXPORT_HELP = (
    '## What to do here\n'
    '1. Check the folder. Usually it is the folder of your measurement file. Click "Browse" to choose another one.\n'
    '2. Click "Export". Plasmatti makes a new folder with five files. Your own files are never changed, and earlier results are '
    'never overwritten.\n'
    '## Which file do I need?\n'
    '| To check the results | ICP results - review.xlsx\n'
    '| To share the results | ICP results - report.xlsx\n'
    '| To see how a result was calculated | Detailed explanations.docx\n'
    '| To see all numbers in tables | Detailed calculations.xlsx\n'
    '| To continue later | Project.plasmatti.json\n'
    'To continue later, open the project file in Step 1 with "Open saved project". This also works if the instrument files were '
    'moved.\n'
    '## If the files cannot be saved\n'
    'Windows sometimes does not allow a program to write in a folder. Choose another folder, for example the Desktop.')
# --------------------------------------------------------------------------
# Plots of the data behind the results
# --------------------------------------------------------------------------

PLOT_BLUE, PLOT_ORANGE, PLOT_GREEN, PLOT_RED, PLOT_GRAY = '#1D4ED8', '#C2410C', '#15803D', '#B91C1C', '#64748B'
PLOT_LEVEL_COLORS = ['#1D4ED8', '#C2410C', '#15803D', '#7C3AED', '#0E7490', '#A16207']

def nice_ticks(lo, hi, count=6):
    """Round tick values between lo and hi."""
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return [lo]
    raw = (hi - lo) / max(1, count)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step) * step
    out, x = [], first
    while x <= hi + step * 1e-9 and len(out) < 50:
        out.append(0.0 if abs(x) < step * 1e-9 else x)
        x += step
    return out

def tick_text(v):
    """A number for an axis label, for example 0.5 or 200,000."""
    if v == 0:
        return '0'
    a = abs(v)
    if 1e3 <= a < 1e9 and abs(v - round(v)) < 1e-9 * a:
        return f'{v:,.0f}'
    return f'{v:.3g}' if a < 1e-3 or a >= 1e9 else f'{v:.6g}'

class XYPlot(QWidget):
    """A small plot drawn with QPainter: points and lines, hover for the values.
        Wheel zooms around the cursor, drag moves the view, double-click shows everything."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.title = ''
        self.xlabel = ''
        self.ylabel = ''
        self.series = []
        self.empty_text = ''
        self._view = None
        self._drag = None
        self._hits = []
        self.x_range, self.y_zero, self.whole_x = None, False, False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 220)

    def set_plot(self, title, xlabel, ylabel, series, empty_text='No data to show.', x_range=None, y_zero=False, whole_x=False):
        """series: dicts with label, points [(x, y, tooltip)], color, line (True/False/'dash'/'dot'),
            marker ('o', 's', 'x' or None), filled (True/False). x_range: the x values to show; y_zero: the axis starts at
            zero; whole_x: only whole numbers on the x axis."""
        self.x_range, self.y_zero, self.whole_x = x_range, y_zero, whole_x
        self.title, self.xlabel, self.ylabel = title, xlabel, ylabel
        self.series = [s for s in series if s.get('points')]
        self.empty_text = empty_text
        self._view = None
        self.update()

    def limits(self):
        xs = [p[0] for s in self.series for p in s['points'] if p[0] is not None and math.isfinite(p[0])]
        ys = [p[1] for s in self.series for p in s['points'] if p[1] is not None and math.isfinite(p[1])]
        if not xs or not ys:
            return None
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if self.x_range:
            x0, x1 = self.x_range
        if self.y_zero:
            y0, y1 = min(0.0, y0), max(0.0, y1)
        if x1 == x0:
            x0, x1 = x0 - (abs(x0) or 1) * .1, x1 + (abs(x1) or 1) * .1
        if y1 == y0:
            y0, y1 = y0 - (abs(y0) or 1) * .1, y1 + (abs(y1) or 1) * .1
        px, py = (x1 - x0) * .06, (y1 - y0) * .08
        return [x0 - px, x1 + px, y0 - (py if y0 < 0 or not self.y_zero else 0), y1 + py]

    def x_ticks(self, view):
        ticks = nice_ticks(view[0], view[1])
        if not self.whole_x:
            return ticks
        whole = [t for t in ticks if abs(t - round(t)) < 1e-9]
        return whole if len(whole) > 1 or view[1] - view[0] < 1 else list(range(math.ceil(view[0]), math.floor(view[1]) + 1))

    def legend_layout(self):
        """Legend entries in rows above the plot: [(x, y, series)], and the height they take."""
        from PySide6.QtGui import QFontMetrics
        fm = QFontMetrics(self.font())
        top = 34 if self.title else 10
        x, y, out = 78, top, []
        for s in (s for s in self.series if s.get('label')):
            w_ = fm.horizontalAdvance(s['label']) + 46
            if x + w_ > self.width() - 10 and x > 78:
                x, y = 78, y + 18
            out.append((x, y, s))
            x += w_
        return out, (y - top + 22 if out else 0)

    def frame(self):
        top = (34 if self.title else 14) + self.legend_layout()[1]
        return QRectF(78, top, max(10, self.width() - 78 - 18), max(10, self.height() - top - 58))

    def to_px(self, x, y, view, r):
        return QPointF(r.left() + (x - view[0]) / (view[1] - view[0]) * r.width(),
                       r.bottom() - (y - view[2]) / (view[3] - view[2]) * r.height())

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor('#FFFFFF'))
        view = self._view or self.limits()
        if self.title:
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(8, 6, self.width() - 16, 22), Qt.AlignLeft | Qt.AlignVCenter, self.title)
            f.setBold(False)
            p.setFont(f)
        if view is None:
            p.setPen(QColor(PLOT_GRAY))
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.empty_text)
            p.end()
            return
        r = self.frame()
        p.setPen(QPen(QColor('#E2E8F0'), 1))
        for t in self.x_ticks(view):
            q = self.to_px(t, view[2], view, r)
            p.drawLine(QPointF(q.x(), r.top()), QPointF(q.x(), r.bottom()))
        for t in nice_ticks(view[2], view[3]):
            q = self.to_px(view[0], t, view, r)
            p.drawLine(QPointF(r.left(), q.y()), QPointF(r.right(), q.y()))
        p.setPen(QPen(QColor('#334155'), 1))
        p.drawRect(r)
        for t in self.x_ticks(view):
            q = self.to_px(t, view[2], view, r)
            p.drawText(QRectF(q.x() - 40, r.bottom() + 4, 80, 16), Qt.AlignHCenter | Qt.AlignTop, tick_text(t))
        for t in nice_ticks(view[2], view[3]):
            q = self.to_px(view[0], t, view, r)
            p.drawText(QRectF(r.left() - 76, q.y() - 8, 70, 16), Qt.AlignRight | Qt.AlignVCenter, tick_text(t))
        p.drawText(QRectF(r.left(), r.bottom() + 22, r.width(), 18), Qt.AlignHCenter, self.xlabel)
        p.save()
        p.translate(14, r.center().y())
        p.rotate(-90)
        p.drawText(QRectF(-r.height() / 2, -10, r.height(), 18), Qt.AlignHCenter, self.ylabel)
        p.restore()
        p.setClipRect(r)
        self._hits = []
        for s in self.series:
            color = QColor(s.get('color', PLOT_BLUE))
            pts = [(x, y, tip) for x, y, tip in s['points'] if x is not None and y is not None
                   and math.isfinite(x) and math.isfinite(y)]
            line = s.get('line')
            if line and len(pts) > 1:
                pen = QPen(color, 1.6)
                if line == 'dash':
                    pen.setStyle(Qt.DashLine)
                elif line == 'dot':
                    pen.setStyle(Qt.DotLine)
                p.setPen(pen)
                path = QPainterPath(self.to_px(pts[0][0], pts[0][1], view, r))
                for x, y, _ in pts[1:]:
                    path.lineTo(self.to_px(x, y, view, r))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            marker = s.get('marker')
            for x, y, tip in pts:
                q = self.to_px(x, y, view, r)
                if tip:
                    self._hits.append((q, tip))
                if not marker:
                    continue
                p.setPen(QPen(color, 1.6))
                p.setBrush(QBrush(color) if s.get('filled', True) else QBrush(QColor('#FFFFFF')))
                self.draw_marker(p, marker, q, 4.5)
        self.draw_overlay(p, view, r)
        p.setClipping(False)
        for x0, y0, s in self.legend_layout()[0]:
            y = y0 + 9
            color = QColor(s.get('color', PLOT_BLUE))
            pen = QPen(color, 1.6)
            if s.get('line') == 'dash':
                pen.setStyle(Qt.DashLine)
            elif s.get('line') == 'dot':
                pen.setStyle(Qt.DotLine)
            p.setPen(pen)
            if s.get('line'):
                p.drawLine(QPointF(x0, y), QPointF(x0 + 22, y))
            if s.get('marker'):
                p.setPen(QPen(color, 1.6))
                p.setBrush(QBrush(color) if s.get('filled', True) else QBrush(QColor('#FFFFFF')))
                self.draw_marker(p, s['marker'], QPointF(x0 + 11, y), 3.5)
            p.setPen(QColor('#0F172A'))
            p.drawText(QRectF(x0 + 28, y - 8, 400, 16), Qt.AlignLeft | Qt.AlignVCenter, s['label'])
        p.end()

    def draw_overlay(self, p, view, r):
        """Drawn over the series inside the plot frame (nothing here; see SpectrumPlot)."""

    @staticmethod
    def draw_marker(p, marker, q, size):
        if marker == 's':
            p.drawRect(QRectF(q.x() - size, q.y() - size, 2 * size, 2 * size))
        elif marker == 'x':
            p.drawLine(QPointF(q.x() - size, q.y() - size), QPointF(q.x() + size, q.y() + size))
            p.drawLine(QPointF(q.x() - size, q.y() + size), QPointF(q.x() + size, q.y() - size))
        elif marker == 'd':
            path = QPainterPath(QPointF(q.x(), q.y() - size * 1.25))
            path.lineTo(QPointF(q.x() + size, q.y()))
            path.lineTo(QPointF(q.x(), q.y() + size * 1.25))
            path.lineTo(QPointF(q.x() - size, q.y()))
            path.closeSubpath()
            p.drawPath(path)
        else:
            p.drawEllipse(q, size, size)

    def zoom(self, kx, ky, cx=None, cy=None):
        view = self._view or self.limits()
        if view is None:
            return
        cx = (view[0] + view[1]) / 2 if cx is None else cx
        cy = (view[2] + view[3]) / 2 if cy is None else cy
        self._view = [cx - (cx - view[0]) * kx, cx + (view[1] - cx) * kx, cy - (cy - view[2]) * ky, cy + (view[3] - cy) * ky]
        self.update()

    def wheelEvent(self, event):
        # wheel: both axes; Shift: only the vertical axis; Ctrl: only the horizontal axis
        view = self._view or self.limits()
        if view is None:
            return
        r = self.frame()
        pos = event.position()
        fx = min(1, max(0, (pos.x() - r.left()) / r.width()))
        fy = min(1, max(0, (r.bottom() - pos.y()) / r.height()))
        delta = event.angleDelta().y() or event.angleDelta().x()
        k = 0.8 if delta > 0 else 1.25
        mods = event.modifiers()
        kx = 1.0 if mods & Qt.ShiftModifier else k
        ky = 1.0 if mods & Qt.ControlModifier else k
        self.zoom(kx, ky, view[0] + fx * (view[1] - view[0]), view[2] + fy * (view[3] - view[2]))
        event.accept()

    def keyPressEvent(self, event):
        # + / - zoom, up / down zoom the vertical axis, 0 or Home shows everything
        key = event.key()
        if key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom(0.8, 0.8)
        elif key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.zoom(1.25, 1.25)
        elif key == Qt.Key_Up:
            self.zoom(1.0, 0.8)
        elif key == Qt.Key_Down:
            self.zoom(1.0, 1.25)
        elif key in (Qt.Key_0, Qt.Key_Home):
            self._view = None
            self.update()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def mousePressEvent(self, event):
        self.setFocus()
        self._drag = (event.position(), list(self._view or self.limits() or [0, 1, 0, 1]))
        self.grabMouse()

    def mouseReleaseEvent(self, _event):
        if self._drag is not None:
            self.releaseMouse()
        self._drag = None

    def mouseDoubleClickEvent(self, _event):
        self._view = None
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag is not None and event.buttons():
            start, view = self._drag
            r = self.frame()
            dx = (pos.x() - start.x()) / r.width() * (view[1] - view[0])
            dy = (pos.y() - start.y()) / r.height() * (view[3] - view[2])
            self._view = [view[0] - dx, view[1] - dx, view[2] + dy, view[3] + dy]
            self.update()
            return
        near = min(self._hits, key=lambda h: (h[0].x() - pos.x()) ** 2 + (h[0].y() - pos.y()) ** 2, default=None)
        if near and (near[0].x() - pos.x()) ** 2 + (near[0].y() - pos.y()) ** 2 <= 64:
            QToolTip.showText(event.globalPosition().toPoint(), near[1], self)
        else:
            QToolTip.hideText()

class SpectrumPlot(XYPlot):
    """An emission spectrum with the integration window: the shaded peak area with its two
        edges on the curve and the two background correction points (BGC) joined by the straight background line. All four are dragged
        along the curve and may sit between two measured points (0.01 point); the arrow keys move the marker last
        used by one point (Shift: 10, Ctrl: 0.1). A label on the peak gives the net intensity and, while dragging,
        its change since the drag started."""

    HANDLES = ('start', 'end', 'left', 'right')
    # WinLab32's words: the "Peak Area" algorithm sums the measured points between the two peak area markers
    # ("Points Per Peak" in the method); BGC1 and BGC2 are the background correction points, either one on either side.
    NAMES = {'start': 'Peak', 'end': 'Peak', 'left': 'Background', 'right': 'Background'}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.xs = []                # wavelength of every point of the grid
        self.curve = []             # the spectrum the window is drawn on (mean of the replicates shown)
        self.window = None          # {'start', 'end', 'left', 'right'}: positions in points
        self.on_window = None       # called with (window, finished) while dragging and at the end
        self.hover = None
        self.reference = None
        self.last = 'end'
        self.calibration = None     # called with a window, returns {'points', 'line', 'low', 'high'}
        self._inset = None
        self._handle = None
        self._drag_net = None
        self._grips = {}
        self.setFocusPolicy(Qt.StrongFocus)

    def set_window(self, xs, curve, window, reference=None):
        """reference: the instrument's own window, drawn faintly when the window shown differs from it."""
        self.xs, self.curve, self.window = list(xs), list(curve), dict(window) if window else None
        self.reference = dict(reference) if reference else None
        self.update()

    def wl(self, pos):
        """Wavelength at a position in points (between two points too)."""
        if len(self.xs) < 2:
            return self.xs[0] if self.xs else 0.0
        return self.xs[0] + pos * (self.xs[1] - self.xs[0])

    def draw_overlay(self, p, view, r):
        self._grips = {}
        w = self.window
        if not w or not self.curve or not self.xs:
            return
        val = lambda pos: spectra.spectrum_value(self.curve, pos)
        pt = lambda pos, y: self.to_px(self.wl(pos), y, view, r)
        y0, y1 = val(w['left']), val(w['right'])
        def base(pos):
            return y0 if w['right'] == w['left'] else y0 + (y1 - y0) * (pos - w['left']) / (w['right'] - w['left'])
        inner = [i for i in range(int(math.floor(w['start'])) + 1, int(math.ceil(w['end']))) if w['start'] < i < w['end']]
        along = [w['start']] + inner + [w['end']]
        path = QPainterPath(pt(along[0], val(along[0])))
        for pos in along[1:]:
            path.lineTo(pt(pos, val(pos)))
        for pos in reversed(along):
            path.lineTo(pt(pos, base(pos)))
        path.closeSubpath()
        fill = QColor(PLOT_BLUE)
        fill.setAlpha(55)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawPath(path)
        p.setPen(QPen(QColor(PLOT_RED), 2))
        p.drawLine(pt(w['left'], y0), pt(w['right'], y1))
        ref = self.reference
        if ref and any(abs(ref[k] - w[k]) > 1e-9 for k in self.HANDLES):
            # where the instrument's own points are: faint, so the analyst sees both
            faint = QColor(PLOT_GRAY)
            faint.setAlpha(150)
            pen = QPen(faint, 1.2, Qt.DashLine)
            p.setPen(pen)
            p.drawLine(pt(ref['left'], val(ref['left'])), pt(ref['right'], val(ref['right'])))
            for name in self.HANDLES:
                if abs(ref[name] - w[name]) <= 1e-9:
                    continue
                q = pt(ref[name], val(ref[name]))
                p.setPen(QPen(faint, 1.5))
                p.setBrush(QColor(255, 255, 255, 200))
                if name in ('left', 'right'):
                    p.drawRect(QRectF(q.x() - 5, q.y() - 5, 10, 10))
                else:
                    p.drawEllipse(q, 5, 5)
                p.drawText(QRectF(q.x() - 45, q.y() + 8, 90, 14), Qt.AlignCenter, 'instrument')
        for name in self.HANDLES:
            q = pt(w[name], val(w[name]))
            hot = self.hover == name or self._handle == name
            c = QColor(PLOT_RED if name in ('left', 'right') else PLOT_BLUE)
            if not r.adjusted(-1, -1, 1, 1).contains(q):
                # outside the view: an arrow at the edge shows where it is
                x = min(max(q.x(), r.left() + 8), r.right() - 8)
                y = min(max(q.y(), r.top() + 8), r.bottom() - 8)
                arrow = QPainterPath()
                if q.x() < r.left() or q.x() > r.right():
                    d = -1 if q.x() < r.left() else 1
                    arrow.moveTo(x + 7 * d, y)
                    arrow.lineTo(x - 5 * d, y - 6)
                    arrow.lineTo(x - 5 * d, y + 6)
                else:
                    d = -1 if q.y() < r.top() else 1
                    arrow.moveTo(x, y + 7 * d)
                    arrow.lineTo(x - 6, y - 5 * d)
                    arrow.lineTo(x + 6, y - 5 * d)
                arrow.closeSubpath()
                p.fillPath(arrow, c)
                continue
            p.setPen(QPen(QColor('#FFFFFF'), 2))
            p.setBrush(c.darker(125) if hot else c)
            if name in ('left', 'right'):
                size = 7 if hot else 5.5
                p.drawRect(QRectF(q.x() - size, q.y() - size, 2 * size, 2 * size))
            else:
                p.drawEllipse(q, 8 if hot else 6, 8 if hot else 6)
            self._grips[name] = q
            p.setPen(c.darker(115))
            p.drawText(QRectF(q.x() - 45, q.y() - 26, 90, 16), Qt.AlignCenter, self.NAMES[name])
        p.setBrush(Qt.NoBrush)
        self.draw_inset(p, r)
        self.draw_label(p, view, r, val, pt)

    def draw_inset(self, p, r):
        """The calibration with the window shown, as a small plot in the top right corner: the standards (mean net
            intensity of their replicates), the line refitted on them, r, and how the standards read back on that line.
            It follows a drag, so the effect of a window on the calibration is seen while it is moved."""
        if not self.calibration:
            return
        cal = self.calibration(self.window)
        if not cal or len(cal['points']) < 2:
            return
        a, b, rr = cal['line']
        fm = p.fontMetrics()
        foot = f'r = {rr:.5f}   standards {cal["low"]:.1f} to {cal["high"]:.1f} %'
        width = max(230, fm.horizontalAdvance(foot) + 20, fm.horizontalAdvance('Calibration with these points') + 20)
        box = QRectF(r.right() - width - 6, r.top() + 6, width, 170)
        self._inset = box
        p.setPen(QPen(QColor('#94A3B8'), 1))
        p.setBrush(QColor(255, 255, 255, 240))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QColor('#0F172A'))
        p.drawText(QRectF(box.left(), box.top() + 3, box.width(), fm.height()), Qt.AlignCenter, 'Calibration with these points')
        p.drawText(QRectF(box.left(), box.bottom() - fm.height() - 3, box.width(), fm.height()), Qt.AlignCenter, foot)
        area = QRectF(box.left() + 12, box.top() + fm.height() + 8, box.width() - 24, box.height() - 2 * fm.height() - 18)
        xs = [x for x, _ in cal['points']]; ys = [y for _, y in cal['points']]
        x0, x1 = min(0.0, min(xs)), max(xs) * 1.05 or 1.0
        y0 = min(0.0, min(ys), a); y1 = max(ys + [a + b * x1]) * 1.05 or 1.0
        q = lambda x, y: QPointF(area.left() + (x - x0) / (x1 - x0) * area.width(),
                                area.bottom() - (y - y0) / (y1 - y0) * area.height())
        p.setPen(QPen(QColor('#CBD5E1'), 1))
        p.drawLine(QPointF(area.left(), area.bottom()), QPointF(area.right(), area.bottom()))
        p.drawLine(QPointF(area.left(), area.top()), QPointF(area.left(), area.bottom()))
        p.setPen(QPen(QColor(PLOT_BLUE), 1.4))
        p.drawLine(q(x0, a + b * x0), q(x1, a + b * x1))
        p.setBrush(QColor(PLOT_ORANGE)); p.setPen(QPen(QColor(PLOT_ORANGE), 1))
        for x, y in cal['points']:
            p.drawEllipse(q(x, y), 3.2, 3.2)
        p.setBrush(Qt.NoBrush)

    def draw_label(self, p, view, r, val, pt):
        """Net intensity on the plot, where it does not cover the curve or a marker."""
        w = self.window
        net = spectra.window_net(self.curve, w)
        lines = [f'Peak intensity {net:,.0f}' if abs(net) >= 1000 else f'Peak intensity {net:.4g}']
        if self._handle and self._drag_net:
            lines.append(f'{100 * (net - self._drag_net) / abs(self._drag_net):+.2f} % since you started to move it')
        fm = p.fontMetrics()
        width = max(fm.horizontalAdvance(t) for t in lines) + 16
        height = fm.height() * len(lines) + 8
        apex = max(range(int(math.ceil(w['start'])), int(math.floor(w['end'])) + 1) or [int(w['start'])],
                   key=lambda i: self.curve[min(i, len(self.curve) - 1)])
        a = pt(apex, val(apex))
        taken = [QRectF(q.x() - 46, q.y() - 28, 92, 40) for q in self._grips.values()]
        if self._inset is not None:
            taken.append(self._inset)
        trace = [pt(i, self.curve[i]) for i in range(len(self.curve))]
        def crosses(box):
            for q0, q1 in zip(trace, trace[1:]):
                if max(q0.x(), q1.x()) < box.left() or min(q0.x(), q1.x()) > box.right():
                    continue
                for f in (0.0, 0.25, 0.5, 0.75, 1.0):
                    x, y = q0.x() + (q1.x() - q0.x()) * f, q0.y() + (q1.y() - q0.y()) * f
                    if box.contains(QPointF(x, y)):
                        return True
            return False
        places = [(a.x() + 16, a.y() - height / 2), (a.x() - width - 16, a.y() - height / 2),
                  (a.x() - width / 2, a.y() - height - 14), (a.x() + 16, a.y() + 10), (a.x() - width - 16, a.y() + 10)]
        places += [(x, y) for y in range(int(r.top() + 6), int(r.bottom() - height), 18)
                   for x in (r.right() - width - 6, r.left() + 6)]
        box = None
        for x, y in places:
            cand = QRectF(min(max(x, r.left() + 4), r.right() - width - 4), min(max(y, r.top() + 4), r.bottom() - height - 4),
                          width, height)
            if not crosses(cand) and not any(cand.intersects(t) for t in taken):
                box = cand
                break
        box = box or QRectF(r.right() - width - 6, r.top() + 6, width, height)
        p.setPen(QPen(QColor(PLOT_BLUE), 1))
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QColor('#0F172A'))
        y = box.top() + 4
        for t in lines:
            p.drawText(QRectF(box.left(), y, box.width(), fm.height()), Qt.AlignCenter, t)
            y += fm.height()
        p.setBrush(Qt.NoBrush)

    def handle_at(self, pos):
        near = [(n, (q.x() - pos.x()) ** 2 + (q.y() - pos.y()) ** 2) for n, q in self._grips.items()]
        near = [x for x in near if x[1] <= 196]
        return min(near, key=lambda x: x[1])[0] if near else None

    def position_at(self, x_px):
        """Position in points under the pointer, to 0.01 point."""
        view = self._view or self.limits()
        r = self.frame()
        if not view or len(self.xs) < 2:
            return None
        wl = view[0] + (x_px - r.left()) / r.width() * (view[1] - view[0])
        return round((wl - self.xs[0]) / (self.xs[1] - self.xs[0]), 2)

    def moved(self, name, pos):
        """The window with one marker moved to pos, kept in order: left < start <= end < right."""
        w = dict(self.window)
        n = len(self.xs) - 1
        gap = 0.01
        if name == 'start':
            w['start'] = max(w['left'] + gap, min(pos, w['end']))
        elif name == 'end':
            w['end'] = min(w['right'] - gap, max(pos, w['start']))
        elif name == 'left':
            w['left'] = max(0.0, min(pos, w['start'] - gap))
        else:
            w['right'] = min(float(n), max(pos, w['end'] + gap))
        return w                # only the moved marker changes; the others keep their exact positions

    def mousePressEvent(self, event):
        name = self.handle_at(event.position()) if self.on_window else None
        if name:
            self.setFocus()
            self._handle = self.last = name
            self._drag_net = spectra.window_net(self.curve, self.window)
            self.grabMouse()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._handle:
            pos = self.position_at(event.position().x())
            if pos is None:
                return
            w = self.moved(self._handle, pos)
            if w != self.window:
                self.window = w
                self.update()
                self.on_window(dict(w), False)
            return
        name = self.handle_at(event.position()) if self.on_window else None
        if name != self.hover:
            self.hover = name
            self.setCursor(Qt.SizeHorCursor if name else Qt.ArrowCursor)
            self.update()
        if name:
            QToolTip.showText(event.globalPosition().toPoint(),
                              f'{self.NAMES[name]}: {self.wl(self.window[name]):.4f} nm (point {self.window[name]:.2f})\n'
                              'Drag along the curve, or use ← → (Shift: 10 points, Ctrl: 0.1 point)', self)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._handle:
            self.releaseMouse()
            self._handle = None
            self._drag_net = None
            self.update()
            self.on_window(dict(self.window), True)
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1.0, Qt.Key_Right: 1.0}.get(event.key())
        if step is None or not self.window or not self.on_window:
            super().keyPressEvent(event)
            return
        mods = event.modifiers()
        step *= 10 if mods & Qt.ShiftModifier else (0.1 if mods & Qt.ControlModifier else 1)
        name = self.hover if self.hover in self.HANDLES else self.last
        w = self.moved(name, round(self.window[name] + step, 6))
        self.last = name
        if w != self.window:
            self.window = w
            self.update()
            self.on_window(dict(w), True)
        event.accept()

SPECTRA_HELP = (
    '## What you see\n'
    'For each replicate, the instrument measures a small spectrum around the wavelength. The blue area is the peak. The two red '
    'points show the background, and the red line between them is subtracted from the peak. The dotted green line shows the '
    'wavelength.\n'
    'All solutions use the same points at one wavelength.\n'
    '## What to check\n'
    'Look at some samples. The two red points should be on the flat background and not on another peak. Usually you do not need to '
    'change anything.\n'
    '## When can I move a point?\n'
    'Move a red point if it is on the peak of another element, because then the result is too low. Put it on a flat place close to '
    'the peak. The place must also be flat for the blanks and the standards.\n'
    'Decide from the spectrum and not from the result. Another wavelength of the element is often a better choice.\n'
    '## How to move a point\n'
    'Drag it with the mouse, or click it and use the arrow keys. Hold Ctrl for smaller steps and Shift for larger steps.\n'
    'Nothing changes in the results until you click "Use for all samples".\n'
    '## The buttons\n'
    '| Find the peak automatically | Plasmatti finds the peak in the standards and moves the points.\n'
    '| Reset the points | Move the points back to the places that the instrument used.\n'
    '| Use for all samples | Plasmatti calculates all solutions at this wavelength again, also the calibration and the standards. The '
    'exported files say which points you used.\n'
    '| Undo | Use the values of the instrument again.')


class AdvancedToolsDialog(QDialog):
    """The window "Plots": the data behind the results. Only "Use for all samples" in the tab Spectra changes results."""

    def __init__(self, parent, project, analysis, element=None, sequence=None, adopt=None):
        """adopt: called with a change, a function that changes a project (Use for all samples). The host
            applies it to its project as it is at that moment (the window is not modal, so the project can have changed
            since the dialog opened) and returns (project, analysis) as they are afterwards. Without it, the Spectra
            tab cannot change a result."""
        super().__init__(parent)
        self.adopt = adopt
        self.setWindowTitle('Plots')
        self.resize(1180, 780)
        self.project, self.analysis = project, analysis
        _, _, self.model = explanations.calculation_model(project, analysis)
        self.elements = {e['element']: e for e in self.model['elements']}
        v = QVBoxLayout(self)
        note = QLabel('Point at a symbol to see its value. Zoom with the mouse wheel, drag to move the plot, and double-click to see '
                      'everything again.')
        note.setWordWrap(True)
        v.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(QLabel('Element'))
        self.element_box = QComboBox()
        for e in self.elements:
            chosen = self.elements[e]['chosen']
            self.element_box.addItem(f'{e}   ({chosen})' if chosen else f'{e}   (no wavelength chosen)', e)
        row.addWidget(self.element_box)
        row.addStretch(1)
        v.addLayout(row)
        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)
        # Replicates
        rep = QWidget()
        rl = QHBoxLayout(rep)
        self.rep_list = QListWidget()
        self.rep_list.setMaximumWidth(330)
        rl.addWidget(self.rep_list)
        right = QVBoxLayout()
        self.rep_plot = XYPlot()
        right.addWidget(self.rep_plot, 1)
        self.rep_text = QLabel('')
        self.rep_text.setWordWrap(True)
        right.addWidget(self.rep_text)
        rl.addLayout(right, 1)
        self.tabs.addTab(rep, 'Replicates')
        # Spectra
        spe = QWidget()
        sl = QVBoxLayout(spe)
        widgets.help_row(sl, self, 'Usually you do not need to change anything here. Check that the two red points are on the flat '
                         'background.', 'Instructions for the spectra', SPECTRA_HELP)
        top = QHBoxLayout()
        top.addWidget(QLabel('Wavelength'))
        self.spec_channel = QComboBox()
        self.spec_channel.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.spec_channel.setMinimumWidth(220)
        top.addWidget(self.spec_channel)
        top.addSpacing(16)
        top.addWidget(QLabel('Show also'))
        self.spec_blank = QCheckBox('Sample blank')
        self.spec_blank.setChecked(True)
        self.spec_std = QCheckBox('Highest calibration standard')
        self.spec_std.setChecked(False)     # often far taller than a sample's peak
        top.addWidget(self.spec_blank)
        top.addWidget(self.spec_std)
        top.addStretch(1)
        self.spec_found = QPushButton('Find the peak automatically')
        top.addWidget(self.spec_found)
        self.spec_reset = QPushButton('Reset the points')
        top.addWidget(self.spec_reset)
        sl.addLayout(top)
        act = QHBoxLayout()
        self.spec_state = QLabel('')
        self.spec_state.setWordWrap(True)
        act.addWidget(self.spec_state, 1)
        self.spec_apply = QPushButton('Use for all samples')
        self.spec_undo = QPushButton('Undo')
        act.addWidget(self.spec_apply)
        act.addWidget(self.spec_undo)
        mid = QHBoxLayout()
        self.spec_list = QListWidget()
        self.spec_list.setMaximumWidth(330)
        mid.addWidget(self.spec_list)
        self.spec_plot = SpectrumPlot()
        mid.addWidget(self.spec_plot, 1)
        sl.addLayout(mid, 1)
        self.spec_text = QLabel('')
        self.spec_text.setWordWrap(True)
        self.spec_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sl.addWidget(self.spec_text)
        sl.addLayout(act)
        self.spec_tab = spe
        # only when the measurement file contains them (the demos show invented ones)
        self.has_instrument_data = bool(identification.made_up_spectra(project)
                                        or ((project.source_comparison or {}).get('instrument_session') or {}).get('path'))
        if self.has_instrument_data:
            self.tabs.addTab(spe, 'Spectra')
        self.spectra = None          # {wavelength: grid} of the instrument database, read when first shown
        self.windows = {}            # {wavelength: window}: the window shown (nothing is applied)
        self.start_windows = {}      # {wavelength: (window, median difference from the instrument, the instrument's own)}
        # Correction
        cor = QWidget()
        cl = QVBoxLayout(cor)
        self.cor_plot = XYPlot()
        cl.addWidget(self.cor_plot, 1)
        self.cor_text = QLabel('')
        self.cor_text.setWordWrap(True)
        cl.addWidget(self.cor_text)
        self.tabs.addTab(cor, 'Standards')
        # Drift
        dr = QWidget()
        dl = QVBoxLayout(dr)
        self.drift_plot = XYPlot()
        self.blank_plot = XYPlot()
        dl.addWidget(self.drift_plot, 3)
        dl.addWidget(self.blank_plot, 2)
        self.drift_text = QLabel('')
        self.drift_text.setWordWrap(True)
        dl.addWidget(self.drift_text)
        self.tabs.addTab(dr, 'Changes during the run')
        # Instrument calibration
        cal = QWidget()
        kl = QHBoxLayout(cal)
        self.cal_list = QListWidget()
        self.cal_list.setMinimumWidth(360)
        self.cal_list.setMaximumWidth(440)
        kl.addWidget(self.cal_list)
        right = QVBoxLayout()
        self.cal_samples = QCheckBox('Show my samples')
        self.cal_samples.setChecked(True)
        right.addWidget(self.cal_samples)
        self.cal_plot = XYPlot()
        right.addWidget(self.cal_plot, 3)
        self.cal_table = QTableWidget(0, 5)
        self.cal_table.setHorizontalHeaderLabels(['Standard (mg/L)', 'Intensity', 'Calculated (mg/L)', 'Recovery (%)', 'Remark'])
        self.cal_table.verticalHeader().setVisible(False)
        self.cal_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.cal_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.cal_table.setMaximumHeight(170)
        right.addWidget(self.cal_table, 1)
        self.cal_text = QLabel('')
        self.cal_text.setWordWrap(True)
        right.addWidget(self.cal_text)
        kl.addLayout(right, 1)
        if self.has_instrument_data:
            self.tabs.addTab(cal, 'Instrument calibration')
        self.cal_tab = cal
        self.curves = None
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self.element_box.currentIndexChanged.connect(self.show_element)
        self.rep_list.currentRowChanged.connect(self.show_replicates)
        self.cal_list.currentRowChanged.connect(self.show_curve)
        self.cal_samples.toggled.connect(lambda *_: self.show_curve(self.cal_list.currentRow()))
        self.tabs.currentChanged.connect(self.tab_shown)
        self.spec_channel.currentIndexChanged.connect(self.fill_spectra_list)
        self.spec_list.currentRowChanged.connect(lambda *_: self.show_spectrum())
        self.spec_blank.toggled.connect(lambda *_: self.show_spectrum())
        self.spec_std.toggled.connect(lambda *_: self.show_spectrum())
        self.spec_reset.clicked.connect(self.reset_window)
        self.spec_found.clicked.connect(self.find_window)
        self.spec_apply.clicked.connect(self.apply_window)
        self.spec_undo.clicked.connect(self.undo_window)
        self.spec_plot.on_window = self.window_moved
        if element in self.elements:
            self.element_box.setCurrentIndex(list(self.elements).index(element))
        self.show_element()
        if sequence is not None:
            for i, r in enumerate(self.rep_rows):
                if r.sequence == sequence:
                    self.rep_list.setCurrentRow(i)

    def element(self):
        return self.elements.get(self.element_box.currentData()) or {}

    def show_element(self, *_):
        el = self.element()
        self.rep_rows = [r for r, _, _ in el.get('results', [])]
        names = Counter(r.report_name or r.sample_id for r in self.rep_rows)
        self.rep_list.blockSignals(True)
        self.rep_list.clear()
        for r in self.rep_rows:
            name = r.report_name or r.sample_id
            self.rep_list.addItem(name + (f'   (measurement {r.sequence})' if names[name] > 1 else ''))
            self.rep_list.item(self.rep_list.count() - 1).setToolTip(f'Measurement {r.sequence}')
        self.rep_list.blockSignals(False)
        if self.rep_rows:
            self.rep_list.setCurrentRow(0)
        else:
            self.rep_plot.set_plot('', '', '', [], 'No result for this element.')
            self.rep_text.setText('')
        self.show_correction()
        self.show_drift()
        if self.curves is not None:
            self.fill_curves()
        if self.spectra is not None:
            self.fill_spectra_channels()

    def tab_shown(self, i):
        widget = self.tabs.widget(i)
        if widget is self.cal_tab:
            if self.curves is None:
                self.load_calibration()
            else:
                self.show_curve(self.cal_list.currentRow())
        elif widget is self.spec_tab:
            self.load_spectra()

    # ---- Spectra ---------------------------------------------------------
    def load_spectra(self):
        if self.spectra is not None:
            return
        day = (self.project.source_comparison or {}).get('instrument_session') or {}
        self.spectra = {}
        message = ''
        if identification.made_up_spectra(self.project):
            self.spectra = self.demo_data()[1]
        elif not day.get('path'):
            message = 'The file contains no spectra.'
        elif not Path(day['path']).is_file():
            message = f'Plasmatti cannot find the file {Path(day["path"]).name} any more.'
        else:
            try:
                self.spectra = widgets.run_task(self, 'Reading the spectra', lambda: spectra.instrument_spectra(day['path'], day['key']))
            except Exception as exc:
                message = f'The spectra cannot be read. {exc}'
        for widget in (self.spec_channel, self.spec_list, self.spec_blank, self.spec_std, self.spec_reset, self.spec_found):
            widget.setEnabled(bool(self.spectra))
        for widget in (self.spec_apply, self.spec_undo, self.spec_state):
            widget.setVisible(bool(self.spectra))
        self.spec_list.setVisible(bool(self.spectra))
        if not self.spectra:
            self.spec_plot.set_plot('', '', '', [], message or 'The file contains no spectra for this session.')
            self.spec_plot.set_window([], [], None)
            self.spec_text.setText(message)
            return
        self.fill_spectra_channels()

    def demo_data(self):
        if getattr(self, '_demo_data', None) is None:
            self._demo_data = spectra.demo_instrument_data(self.project)
        return self._demo_data

    def fill_spectra_channels(self):
        el = self.element()
        chosen = el.get('chosen')
        channels = [c for c in sorted(self.spectra or {}) if core.split_channel(c)[0] == el.get('element')] if self.spectra else []
        self.spec_channel.blockSignals(True)
        self.spec_channel.clear()
        for c in channels:
            self.spec_channel.addItem(c + ('   (used)' if c == chosen else ''), c)
        if chosen in channels:
            self.spec_channel.setCurrentIndex(channels.index(chosen))
        self.spec_channel.blockSignals(False)
        self.fill_spectra_list()

    def spectra_grid(self):
        return (self.spectra or {}).get(self.spec_channel.currentData())

    def window_for(self, channel):
        if channel not in self.start_windows:
            grid = self.spectra[channel]
            def find():
                own = spectra.instrument_window(grid)
                if own and own['exact']:
                    return dict(own['window']), 0.0, True
                return spectra.closest_window(grid) + (False,)
            self.start_windows[channel] = widgets.run_task(self, 'Reading the spectra', find)
        applied = ((self.project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).get(channel)
        if channel not in self.windows and applied:
            self.windows[channel] = dict(applied['window'])
        elif channel not in self.windows and self.start_windows[channel][0]:
            self.windows[channel] = dict(self.start_windows[channel][0])
        return self.windows.get(channel)

    def fill_spectra_list(self, *_):
        grid = self.spectra_grid()
        self.spec_list.blockSignals(True)
        self.spec_list.clear()
        self.spec_rows = []          # the measurement of every row; None for a heading
        if grid:
            roles = {a.sequence: a.role for a in self.project.assignments.values()} if self.project.assignments else {}
            firsts = {}
            for sp in grid['spectra']:
                firsts.setdefault(sp['measurement'], sp)
            calibration = [sp for sp in firsts.values() if sp['type'] not in (0, None)]
            run = [sp for sp in firsts.values() if sp['type'] in (0, None)]
            tint = QColor('#EAF2FF')
            for title, group, is_cal in (('Calibration', calibration, True), ('This session', run, False)):
                if not group:
                    continue
                head = QListWidgetItem(title)
                font = head.font()
                font.setBold(True)
                head.setFont(font)
                head.setFlags(Qt.NoItemFlags)
                head.setForeground(QColor('#0F172A'))
                self.spec_list.addItem(head)
                self.spec_rows.append(None)
                for sp in group:
                    kind = '' if is_cal else roles.get(sp['measurement'], '')
                    item = QListWidgetItem(f'   {sp.get("shown", sp["measurement"])}   {sp["name"]}' +
                                           (f'   ({kind.lower()})' if kind else ''))
                    if is_cal:
                        item.setBackground(tint)
                    self.spec_list.addItem(item)
                    self.spec_rows.append(sp['measurement'])
        self.spec_list.blockSignals(False)
        want = getattr(self, 'rep_rows', None)
        current = self.rep_rows[self.rep_list.currentRow()].sequence if want and 0 <= self.rep_list.currentRow() < len(want) else None
        if current is not None and current in self.spec_rows:
            row = self.spec_rows.index(current)
        else:
            row = next((i for i, m in enumerate(self.spec_rows) if m is not None and firsts[m]['type'] in (0, None)),
                       next((i for i, m in enumerate(self.spec_rows) if m is not None), -1)) if grid else -1
        if grid:
            self.window_for(self.spec_channel.currentData())
        self.spec_list.setCurrentRow(row)
        if row < 0:
            self.spec_plot.set_plot('', '', '', [], 'The file contains no spectra for this element.')
            self.spec_plot.set_window([], [], None)
            self.spec_text.setText('')

    def show_spectrum(self, keep_view=False):
        grid = self.spectra_grid()
        row = self.spec_list.currentRow()
        if not grid or not 0 <= row < len(self.spec_rows) or self.spec_rows[row] is None:
            return
        channel = self.spec_channel.currentData()
        measurement = self.spec_rows[row]
        xs = [grid['start'] + i * grid['step'] for i in range(grid['points'])]
        mine = [sp for sp in grid['spectra'] if sp['measurement'] == measurement]
        blues = ['#1D4ED8', '#2563EB', '#3B82F6', '#60A5FA', '#93C5FD']
        name = mine[0]['name'] if mine else ''
        def pts(sp, label):
            return [(x, y, f'{label}: {x:.4f} nm, intensity {y:,.0f}') for x, y in zip(xs, sp['values'])]
        series = [{'label': name if k == 0 else '', 'points': pts(sp, f'{name}, replicate {sp["replicate"]}'),
                   'color': blues[k % len(blues)], 'line': True} for k, sp in enumerate(mine)]
        roles = {a.sequence: a.role for a in self.project.assignments.values()} if self.project.assignments else {}
        if self.spec_blank.isChecked():
            blanks = [sp for sp in grid['spectra'] if roles.get(sp['measurement']) in ('Sample blank', 'Both blanks')
                      and sp['measurement'] != measurement]
            if blanks:
                near = min({sp['measurement'] for sp in blanks}, key=lambda m: abs(m - measurement))
                sp = next(sp for sp in blanks if sp['measurement'] == near)
                series.append({'label': f'{sp["name"]} (sample blank)', 'color': PLOT_GRAY,
                               'line': 'dash', 'points': pts(sp, sp['name'])})
        if self.spec_std.isChecked():
            stds = [x for x in grid.get('standards', []) if x['used'] and x['conc'] is not None]
            if stds:
                top = max(stds, key=lambda x: x['conc'])
                sp = next((sp for sp in grid['spectra'] if sp['mean'] == top['mean'] and sp['measurement'] != measurement), None)
                if sp:
                    series.append({'label': f'{sp["name"]} (calibration standard)', 'color': PLOT_ORANGE,
                                   'line': 'dash', 'points': pts(sp, sp['name'])})
        nominal = grid.get('nominal')
        if nominal is not None:
            ys = [p[1] for s_ in series for p in s_['points']]
            series.append({'label': f'{nominal:g} nm', 'color': PLOT_GREEN, 'line': 'dot',
                           'points': [(nominal, min(ys), ''), (nominal, max(ys), '')]})
        view = self.spec_plot._view if keep_view else None
        self.spec_plot.set_plot(f'{name}, {channel}' + ('   (invented data)' if self.project.demo else ''),
                                'Wavelength (nm)', 'Intensity', series)
        self.spec_plot._view = view
        curve = [sum(sp['values'][i] for sp in mine) / len(mine) for i in range(grid['points'])] if mine else []
        own = self.start_windows.get(channel) or (None, None, False)
        shown_curve = mine[0]['curve'] if mine else None
        stds_of = [x for x in grid.get('standards', []) if x['used'] and x['conc'] is not None]
        curve_id = shown_curve if any(x['curve'] == shown_curve for x in stds_of) else (stds_of[0]['curve'] if stds_of else None)

        def calibration(win, grid=grid, curve_id=curve_id):
            nets = defaultdict(list)
            for sp_ in grid['spectra']:
                nets[sp_['mean']].append(spectra.window_net(sp_['values'], win))
            pts_ = [(x['conc'], sum(nets[x['mean']]) / len(nets[x['mean']])) for x in grid.get('standards', [])
                    if x['curve'] == curve_id and x['used'] and nets.get(x['mean']) and x['conc'] is not None]
            lines, _ = spectra.window_concentrations(grid, win)
            if curve_id not in lines or len(pts_) < 2:
                return None
            a_, b_, r_ = lines[curve_id]
            back = [100 * ((y - a_) / b_) / c for c, y in pts_ if c > 0 and b_]
            if not back:
                return None
            return {'points': pts_, 'line': (a_, b_, r_ or 0.0), 'low': min(back), 'high': max(back)}
        self.spec_plot.calibration = calibration
        self.spec_plot.set_window(xs, curve, self.windows.get(channel), own[0] if own[2] else None)
        self.describe_window()

    def window_moved(self, window, finished):
        channel = self.spec_channel.currentData()
        if channel:
            self.windows[channel] = dict(window)
            self.describe_window()

    def find_window(self):
        grid, channel = self.spectra_grid(), self.spec_channel.currentData()
        found = spectra.found_window(grid) if grid else None
        if not found:
            widgets.ui.info(self, 'Find the peak automatically', 'No clear peak was found, so the points were not moved.')
            return
        self.windows[channel] = found
        self.show_spectrum(keep_view=True)

    def reset_window(self):
        channel = self.spec_channel.currentData()
        start = (self.start_windows.get(channel) or (None,))[0]
        if start:
            self.windows[channel] = dict(start)
            self.show_spectrum(keep_view=True)

    def describe_window(self):
        grid = self.spectra_grid()
        channel = self.spec_channel.currentData()
        win = self.windows.get(channel)
        row = self.spec_list.currentRow()
        if not grid or not win or not 0 <= row < len(self.spec_rows) or self.spec_rows[row] is None:
            self.spec_text.setText('No window could be placed on this wavelength.' if grid else '')
            return
        measurement = self.spec_rows[row]
        mine = [sp for sp in grid['spectra'] if sp['measurement'] == measurement]

        def number(x):
            return f'{x:,.0f}' if abs(x) >= 1000 else f'{x:.4g}'
        text = ''
        nets = [spectra.window_net(sp['values'], win) for sp in mine]
        inst = [sp['net'] for sp in mine if sp['net'] is not None]
        if nets:
            text = f'Peak intensity {number(sum(nets) / len(nets))}' + (f' (instrument {number(sum(inst) / len(inst))})' if inst else '') + '. '
            c = spectra.window_concentrations(grid, win)[1].get(measurement)
            ic = mine[0]['instrument_conc']
            if c is not None:
                text += (f'Concentration {c:.4g} mg/L' + (f' (instrument {ic:.4g} mg/L)' if ic is not None else '')
                         + ', before the correction with the blanks and standards. ')
        start = self.start_windows.get(channel) or (None, None, False)
        if not start[2] and start[1] is not None:
            text += (f'The points of the instrument are not known exactly at this wavelength. These points give almost the same values '
                     f'(difference {100 * start[1]:.2f} %). ')
        if identification.made_up_spectra(self.project):
            text += 'The spectra of the demo are invented.'
            if channel == spectra.DEMO_INTERFERED_CHANNEL:
                text += ' Here, copper has a peak next to this wavelength, and one background point is close to it.'
        self.spec_text.setText(text)
        self.show_apply_state()

    def show_apply_state(self):
        channel = self.spec_channel.currentData()
        applied = ((self.project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).get(channel)
        win = self.windows.get(channel)
        same = bool(applied) and applied['window'] == win
        if applied:
            try:
                when = _dt.datetime.fromisoformat(applied['time']).astimezone().strftime('%d %b %Y, %H:%M')
            except (ValueError, TypeError):
                when = str(applied.get('time', ''))[:16]
            text = f'The results use the points that you chose ({when}).' + ('' if same else ' You moved the points again.')
        else:
            text = 'The results use the values of the instrument.'
        self.spec_state.setText(text)
        self.spec_apply.setEnabled(bool(win) and self.adopt is not None and not same)
        self.spec_undo.setEnabled(bool(applied) and self.adopt is not None)

    def refresh_after_change(self, project, analysis):
        self.project, self.analysis = project, analysis
        _, _, self.model = explanations.calculation_model(project, analysis)
        self.elements = {e['element']: e for e in self.model['elements']}
        channel, row = self.spec_channel.currentData(), self.spec_list.currentRow()
        self.show_element()
        for i in range(self.spec_channel.count()):
            if self.spec_channel.itemData(i) == channel:
                self.spec_channel.setCurrentIndex(i)
        if 0 <= row < self.spec_list.count():
            self.spec_list.setCurrentRow(row)
        self.show_spectrum(keep_view=True)

    def apply_window(self):
        grid, channel = self.spectra_grid(), self.spec_channel.currentData()
        win = self.windows.get(channel)
        if not grid or not win or self.adopt is None:
            return
        if not widgets.ui.ask(self, 'Use for all samples', f'Do you want to use these points for all solutions at {channel}?\n\nPlasmatti '
                              'calculates them again, also the calibration and the standards. Your file is not changed, and you can undo it.'):
            return
        done = {}

        def change(project):
            done['record'] = spectra.apply_spectral_window(project, grid, channel, win)
        try:
            after = self.adopt(change)
        except Exception as exc:
            widgets.ui.warn(self, 'The points cannot be used', exc)
            return
        self.refresh_after_change(*after)
        record = done['record']
        kept = record['kept_instrument_values']
        n = len(record['original'])
        widgets.ui.info(self, 'Use for all samples', f'{n} measurement{" was" if n == 1 else "s were"} calculated again at {channel}.' +
                        (f' Measurement{"" if len(kept) == 1 else "s"} {", ".join(map(str, kept))} could not be calculated.' if kept else ''))

    def undo_window(self):
        channel = self.spec_channel.currentData()
        if self.adopt is None or not ((self.project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).get(channel):
            return
        try:
            after = self.adopt(lambda project: spectra.undo_spectral_window(project, channel))
        except Exception as exc:
            widgets.ui.warn(self, 'Undo is not possible', exc)
            return
        self.windows.pop(channel, None)
        self.refresh_after_change(*after)

    def show_replicates(self, row):
        if not 0 <= row < len(self.rep_rows):
            return
        r = self.rep_rows[row]
        kept, removed = [], []
        for i, x in enumerate(r.raw_replicates, 1):
            (removed if i in r.rejected_indices else kept).append((i, x, f'Replicate {i}: {x:.6g} mg/L' +
                                                                   (' (removed)' if i in r.rejected_indices else '')))
        series = [{'label': 'used', 'points': kept, 'color': PLOT_BLUE, 'marker': 'o'},
                  {'label': 'removed', 'points': removed, 'color': PLOT_RED, 'marker': 'x'}]
        vals = [x for _, x, _ in kept]
        n = len(r.raw_replicates)
        if vals:
            m = sum(vals) / len(vals)
            series.append({'label': 'mean', 'color': PLOT_GRAY, 'line': 'dash',
                           'points': [(0.6, m, ''), (n + 0.4, m, f'Mean {m:.6g} mg/L')]})
        self.rep_plot.set_plot(f'{r.report_name or r.sample_id}, {r.channel}', 'Replicate', 'Measured concentration (mg/L)', series,
                               'The file contains no replicates for this result.', whole_x=True)
        text = f'The scatter (RSD) is {r.rsd_final:.2f} %. ' if math.isfinite(r.rsd_final) else ''
        ids = r.rejected_indices
        text += (f'Replicate{"" if len(ids) == 1 else "s"} {wording.names(ids)} {"was" if len(ids) == 1 else "were"} removed. ' if ids else
                 'No replicate was removed. ')
        text += f'The result is {r.reported} {r.units}.' if r.category != 'blocked' else 'The result was not calculated.'
        self.rep_text.setText(text)

    def show_correction(self):
        el = self.element()
        chosen = el.get('chosen') or ''
        stds = el.get('standards', [])
        series = []
        for when, color, marker in (('before', PLOT_BLUE, 's'), ('after', PLOT_RED, 's')):
            pts = sorted((s['S'], s['level'], f'{s["level"]:g} mg/L standard {when} the samples: {s["S"]:.4g} mg/L measured')
                         for s in stds if s['when'] == when and s['S'] is not None)
            series.append({'label': f'standards {when} the samples', 'points': [(0.0, 0.0, '')] + pts if pts else [], 'color': color,
                           'marker': marker, 'line': True})
        top = max([s['level'] for s in stds] + [s['S'] for s in stds if s['S'] is not None] + [0])
        if top:
            series.append({'label': 'no correction', 'points': [(0, 0, ''), (top, top, '')],
                           'color': PLOT_GRAY, 'line': 'dot', 'marker': None})
        samples = []
        for r, _, _ in el.get('results', []):
            if r.corrected_mean_mg_l is None or r.blank is None:
                continue
            used = ([x for i, x in enumerate(r.raw_replicates, 1) if i not in r.rejected_indices]
                    if r.rejected_indices else None)
            raw = sum(used) / len(used) if used else r.original_mean
            if raw is None or not math.isfinite(raw):
                continue
            samples.append((raw - r.blank, r.corrected_mean_mg_l,
                            f'{r.report_name or r.sample_id}: {raw - r.blank:.4g} mg/L measured, {r.corrected_mean_mg_l:.4g} mg/L corrected'))
        series.append({'label': 'samples', 'points': samples, 'color': PLOT_GREEN, 'marker': 'o'})
        self.cor_plot.set_plot(chosen, 'Measured minus blank (mg/L)', 'Concentration (mg/L)', series, 'There are no standards for this element.')
        sides = {s['when'] for s in stds if s['S'] is not None}
        rule = self.project.settings.correction_model
        if not sides:
            text = ''
        elif sides == {'before', 'after'}:
            text = ('The blue line shows the standards before the samples, and the red line shows them after the samples. If the two lines are '
                    'far apart, the instrument changed a lot during the run. ')
            text += 'Each sample lies between the two lines.' if rule == 'two_point' else ''
        else:
            text = 'The line shows the standards. ' + ('Each sample lies on this line.' if rule == 'two_point' else '')
        if sides and rule == 'instrument':
            text += 'You chose "No correction", so the samples lie on the dotted line.'
        elif sides and rule in ('single_standard', 'candidates'):
            text += 'You chose "With the blank and one standard", so a sample can lie beside the lines.'
        self.cor_text.setText(text)

    def show_drift(self):
        el = self.element()
        stds = el.get('standards', [])
        series = []
        for i, level in enumerate(sorted({s['level'] for s in stds})):
            pts = sorted((s['seq'], s['pct'], f'{level:g} mg/L standard, measurement {s["seq"]}: {s["pct"]:+.1f} %')
                         for s in stds if s['level'] == level)
            series.append({'label': f'{level:g} mg/L standard', 'points': pts, 'line': True, 'marker': 's',
                           'color': PLOT_LEVEL_COLORS[i % len(PLOT_LEVEL_COLORS)]})
        blanks = [(s, b, f'Sample blank, measurement {s}: {b:.4g} mg/L') for s, b in el.get('blanks', []) if b is not None]
        seqs = [r.sequence for r, _, _ in el.get('results', [])]
        xs = [s['seq'] for s in stds] + seqs + [s for s, _, _ in blanks]
        whole = (min(xs), max(xs)) if xs else None              # both plots show the same measurements
        if stds:
            series.append({'label': '', 'points': [(whole[0], 0.0, ''), (whole[1], 0.0, '')], 'color': PLOT_GRAY,
                           'line': 'dot'})
        if seqs:
            series.append({'label': 'samples (only their place in the run)', 'color': PLOT_GREEN, 'marker': 'o', 'filled': False,
                           'points': [(r.sequence, 0.0, f'{r.report_name or r.sample_id}, measurement {r.sequence}')
                                      for r, _, _ in el.get('results', [])]})
        self.drift_plot.set_plot('Standards', 'Measurement', 'Difference from the known value (%)', series,
                                 'There are no standards for this element.', x_range=whole, whole_x=True)
        self.blank_plot.set_plot('Sample blanks', 'Measurement', 'Measured (mg/L)',
                                 [{'label': '', 'points': blanks, 'color': PLOT_BLUE, 'marker': 'o', 'line': True}],
                                 'There is no sample blank for this element.', x_range=whole, y_zero=True, whole_x=True)
        text = ('0 % means that a standard was measured correctly. If a line goes up or down, the instrument changed during the run. '
                if stds else '')
        if stds:
            text += ('You chose "No correction", so this change is not corrected.' if self.project.settings.correction_model == 'instrument' else
                     'Plasmatti corrects this change.' if {s['when'] for s in stds} == {'before', 'after'} else
                     'The standards were measured only on one side of the samples, so Plasmatti cannot correct this change.')
        self.drift_text.setText(text)

    def load_calibration(self):
        if self.curves is not None:
            return
        day = (self.project.source_comparison or {}).get('instrument_session') or {}
        self.curves = []
        self.cal_list.setVisible(bool(day.get('path')) or identification.made_up_spectra(self.project))
        if identification.made_up_spectra(self.project):
            self.curves = self.demo_data()[0]
        elif not day.get('path'):
            self.cal_text.setText('The file does not contain the calibration of the instrument.')
        elif not Path(day['path']).is_file():
            self.cal_text.setText(f'Plasmatti cannot find the file {Path(day["path"]).name} any more.')
        else:
            try:
                self.curves = widgets.run_task(self, 'Reading the calibration',
                                         lambda: spectra.instrument_calibration(day['path'], day['key']))
            except Exception as exc:
                self.cal_text.setText(f'The calibration cannot be read. {exc}')
        self.fill_curves()

    def fill_curves(self):
        el = self.element()
        chosen = el.get('chosen')
        self.cal_rows = [c for c in self.curves or [] if core.split_channel(c['channel'])[0] == el.get('element')]
        twice = Counter(c['channel'] for c in self.cal_rows)
        self.cal_list.blockSignals(True)
        self.cal_list.clear()
        for c in self.cal_rows:
            r = f'   r = {c["r"]:.5f}' if c['r'] is not None else ''
            when = c['time'].strftime('   %H:%M') if c['time'] and twice[c['channel']] > 1 else ''
            ck = spectra.calibration_check(c)
            mark = '   (no line)' if ck['no_line'] else ('   (check)' if ck['flags'] else '')
            self.cal_list.addItem(f'{c["channel"]}{r}{when}' + ('   (used)' if c['channel'] == chosen else '') + mark)
        self.cal_list.blockSignals(False)
        if self.cal_rows:
            pick = next((i for i, c in enumerate(self.cal_rows) if c['channel'] == chosen), 0)
            self.cal_list.setCurrentRow(pick)
            self.show_curve(pick)
        else:
            self.cal_plot.set_plot('', '', '', [], 'The file contains no calibration for this element.')
            self.cal_table.setRowCount(0)

    def show_curve(self, row):
        if not 0 <= row < len(getattr(self, 'cal_rows', [])):
            self.cal_table.setRowCount(0)
            return
        c = self.cal_rows[row]
        check = spectra.calibration_check(c)
        on_line = {id(p) for p, r in zip([p for p in c['points'] if p['used'] and p['conc'] is not None
                                         and p['intensity'] is not None], check['rows']) if r.get('on_line', True)}
        flagged = {id(p) for p, r in zip([p for p in c['points'] if p['used'] and p['conc'] is not None
                                          and p['intensity'] is not None], check['rows']) if r['flags']}
        def tip(p, extra=''):
            return (f'{p["conc"]:g} mg/L' + (' (calibration blank)' if p['blank'] else '') +
                    f': intensity {p["intensity"]:,.0f}' + extra)
        used = [(p['conc'], p['intensity'], tip(p)) for p in c['points'] if p['used'] and id(p) in on_line and id(p) not in flagged]
        marked = [(p['conc'], p['intensity'], tip(p, ' (see the table)')) for p in c['points'] if id(p) in flagged]
        off = [(p['conc'], p['intensity'], tip(p, ' (not used for the line)')) for p in c['points']
               if p['used'] and id(p) not in on_line and id(p) not in flagged]
        unused = [(p['conc'], p['intensity'], tip(p, ' (not used by the instrument)')) for p in c['points'] if not p['used']]
        if check['no_line']:
            used, off = [(p['conc'], p['intensity'], tip(p, ' (no line)')) for p in c['points'] if p['used']], []
        series = [{'label': 'calibration standards', 'points': used,
                   'color': PLOT_RED if check['no_line'] else PLOT_BLUE, 'marker': 'o'},
                  {'label': 'more than 10 % wrong', 'points': marked, 'color': PLOT_ORANGE, 'marker': 'o'},
                  {'label': 'not used for the line', 'points': off, 'color': PLOT_GRAY, 'marker': 'o', 'filled': False},
                  {'label': 'not used by the instrument', 'points': unused, 'color': PLOT_RED, 'marker': 'x'}]
        xs = [p['conc'] for p in c['points']]
        # without a line the instrument gives every sample 0 mg/L, so the samples are not drawn
        roles = {a.sequence: a.role for a in self.project.assignments.values()}
        mine = [s_ for s_ in c.get('samples') or [] if roles.get(s_['measurement']) == 'Sample']      # no blanks and standards
        samples = mine if self.cal_samples.isChecked() and not check['no_line'] else []
        chosen_seq = None
        if getattr(self, 'rep_rows', None) and 0 <= self.rep_list.currentRow() < len(self.rep_rows):
            chosen_seq = self.rep_rows[self.rep_list.currentRow()].sequence
        if c['linear'] and xs and c['slope']:
            top = max(xs)
            series.append({'label': 'calibration line', 'color': PLOT_GRAY, 'line': 'dash',
                           'points': [(x, c['intercept'] + c['slope'] * x, '') for x in (min(xs + [0]), top)]})
            far = max([s_['conc'] for s_ in samples] + [top])
            if far > top:
                series.append({'label': 'above the highest standard', 'color': PLOT_GRAY, 'line': 'dot',
                               'points': [(top, c['intercept'] + c['slope'] * top, ''), (far, c['intercept'] + c['slope'] * far, '')]})
        top_std = max(xs) if xs else None
        def stip(s_):
            return (f'{s_["name"]}: {s_["conc"]:.4g} mg/L, intensity {s_["intensity"]:,.0f}' +
                    (' (above the highest standard)' if top_std is not None and s_['conc'] > top_std else ''))
        series.append({'label': 'samples', 'color': PLOT_GREEN, 'marker': 'd', 'filled': False,
                       'points': [(s_['conc'], s_['intensity'], stip(s_)) for s_ in samples if s_['measurement'] != chosen_seq]})
        series.append({'label': 'selected sample', 'color': PLOT_GREEN, 'marker': 'd',
                       'points': [(s_['conc'], s_['intensity'], stip(s_)) for s_ in samples if s_['measurement'] == chosen_seq]})
        self.cal_plot.set_plot(c['channel'] + ('   (invented data)' if self.project.demo else ''),
                               'Concentration (mg/L)', 'Intensity', series)
        left = c.get('left_out') or []                      # the standards that the instrument did not use
        rows = []
        for r in check['rows']:
            remark = '. '.join(r['flags']) or ('Not used for the line' if not check['no_line'] and not r.get('on_line', True) else '')
            rows.append(([f'{r["conc"]:g}', f'{r["intensity"]:,.0f}' if abs(r['intensity']) >= 100 else f'{r["intensity"]:.4g}',
                          '' if r['back'] is None else f'{r["back"]:.4g}', '' if r['recovery'] is None else f'{r["recovery"]:.1f}', remark],
                         bool(r['flags'])))
        rows += [([x['name'], '', '', '', f'Not used by the instrument. {x["message"]}'], True) for x in left]
        self.cal_table.setRowCount(len(rows))
        for i, (cells, marked_) in enumerate(rows):
            for k, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if marked_:
                    item.setBackground(QColor('#FFF1E0'))
                self.cal_table.setItem(i, k, item)
        self.cal_table.resizeColumnsToContents()
        if check['no_line']:
            text = ['The instrument has no calibration line at this wavelength.'] + check['flags'] + ['Plasmatti does not use this wavelength.']
        elif c['linear'] and c['slope']:
            text = ['The instrument calculated all concentrations with this line.']
            if c['r'] is not None:
                text.append(f'Its correlation coefficient (r) is {c["r"]:.5f}.')
            text += check['flags']
            if check['few']:
                text.append(f'The line has only {check["few"]} standard{"" if check["few"] == 1 else "s"} above zero, so check it carefully.')
        else:
            text = ['The instrument used a curve that is not a straight line. Only its standards are shown.'] + check['flags']
        above = [s_ for s_ in mine if top_std is not None and s_['conc'] > top_std]
        if above and not check['no_line']:
            text.append(f'{len(above)} sample{" is" if len(above) == 1 else "s are"} above the highest standard ({top_std:g} mg/L).')
        if c.get('messages'):
            text.append('Message of the instrument: ' + ' '.join(m if m.endswith('.') else m + '.' for m in c['messages']))
        if not check['no_line'] and self.project.settings.correction_model != 'instrument':
            text.append('Plasmatti then corrects the concentrations with the standards measured with the samples.')
        text += [wording.calibration_sentence(r) + ' The plot shows the calibration of the instrument.'
                 for e, r in calibration.corrections(self.project).items() if e == core.split_channel(c['channel'])[0]]
        if identification.made_up_spectra(self.project):
            text.append('The calibration of the demo is invented.')
        self.cal_text.setText(' '.join(text))


class ResultsPage(Page):
    """Step 5: the results, with the decisions that are needed and the checks of the run."""
    COLS = ['Sample', 'Element', 'Result', 'SD', 'Unit', 'Status']

    def __init__(self):
        super().__init__()
        self.setTitle(step_title(RESULTS))
        self.setSubTitle('Check the results, then click Next to export them.')
        self.filter_key = 'all'
        self.decision_cards = []
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Click a result to see how it was calculated.', 'Instructions for Step 5', RESULTS_HELP)
        self.ident = widgets.banner('', 'warn')          # only shown when something is still open
        v.addWidget(self.ident)
        links = QHBoxLayout()
        self.questions_btn = QPushButton('Answer the questions')
        links.addWidget(self.questions_btn)
        links.addStretch(1)
        v.addLayout(links)
        self.checks_btn = QPushButton('')
        self.checks_btn.setCheckable(True)
        self.checks_btn.setStyleSheet('QPushButton { text-align:left; padding:7px 12px; background:#FFF7ED; '
                                      'border:1px solid #F2C79B; border-radius:6px; color:#7C2D12; font-weight:600; } '
                                      'QPushButton:checked { background:#FFEBD2; }')
        v.addWidget(self.checks_btn)
        # decisions and not-calculated explanations
        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QFrame.NoFrame)
        self.cards_scroll.setMaximumHeight(330)
        holder = QWidget()
        self.cards_layout = QVBoxLayout(holder)
        self.cards_layout.setContentsMargins(0, 0, 4, 0)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        self.cards_scroll.setWidget(holder)
        v.addWidget(self.cards_scroll)
        # summary chips = filters
        chips = QHBoxLayout()
        self.chip_group = QButtonGroup(self)
        self.chips = {}
        for key in ('all', 'ok', 'below_limit', 'attention', 'blocked'):
            b = QPushButton('')
            b.setCheckable(True)
            b.setProperty('key', key)
            bg, fg = core.CATEGORY_COLORS.get(key, ('#FFFFFF', '#0F172A'))
            border = {'ok': '#94A3B8', 'below_limit': '#CBD5E1', 'attention': '#F2C79B', 'blocked': '#F3A5A5'}.get(key, '#94A3B8')
            b.setStyleSheet(f'QPushButton {{ padding:4px 10px; background:{bg}; color:{fg}; border:1px solid {border}; '
                            f'border-radius:4px; }} QPushButton:checked {{ border:2px solid #1D4ED8; font-weight:700; }}')
            self.chip_group.addButton(b)
            chips.addWidget(b)
            self.chips[key] = b
        self.chips['all'].setChecked(True)
        chips.addStretch(1)
        self.unit_label = QLabel('')
        self.unit_label.setStyleSheet('color:#475569;')
        chips.addWidget(self.unit_label)
        chips.addSpacing(12)
        self.grid_btn = QPushButton('Table')
        self.list_btn = QPushButton('List')
        self.view_group = QButtonGroup(self)
        for b in (self.grid_btn, self.list_btn):
            b.setCheckable(True)
            self.view_group.addButton(b)
            chips.addWidget(b)
        self.grid_btn.setChecked(True)
        v.addLayout(chips)
        # results + details side by side
        split = QSplitter(Qt.Horizontal)
        views = QWidget()
        vl = QVBoxLayout(views)
        vl.setContentsMargins(0, 0, 0, 0)
        self.grid = QTableWidget(0, 0)
        self.grid.setAlternatingRowColors(False)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.grid.verticalHeader().setDefaultSectionSize(26)
        vl.addWidget(self.grid)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        widgets.table_setup(self.table, minimum_height=220)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        vl.addWidget(self.table)
        split.addWidget(views)
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.details, 1)
        self.regime_btn = QPushButton('Choose the standard')
        rl.addWidget(self.regime_btn)
        self.replicate_btn = QPushButton('Choose the replicates')
        self.replicate_btn.setToolTip('Choose which replicates of this result are used, and give the reason')
        rl.addWidget(self.replicate_btn)
        split.addWidget(right)
        split.setSizes([1000, 460])
        v.addWidget(split, 1)
        tools = QHBoxLayout()
        self.save_btn = QPushButton('Save project')
        self.plots_btn = QPushButton('Plots')
        self.plots_btn.setToolTip('See the replicates and the standards as plots')
        tools.addWidget(self.save_btn)
        self.channels_btn = QPushButton('Choice of wavelengths')
        self.channels_btn.setToolTip('See which wavelength was used for each element, and why')
        tools.addStretch(1)
        tools.addWidget(self.channels_btn)
        tools.addWidget(self.plots_btn)
        v.addLayout(tools)
        self.checks_btn.toggled.connect(lambda *_: self._show_cards())
        self.questions_btn.clicked.connect(self.open_questions)
        self.chip_group.buttonClicked.connect(self._chip)
        self.view_group.buttonClicked.connect(lambda *_: self.populate())
        self.table.itemSelectionChanged.connect(self.show_details)
        self.grid.itemSelectionChanged.connect(self.show_details)
        self.regime_btn.clicked.connect(self.decide_regime)
        self.replicate_btn.clicked.connect(self.exclude_replicates)
        self.save_btn.clicked.connect(self.save_session)
        self.plots_btn.clicked.connect(self.open_plots)
        self.channels_btn.clicked.connect(self.show_channels)

    def initializePage(self):
        self.recalculate()

    def recalculate(self):
        h = self.host
        h.ensure_analysis(self)
        report = h.report or {}
        prep = preparation.preparation_status(self.project)
        problems = []
        if not report.get('ready'):
            n = len(report.get('issues', []))
            problems.append(f'{n} question{"" if n == 1 else "s"} {"is" if n == 1 else "are"} not answered yet. Click "Answer the questions".')
        if not prep['ready']:
            problems.append('Step 3 is not finished. Click "3. Samples" on the left.')
        if report.get('review_only'):
            problems.append('For review only. The averages in the file from the instrument software do not agree with the measurements.')
        self.ident.setText(' '.join(problems))
        self.ident.setVisible(bool(problems))
        widgets.set_tone(self.ident, 'bad' if (not report.get('ready') or not prep['ready']) else 'warn')
        self.questions_btn.setVisible(not report.get('ready', False))
        self.populate()
        self.completeChanged.emit()

    def isComplete(self):
        h = self.host
        return h.analysis is not None and bool(h.report and h.report.get('ready')) and preparation.preparation_status(self.project)['ready']

    # -- decisions and explanations --
    def _clear_cards(self):
        for c in self.decision_cards:
            self.cards_layout.removeWidget(c)
            c.hide()
            c.deleteLater()
        self.decision_cards = []

    def _card(self, html, buttons=(), info=False):
        frame = QFrame()
        frame.setObjectName('resCard')
        frame.setStyleSheet('QFrame#resCard { background:#FFFFFF; border:1px solid #F2C79B; border-radius:6px; }')
        fv = QVBoxLayout(frame)
        fv.setContentsMargins(12, 8, 12, 8)
        label = QLabel(html)
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        label.setStyleSheet('border:none; background:transparent; font-size:14px;')
        fv.addWidget(label)
        frame.label = label
        frame.info = info
        frame.buttons = []
        if buttons:
            row = QHBoxLayout()
            for caption, slot in buttons:
                b = QPushButton(caption)
                b.clicked.connect(slot)
                row.addWidget(b)
                frame.buttons.append(b)
            row.addStretch(1)
            fv.addLayout(row)
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, frame)
        self.decision_cards.append(frame)
        return frame

    def decisions(self):
        a = self.host.analysis
        return [r for r in (a.results if a else []) if r.category == 'blocked' and any('BOUNDARY_REVIEW' in n for n in r.notes)]

    def build_cards(self):
        import html as _html
        self._clear_cards()
        a = self.host.analysis
        summary, not_calc = [], 0
        if a is None:
            self.check_summary = []
            self.cards_scroll.hide()
            self.checks_btn.hide()
            return
        number = 0
        for r in self.decisions():
            number += 1
            lo, hi = r.low_candidate_mg_l, r.high_candidate_mg_l
            text = (f'<p style="font-size:16px; font-weight:650; margin:0 0 4px 0;">{number}. Which standard should correct '
                    f'{_html.escape(r.element)} in {_html.escape(r.report_name)}?</p>'
                    f'<p style="margin:2px 0;">The result is <b>{lo:.4g} mg/L</b> with the low standard and <b>{hi:.4g} mg/L</b> with the high '
                    'standard.</p>')
            self._card(text, [(f'Low standard ({lo:.4g} mg/L)', lambda _=False, r=r: self.choose_regime(r, 'low')),
                              (f'High standard ({hi:.4g} mg/L)', lambda _=False, r=r: self.choose_regime(r, 'high'))])
        checks = getattr(a, 'standard_checks', None) or []
        if checks:
            lines = grouped_standard_checks(checks)
            items = ''.join(f'<li>{x}</li>' for x in lines[:12])
            more = f'<p style="margin:2px 0;">There are {len(lines) - 12} more. See the sheet Notes after the export.</p>' if len(lines) > 12 else ''
            tol = f'{100 * core.STANDARD_CHECK_TOLERANCE:.0f} %'
            title = f'A standard was more than {tol} wrong' if len(checks) == 1 else f'{len(checks)} standards were more than {tol} wrong'
            self._card(f'<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">{title}</p>'
                       f'<ul style="margin:2px 0 2px -20px;">{items}</ul>{more}'
                       f'<p style="margin:2px 0;">The results marked with {wording.DAGGER} may be less accurate.</p>', info=True)
            summary.append(title)
        above = defaultdict(list)
        for r in a.results:
            if any(n.startswith('Above the highest standard') for n in r.notes) and getattr(r, 'dilution_used', None) is not False:
                above[(r.element, r.channel)].append(r)
        if above:
            lines = []
            for (element, channel), rs in sorted(above.items()):
                top = max(core.CorrectionContext(self.project).standards(element, channel) or [0])
                for x in rs:
                    lines.append(f'<li>{_html.escape(element)} in {_html.escape(x.report_name)}: {x.corrected_mean_mg_l:.3g} mg/L was measured, '
                                 f'but the highest standard contains {top:g} mg/L.</li>')
            n_above = sum(len(rs) for rs in above.values())
            title = f'{n_above} result{" is" if n_above == 1 else "s are"} above the highest standard'
            more = f'<p style="margin:2px 0;">There are {len(lines) - 12} more.</p>' if len(lines) > 12 else ''
            one = n_above == 1
            self._card(f'<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">{title}</p>'
                       f'<ul style="margin:2px 0 2px -20px;">{"".join(lines[:12])}</ul>{more}'
                       f'<p style="margin:2px 0;">{"It is" if one else "They are"} marked with {wording.ARROW}. Dilute the sample{"" if one else "s"} '
                       f'and measure {"it" if one else "them"} again.</p>', info=True)
            summary.append(title)
        groups = {}
        for r in a.results:
            if r.category != 'blocked':
                continue
            reason = plain_block_reason(r, a)
            if reason is None:
                continue
            groups.setdefault((r.element, reason), []).append(r.report_name)
        for (element, reason), names in sorted(groups.items()):
            n = len(names)
            every = n == len({x.sequence for x in a.results})
            who = 'all samples' if every else f'{n} sample{"" if n == 1 else "s"}'
            listed = '' if every else f' ({", ".join(names[:4])}' + (f' and {n - 4} more' if n > 4 else '') + ')'
            text = (f'<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">{_html.escape(element)} was not calculated in {who}</p>'
                    f'<p style="margin:2px 0;">{_html.escape(reason[:1].upper() + reason[1:])}{_html.escape(listed)}. Plasmatti does not estimate '
                    'these results.</p>')
            self._card(text, info=True)
            not_calc += n
        if not_calc:
            summary.append(f'{not_calc} result{" was" if not_calc == 1 else "s were"} not calculated')
        self.check_summary = summary
        self._show_cards()

    def _show_cards(self):
        """Decisions are always shown; the information cards only when the Checks bar is open."""
        summary = getattr(self, 'check_summary', [])
        open_ = self.checks_btn.isChecked()
        self.checks_btn.setVisible(bool(summary))
        n = len(summary)
        self.checks_btn.setText(('\u25BE  ' if open_ else '\u25B8  ') + f'{n} thing{"" if n == 1 else "s"} to check'
                                + ('   (click to hide)' if open_ else '   (click to show)'))
        for c in self.decision_cards:
            c.setVisible(not c.info or open_)
        self.cards_scroll.setVisible(any(not c.isHidden() for c in self.decision_cards))
        QTimer.singleShot(0, self, self._fit_cards)   # canceled if the page is deleted

    def _fit_cards(self):
        """Give each card exactly the height its wrapped text needs; scroll only when many."""
        if not self.decision_cards:
            return
        # narrower than the viewport: card margins and the scroll bar, so wrapped text is never cut off
        width = max(300, self.cards_scroll.viewport().width() - 4 - 24 - 20)
        total = 0
        for c in self.decision_cards:
            if c.isHidden():
                continue
            h = c.label.heightForWidth(width) + 30
            if c.buttons:
                h += c.buttons[0].sizeHint().height() + 6
            c.setFixedHeight(h)
            total += h + 8
        self.cards_scroll.setFixedHeight(max(1, min(330, total)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_cards()

    def choose_regime(self, r, value):
        draft = copy.deepcopy(self.project)
        draft.assignments[r.sequence].standard_overrides[r.element] = value
        draft.decision_log.append({'action': 'standard_regime_decision', 'time': core.utc_now(), 'sequence': r.sequence,
                                   'element': r.element, 'choice': value,
                                   'reason': f'Chosen on the Results page (low {r.low_candidate_mg_l:.9g}, '
                                             f'high {r.high_candidate_mg_l:.9g} mg/L)'})
        self._adopt(draft)

    # -- results --
    def _chip(self, button):
        self.filter_key = button.property('key')
        self.populate()

    def show_group(self, key):
        """Show only the results of one group (as a click on its button)."""
        self.chips[key].setChecked(True)
        self._chip(self.chips[key])

    def _matches(self, r):
        return self.filter_key == 'all' or core.screen_category(r) == self.filter_key

    def populate(self, *_):
        a = self.host.analysis
        self.build_cards()
        self.table.setRowCount(0)
        self.grid.clear()
        self.grid.setRowCount(0)
        self.grid.setColumnCount(0)
        self.details.clear()
        if a is None:
            for b in self.chips.values():
                b.setText('')
            self.details.setPlainText(self.host.analysis_error or 'No results.')
            return
        counts = Counter(core.screen_category(r) for r in a.results)
        limits = wording.has_limits(a)
        self.chips['all'].setText(f'All results: {len(a.results)}')
        for key in ('ok', 'below_limit', 'attention', 'blocked'):
            self.chips[key].setText(f'{wording.group_label(key, limits)}: {counts.get(key, 0)}')
            self.chips[key].setVisible(counts.get(key, 0) > 0 or key == self.filter_key)
        for b in self.chips.values():             # wide enough for the bold text of the chosen button
            font = b.font()
            font.setBold(True)
            b.setMinimumWidth(QFontMetrics(font).horizontalAdvance(b.text()) + 30)
        grid_mode = self.grid_btn.isChecked()
        self.grid.setVisible(grid_mode)
        self.table.setVisible(not grid_mode)
        if grid_mode:
            self._fill_grid(a)
        else:
            self._fill_list(a)
        self.show_details()

    def _paint(self, item, r):
        cat = core.screen_category(r)
        bg, fg = core.CATEGORY_COLORS[cat]
        if not self._matches(r):
            bg, fg = '#FFFFFF', '#CBD5E1'
        elif getattr(r, 'dilution_used', None) is False:
            bg, fg = '#F8FAFC', '#475569'          # another dilution of this sample is recommended
        item.setBackground(QColor(bg))
        item.setForeground(QColor(fg))
        item.setToolTip(f'{r.report_name}, {r.element}: {r.reported} {r.units}. '
                        f'{wording.status_text(r)}')

    def _fill_grid(self, a):
        order = [e for e in (self.project.method_element_order or []) if any(r.element == e for r in a.results)]
        for r in a.results:
            if r.element not in order:
                order.append(r.element)
        samples = []
        for r in a.results:
            if r.sequence not in [s for s, _ in samples]:
                samples.append((r.sequence, r.report_name))
        self.grid.setColumnCount(len(order))
        self.grid.setRowCount(len(samples))
        unit = a.results[0].units if a.results else ''
        self.unit_label.setText(f'Results in {unit}' if unit else '')
        self.grid.setHorizontalHeaderLabels(order)
        self.grid.setVerticalHeaderLabels([name for _, name in samples])
        row_of = {seq: i for i, (seq, _) in enumerate(samples)}
        col_of = {e: j for j, e in enumerate(order)}
        for idx, r in enumerate(a.results):
            item = widgets.readonly('Not calculated' if r.category == 'blocked' else r.reported + core.mark_symbols(r))
            item.setData(Qt.UserRole, idx)
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self._paint(item, r)
            self.grid.setItem(row_of[r.sequence], col_of[r.element], item)
        self.grid.horizontalHeader().setDefaultSectionSize(78)
        if self.filter_key != 'all':
            # show only the samples and elements that have a result of this kind
            keep_rows = {row_of[r.sequence] for r in a.results if self._matches(r)}
            keep_cols = {col_of[r.element] for r in a.results if self._matches(r)}
            for i in range(len(samples)):
                self.grid.setRowHidden(i, i not in keep_rows)
            for j in range(len(order)):
                self.grid.setColumnHidden(j, j not in keep_cols)
        self.grid.setToolTip('')
        target = next(((row_of[r.sequence], col_of[r.element]) for r in a.results if self._matches(r)), None)
        if target:
            self.grid.setCurrentCell(*target)

    def _fill_list(self, a):
        for idx, r in enumerate(a.results):
            if not self._matches(r):
                continue
            i = self.table.rowCount()
            self.table.insertRow(i)
            for c, value in enumerate((r.report_name, r.element, 'Not calculated' if r.category == 'blocked'
                                       else r.reported + core.mark_symbols(r),
                                       r.sd_display, r.units, wording.status_text(r))):
                item = widgets.readonly(value)
                item.setData(Qt.UserRole, idx)
                if c in (2, 3):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                bg, fg = core.CATEGORY_COLORS[core.screen_category(r)]
                if getattr(r, 'dilution_used', None) is False:
                    bg, fg = '#F8FAFC', '#475569'      # another dilution of this sample is recommended
                    if c in (2, 3):
                        item.setForeground(QColor(fg))
                item.setBackground(QColor(bg))
                if c == 5:
                    item.setForeground(QColor(fg))
                self.table.setItem(i, c, item)
        if self.table.rowCount():
            self.table.selectRow(0)

    def selected_result(self):
        a = self.host.analysis
        if a is None:
            return None
        view = self.grid if self.grid_btn.isChecked() else self.table
        item = view.currentItem()
        if item is None:
            if view is self.table and self.table.currentRow() >= 0:
                item = self.table.item(self.table.currentRow(), 0)
            if item is None:
                return None
        idx = item.data(Qt.UserRole)
        return None if idx is None else a.results[idx]

    def show_details(self):
        r = self.selected_result()
        if r is None:
            self.details.setHtml('<p style="color:#64748B">Click a result to see how it was calculated.</p>')
            self.regime_btn.setVisible(False)
            self.replicate_btn.setVisible(False)
            return
        self.details.setHtml(result_explanation(r, self.project.settings.rsd_limit))
        self.regime_btn.setVisible(any('BOUNDARY_REVIEW' in n or 'regime override' in n for n in r.notes))
        self.regime_btn.setEnabled(self.regime_btn.isVisible())
        self.replicate_btn.setVisible(self._can_exclude(r))

    def _can_exclude(self, r):
        a = self.project.assignments.get(r.sequence)
        reading = core._reading_lookup(self.project.readings).get((r.sequence, r.channel)) if r.channel else None
        return (a is not None and a.role == 'Sample' and reading is not None
                and len(reading.replicates) > core.MIN_KEPT_REPLICATES)

    def exclude_replicates(self):
        r = self.selected_result()
        if r is None or not self._can_exclude(r):
            return
        dialog = widgets.ReplicateExclusionDialog(self.project, r.sequence, r.channel,
                                                  title=r.report_name, parent=self)
        if dialog.exec() == QDialog.Accepted:
            self._adopt(dialog.project)

    def open_plots(self):
        h = self.host
        if h.analysis is None:
            widgets.ui.info(self, 'Plots', 'There are no results yet. Answer the questions in Step 2 first.')
            return
        r = self.selected_result()
        try:
            def adopt(change):
                # the project as it is now, not the copy the dialog was opened with (F2)
                draft = copy.deepcopy(h.project)
                change(draft)
                self._adopt(draft)
                h.spectral_windows = {c: dict(x['window']) for c, x in
                                      ((h.project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).items()}
                return h.project, h.analysis
            dialog = AdvancedToolsDialog(self, h.project, h.analysis, element=r.element if r else None,
                                         sequence=r.sequence if r else None, adopt=adopt)
        except Exception as exc:
            widgets.ui.warn(self, 'Plots', exc)
            return
        dialog.setModal(False)
        dialog.show()
        self._plots = dialog

    def decide_regime(self):
        r = self.selected_result()
        if r is None:
            return
        choice, ok = QInputDialog.getItem(
            self, 'Low or high standard',
            f'{r.report_name}, {r.element}\nWith the low standard: {widgets.numeric_text(r.low_candidate_mg_l)} mg/L. '
            f'With the high standard: {widgets.numeric_text(r.high_candidate_mg_l)} mg/L. Switch point: '
            f'{widgets.numeric_text(r.regime_threshold_mg_l)} mg/L.\nYour choice is saved with the project.',
            ['Low standard', 'High standard', 'Let Plasmatti decide (only when one choice fits)'], 0, False)
        if not ok:
            return
        draft = copy.deepcopy(self.project)
        a = draft.assignments[r.sequence]
        if choice.startswith('Let'):
            a.standard_overrides.pop(r.element, None)
            value = 'automatic'
        else:
            value = 'low' if choice.startswith('Low') else 'high'
            a.standard_overrides[r.element] = value
        draft.decision_log.append({'action': 'standard_regime_decision', 'time': core.utc_now(), 'sequence': r.sequence,
                                   'element': r.element, 'choice': value, 'reason': 'Changed on the Results page'})
        self._adopt(draft)

    def _adopt(self, project):
        self.host.set_project(project)
        self.host.check_identification(self)
        self.recalculate()

    def open_questions(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('Questions')
        dlg.resize(900, 520)
        v = QVBoxLayout(dlg)
        holder = {'project': self.project}

        def set_project(project, report):
            holder['project'] = project
            self.host.set_project(project, report)
        panel = widgets.QuestionsPanel(lambda: holder['project'], set_project, dlg)
        panel.show_report(self.host.report)
        v.addWidget(panel)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(dlg.reject)
        v.addWidget(close)
        dlg.exec()
        self.recalculate()

    def save_session(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Save project', 'Plasmatti.plasmatti.json', 'Plasmatti project (*.plasmatti.json)')
        if not path:
            return
        try:
            widgets.run_task(self, 'Saving project', lambda p=self.project: history.save_project(p, path))
            widgets.ui.info(self, 'The project was saved', 'You can open it again in Step 1 with "Open saved project".')
        except Exception as exc:
            widgets.ui.warn(self, 'The project was not saved', exc)

    def show_channels(self):
        a = self.host.analysis
        if a is None:
            return
        widgets.WavelengthChoiceDialog(self.project, a, self).exec()

    def nextId(self):
        return EXPORT


# --------------------------------------------------------------------------
# 5. Export
# --------------------------------------------------------------------------

class ExportPage(Page):
    """Step 6: write the outputs to a new folder."""
    def __init__(self):
        super().__init__()
        self.setTitle(step_title(EXPORT))
        self.setSubTitle('Save your results in a new folder.')
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Choose the folder, then click Export.', 'Instructions for Step 6', EXPORT_HELP)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.browse = QPushButton('Browse')
        row.addWidget(QLabel('Save in folder'))
        row.addWidget(self.path, 1)
        row.addWidget(self.browse)
        v.addLayout(row)
        self.summary = QLabel('')
        self.summary.setTextFormat(Qt.RichText)
        self.summary.setWordWrap(True)
        v.addWidget(self.summary)
        v.addStretch(1)
        cite = QFrame()
        cite.setObjectName('citeBox')
        cite.setStyleSheet('QFrame#citeBox { background:#FFFFFF; border:1px solid #C9DCF2; border-radius:6px; } '
                           'QFrame#citeBox QLabel { border:none; background:transparent; font-size:14px; }')
        cv = QVBoxLayout(cite)
        cv.setContentsMargins(14, 10, 14, 10)
        cv.addWidget(QLabel('<b>If you use Plasmatti in your work, please cite:</b>'))
        self.citation = QLabel(core.APP_CITATION_HTML)
        self.citation.setTextFormat(Qt.RichText)
        self.citation.setWordWrap(True)
        self.citation.setTextInteractionFlags(Qt.TextBrowserInteraction)
        cv.addWidget(self.citation)
        crow = QHBoxLayout()
        self.copy_btn = QPushButton('Copy citation')
        self.copy_btn.clicked.connect(self.copy_citation)
        crow.addWidget(self.copy_btn)
        crow.addStretch(1)
        cv.addLayout(crow)
        v.addWidget(cite)
        self.browse.clicked.connect(self.pick)
        self.path.textChanged.connect(lambda *_: self.completeChanged.emit())

    def initializePage(self):
        self.path.setText(self.default_folder())
        a = self.host.analysis
        counts = Counter(core.screen_category(r) for r in a.results) if a else Counter()
        st = self.project.settings
        limits = wording.has_limits(a) if a else False
        rows = ''.join(f'<tr><td style="padding:2px 18px 2px 0;">{wording.group_label(k, limits)}</td>'
                       f'<td align="right"><b>{counts.get(k, 0)}</b></td></tr>' for k in ('ok', 'below_limit', 'attention', 'blocked')
                       if limits or k != 'below_limit')
        used = wording.wavelength_words(self.project, a).split(',')[0] if a else ''
        rules = [wording.correction_phrase(st.correction_model), wording.outlier_words(st).split(',')[0], 'wavelengths chosen with the ' + used]
        rules = ', '.join([rules[0]] + [x if x.startswith(('Grubbs', 'Dixon')) else x[:1].lower() + x[1:] for x in rules[1:]])
        rules = rules[:1].lower() + rules[1:]
        rules = rules.replace('the Calibration', 'the calibration').replace('the Standards', 'the standards')
        n = len(a.results) if a else 0
        self.summary.setText(
            f'<p style="font-size:15px;"><b>{_esc(core.run_name(st))}</b> &nbsp;|&nbsp; {core.SAMPLE_TYPE_NAMES.get(st.sample_type, st.sample_type)} '
            f'&nbsp;|&nbsp; {n} result{"" if n == 1 else "s"} in {core.report_unit(st)}</p>'
            f'<table style="font-size:14px;">{rows}</table>'
            f'<p style="font-size:14px;"><b>Calculation rules:</b> {_esc(rules)}</p>'
            '<p style="font-size:14px;"><b>A new folder will contain:</b></p><ul style="font-size:14px;">'
            '<li><b>ICP results - review.xlsx</b>: all results with colors and remarks, for your own check</li>'
            '<li><b>ICP results - report.xlsx</b>: the results without colors and remarks, ready to share</li>'
            '<li><b>Detailed explanations.docx</b>: how each result was calculated, in words and formulas</li>'
            '<li><b>Detailed calculations.xlsx</b>: all numbers of the calculation in tables</li>'
            '<li><b>Project.plasmatti.json</b>: the saved project, which you can open again in Step 1</li></ul>')

    def copy_citation(self):
        QGuiApplication.clipboard().setText(core.APP_CITATION_TEXT)
        self.copy_btn.setText('Copied')

    def pick(self):
        folder = QFileDialog.getExistingDirectory(self, 'Choose export folder', self.path.text().strip())
        if folder:
            self.path.setText(folder)

    def isComplete(self):
        return bool(self.path.text().strip())

    def validatePage(self):
        p = self.path.text().strip()
        if os.path.exists(p) and not os.path.isdir(p):
            widgets.ui.warn(self, 'The files were not saved', 'This is a file, not a folder. Choose a folder.')
            return False
        self.host.output_folder = p
        self.host.output_folder_run = tuple(self.host.paths)
        return True

    def default_folder(self):
        """Where the results are saved unless the user chooses another folder: the folder chosen at the
            last export of this same run; otherwise the folder of the run's measurement file (the results go next
            to the run, in a new subfolder; the run's own files are never changed); for a reopened project whose
            files have moved, the folder of the project file; for the demo, Documents."""
        h = self.host
        if h.output_folder and getattr(h, 'output_folder_run', None) == tuple(h.paths):
            return h.output_folder
        if not h.is_demo:
            if h.instrument_day:
                # The database is in the instrument's own data folder: the session's other files decide,
                # otherwise Documents (never the instrument's folder).
                for f in (h.dissolution_path, h.autosampler_path, getattr(h, 'names_file', '')):
                    if f and Path(f).parent.is_dir():
                        return str(Path(f).parent)
                saved = getattr(h, 'saved_project_path', '')
                if saved and Path(saved).parent.is_dir():
                    return str(Path(saved).parent)
                return str(Path.home() / 'Documents')
            for f in list(h.replicate_paths) + [x for x in h.paths if x != h.dissolution_path]:
                folder = Path(f).parent
                if f and folder.is_dir():
                    return str(folder)
            saved = getattr(h, 'saved_project_path', '')
            if saved and Path(saved).parent.is_dir():
                return str(Path(saved).parent)
        return str(Path.home() / 'Documents')

    def nextId(self):
        return -1


# --------------------------------------------------------------------------
# Wizard
# --------------------------------------------------------------------------

class PlasmattiWizard(QWizard):
    """The main window: the six steps from import to export, and the project shared by them."""
    def __init__(self):
        super().__init__()
        self.project = None
        self.report = None
        self.analysis = None
        self.analysis_key = None
        self.analysis_error = ''
        self.input_signature = None
        self.paths = []
        self.replicate_paths = []
        self.autosampler_path = ''
        self.summary_path = ''
        self.dissolution_path = ''
        self.dissolution_decimal = ('', 'auto')          # (dissolution file, how its numbers are written)
        self.instrument_day = None          # the day chosen in the instrument database: {'key', 'name', 'label'}
        self.name_edits = {}                # sample names edited for a database import: {measurement: name}
        self.export_profile = None          # how to read another instrument's export, when described by the user
        self.export_unit = None             # the unit of its concentrations, when the export gives none
        self.export_decimal = None          # its decimal mark, when the numbers do not show it
        self.export_contents = None         # the file that these answers are for (see file_contents)
        self.names_file = ''                # an autosampler file whose names were loaded into that table
        self.spectral_windows = {}          # wavelengths worked out again from the spectra: {wavelength: window}
        self.calibration_choices = {}       # calibration standards left out in Step 4: {element: measurements}
        self.loaded_paths = []
        self.output_folder = ''
        self.output_folder_run = None       # the run (its files) the output folder was chosen for
        self.saved_project_path = ''        # the project file, when a saved project was opened
        self.is_demo = False
        self.last_export = None
        self.fresh_project = False          # True after a new import
        self.setWindowTitle(f'{core.APP_NAME} {core.APP_VERSION}')
        self.setWizardStyle(QWizard.ModernStyle)
        # a normal window (minimize, maximize, resize), not a dialog box
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowMinimizeButtonHint
                            | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
        self.setWindowIcon(app_icon())
        self.setStyleSheet(SELECTION_STYLE)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.setPage(WELCOME, WelcomePage())
        self.setPage(IMPORT, ImportPage())
        self.setPage(QUESTIONS, QuestionsPage())
        self.setPage(PREPARATION, PreparationPage())
        self.setPage(RULES, RulesPage())
        self.setPage(RESULTS, ResultsPage())
        self.setPage(EXPORT, ExportPage())
        self.setStartId(WELCOME)
        self.setButtonLayout([QWizard.CustomButton2, QWizard.Stretch, QWizard.BackButton, QWizard.NextButton, QWizard.CustomButton1,
                              QWizard.FinishButton, QWizard.CancelButton])
        self.button(QWizard.CustomButton1).clicked.connect(lambda *_: self.make_exe())
        self.button(QWizard.CustomButton2).clicked.connect(lambda *_: AboutDialog(self).exec())
        self.currentIdChanged.connect(lambda *_: self._exe_button())
        self.steps = StepList()
        self.steps.on_click = self.go_to_step
        self.forced_step = None
        self.setSideWidget(self.steps)
        self.currentIdChanged.connect(self._show_steps)
        self.setButtonText(QWizard.FinishButton, 'Export')
        self.setButtonText(QWizard.CancelButton, 'Close')
        self.setMinimumSize(900, 600)
        self._unlimited_size()
        self.currentIdChanged.connect(lambda *_: self._unlimited_size())
        self.resize(1120, 740)

    def _unlimited_size(self):
        """QWizard gives itself a maximum size taken from its pages (524287 px). On Windows any
        maximum size removes the Maximize button, so the maximum is reset to 'no limit', as in
        Elementti, whenever the page changes."""
        if self.layout() is not None:
            self.layout().setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)
        self.setMaximumSize(QWIDGETSIZE_MAX, QWIDGETSIZE_MAX)

    def showEvent(self, event):
        self._unlimited_size()
        super().showEvent(event)
        self._show_steps()
        self._exe_button()

    # -- the shareable program (Plasmatti.exe) --
    def _exe_button(self):
        """'Create Plasmatti.exe' between Start and Close, on the welcome page, when not running as Plasmatti.exe."""
        script = build.main_script()
        first = self.currentId() == WELCOME
        self.setOption(QWizard.HaveCustomButton2, first)          # "About Plasmatti" at the bottom left of the first page
        if first:
            self.setButtonText(QWizard.CustomButton2, 'About Plasmatti')
        show = first and script is not None
        self.setOption(QWizard.HaveCustomButton1, show)
        self.button(QWizard.CustomButton1).setVisible(show)     # never an empty button on the other pages
        self.button(QWizard.CustomButton2).setVisible(first)
        if show:
            self.setButtonText(QWizard.CustomButton1, 'Create Plasmatti.exe')
            self.button(QWizard.CustomButton1).setToolTip('Make one program file that starts without Python')

    def make_exe(self):
        script = build.main_script()
        if script is None:
            widgets.ui.warn(self, 'Create Plasmatti.exe', 'This is already the built program; create it from Plasmatti started with Python.')
            return
        start = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation) or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, 'Choose where to save Plasmatti.exe', start)
        if not folder:
            return
        text = 'This takes about 3 to 5 minutes'
        text += ' and needs an internet connection.' if build.needs_internet() else '.'
        if build.exe_path(script, folder).exists():
            text += '\n\nThe Plasmatti.exe already in this folder will be replaced.'
        if not widgets.ui.ask(self, 'Create Plasmatti.exe', text, default_yes=True, yes='Create', no='Cancel'):
            return
        try:
            path, note = widgets.run_task(self, 'Creating Plasmatti.exe (about 3 to 5 minutes)',
                                    lambda: build.build_exe(script, out_dir=folder))
        except Exception as exc:
            widgets.ui.warn(self, 'Plasmatti.exe not created', exc)
            return
        if widgets.ui.ask(self, 'Plasmatti.exe created', f'Plasmatti.exe was saved here:\n\n{path}\n\n{note}',
                  default_yes=True, yes='Open the folder', no='Close'):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _show_steps(self, *_):
        current = self.currentId()
        if current == self.forced_step or current in (RULES, RESULTS, EXPORT):
            self.forced_step = None
        self.steps.setVisible(current != WELCOME)
        self.steps.show_state(current, set(self.visitedIds()))

    def go_to_step(self, page):
        """Go back to an earlier step. A step that was skipped (nothing to ask) is opened anyway."""
        order = [p for p, _ in STEPS]
        current = self.currentId()
        if page not in order or current not in order or order.index(page) >= order.index(current):
            return
        visited = list(self.visitedIds())
        if page in visited:
            while self.currentId() != page:
                self.back()
            return
        earlier = [p for p in visited if p in order and order.index(p) < order.index(page)]
        if not earlier:
            return
        stop = max(earlier, key=order.index)
        while self.currentId() != stop:
            self.back()
        self.forced_step = page
        self.next()

    # -- state --
    def forget_export_answers(self):
        """The layout, unit and decimal mark belong to one file: they are asked again for another one."""
        self.export_profile = self.export_unit = self.export_decimal = self.export_contents = None

    def reset_project(self):
        self.project = None
        self.report = None
        self.analysis = None
        self.analysis_key = None
        self.analysis_error = ''
        self.input_signature = None
        self.loaded_paths = []
        self.is_demo = False
        self.saved_project_path = ''

    def set_project(self, project, report=None):
        if project is not self.project and (self.project is None or project.readings is not self.project.readings):
            self.input_signature = identification.identity_signature(project)
        self.project = project
        if report is not None:
            self.report = report

    def check_identification(self, parent=None):
        self.report = widgets.run_task(parent or self, 'Checking run identification', lambda p=self.project: identification.inspect_run(p))
        return self.report

    def calculation_key(self):
        p = self.project
        state = p.automatic_run or {}
        return identification.digest({'input': self.input_signature, 'assignments': {k: asdict(a) for k, a in p.assignments.items()},
                       'channels': {k: asdict(c) for k, c in p.channels.items()}, 'settings': asdict(p.settings),
                       'method': p.method_recognition.get('status') if p.method_recognition else '',
                       'spectral_windows': {c: x.get('window') for c, x in ((p.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).items()},
                       'calibration': calibration.choices(p),
                       'overrides': state.get('overrides'), 'acks': [state.get('method_acknowledgement'),
                                                                      state.get('source_acknowledgement'),
                                                                      state.get('blocks_acknowledgement')]})

    def ensure_analysis(self, parent=None):
        """Recalculate only when inputs, decisions or settings changed."""
        if self.project is None:
            return None
        if not (self.report and self.report.get('ready')):
            self.analysis, self.analysis_key = None, None
            self.analysis_error = 'Identification needs attention; results are calculated once the questions are answered.'
            return None
        key = self.calculation_key()
        if self.analysis is not None and key == self.analysis_key:
            return self.analysis
        try:
            self.analysis = widgets.run_task(parent or self, 'Calculating corrections and results',
                                       lambda p=self.project: identification.analyze_identified(p))
            self.analysis_key = key
            self.analysis_error = ''
        except Exception as exc:
            self.analysis, self.analysis_key = None, None
            self.analysis_error = f'Calculation error: {exc}'
        return self.analysis

    def route(self, after):
        if self.project is None:
            return IMPORT
        # Every step is shown, in order; known answers are filled in (Questions says when there is nothing to ask).
        return {IMPORT: QUESTIONS, QUESTIONS: PREPARATION}.get(after, RULES)

    # -- finish --
    def reject(self):
        self.reset_project()
        super().reject()

    def accept(self):
        # The Export button calls accept() directly: the Export page (the chosen folder) is validated here.
        if not self.validateCurrentPage():
            return
        if self.analysis is None:
            widgets.ui.info(self, 'Export', 'There are no results yet. Answer the questions in Step 2 first.')
            return
        groups = Counter(core.screen_category(r) for r in self.analysis.results)
        attention, blocked = groups.get('attention', 0), groups.get('blocked', 0)
        if attention or blocked:
            def count(n, one, more):
                return f'{n} result{" " + one if n == 1 else "s " + more}'
            parts = ([count(attention, 'needs attention', 'need attention')] if attention else [])
            if blocked:
                parts.append(count(blocked, 'was not calculated', 'were not calculated') if not attention else
                             f'{blocked} {"was" if blocked == 1 else "were"} not calculated')
            total = attention + blocked
            color = 'orange' if not blocked else 'red' if not attention else 'orange or red'
            text = (', and '.join(parts) + '. ' + ('It is ' if total == 1 else 'They are ') + color + ' in the Excel file for your own check, and '
                    + ('a remark explains why.' if total == 1 else 'the remarks explain why.')
                    + f'\n\nDo you want to export now, or look at {"this result" if total == 1 else "these results"} first?')
            if not widgets.ui.ask(self, 'Export', text, default_yes=True, yes='Export now',
                                  no='Look at the result' if total == 1 else 'Look at the results'):
                self.back()                                   # Step 5, with only these results
                self.page(RESULTS).show_group('attention' if attention else 'blocked')
                return
        if (self.report or {}).get('review_only') and not widgets.ui.ask(
                self, 'For review only', 'The averages in the file from the instrument software do not agree with the measurements. '
                'The exported files are marked "for review only".\n\nDo you want to continue?',
                default_yes=False, yes='Export', no='Cancel'):
            return
        try:
            paths = widgets.run_task(self, 'Saving the files',
                               lambda: workbooks.export_analysis(self.project, self.analysis, self.output_folder))
        except OSError:
            widgets.ui.warn(self, 'The files were not saved', 'Plasmatti cannot write in this folder. Choose another folder.')
            return
        except Exception as exc:
            widgets.ui.warn(self, 'The files were not saved', exc)
            return
        self.last_export = paths
        if widgets.ui.ask(self, 'Your results are saved', f'The five files are in this folder:\n\n{paths["Folder"]}', default_yes=True,
                          yes='Open the folder', no='Close'):
            QDesktopServices.openUrl(QUrl.fromLocalFile(paths['Folder']))


def gui_main():
    """Open the main window and run the desktop application; returns the exit code."""
    set_windows_app_user_model_id()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    window = PlasmattiWizard()
    window.show()
    return app.exec()
