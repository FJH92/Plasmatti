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
import shutil
import sys
import tempfile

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
from PySide6.QtWidgets import QMenu
from PySide6.QtWidgets import QPlainTextEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QScrollArea
from PySide6.QtWidgets import QSplitter
from PySide6.QtWidgets import QTabWidget
from PySide6.QtWidgets import QTableWidget
from PySide6.QtWidgets import QTableWidgetItem
from PySide6.QtWidgets import QTextBrowser
from PySide6.QtWidgets import QToolButton
from PySide6.QtWidgets import QToolTip
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget
from PySide6.QtWidgets import QWizard
from PySide6.QtWidgets import QWizardPage

from .. import resources
from .. import core
from .. import vendor_exports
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
QWIDGETSIZE_MAX = 16777215          # Qt's 'no maximum size'

IMPORT_HELP = (
    '## This page\n'
    'Add the files of one instrument session. A session is everything the instrument measured in one go from one '
    'autosampler tray: blanks, standards and samples. Do not mix files from different sessions.\n\n'
    '## Open instrument database (.mdb)\n'
    'The instrument keeps all its results in one file, results.mdb, with one data set per day. Choose this file and '
    'then the day of the session. Plasmatti reads the samples of that day with every replicate, exactly the values '
    'the instrument reports (the same numbers as its CSV export), and the instrument\'s messages, for example '
    'saturation. The file is only read, never changed. The instrument\'s own calibration solutions are not imported.\n'
    'The sample names are read from the database too: section 2 shows how many there are, and "Show and edit '
    'sample names" opens them in a table. A name can be edited there (the database is not changed; where a name '
    'was edited, the results show both names), names can be loaded from an autosampler file by tray position, and '
    'the table can be saved as an autosampler file (Excel) for the session folder. The database does not hold the '
    'masses of solid samples: add the dissolution file as before. The results are saved by default in the folder '
    'of the dissolution file, otherwise in Documents.\n\n'
    '## Other formats\n'
    'The export with all readings of every solution. The PerkinElmer CSV is recommended. A PDF report also works if '
    'its text can be selected (not a scanned image). If you add both, Plasmatti uses the CSV and does not read the '
    'PDF.\n\n'
    'You can also choose an Excel file (XLS, XLSX or XLSM). Plasmatti checks what is inside and tells you what it '
    'found. AVG and AVG+STDEV reports are used as checks only. A file with corrected or edited results is not used as '
    'measurements.\n\n'
    '## Exports of other instruments\n'
    'The CSV, TXT or Excel export of another instrument\'s software can be used too. Plasmatti recognises the exports '
    'of Agilent ICP Expert and Thermo Qtegra, and tables with usual column names (for example Teledyne Leeman '
    'Prodigy), by itself. For any other layout it shows the file and asks once which rows and columns hold the '
    'solution names, the emission lines, the concentrations and, if given, the standard deviations, the single '
    'replicates and the standards\' concentrations. It checks the choice on the whole file and remembers it for the '
    'next file with the same columns.\n'
    'Emission lines can be written in the usual ways ("Ca 317.933 nm", "Ca 317.933 (Axial)", "Be 234.861 {144} '
    '(Radial)"). Concentrations in ppb or µg/L are converted to mg/L, and amounts of substance (µM, mM) with the '
    'standard atomic weights. Concentrations in the solid (%, mg/kg) mean that the instrument was calibrated with solid '
    'standards: the sample type is then "Solid, calibrated with solid standards", and only the dilution is applied. '
    'Rows named "name - 1", "name - 2" and so on are joined into one measurement with these replicates. '
    'When the export gives the standards\' '
    'concentrations, those solutions are the standards (repeats with the same name too), and a solution whose name '
    'only looks like a standard becomes a question. When the export has only the mean and standard deviation of each '
    'measurement, the replicate rules (Dixon\'s or Grubbs\' test) cannot be applied, and the results say so.\n'
    'The run can have standards before, between and after the samples: each sample is corrected with the standards '
    'nearest before and after it, and the samples after the last standards with those standards alone. One standard '
    'level and one blank for the whole run are enough; the results say when they were used.\n'
    'A run without standards of an element can be corrected with a drift solution: a solution measured again '
    'through the run (named "DRIFT", or given the role "Drift solution" in the Identification window). Its concentration '
    'need not be known. The instrument\'s own calibration is then kept, and each sample and blank is multiplied by '
    'the first drift reading divided by the drift reading at its position (ODP Technical Note 29). A drift reading '
    'that is not clearly measured is not used.\n\n'
    '## Autosampler file (optional)\n'
    'It lists the sample name for each tray position (XLS, XLSX or CSV). You need it only if the measurement files '
    'have no real sample names, for example if the samples appear as "Position 5" or "Entry 5". If you add it, '
    'Plasmatti compares its names with the instrument\'s names and asks you when they differ.\n\n'
    '## Dissolution file (optional; only for solid samples)\n'
    'The sheet made when the solid samples were weighed and dissolved (XLS, XLSX or CSV). Plasmatti reads the weighed '
    'mass of each sample and, when they are given, the final volume, the dilution and the moisture, and fills them in '
    'on the Samples page (step 3). If the file is in the same folder as the measurement file, Plasmatti finds it by '
    'itself.\n'
    'The table can start anywhere in the sheet: Plasmatti looks for a sample column and a mass column, for example '
    '"Sample" and "Weight (g)"; other columns (bomb, reagents) are ignored. The final volume can be a column or written '
    'once above the table, for example "to 50 ml". Rows without a mass ("xxx", empty, for example a blank) are skipped. '
    'The samples are matched by their exact name, also when the instrument name has a dilution added ("Algae 1:10" for '
    '"Algae").\n'
    'Plasmatti never guesses: a column without a unit, a name that appears twice, or two different volumes are '
    'reported in step 3 and not used, and anything that could not be read is asked there.\n\n'
    '## Other buttons\n'
    'Liquid demo and Solid demo open invented example sessions (no real measurements) made to show every option of '
    'Plasmatti: water samples, or solid samples with a dissolution file (masses, "to 50 ml") and results in mg/kg. '
    'Each demo folder holds a description (ABOUT_DEMO.txt). "Demos of other instruments" opens the same invented run '
    'in the file layouts of other instruments\' software.\n'
    'Choosing a measurement file from another folder starts a new session: the autosampler, dissolution and other '
    'files of the previous session are removed, and the ones next to the new file are used. A file from the same '
    'folder (for example the PDF of the same run) keeps what is already chosen.\n\nMore options: '
    'open a saved project '
    '(Project.plasmati.json from an earlier export), choose a folder with the files of one session, choose a session '
    'from a ZIP file.\n\n'
    '## If something goes wrong\n'
    '"The PDF cannot be read": it is a scanned image; export the CSV from the instrument software instead.\n'
    'The samples are called "Position 5" or "Entry 5": add the autosampler file of the session.\n'
    '"The tray positions do not match": the autosampler file belongs to another session.')

QUESTIONS_HELP = (
    '## This page\n'
    'Plasmatti identifies the samples, blanks and standards by itself. This page lists only what it could not decide '
    'safely. If there is nothing to ask, it says "No questions" and you simply click Next.\n\n'
    '## Questions\n'
    'Read the question and its explanation, then click the button with your answer. Each explanation says what each '
    'answer does. Your answers are saved with the project, with the time, and are listed in the export.\n\n'
    '## Problems\n'
    'Plasmatti cannot continue until a problem is fixed. The text of the problem says how: usually with its own '
    'button, with the Identification or Method button at the bottom of this page, or by importing the files again '
    'in step 1.\n\n'
    '## Identification and Method\n'
    'Identification shows the role Plasmatti gave every measurement (sample, blank, standard, rinse) and lets you '
    'change it. Method shows the method name and the wavelengths with their priority and limit.\n\n'
    '## Good to know\n'
    '"No reporting limit": you have not given a limit for that wavelength, so Plasmatti cannot tell whether a result is '
    'below the limit. Plasmatti never guesses a limit. You can add your own limit table in step 4.\n'
    'Answering the questions identifies the measurements; it does not approve the quality of the results.')

PREPARATION_HELP = (
    '## This page\n'
    'The instrument files do not say how the samples were prepared. Plasmatti needs this to turn the measured '
    'concentration into the result, and it never guesses it. Answers that are already known (for example in the demo '
    'or in a saved project) are filled in; check them and click Next.\n\n'
    '## Liquid or solid, and the unit\n'
    'Liquids are reported per litre of the sample solution (mg/L by default; also µg/L or g/L). Solids are reported per '
    'kilogram of sample (mg/kg by default; also mg/100 g, g/kg, % (w/w) or µg/kg) and need the weighed mass and the '
    'final volume of each sample:\n'
    'mg/kg = mg/L × final volume (mL) ÷ mass (g) × dilution.\n'
    'On a dry basis, the mass is first corrected with the measured moisture.\n\n'
    '## Dilution\n'
    'If a sample was diluted again before it was measured (for example 1 mL made up to 10 mL = factor 10), Plasmatti '
    'multiplies its result by that factor. A factor of 1 means not diluted. If a sample name contains a dilution such '
    'as "1:10", Plasmatti fills it in for that sample, and your answer to the dilution question is for the other '
    'samples. You can change any factor in the table.\n\n'
    '## The table\n'
    'The table shows every value that goes into the calculation: the dilution and, for solids, the mass, the final '
    'volume and (on a dry basis) the moisture. The last column says where each value came from: the sample name, a '
    'saved answer, a pasted table, a file, or typed in the table. Plasmatti never fills in a value it has not found. '
    'Questions that still need an answer have an orange border, and empty cells that need a value are orange. The '
    'tools above the table fill it: "Import a file" (a dissolution file or another table), "Paste from Excel", '
    '"Same volume for all" and "Set value for selected rows".\n\n'
    '## The limit of each result\n'
    'The limit (LOQ) of a wavelength is in mg/L of the solution that was measured. It is converted to the sample in '
    'the same way as the result:\n'
    '    liquid:   limit = LOQ × dilution\n'
    '    solid:    limit (mg/kg) = LOQ (mg/L) × final volume (mL) ÷ mass (g) × dilution\n'
    'Example: LOQ 0.07 mg/L, 0.5 g made up to 50 mL, not diluted: 0.07 × 50 ÷ 0.5 = 7 mg/kg. A result below its limit '
    'is reported as "<limit".\n\n'
    '## Values from the dissolution file\n'
    'If a dissolution file was added in step 1, its masses, final volumes, dilutions and moisture are already in the '
    'table, with "dissolution file, row N" in the last column. The line above the table says what was filled in and '
    'what was not: samples that are not in the file are left empty for you to enter. A dilution in the file that '
    'differs from the one in the sample name is left empty too, so that you choose. A dissolution file with masses '
    'makes Plasmatti choose Solid, unless the folder name says "(liquid)"; then you are asked.\n\n'
    '## Values from Excel\n'
    'Copy the columns with their header row and click "Paste from Excel". Plasmatti finds each sample by its name or '
    'by a Sequence column. Mass can be in g or mg, volume in mL or L.\n\n'
    'Your answers are used only when you click Next.')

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

ABOUT = (f'{core.APP_NAME} {core.APP_VERSION}\nAutomatic processing of ICP-OES data.\n\n'
         'Plasmatti identifies samples, blanks and standards, chooses the wavelength, applies the blank and '
         'standard corrections and the replicate rule, converts units and writes the results workbook with a full '
         'explanation of every calculation. It does not control the instrument.\n\n'
         + core.APP_DEVELOPER_TEXT + '\n\nHow to cite: ' + core.APP_CITATION_TEXT
         + '\n\nLicence: GNU General Public License v3.0 (GPL-3.0).')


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

APP_TAGLINE = 'Automatic processing of ICP-OES data'
WELCOME_TEXT = ('Plasmatti processes the results of PerkinElmer Optima ICP-OES measurements after they '
                'are measured. It identifies samples, blanks and standards, applies the blank '
                'and standard corrections, and writes the results to Excel with a full record of every calculation. '
                'It asks you whenever something cannot be identified safely; it never guesses.')


class WelcomePage(Page):
    """The welcome page: what Plasmatti does, the demos, and the button that builds Plasmatti.exe."""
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
        self.credits = label(core.APP_DEVELOPER_TEXT, style='color:#334155; font-size:16px;')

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
        self.setSubTitle('Choose the files from one instrument session.')
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel(f'PLASMATTI  {core.APP_VERSION}')
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        title.setFont(f)
        head.addWidget(title)
        head.addWidget(QLabel('ICP-OES data processing'))
        head.addStretch(1)
        v.addLayout(head)
        self.help_btn = widgets.help_row(v, self, 'Open the instrument database and choose the day, or add an exported file '
                                   '(CSV, TXT, PDF, XLS or XLSX) or an Agilent worksheet (ESWS).', 'Import help', IMPORT_HELP)
        rep, r = widgets.card('1   Measurements')
        row = QHBoxLayout()
        self.db_btn = QPushButton('Open instrument database (.mdb)')
        self.db_btn.setToolTip('The instrument\'s own results file (results.mdb). You choose the day; nothing in the file is changed.')
        self.rep_btn = QPushButton('Other formats')
        self.rep_btn.setToolTip('An exported file of one session: the PerkinElmer replicate CSV or PDF report, or the CSV, TXT, Excel or '
                                'Excel XML export of another instrument\'s software')
        self.rem_btn = QPushButton('Remove selected')
        row.addWidget(self.db_btn)
        row.addWidget(self.rep_btn)
        row.addWidget(self.rem_btn)
        row.addStretch(1)
        r.addLayout(row)
        self.replicates = QListWidget()
        self.replicates.setMaximumHeight(80)
        r.addWidget(self.replicates)
        v.addWidget(rep)
        amap, m = widgets.card('2   Autosampler file (optional, needed only if the measurement files have no real sample names)')
        self.map_title = amap.findChildren(QLabel)[0]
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
        diss, d = widgets.card('3   Dissolution file (optional; only for solid samples, leave empty for liquid samples)',
                         'The sheet with the weighed mass of each sample.')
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
        self.demo_btn = QPushButton('Liquid demo')
        self.demo_btn.setToolTip('An invented session of water samples, to try Plasmatti')
        self.solid_demo_btn = QPushButton('Solid demo')
        self.solid_demo_btn.setToolTip('An invented session of solid samples with a dissolution file (mg/kg)')
        self.vendor_demo_btn = QToolButton()
        self.vendor_demo_btn.setText('Demos of other instruments')
        self.vendor_demo_btn.setToolTip('The same invented run in the file layouts of other instruments\' software')
        self.vendor_demo_btn.setPopupMode(QToolButton.InstantPopup)
        vendor_menu = QMenu(self.vendor_demo_btn)
        for name in identification.VENDOR_DEMOS:
            vendor_menu.addAction(name).triggered.connect(lambda checked=False, n=name: self.vendor_demo(n))
        self.vendor_demo_btn.setMenu(vendor_menu)
        self.more_btn = QToolButton()
        self.more_btn.setText('More options')
        self.more_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.more_btn)
        self.act_open = menu.addAction('Open saved project')
        self.act_folder = menu.addAction('Choose a session folder')
        self.act_zip = menu.addAction('Choose a session from a ZIP file')
        menu.addSeparator()
        self.act_clear = menu.addAction('Clear inputs')
        menu.addSeparator()
        self.act_about = menu.addAction('About Plasmatti')
        self.more_btn.setMenu(menu)
        row.addWidget(self.demo_btn)
        row.addWidget(self.solid_demo_btn)
        row.addWidget(self.vendor_demo_btn)
        row.addWidget(self.more_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.status = widgets.banner('', 'info')
        v.addWidget(self.status)
        v.addStretch(1)
        self.act_about.triggered.connect(lambda: widgets.ui.info(self, 'About Plasmatti', ABOUT))
        self.db_btn.clicked.connect(self.pick_database)
        self.rep_btn.clicked.connect(self.pick_replicates)
        self.rem_btn.clicked.connect(self.remove_replicate)
        self.map_btn.clicked.connect(self.pick_autosampler)
        self.names_btn.clicked.connect(self.edit_names)
        self.diss_btn.clicked.connect(self.pick_dissolution)
        self.diss_clear_btn.clicked.connect(lambda: self.set_sources(self.host.replicate_paths, self.host.autosampler_path,
                                                                     summary=self.host.summary_path,
                                                                     notes=self.found_notes, dissolution=''))
        self.demo_btn.clicked.connect(self.demo)
        self.solid_demo_btn.clicked.connect(self.solid_demo)
        self.act_open.triggered.connect(self.open_saved)
        self.act_folder.triggered.connect(self.pick_folder)
        self.act_zip.triggered.connect(self.pick_archive)
        self.act_clear.triggered.connect(lambda: self.set_sources([], '', dissolution=''))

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
        archive = h.archive_dir
        sources = [str(p) for p in replicates] + ([str(autosampler)] if autosampler else []) + ([str(summary)] if summary else [])
        keep = archive if archive and any(Path(p).resolve().is_relative_to(Path(archive).resolve()) for p in sources) else None
        if keep:
            h.archive_dir = None
        h.reset_project()
        if keep:
            h.archive_dir = keep
        h.replicate_paths = list(replicates)
        h.autosampler_path = str(autosampler or '')
        h.summary_path = str(summary or '')
        h.dissolution_path = str(dissolution or '')
        h.paths = list(replicates) + ([str(autosampler)] if autosampler else []) + ([h.summary_path] if h.summary_path else []) \
            + ([h.dissolution_path] if h.dissolution_path else [])
        h.is_demo = bool(demo)
        # name edits and windows belong to one day of one database file (F5)
        if not day or not same_file or (h.instrument_day or {}).get('key') != day.get('key'):
            h.name_edits, h.names_file, h.spectral_windows = {}, '', {}
        if not same_measurements:
            h.export_profile = None        # a layout described for another file is found again from the saved ones
            h.export_unit = None           # the unit belongs to one file; it is asked again for another
        h.instrument_day = day
        self.found_notes = list(notes)
        self.session_line = ''
        self.refresh()

    @staticmethod
    def _needs_action(note):
        return 'More than one' in note

    @staticmethod
    def _hint(note):
        return note

    def refresh(self):
        h = self.host
        self.replicates.clear()
        for p in h.replicate_paths:
            if winlab_db.is_instrument_database(p):
                day = h.instrument_day or {}
                item = QListWidgetItem(f'{Path(p).name}   (instrument database, day {day.get("label", "not chosen")})')
            else:
                item = QListWidgetItem(f'{Path(p).name}   ({Path(p).suffix.upper()[1:]})')
            item.setToolTip(p)
            item.setData(Qt.UserRole, 'measurement')
            self.replicates.addItem(item)
        if h.summary_path and not h.is_demo:
            item = QListWidgetItem(f'{Path(h.summary_path).name}   (check only)')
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
            self.map_title.setText('2   Sample names (read from the instrument database)')
            n = (h.instrument_day or {}).get('samples')
            edited = len(h.name_edits)
            self.names_label.setText((f'{n} measurements. ' if n else '') +
                                     (f'{edited} name(s) edited in Plasmatti (the database is unchanged).' if edited
                                      else 'The names are as in the instrument database.'))
        else:
            self.map_title.setText('2   Autosampler file (optional, needed only if the measurement files have no real sample names)')
        self.diss_line.setText(h.dissolution_path)
        self.diss_clear_btn.setEnabled(bool(h.dissolution_path))
        hints = ([getattr(self, 'session_line', '')] if getattr(self, 'session_line', '') else []) + \
            [self._hint(n) for n in self.found_notes if self._needs_action(n)]
        self.found_label.setText('\n'.join(hints))
        self.found_label.setVisible(bool(hints))
        if identification.is_vendor_demo(h.replicate_paths):
            self.status.setText('Demo loaded: an invented run in the file layout of another instrument\'s software, '
                                'no real measurements. Click Next.')
            widgets.set_tone(self.status, 'ok')
        elif h.is_demo:
            self.status.setText(('Solid demo loaded: invented solid samples with a dissolution file' if h.dissolution_path
                                 else 'Liquid demo loaded: invented water samples') + ', no real measurements. Click Next.')
            widgets.set_tone(self.status, 'ok')
        elif h.project is not None and h.loaded_paths == h.paths:
            self.status.setText('Saved Plasmatti project loaded with its cached measurements and decisions. Click Next.')
            widgets.set_tone(self.status, 'ok')
        elif h.instrument_day and any(winlab_db.is_instrument_database(p) for p in h.replicate_paths):
            self.status.setText('Instrument database and day selected. Click Next to import and check the run.')
            widgets.set_tone(self.status, 'info')
        elif h.replicate_paths and h.autosampler_path:
            self.status.setText('Measurements and autosampler file selected. Click Next to import and check the run.')
            widgets.set_tone(self.status, 'info')
        elif h.replicate_paths:
            self.status.setText('Measurements selected. No autosampler file: the instrument\'s own sample labels will be used '
                                '(Plasmatti asks for the file if the measurements carry no names). Click Next.')
            widgets.set_tone(self.status, 'info')
        else:
            self.status.setText('Choose a measurement file.')
            widgets.set_tone(self.status, 'info')
        self.completeChanged.emit()

    def isComplete(self):
        h = self.host
        return bool(h.project is not None and h.loaded_paths == h.paths) or bool(h.replicate_paths)

    def pick_replicates(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Choose an exported measurement file', '',
                                                'Measurement files (*.csv *.txt *.pdf *.xls *.xlsx *.xlsm *.xml *.esws)')
        if not paths:
            return
        if len(paths) == 1 and winlab_db.is_instrument_database(paths[0]):
            self.open_database(paths[0])
            return
        if any(Path(p).suffix.lower() not in MEASUREMENT_TYPES for p in paths):
            widgets.ui.warn(self, 'Measurement file', 'This file type is not supported. Use a CSV, TXT, Excel or Excel XML export, an Agilent ICP Expert worksheet (.esws), or a PerkinElmer PDF report.')
            return
        if len({Path(p).suffix.lower() for p in paths}) != len(paths):
            widgets.ui.warn(self, 'Measurement file', 'Choose at most one file of each type.')
            return
        h = self.host
        folder = Path(paths[0]).resolve().parent
        current = {Path(p).resolve().parent for p in h.replicate_paths}
        same_session = bool(h.replicate_paths) and current == {folder} and not h.is_demo and not h.instrument_day
        if same_session:
            # Another file of the same session (e.g. the PDF next to the CSV): keep what is already chosen.
            selected = {Path(p).suffix.lower(): p for p in h.replicate_paths}
            for p in paths:
                selected[Path(p).suffix.lower()] = p
            chosen = [selected[k] for k in MEASUREMENT_TYPES if k in selected]
            found = importers.discover_run_files(chosen)
            self.set_sources(found['replicates'] or chosen, h.autosampler_path or found['autosampler'],
                             summary=found['summary'], notes=found['notes'])
            return
        # A new session: nothing of the previous session is kept; the files next to the new one are used.
        had_previous = bool(h.replicate_paths or h.autosampler_path or h.dissolution_path or h.summary_path)
        chosen = [p for k in MEASUREMENT_TYPES for p in paths if Path(p).suffix.lower() == k]
        found = importers.discover_run_files(chosen)
        try:
            others = [str(x) for x in folder.iterdir() if x.is_file() and str(x) not in chosen]
        except OSError:
            others = []
        dissolution = dissolution_files.find_dissolution_file([p for p in others if p != found['autosampler'] and p != found['summary']]) or ''
        self.set_sources(found['replicates'] or chosen, found['autosampler'], summary=found['summary'],
                         notes=found['notes'], dissolution=dissolution)
        taken = [x for x, v in (('the autosampler file', found['autosampler']), ('the dissolution file', dissolution)) if v]
        missing = [x for x, v in (('autosampler file', found['autosampler']), ('dissolution file', dissolution)) if not v]
        line = (f'New session: {" and ".join(taken)} {"were" if len(taken) > 1 else "was"} taken from the folder of '
                f'{Path(chosen[0]).name}.' if taken else f'New session from {Path(chosen[0]).name}.')
        if missing:
            line += ' No ' + ' or '.join(missing) + ' was found next to it.'
        if had_previous:
            line += ' The files of the previous session were removed.'
        self.session_line = line
        self.refresh()

    def pick_database(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open the instrument database', '',
                                              'Instrument database (*.mdb);;All files (*)')
        if path:
            self.open_database(path)

    def open_database(self, path):
        """The instrument database: the analyst chooses the day; the autosampler and dissolution files of the
            session are chosen as for an export (they are not kept beside the database)."""
        try:
            days = widgets.run_task(self, 'Reading the days in the instrument database', lambda: winlab_db.instrument_sessions(path))
        except Exception as exc:
            widgets.ui.warn(self, 'Instrument database not readable', exc)
            return
        days = [d for d in days if d['samples']]
        if not days:
            widgets.ui.warn(self, 'Instrument database', 'This database holds no day with measured samples.')
            return
        d = widgets.pick_instrument_day(self, days)
        if d is None:
            return
        h = self.host
        had_previous = bool(h.replicate_paths or h.autosampler_path or h.dissolution_path or h.summary_path)
        day = {'key': d['key'], 'name': d['name'], 'label': winlab_db.session_label(d), 'samples': d['samples']}
        self.set_sources([path], '', dissolution='', day=day)
        self.session_line = (f'Day {day["label"]} of the instrument database. The sample names are read from it '
                             '(section 2). For solid samples, add the dissolution file.' +
                             (' The files of the previous session were removed.' if had_previous else ''))
        self.refresh()

    def edit_names(self):
        h = self.host
        day = h.instrument_day or {}
        db = next((p for p in h.replicate_paths if winlab_db.is_instrument_database(p)), '')
        if not db or not Path(db).is_file():
            widgets.ui.warn(self, 'Sample names', 'The instrument database is not available at ' + (db or 'its place') + '.')
            return
        try:
            rows = widgets.run_task(self, 'Reading the sample names', lambda: winlab_db.instrument_samples(db, day['key']))
        except Exception as exc:
            widgets.ui.warn(self, 'Sample names', exc)
            return
        got = widgets.edit_sample_names(self, rows, dict(h.name_edits),
                                  note=f'Made with Plasmatti {core.APP_VERSION} from {Path(db).name}, day {day.get("label", "")}.')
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
                raise ValueError('The autosampler file is empty.')
            self.set_sources(self.host.replicate_paths, path, summary=self.host.summary_path, notes=self.found_notes)
        except Exception as exc:
            widgets.ui.warn(self, 'Autosampler file not usable', exc)

    def pick_dissolution(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose the dissolution file', '', 'Dissolution file (*.xls *.xlsx *.csv)')
        if not path:
            return
        info = widgets.run_task(self, 'Reading the dissolution file', lambda: dissolution_files.read_dissolution_file(path))
        if not info['entries']:
            widgets.ui.warn(self, 'Dissolution file', 'No sample with a mass could be read from this file. ' + ' '.join(info['problems']) +
                    '\n\nThe file is kept; in step 3 you can enter the values yourself.')
        self.set_sources(self.host.replicate_paths, self.host.autosampler_path, summary=self.host.summary_path,
                         notes=self.found_notes, dissolution=path)

    def demo(self):
        try:
            csv_path, map_path = identification.demo_paths()
        except FileNotFoundError as exc:
            widgets.ui.warn(self, 'Demo missing', exc)
            return
        self.set_sources([csv_path], map_path, demo=True, dissolution='')

    def solid_demo(self):
        try:
            csv_path, map_path, diss_path = identification.solid_demo_paths()
        except FileNotFoundError as exc:
            widgets.ui.warn(self, 'Demo missing', exc)
            return
        self.set_sources([csv_path], map_path, demo=True, dissolution=diss_path)

    def vendor_demo(self, name):
        try:
            path = identification.vendor_demo_path(name)
        except FileNotFoundError as exc:
            widgets.ui.warn(self, 'Demo missing', exc)
            return
        self.set_sources([path], '', demo=True, dissolution='')

    def _select_from_run(self, paths):
        """Pick the replicate export(s) and the autosampler file from a run folder.

        Only files whose names say what they are are suggested; an arbitrary
        spreadsheet next to a CSV is not assumed to be the autosampler file.
        """
        reps = [p for p in paths if (Path(p).suffix.lower() == '.pdf' and importers.classify_pdf(p) == 'replicate') or
                (Path(p).suffix.lower() == '.csv' and importers.classify_csv(p) == 'replicate')]
        found = {}
        for p in reps:
            ext = Path(p).suffix.lower()
            if ext in found:
                raise ValueError(f'More than one replicate {ext} file in this folder. Choose the matching files manually.')
            found[ext] = p
        maps = [p for p in paths if 'autosampler' in Path(p).stem.casefold() and Path(p).suffix.lower() in ('.xls', '.xlsx', '.csv')]
        if not found:
            raise ValueError('No PerkinElmer replicate CSV/PDF export was found in this folder.')
        if len(maps) > 1:
            raise ValueError('More than one autosampler file found. Choose one manually.')
        chosen = [found['.csv'] if '.csv' in found else found['.pdf']]   # the CSV is the source; a PDF only without it
        disc = importers.discover_run_files(chosen)
        others = [p for p in paths if p not in chosen and p not in maps and p != disc['summary']]
        self.set_sources(chosen, maps[0] if maps else disc['autosampler'], summary=disc['summary'],
                         notes=[n for n in disc['notes'] if 'Autosampler file' not in n],
                         dissolution=dissolution_files.find_dissolution_file(others) or '')
        if not maps and not disc['autosampler']:
            widgets.ui.info(self, 'Autosampler file', 'No file named as an autosampler file was found. Choose it with '
                    '"Choose file" next to the autosampler file.')

    def pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Select one analytical run folder')
        if not folder:
            return
        try:
            runs = widgets.run_task(self, 'Indexing run folders', lambda: history.index_history(folder))
            if len(runs) > 1:
                run = self._choose_run(runs)
                if run is None:
                    return
                paths = [str(Path(folder) / x) for x in run.files]
            elif len(runs) == 1:
                paths = [str(Path(folder) / x) for x in runs[0].files]
            else:
                paths = [str(p) for p in Path(folder).iterdir() if p.is_file()]
            self._select_from_run(paths)
        except Exception as exc:
            widgets.ui.warn(self, 'Run folder import failed', exc)

    def _choose_run(self, runs):
        return widgets.pick_history_run(self, runs)

    def pick_archive(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open a ZIP file of sessions', '', 'ZIP archives (*.zip)')
        if not path:
            return
        try:
            runs = widgets.run_task(self, 'Indexing history ZIP', lambda: history.index_history(path))
            run = self._choose_run(runs) if runs else None
            if run is None:
                return
            self.host.reset_project()
            self.host.archive_dir = tempfile.mkdtemp(prefix='plasmati_history_')
            paths = widgets.run_task(self, 'Extracting the selected run', lambda d=self.host.archive_dir: history.materialize_run(path, run, d))
            self._select_from_run(paths)
        except Exception as exc:
            widgets.ui.warn(self, 'History archive import failed', exc)

    def open_saved(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open Plasmatti project', '', 'Plasmatti projects (*.plasmati.json);;JSON (*.json)')
        if path:
            self.load_saved(path)

    def load_saved(self, path):
        try:
            project = widgets.run_task(self, 'Loading Plasmatti project', lambda: history.load_project(path))
        except Exception as exc:
            widgets.ui.warn(self, 'Project not loaded', exc)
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
            widgets.ui.info(self, 'Older project updated', '\n\n'.join(project.migration_notes))
        return True

    def validatePage(self):
        h = self.host
        if not self.isComplete():
            widgets.ui.warn(self, 'Import', 'Choose a measurement file.')
            return False
        try:
            if h.project is None or h.loaded_paths != h.paths:
                # the demos of other instruments go through the import, like a real file of these instruments
                own_demo = h.is_demo and not identification.is_vendor_demo(h.replicate_paths)
                if own_demo and h.dissolution_path:
                    project = widgets.run_task(self, 'Loading the solid demo session', identification.load_solid_demo)
                elif own_demo:
                    project = widgets.run_task(self, 'Loading the demo session', identification.load_demo)
                else:
                    def work(paths=list(h.paths), amap=h.autosampler_path, diss=h.dissolution_path,
                             session=(h.instrument_day or {}).get('key'), names=dict(h.name_edits),
                             windows=dict(h.spectral_windows)):
                        details = {}
                        measured = [x for x in paths if x != diss]
                        readings, notes = importers.load_files(measured, autosampler_path=amap, details=details,
                                                          session=session, names=names, profile=h.export_profile,
                                                          unit=h.export_unit)
                        importers.check_sample_names(readings, bool(amap))
                        project = core.make_project(readings, measured, demo=identification.is_vendor_demo(measured), warnings=notes,
                                                    source_comparison=details)
                        if project.demo:
                            project.settings.project = 'Demo session'
                        if diss:
                            project.extra_fields[dissolution_files.DISSOLUTION_KEY] = dissolution_files.read_dissolution_file(diss)
                        db = next((x for x in measured if winlab_db.is_instrument_database(x)), None)
                        if windows and db and session is not None:
                            spectra.reapply_spectral_windows(project, db, session, windows)
                        return project
                    project = widgets.run_task(self, 'Importing measurements and identifying the run', work)
                if own_demo and h.spectral_windows:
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
            return self.validatePage()
        except vendor_exports.VendorUnitMissing as exc:
            unit = widgets.ask_export_unit(self, exc.path, exc.examples)
            if unit is None:
                return False
            h.export_unit = unit
            return self.validatePage()
        except Exception as exc:
            widgets.ui.warn(self, 'Could not import the run', exc)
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
        widgets.help_row(v, self, 'Answer the questions below, if there are any, then click Next.', 'Questions help', QUESTIONS_HELP)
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
        self.setSubTitle('No questions to answer. Click Next to continue.' if ready else 'Plasmatti needs your answer.')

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
        widgets.help_row(v, self, 'Answer the questions below (known answers are filled in), then click Next.', 'Samples help',
                   PREPARATION_HELP)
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
        widgets.help_row(v, self, 'Check the rules, change one if needed, then click Next.', 'Calculation rules help', widgets.RULES_HELP)
        self.panel = widgets.RulesPanel()
        self.panel.limits_added.connect(lambda: self.host.set_project(self.panel.project))
        v.addWidget(self.panel, 1)

    def initializePage(self):
        h = self.host
        self.panel.load(self.project)

    def validatePage(self):
        h = self.host
        try:
            draft = self.panel.commit()
        except Exception as exc:
            widgets.ui.warn(self, 'Rules not used', exc)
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
CATEGORY_COLOURS = core.CATEGORY_COLOURS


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
        if hi < 0:
            size = f'{abs(hi):.0f}\u2013{abs(lo):.0f} % low'
        elif lo > 0:
            size = f'{lo:.0f}\u2013{hi:.0f} % high'
        else:
            size = f'between {lo:+.0f} % and {hi:+.0f} %'
        names = ', '.join(sorted(e for e, _ in items))
        where = f' (measurement {seq})' if seq is not None else ''
        lines.append(f'<b>The {level:g} mg/L standard {when} the samples{where} reads {size} for {len(items)} elements:</b> '
                     f'{_html.escape(names)}. Probably one problem with that vial or measurement; the results of these '
                     'elements may be biased, the more so the closer a sample was measured to it.')
        covered.update((e, level, when) for e, _ in items)
    for c in checks:
        rest = [when for when in ('before', 'after') if abs(c[when + '_pct']) > tol
                and (c['element'], c['level'], when) not in covered]
        if rest:
            lines.append(_html.escape(core.standard_check_text(c)))
    return lines


def above_highest(r):
    """True when the result is above the highest standard."""
    return any(n.startswith('Above the highest standard') for n in r.notes)


def flag_words(r, rsd_limit=3.0):
    """Plain words for the status flags of one result."""
    words = []
    if getattr(r, 'dilution_used', None) is False:
        words.append('another dilution of this sample is recommended')
    elif getattr(r, 'dilution_used', None):
        words.append('recommended dilution of this sample (\u2605)'
                     + (', not checked with another dilution' if core.NOT_CHECKED_START in r.dilution_note else ''))
    if above_highest(r):
        words.append('above the highest standard (\u2191, extrapolated; dilute and measure again)')
    if 'STANDARD_OFF' in (getattr(r, 'marks', None) or []):
        words.append(core.standard_off_words(r.correction_model) + ' (\u2020)')
    if 'BLANK_OFF' in (getattr(r, 'marks', None) or []):
        words.append(core.BLANK_OFF_WORDS + ' (\u2021)')
    for f in r.flags:
        if f.startswith('BELOW_'):
            words.append(f'below the limit ({f[6:]} {widgets.numeric_text(r.dl)} {r.units})')
        elif f == 'HIGH_CORRECTED_RSD':
            words.append(('imprecise' if r.correction_model == 'instrument' else 'imprecise after blank subtraction')
                         + f' (RSD above {core.CORRECTED_RSD_LIMIT:g} %)')
        elif f == 'BLOCKED':
            words.append('not calculated')
        elif f == 'NEGATIVE':
            words.append('zero or negative result')
        elif f.startswith('MISSING_') and f != 'MISSING_SD':
            words.append('no reporting limit')
        elif f == 'SUMMARY_ONLY':
            words.append('only the average was exported (no replicates)')
        elif f == 'MISSING_SD':
            words.append('no SD available')
        elif f == 'ONE_STANDARD':
            words.append('only the low standard was usable (the higher one has no value); extrapolated above it')
        elif f == 'OTHER_BLANK':
            words.append('standards corrected with the standard blank from the other side of the samples, because '
                         'their own standard blank read as much as a standard')
        elif f == 'OTHER_WAVELENGTH':
            words.append(f'calculated on another wavelength ({r.channel}), because the chosen one has no value for this sample')
        elif f == 'DILUTIONS_DIFFER':
            words.append('the dilutions of this sample differ by more than 10 % (possible matrix effect)')
        elif f == 'REVIEW':
            override = next((n for n in r.notes if 'regime override' in n), '')
            if override:
                choice = 'low' if 'low-standard' in override else 'high'
                words.append(f'{choice} standard chosen by the analyst (marked for review)')
            else:
                words.append('check this result')
        else:
            words.append(f)
    return ', '.join(words) or 'measured'


def plain_block_reason(r, analysis):
    """One plain sentence for why a result was not calculated (None for a low/high decision)."""
    notes = ' '.join(r.notes)
    if 'BOUNDARY_REVIEW' in notes:
        return None
    if 'Instrument value/units unavailable' in notes:
        reason = f'the instrument file has no values for {r.channel}'
    elif 'not measured for this sample' in notes:
        reason = f'{r.channel} was not measured for this sample'
    else:
        reason = (r.notes[-1] if r.notes else 'the calculation could not be completed').rstrip('.')
    other = next((n for n in r.notes if n.startswith('Another wavelength was not used') or
                  n.startswith(f'No other wavelength of {r.element} has usable standards')), '')
    if other and other.rstrip('.') != reason:
        reason += '. ' + other.rstrip('.')
    if any(w_.startswith(f'{r.element}: no complete valid standard pairs') for w_ in getattr(analysis, 'warnings', []) or []) \
            or any(n.startswith(f'{r.element}: no complete valid standard pairs') for n in analysis.notes):
        reason += (f', and no {r.element} wavelength has usable standards '
                   '(a low and a high standard before and after the samples)')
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


def result_explanation(r, rsd_limit=3.0):
    """How one result was calculated, as numbered plain steps (HTML)."""
    import html
    f = widgets.numeric_text
    e = html.escape

    def g(x, n=4):
        return '-' if x is None or not (-1e15 < x < 1e15) else f'{x:.{n}g}'

    def pct(x):
        return '-' if x is None or not (-1e15 < x < 1e15) else f'{x:.1f} %'
    head = (f'<p style="font-size:15px; font-weight:650; margin:0;">{e(r.report_name)}: {e(r.element)}</p>'
            f'<p style="margin:2px 0 8px 0; color:#475569;">Wavelength {e(r.channel)}</p>')
    if r.dilution_note:
        head += f'<p style="margin:0 0 8px 0; color:#1E3A8A;">{e(r.dilution_note)}</p>'
    if 'OTHER_WAVELENGTH' in r.flags and r.notes:
        head += f'<p style="margin:0 0 8px 0; color:#7C2D12;">{e(next((n for n in r.notes if n.startswith("Calculated on ")), r.notes[0]))}</p>'
    if 'OTHER_BLANK' in r.flags:
        note = next((n for n in r.notes if n.startswith('The standard blank ') and 'were corrected with' in n), '')
        if note:
            head += f'<p style="margin:0 0 8px 0; color:#7C2D12;">{e(note)}</p>'
    shown = 'not calculated' if r.category == 'blocked' else f'{e(r.reported)} {e(r.units)}'
    head += (f'<p style="font-size:15px; margin:0 0 4px 0;">Result: <b>{shown}</b>'
             + (f', SD {e(r.sd_display)}' if r.category != 'blocked' and r.sd_display not in ('', 'n/a') else '') + '</p>'
             f'<p style="margin:0 0 8px 0;">Status: {e(flag_words(r, rsd_limit))}</p>')
    steps = []
    reps = r.raw_replicates or []
    if reps:
        steps.append(f'The instrument measured {len(reps)} replicates: {e(", ".join(g(x) for x in reps))} mg/L '
                     f'(RSD {pct(r.rsd_initial)}).')
        if r.rejected_indices:
            how = f'by {core.replicate_test_name(getattr(r, "replicate_rule", "grubbs"))} (95 %)'
            steps.append(f'Replicate{"s" if len(r.rejected_indices) > 1 else ""} '
                         f'{e(", ".join(str(i) for i in r.rejected_indices))} '
                         f'{"were" if len(r.rejected_indices) > 1 else "was"} removed {how}. '
                         f'{len(r.kept_indices)} kept, RSD now {pct(r.rsd_final)}.')
        else:
            steps.append(f'All replicates were kept (RSD {pct(r.rsd_final)}).')
    else:
        steps.append('No replicates were exported for this measurement.')
    if r.category == 'blocked':
        reason = '; '.join(r.notes[-2:]) if r.notes else 'the calculation could not be completed'
        if any('BOUNDARY_REVIEW' in n for n in r.notes):
            reason = (f'it is not clear whether the low or the high standard applies (low: {g(r.low_candidate_mg_l)} mg/L, '
                      f'high: {g(r.high_candidate_mg_l)} mg/L). Answer the decision at the top of the page.')
        steps.append('Not calculated: ' + e(reason))
    else:
        kept = [reps[i - 1] for i in r.kept_indices if 0 < i <= len(reps)] if r.rejected_indices and reps else []
        if kept:
            mean_used = sum(kept) / len(kept)
            label = 'Mean of the kept replicates'
        else:
            mean_used = r.original_mean
            label = "Mean of the replicates (the instrument's own mean)" if reps else 'Mean (from the instrument file)'
        drift_note = next((n for n in r.notes if n.startswith(core.DRIFT_NOTE_START)), '')
        if r.correction_model == 'instrument':
            steps.append(f'{label}: {g(mean_used)} mg/L. This is the instrument\'s own result in the measured solution. It is '
                         'not corrected; the blanks and standards were only checked.')
        elif drift_note:
            steps.append(f'{label}: {g(mean_used)} mg/L. ' + e(drift_note)
                         + f' Result: {g(r.corrected_mean_mg_l)} mg/L in the measured solution.')
        else:
            y = mean_used - r.blank if mean_used is not None and r.blank is not None else None
            one_blank = next((n for n in r.notes if n.startswith('The run has a sample blank on one side')), '')
            where = (re.search(r'\(measurement (\d+)\)', one_blank) if one_blank else None)
            how_blank = (f'measurement {where.group(1)}, the only sample blank, not interpolated' if where else
                         'interpolated between the blanks before and after the samples')
            steps.append(f'{label}: {g(mean_used)} mg/L. The sample blank ({g(r.blank)} mg/L, {how_blank}) '
                         f'was subtracted: y = {g(y)} mg/L.')
            one_sided = next((n for n in r.notes if n.startswith('Standards were measured on one side of this sample')), '')
            if one_sided:
                steps.append(e(one_sided))
            planned_one = next((n for n in r.notes if n.startswith('The run has one standard for ')), '')
            one_standard = any(n.startswith('Only the ') and 'standard was usable' in n for n in r.notes)
            both_lines = any(n.startswith('Replicates on both sides of the low standard') for n in r.notes)
            if planned_one:
                steps.append(f'The run has one standard for {e(r.element)} ({f(r.standard_level)} mg/L): line through zero '
                             f'and this standard, y \u00f7 {g(r.cal_slope, 6)} = {g(r.corrected_mean_mg_l)} mg/L in the '
                             'measured solution.'
                             + (' This is above the standard, so it is extrapolated.' if 'ONE_STANDARD' in r.flags else ''))
            elif one_standard:
                steps.append(f'Only the {f(r.standard_level)} mg/L standard was usable (the instrument gave no value for the '
                             f'higher standard): line through zero and that standard, y \u00f7 {g(r.cal_slope, 6)} = '
                             f'{g(r.corrected_mean_mg_l)} mg/L in the measured solution.'
                             + (' This is above the standard, so it is extrapolated.' if 'ONE_STANDARD' in r.flags else ''))
            elif both_lines:
                steps.append('The kept replicates lie on both sides of the low standard, so each replicate was converted '
                             'with its own line (through zero and the low standard below it, through the low and the high '
                             f'standard above it). The result is their mean, {g(r.corrected_mean_mg_l)} mg/L in the '
                             f'measured solution, and their SD.')
            elif r.correction_model == 'two_point':
                if r.cal_intercept == 0:
                    steps.append(f'At or below the low standard, so on the calibration line through zero and the low standard: '
                                 f'y \u00f7 {g(r.cal_slope, 6)} = {g(r.corrected_mean_mg_l)} mg/L in the measured solution.')
                else:
                    # (y - b) with a negative intercept is written (y + |b|), not (y - -b)
                    sign = '\u2212' if r.cal_intercept > 0 else '+'
                    steps.append(f'Above the low standard, so on the calibration line through the low and the high standard '
                                 f'(slope {g(r.cal_slope, 6)}, intercept {g(r.cal_intercept, 4)}): (y {sign} '
                                 f'{g(abs(r.cal_intercept), 4)}) \u00f7 {g(r.cal_slope, 6)} = {g(r.corrected_mean_mg_l)} mg/L '
                                 'in the measured solution.')
            else:
                steps.append(f'Divided by the standard factor of the {f(r.standard_level)} mg/L standard ({g(r.standard_factor, 6)}): '
                             f'{g(r.corrected_mean_mg_l)} mg/L in the measured solution.')
        if r.units == 'mg/kg' and r.volume_ml is None and r.mass_used_g is None:
            steps.append(f'Multiplied by the dilution factor {f(r.applied_dilution)}. The instrument was calibrated with '
                         'solid standards, so its concentration is already in the solid (mg/kg); no mass or volume is '
                         'applied.')
        elif r.units == 'mg/kg':
            steps.append(f'Converted to mg/kg: \u00d7 final volume {f(r.volume_ml)} mL \u00f7 mass {f(r.mass_used_g)} g '
                         f'\u00d7 dilution {f(r.applied_dilution)}.')
        else:
            steps.append(f'Multiplied by the dilution factor {f(r.applied_dilution)}.')
        if any(fl.startswith('BELOW_') for fl in r.flags):
            steps.append(f'Calculated value {g(r.report_value)} {e(r.units)} is below the limit of {lim_text(r)} {e(r.units)} '
                         f'({e(r.limit_kind)}), so it is reported as "{e(r.reported)}".')
        elif r.dl is None:
            steps.append(f'Result {e(r.reported)} {e(r.units)}. There is no reporting limit for this wavelength.')
        else:
            steps.append(f'Result {e(r.reported)} {e(r.units)} (limit {lim_text(r)} {e(r.units)}, {e(r.limit_kind)}).')
    if r.units == 'mg/kg' and r.volume_ml is None and r.mass_used_g is None:
        steps = [x.replace('mg/L', 'mg/kg') for x in steps]     # calibrated with solid standards
    body = ''.join(f'<li style="margin-bottom:4px;">{x}</li>' for x in steps)
    foot = (f'<p style="color:#475569; margin-top:8px;">Measurement {r.sequence}, autosampler position {r.position}, '
            f'instrument name "{e(r.sample_id)}"' + (f', file {e(Path(r.source).name)}' if r.source else '') + '.</p>')
    other = [n for n in r.notes if 'BOUNDARY_REVIEW' not in n]
    if other:
        foot += '<p style="color:#475569;">Notes: ' + e(' '.join(other)) + '</p>'
    return (head + '<p style="font-weight:650; margin:4px 0;">How it was calculated</p>'
            f'<ol style="margin-left:-20px;">{body}</ol>' + foot)


RESULTS_HELP = (
    '## This page\n'
    'Every result of every sample is shown. Click a result to see, step by step, how it was calculated (on the right).\n\n'
    '## Colours\n'
    'White = measured. Grey = below the limit, shown as "<limit". Orange = needs attention (for example imprecise '
    'after blank subtraction). Red = not '
    'calculated. The filter buttons above the table have the same colours and show only that group when clicked. '
    'The same colours are used in the exported workbooks.\n'
    'A result without a reporting limit is white, and its status says "no reporting limit". It is orange only when it is '
    'imprecise (RSD above 10 %), zero or negative, or has another reason to check it.\n'
    'Below the limit is a normal outcome, not an error. Near zero the replicates scatter a lot, so a high RSD on a '
    'below-limit result is expected; such results count as "below limit". Their flag stays in the details and in the '
    'export.\n'
    '★ after a value: the sample was measured at more than one dilution, and this is the dilution Plasmatti recommends '
    'for this element. It is the least diluted result that is inside the calibration range, above the limit, and agrees '
    'within 10 % with the next dilution. The next dilution can check it only when it reads at least 25 times the limit; '
    'otherwise the explanation of the result says "not checked". When the least diluted result is below the limit, '
    'the star is on that one. All dilutions are exported, and the choice is yours.\n'
    '↑ after a value: above the highest standard (extrapolated); dilute the sample and measure again.\n'
    '† after a value: corrected with a standard that reads more than 10 % from its nominal value; the result may be '
    'biased.\n'
    '‡ after a value: only for results without correction: the sample blank is not close to zero.\n'
    'These marks are information: the colour of the result does not change. They are also shown in the '
    'exported workbooks and in the Remarks column.\n'
    'When the chosen wavelength has no value for one sample (for example saturated), the sample is calculated on '
    'another wavelength of the same element, but only if that wavelength agrees with the chosen one on the other '
    'samples (at least 5 samples above the limit, not above the highest standard and without high scatter on both, '
    'median ratio 0.90 to 1.10, at least 75 % of them within 10 %). Such a result is orange, and its explanation names the wavelength. Otherwise it stays red, with the '
    'reason.\n'
    'When the standard blank on one side of the samples reads as much as a standard (for example a wrong solution '
    'in the tube), the standards on that side are corrected with the standard blank of the other side, but only '
    'if the standards themselves fit that blank. Such a result is orange, and its explanation gives both blanks.\n\n'
    '## Checks\n'
    'The orange bar "Checks" opens: standards more than 10 % from their known value (grouped when one standard reading '
    'is off for several elements), results above the highest standard, and results that could not be calculated with '
    'the reason. They are information only; no result is changed.\n\n'
    '## Grid or List\n'
    'The grid shows samples in rows and elements in columns, like the exported workbook. The list shows one result '
    'per row with its status.\n\n'
    '## Changing something\n'
    'Click an earlier step in the list on the left (for example "4. Calculation rules"), change it, and click Next '
    'until you are back here; the results are calculated again. "More" (bottom right) opens the identification of '
    'samples, blanks and standards, the method and wavelengths, and all processing notes. "Choice of wavelengths" shows '
    'every wavelength of every element with the numbers that decided the choice.')


EXPORT_HELP = (
    '## This page\n'
    'The folder is filled in with the folder of the run\'s measurement file, so the results are kept with the run. '
    'Click Browse to choose another folder. Plasmatti makes a new folder there each time, named after the run and '
    'the date, so nothing is ever overwritten and the run\'s own files are not changed.\n\n'
    '## The five files\n'
    'ICP results - review.xlsx: the results for checking, in the report layout, coloured as '
    'on the Results page, with remarks and a Notes sheet.\n'
    'ICP results - report.xlsx: the results for the researcher on one sheet, in the same layout without colours '
    'or remarks, with the numbers stored rounded as shown, every dilution of a sample on its own row (★ = recommended), and how to cite Plasmatti. For solid samples it shows mg/kg only, with one limit per '
    'element: the average of the samples\' limits, rounded up. When the limits differ too much (for example results '
    'from different dilutions), the limit of each sample is listed under the table.\n'
    'Detailed explanations.docx: every calculation in words and formulas: the rules, the wavelength choice, the '
    'standards, one result worked out in full per element and a table of every sample.\n'
    'Detailed calculations.xlsx: the same numbers as tables (every replicate, blank, standard and decision), to sort, '
    'filter and check.\n'
    'Project.plasmati.json: the saved project. Open it later with "More options" → "Open saved project" on the Import '
    'page, even if the instrument files have been moved.\n\n'
    'Usually only ICP results - report.xlsx goes to the researcher; keep the other files with the run.\n\n'
    '## Citation\n'
    'If you use Plasmatti in your work, please cite the article shown at the bottom of the page ("Copy citation").\n\n'
    '## If something goes wrong\n'
    '"Access is denied": Windows does not allow writing in that folder (company protection sometimes blocks '
    'Documents or a network folder). Choose another folder, for example the Desktop or a project folder.')
# --------------------------------------------------------------------------
# Advanced tools: plots of the data behind the results (read only)
# --------------------------------------------------------------------------

PLOT_BLUE, PLOT_ORANGE, PLOT_GREEN, PLOT_RED, PLOT_GREY = '#1D4ED8', '#C2410C', '#15803D', '#B91C1C', '#64748B'
PLOT_LEVEL_COLOURS = ['#1D4ED8', '#C2410C', '#15803D', '#7C3AED', '#0E7490', '#A16207']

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
    """A number for an axis label: 3 significant digits for very small or large values, otherwise 6."""
    if v == 0:
        return '0'
    a = abs(v)
    return f'{v:.3g}' if a < 1e-3 or a >= 1e5 else f'{v:.6g}'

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
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 220)

    def set_plot(self, title, xlabel, ylabel, series, empty_text='No data to show.'):
        """series: dicts with label, points [(x, y, tooltip)], colour, line (True/False/'dash'/'dot'),
            marker ('o', 's', 'x' or None), filled (True/False)."""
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
        if x1 == x0:
            x0, x1 = x0 - (abs(x0) or 1) * .1, x1 + (abs(x1) or 1) * .1
        if y1 == y0:
            y0, y1 = y0 - (abs(y0) or 1) * .1, y1 + (abs(y1) or 1) * .1
        px, py = (x1 - x0) * .06, (y1 - y0) * .08
        return [x0 - px, x1 + px, y0 - py, y1 + py]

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
            p.setPen(QColor(PLOT_GREY))
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.empty_text)
            p.end()
            return
        r = self.frame()
        p.setPen(QPen(QColor('#E2E8F0'), 1))
        for t in nice_ticks(view[0], view[1]):
            q = self.to_px(t, view[2], view, r)
            p.drawLine(QPointF(q.x(), r.top()), QPointF(q.x(), r.bottom()))
        for t in nice_ticks(view[2], view[3]):
            q = self.to_px(view[0], t, view, r)
            p.drawLine(QPointF(r.left(), q.y()), QPointF(r.right(), q.y()))
        p.setPen(QPen(QColor('#334155'), 1))
        p.drawRect(r)
        for t in nice_ticks(view[0], view[1]):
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
            colour = QColor(s.get('colour', PLOT_BLUE))
            pts = [(x, y, tip) for x, y, tip in s['points'] if x is not None and y is not None
                   and math.isfinite(x) and math.isfinite(y)]
            line = s.get('line')
            if line and len(pts) > 1:
                pen = QPen(colour, 1.6)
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
                p.setPen(QPen(colour, 1.6))
                p.setBrush(QBrush(colour) if s.get('filled', True) else QBrush(QColor('#FFFFFF')))
                self.draw_marker(p, marker, q, 4.5)
        self.draw_overlay(p, view, r)
        p.setClipping(False)
        for x0, y0, s in self.legend_layout()[0]:
            y = y0 + 9
            colour = QColor(s.get('colour', PLOT_BLUE))
            pen = QPen(colour, 1.6)
            if s.get('line') == 'dash':
                pen.setStyle(Qt.DashLine)
            elif s.get('line') == 'dot':
                pen.setStyle(Qt.DotLine)
            p.setPen(pen)
            if s.get('line'):
                p.drawLine(QPointF(x0, y), QPointF(x0 + 22, y))
            if s.get('marker'):
                p.setPen(QPen(colour, 1.6))
                p.setBrush(QBrush(colour) if s.get('filled', True) else QBrush(QColor('#FFFFFF')))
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
        # wheel: both axes; Shift: only the vertical axis; Ctrl: only the horizontal axis (as in CHNSetti)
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
    """An emission spectrum with the integration window drawn as in CHNSetti: the shaded peak area with its two
        edges on the curve and the two background correction points (BGC) joined by the straight background line. All four are dragged
        along the curve and may sit between two measured points (0.01 point); the arrow keys move the marker last
        used by one point (Shift: 10, Ctrl: 0.1). A label on the peak gives the net intensity and, while dragging,
        its change since the drag started."""

    HANDLES = ('start', 'end', 'left', 'right')
    # WinLab32's words: the "Peak Area" algorithm sums the measured points between the two peak area markers
    # ("Points Per Peak" in the method); BGC1 and BGC2 are the background correction points, either one on either side.
    NAMES = {'start': 'Peak area', 'end': 'Peak area', 'left': 'BGC', 'right': 'BGC'}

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
        p.setPen(QPen(QColor(PLOT_ORANGE), 2))
        p.drawLine(pt(w['left'], y0), pt(w['right'], y1))
        ref = self.reference
        if ref and any(abs(ref[k] - w[k]) > 1e-9 for k in self.HANDLES):
            # where the instrument's own points are: faint, so the analyst sees both
            faint = QColor(PLOT_GREY)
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
            c = QColor(PLOT_ORANGE if name in ('left', 'right') else PLOT_BLUE)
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
        foot = f'r = {rr:.5f}   read back {cal["low"]:.1f} to {cal["high"]:.1f} %'
        width = max(230, fm.horizontalAdvance(foot) + 20, fm.horizontalAdvance('Calibration with this window') + 20)
        box = QRectF(r.right() - width - 6, r.top() + 6, width, 170)
        self._inset = box
        p.setPen(QPen(QColor('#94A3B8'), 1))
        p.setBrush(QColor(255, 255, 255, 240))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QColor('#0F172A'))
        p.drawText(QRectF(box.left(), box.top() + 3, box.width(), fm.height()), Qt.AlignCenter, 'Calibration with this window')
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
        lines = [f'net intensity {net:.6g}']
        if self._handle and self._drag_net:
            lines.append(f'{100 * (net - self._drag_net) / abs(self._drag_net):+.2f} % since the drag started')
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
    '## What this tab shows\n'
    'For every wavelength the instrument records a short spectrum around the line in each replicate. It adds the '
    'measured points at the top of the peak (the peak area, shaded; "Points Per Peak" in the WinLab method, 3 here) '
    'and subtracts a straight background line through two background correction points (BGC, one on each side; '
    'BGC1 and BGC2 in the WinLab method). These positions are set in the instrument\'s method; Plasmatti reads them '
    'from the instrument database, so the window shown at first is the instrument\'s own window. The dotted green '
    'line only marks the line\'s wavelength: it is not used in the calculation.\n\n'
    '## Should the window be moved?\n'
    'Usually not. The instrument\'s window is right for most wavelengths and samples, and moving it out of habit, or '
    'to get a result that looks better, makes the result depend on the person instead of the measurement. Use this '
    'tab mainly to look: in the samples, the BGC points should sit on flat background, as in the blank and '
    'the standards.\n\n'
    '## When moving can be justified\n'
    'BGC points: when the sample\'s spectrum shows that a BGC point sits on a line of another element '
    '(too much is subtracted, the result comes out too low or even negative), or on a slope or bump that comes from '
    'the sample and not from the standards. Move it to a flat place close to the peak, where sample, blank and '
    'standards all look like background.\n'
    'Peak area: rarely, only when the peak in the samples is shifted or broader than in the standards. A wider '
    'peak area mostly adds noise. Another wavelength of the same element is often the better choice.\n\n'
    '## If you move something\n'
    '1. Decide from the spectra, not from the result: you should be able to point to what is wrong at the old place.\n'
    '2. Look at several samples and at the standards, not only one sample.\n'
    '3. Check the effect: the standards should still read back correctly (tab Instrument calibration), and the '
    'results should not change in a way the spectrum does not explain.\n'
    '4. Consider another wavelength of the element first.\n'
    'The window always belongs to the whole wavelength (every standard, blank and sample), nothing changes until '
    '"Apply to this wavelength", and the outputs record the window and the line. "Back to the instrument\'s values" '
    'undoes it.')

class AdvancedToolsDialog(QDialog):
    """Plots of the data behind the results. Opening it, or anything done in it, never changes a result."""

    def __init__(self, parent, project, analysis, element=None, sequence=None, adopt=None):
        """adopt: called with a change, a function that changes a project (Apply in the Spectra tab). The host
            applies it to its project as it is at that moment (the window is not modal, so the project can have changed
            since the dialog opened) and returns (project, analysis) as they are afterwards. Without it, the Spectra
            tab cannot apply a window."""
        super().__init__(parent)
        self.adopt = adopt
        self.setWindowTitle('Advanced tools')
        self.resize(1180, 780)
        self.project, self.analysis = project, analysis
        _, _, self.model = explanations.calculation_model(project, analysis)
        self.elements = {e['element']: e for e in self.model['elements']}
        v = QVBoxLayout(self)
        note = QLabel('These plots show the data behind the results. Nothing here changes a result, except "Apply to this '
                      'wavelength" in the Spectra tab, which can be undone. Point at a symbol to see its values; the mouse '
                      'wheel zooms, dragging moves the view and a double-click shows everything again.')
        note.setWordWrap(True)
        v.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(QLabel('Element:'))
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
        self.rep_list.setMaximumWidth(400)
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
        widgets.help_row(sl, self, 'The window starts as the instrument\'s own. Usually it should not be moved: look here that '
                   'the BGC points sit on flat background in the samples.', 'Spectra', SPECTRA_HELP)
        top = QHBoxLayout()
        top.addWidget(QLabel('Wavelength:'))
        self.spec_channel = QComboBox()
        self.spec_channel.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.spec_channel.setMinimumWidth(220)
        top.addWidget(self.spec_channel)
        top.addSpacing(16)
        top.addWidget(QLabel('Compare with:'))
        self.spec_blank = QCheckBox('nearest sample blank')
        self.spec_blank.setChecked(True)
        self.spec_std = QCheckBox('highest calibration standard')
        self.spec_std.setChecked(False)     # often far taller than a sample's peak
        top.addWidget(self.spec_blank)
        top.addWidget(self.spec_std)
        top.addStretch(1)
        self.spec_found = QPushButton('Find the peak area from the spectra')
        self.spec_found.setToolTip('Follows the standards\' peak down to the background on both sides, stopping before a '
                                   'neighbouring peak (as CHNSetti\'s advanced boundaries). Only moves the window.')
        top.addWidget(self.spec_found)
        self.spec_reset = QPushButton('Back to the instrument\'s window')
        top.addWidget(self.spec_reset)
        sl.addLayout(top)
        act = QHBoxLayout()
        self.spec_state = QLabel('')
        self.spec_state.setWordWrap(True)
        act.addWidget(self.spec_state, 1)
        self.spec_apply = QPushButton('Apply to this wavelength')
        self.spec_apply.setToolTip('Work out every solution of this wavelength again with this window and use the new values in the results')
        self.spec_undo = QPushButton('Back to the instrument\'s values')
        act.addWidget(self.spec_apply)
        act.addWidget(self.spec_undo)
        mid = QHBoxLayout()
        self.spec_list = QListWidget()
        self.spec_list.setMaximumWidth(400)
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
        self.tabs.addTab(cor, 'Standards and correction')
        # Drift
        dr = QWidget()
        dl = QVBoxLayout(dr)
        self.drift_plot = XYPlot()
        self.blank_plot = XYPlot()
        dl.addWidget(self.drift_plot, 3)
        dl.addWidget(self.blank_plot, 2)
        self.tabs.addTab(dr, 'Through the run')
        # Instrument calibration
        cal = QWidget()
        kl = QHBoxLayout(cal)
        self.cal_list = QListWidget()
        self.cal_list.setMinimumWidth(360)
        self.cal_list.setMaximumWidth(440)
        kl.addWidget(self.cal_list)
        right = QVBoxLayout()
        self.cal_samples = QCheckBox('Show the samples of this day on the curve')
        self.cal_samples.setChecked(True)
        right.addWidget(self.cal_samples)
        self.cal_plot = XYPlot()
        right.addWidget(self.cal_plot, 3)
        self.cal_table = QTableWidget(0, 7)
        self.cal_table.setHorizontalHeaderLabels(['Standard (mg/L)', 'Intensity', 'Read back (mg/L)', 'Recovery (%)',
                                                  'Residual', 'Line moves without it\n(% of range)', 'Remark'])
        self.cal_table.verticalHeader().setVisible(False)
        self.cal_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.cal_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.cal_table.setMaximumHeight(170)
        right.addWidget(self.cal_table, 1)
        self.cal_text = QLabel('')
        self.cal_text.setWordWrap(True)
        right.addWidget(self.cal_text)
        kl.addLayout(right, 1)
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
        self.rep_list.blockSignals(True)
        self.rep_list.clear()
        for r in self.rep_rows:
            self.rep_list.addItem(f'{r.report_name or r.sample_id}   (measurement {r.sequence}, position {r.position})')
            self.rep_list.item(self.rep_list.count() - 1).setToolTip(self.rep_list.item(self.rep_list.count() - 1).text())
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
            message = ('The spectra are shown only for a session opened from the instrument database (results.mdb): '
                       'the exported files do not hold them.')
        elif not Path(day['path']).is_file():
            message = f'The instrument database is no longer at {day["path"]}.'
        else:
            try:
                self.spectra = widgets.run_task(self, 'Reading the spectra', lambda: spectra.instrument_spectra(day['path'], day['key']))
            except Exception as exc:
                message = f'The spectra could not be read: {exc}'
        for widget in (self.spec_channel, self.spec_list, self.spec_blank, self.spec_std, self.spec_reset, self.spec_found):
            widget.setEnabled(bool(self.spectra))
        for widget in (self.spec_apply, self.spec_undo, self.spec_state):
            widget.setVisible(bool(self.spectra))
        self.spec_list.setVisible(bool(self.spectra))
        if not self.spectra:
            self.spec_plot.set_plot('', '', '', [], message or 'No spectra in the instrument database for this day.')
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
            self.spec_channel.addItem(c + ('   (chosen)' if c == chosen else ''), c)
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
            self.start_windows[channel] = widgets.run_task(self, 'Finding the instrument\'s window', find)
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
            for title, group, is_cal in (('Instrument calibration', calibration, True), ('Measurements of the run', run, False)):
                if not group:
                    continue
                head = QListWidgetItem(title)
                font = head.font()
                font.setBold(True)
                head.setFont(font)
                head.setFlags(Qt.NoItemFlags)
                head.setForeground(QColor('#0F172A'))
                head.setToolTip('The solutions the instrument calibrated with, measured before the run.' if is_cal else
                                'The blanks, standards and samples of the run, in measurement order.')
                self.spec_list.addItem(head)
                self.spec_rows.append(None)
                for sp in group:
                    kind = '' if is_cal else roles.get(sp['measurement'], '')
                    item = QListWidgetItem(f'   {sp.get("shown", sp["measurement"])}   {sp["name"]}' +
                                           (f'   ({kind.lower()})' if kind else ''))
                    if is_cal:
                        item.setBackground(tint)
                        item.setToolTip('A calibration solution of the instrument: its peak is worked out with the same '
                                        'window as every other solution of this wavelength.')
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
            self.spec_plot.set_plot('', '', '', [], 'No spectra for this element on this day.')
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
            return [(x, y, f'{label}: {x:.4f} nm, intensity {y:.6g}') for x, y in zip(xs, sp['values'])]
        series = [{'label': f'{name}, replicates' if k == 0 else '', 'points': pts(sp, f'{name}, replicate {sp["replicate"]}'),
                   'colour': blues[k % len(blues)], 'line': True} for k, sp in enumerate(mine)]
        roles = {a.sequence: a.role for a in self.project.assignments.values()} if self.project.assignments else {}
        if self.spec_blank.isChecked():
            blanks = [sp for sp in grid['spectra'] if roles.get(sp['measurement']) in ('Sample blank', 'Both blanks')
                      and sp['measurement'] != measurement]
            if blanks:
                near = min({sp['measurement'] for sp in blanks}, key=lambda m: abs(m - measurement))
                sp = next(sp for sp in blanks if sp['measurement'] == near)
                series.append({'label': f'{sp["name"]} (sample blank, measurement {near})', 'colour': PLOT_GREY,
                               'line': 'dash', 'points': pts(sp, sp['name'])})
        if self.spec_std.isChecked():
            stds = [x for x in grid.get('standards', []) if x['used'] and x['conc'] is not None]
            if stds:
                top = max(stds, key=lambda x: x['conc'])
                sp = next((sp for sp in grid['spectra'] if sp['mean'] == top['mean'] and sp['measurement'] != measurement), None)
                if sp:
                    series.append({'label': f'{sp["name"]} (calibration standard)', 'colour': PLOT_ORANGE,
                                   'line': 'dash', 'points': pts(sp, sp['name'])})
        nominal = grid.get('nominal')
        if nominal is not None:
            ys = [p[1] for s_ in series for p in s_['points']]
            series.append({'label': f'{nominal:g} nm', 'colour': PLOT_GREEN, 'line': 'dot',
                           'points': [(nominal, min(ys), ''), (nominal, max(ys), '')]})
        view = self.spec_plot._view if keep_view else None
        shown = mine[0].get('shown', measurement) if mine else measurement
        self.spec_plot.set_plot(f'{channel}: measurement {shown}, {name}' + ('   (made-up demo data)' if self.project.demo else ''),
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
            widgets.ui.info(self, 'Peak area', 'No clear peak was found in the standards\' spectra near the line, so the window '
                    'was not moved.')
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
        nm = lambda i: grid['start'] + i * grid['step']
        mine = [sp for sp in grid['spectra'] if sp['measurement'] == measurement]
        text = (f'Window: peak area {nm(win["start"]):.4f} to {nm(win["end"]):.4f} nm ({win["end"] - win["start"] + 1:g} points), '
                f'BGC at {nm(win["left"]):.4f} and {nm(win["right"]):.4f} nm. ')
        nets = [spectra.window_net(sp['values'], win) for sp in mine]
        inst = [sp['net'] for sp in mine if sp['net'] is not None]
        if nets:
            n_mean = sum(nets) / len(nets)
            text += f'This measurement: net intensity {n_mean:.6g}'
            if inst:
                i_mean = sum(inst) / len(inst)
                text += f' (instrument {i_mean:.6g}' + (f', {100 * (n_mean - i_mean) / abs(i_mean):+.2f} %)' if i_mean else ')')
            lines, conc = spectra.window_concentrations(grid, win)
            c = conc.get(measurement)
            ic = mine[0]['instrument_conc'] if mine else None
            if c is not None:
                text += f'; concentration {c:.6g} mg/L' + (f' (instrument {ic:.6g}' + (f', {100 * (c - ic) / abs(ic):+.2f} %)'
                                                                                     if ic else ')') if ic is not None else '')
                text += ' in the measured solution, before Plasmatti\'s blank and standard correction'
            text += '. '
        start = self.start_windows.get(channel) or (None, None, False)
        if start[2]:
            own = start[0]
            if win == own:
                text += ('This is the instrument\'s own window, worked out from the numbers the instrument stored (it gives '
                         'the instrument\'s net intensities to the last digit). ')
            else:
                text += (f'The instrument\'s own window: peak area {nm(own["start"]):.4f} to {nm(own["end"]):.4f} nm (3 points), '
                         f'BGC at {nm(own["left"]):.4f} and {nm(own["right"]):.4f} nm; the faint marks show where its '
                         'points are. ')
        elif start[1] is not None:
            text += (f'On this wavelength the instrument\'s background works differently, so its window cannot be drawn '
                     f'exactly: the window shown is the closest one (median difference {100 * start[1]:.2f} %). ')
        text += ('The window belongs to the wavelength: it is the same for every solution of this wavelength, '
                 'standards included. Drag an edge of the peak area or a BGC point along the curve.')
        if identification.made_up_spectra(self.project):
            text = ('Demo: these spectra are made up from the demo\'s numbers' +
                    (f'; on {spectra.DEMO_INTERFERED_CHANNEL} a neighbouring line sits 0.048 nm from the line, to show what '
                     'moving the window does' if channel == spectra.DEMO_INTERFERED_CHANNEL else '') + '. ' + text)
        self.spec_text.setText(text)
        self.show_apply_state()

    def show_apply_state(self):
        channel = self.spec_channel.currentData()
        applied = ((self.project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).get(channel)
        win = self.windows.get(channel)
        same = bool(applied) and applied['window'] == win
        if applied:
            try:
                when = _dt.datetime.fromisoformat(applied['time']).astimezone().strftime('%d.%m.%Y %H:%M')
            except (ValueError, TypeError):
                when = str(applied.get('time', ''))[:16]
            text = (f'Applied ({when}): the results of {channel} use the window '
                    f'{applied["window_nm"]}.' + ('' if same else ' The window shown is different: click Apply to use it.'))
        else:
            text = f'The results of {channel} use the instrument\'s values.'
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
        if not widgets.ui.ask(self, 'Apply to this wavelength',
                      f'Work out every measurement of {channel} again with this window?\n\nThe calibration line is refitted on '
                      'the instrument\'s calibration standards with the same window, and the new concentrations replace the '
                      'instrument\'s values of this wavelength in the results. The instrument database is not changed. The '
                      'outputs record the window and the line, and "Back to the instrument\'s values" undoes it.'):
            return
        done = {}

        def change(project):
            done['record'] = spectra.apply_spectral_window(project, grid, channel, win)
        try:
            after = self.adopt(change)
        except Exception as exc:
            widgets.ui.warn(self, 'Not applied', exc)
            return
        self.refresh_after_change(*after)
        record = done['record']
        kept = record['kept_instrument_values']
        widgets.ui.info(self, 'Applied', f'{len(record["original"])} measurement(s) of {channel} were worked out again.' +
                (f' Measurement(s) {", ".join(map(str, kept))} have no value to work out (instrument error or not measured).'
                 if kept else ''))

    def undo_window(self):
        channel = self.spec_channel.currentData()
        if self.adopt is None or not ((self.project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}).get(channel):
            return
        try:
            after = self.adopt(lambda project: spectra.undo_spectral_window(project, channel))
        except Exception as exc:
            widgets.ui.warn(self, 'Not undone', exc)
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
        series = [{'label': 'kept', 'points': kept, 'colour': PLOT_BLUE, 'marker': 'o'},
                  {'label': 'removed by the replicate rule', 'points': removed, 'colour': PLOT_RED, 'marker': 'x'}]
        vals = [x for _, x, _ in kept]
        n = len(r.raw_replicates)
        if vals:
            m = sum(vals) / len(vals)
            series.append({'label': 'mean of the kept replicates', 'colour': PLOT_GREY, 'line': 'dash',
                           'points': [(0.6, m, ''), (n + 0.4, m, f'Mean {m:.6g} mg/L')]})
        title = f'{r.report_name or r.sample_id}: {r.channel}'
        self.rep_plot.set_plot(title, 'Replicate', 'Instrument reading (mg/L)', series,
                               'No replicate values for this result (summary only or an instrument error).')
        text = (f'%RSD of all replicates {r.rsd_initial:.3g} %, of the replicates used {r.rsd_final:.3g} %. '
                if math.isfinite(r.rsd_initial) and math.isfinite(r.rsd_final) else '')
        text += (f'Removed: replicate {", ".join(map(str, r.rejected_indices))}. ' if r.rejected_indices else 'No replicate removed. ')
        text += f'Result: {r.reported} {r.units}.'
        self.rep_text.setText(text)

    def show_correction(self):
        el = self.element()
        chosen = el.get('chosen') or ''
        stds = el.get('standards', [])
        series = []
        for when, colour, marker in (('before', PLOT_BLUE, 's'), ('after', PLOT_ORANGE, 's')):
            pts = sorted((s['S'], s['level'], f'{s["level"]:g} mg/L standard {when} the samples, measurement {s["seq"]} '
                          f'"{s["name"]}": reading minus standard blank = {s["S"]:.6g} mg/L ({s["pct"]:+.1f} % of nominal)')
                         for s in stds if s['when'] == when and s['S'] is not None)
            series.append({'label': f'standards {when} the samples', 'points': pts, 'colour': colour,
                           'marker': marker, 'line': True})
        top = max([s['level'] for s in stds] + [s['S'] for s in stds if s['S'] is not None] + [0])
        if top:
            series.append({'label': 'reading = concentration', 'points': [(0, 0, ''), (top, top, '')],
                           'colour': PLOT_GREY, 'line': 'dot', 'marker': None})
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
                            f'{r.report_name or r.sample_id} (measurement {r.sequence}): reading minus sample blank '
                            f'{raw - r.blank:.6g} mg/L, corrected {r.corrected_mean_mg_l:.6g} mg/L in the measured solution'))
        series.append({'label': 'samples (corrected)', 'points': samples, 'colour': PLOT_GREEN, 'marker': 'o'})
        self.cor_plot.set_plot(f'{el.get("element", "")}: {chosen}' if chosen else '', 'Reading minus blank (mg/L)',
                               'Concentration (mg/L)', series, 'No standards for this element.')
        self.cor_text.setText(
            'Each standard is drawn at its reading minus its standard blank (across) and its nominal concentration '
            '(up). Plasmatti corrects every sample with the standards before and after the samples, weighted by '
            'where the sample was measured between them, so the samples lie between the two lines. Dotted: no '
            'correction (reading = concentration).' + ('' if stds else ' No standard pair was found for this element.'))

    def show_drift(self):
        el = self.element()
        stds = el.get('standards', [])
        series = []
        for i, level in enumerate(sorted({s['level'] for s in stds})):
            pts = sorted((s['seq'], s['pct'], f'{level:g} mg/L standard, measurement {s["seq"]}: {s["pct"]:+.2f} % of nominal')
                         for s in stds if s['level'] == level)
            series.append({'label': f'{level:g} mg/L standard', 'points': pts, 'line': True, 'marker': 's',
                           'colour': PLOT_LEVEL_COLOURS[i % len(PLOT_LEVEL_COLOURS)]})
        seqs = [r.sequence for r, _, _ in el.get('results', [])]
        if stds:
            xs = [s['seq'] for s in stds] + seqs
            series.append({'label': '', 'points': [(min(xs), 0.0, ''), (max(xs), 0.0, '')], 'colour': PLOT_GREY,
                           'line': 'dot'})
        if seqs:
            series.append({'label': 'samples (where they were measured)', 'colour': PLOT_GREEN, 'marker': 'o', 'filled': False,
                           'points': [(r.sequence, 0.0, f'{r.report_name or r.sample_id}, measurement {r.sequence}')
                                      for r, _, _ in el.get('results', [])]})
        self.drift_plot.set_plot('Standards through the run (reading minus standard blank, % away from nominal)',
                                 'Measurement number', '% away from nominal', series, 'No standards for this element.')
        blanks = [(s, b, f'Sample blank, measurement {s}: {b:.6g} mg/L') for s, b in el.get('blanks', []) if b is not None]
        self.blank_plot.set_plot('Sample blanks through the run (instrument reading)', 'Measurement number',
                                 'Reading (mg/L)', [{'label': 'sample blanks', 'points': blanks, 'colour': PLOT_BLUE,
                                                     'marker': 'o', 'line': True}], 'No sample blank for this element.')

    def load_calibration(self):
        if self.curves is not None:
            return
        day = (self.project.source_comparison or {}).get('instrument_session') or {}
        self.curves = []
        self.cal_list.setVisible(bool(day.get('path')) or identification.made_up_spectra(self.project))
        if identification.made_up_spectra(self.project):
            self.curves = self.demo_data()[0]
        elif not day.get('path'):
            self.cal_text.setText('The instrument\'s calibration is shown only for a session opened from the instrument '
                                  'database (results.mdb): the exported files do not hold it.')
        elif not Path(day['path']).is_file():
            self.cal_text.setText(f'The instrument database is no longer at {day["path"]}.')
        else:
            try:
                self.curves = widgets.run_task(self, 'Reading the instrument calibration',
                                         lambda: spectra.instrument_calibration(day['path'], day['key']))
            except Exception as exc:
                self.cal_text.setText(f'The calibration could not be read: {exc}')
        self.fill_curves()

    def fill_curves(self):
        el = self.element()
        chosen = el.get('chosen')
        self.cal_rows = [c for c in self.curves or [] if core.split_channel(c['channel'])[0] == el.get('element')]
        self.cal_list.blockSignals(True)
        self.cal_list.clear()
        for c in self.cal_rows:
            r = f'r = {c["r"]:.5f}' if c['r'] is not None else 'no r'
            when = c['time'].strftime('%H:%M') if c['time'] else ''
            ck = spectra.calibration_check(c)
            mark = '   (no line)' if ck['no_line'] else ('   (look at this)' if ck['flags'] else '')
            self.cal_list.addItem(f'{c["channel"]}   {r}   {when}' + ('   (chosen)' if c['channel'] == chosen else '') + mark)
        self.cal_list.blockSignals(False)
        if self.cal_rows:
            pick = next((i for i, c in enumerate(self.cal_rows) if c['channel'] == chosen), 0)
            self.cal_list.setCurrentRow(pick)
            self.show_curve(pick)
        else:
            day = (self.project.source_comparison or {}).get('instrument_session') or {}
            self.cal_plot.set_plot('', '', '', [], 'No instrument calibration for this element.' if day.get('path')
                                   else 'Open the session from the instrument database to see the instrument\'s calibration.')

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
                    f': intensity {p["intensity"]:.6g}' + extra)
        used = [(p['conc'], p['intensity'], tip(p)) for p in c['points'] if p['used'] and id(p) in on_line and id(p) not in flagged]
        marked = [(p['conc'], p['intensity'], tip(p, ' (see the table)')) for p in c['points'] if id(p) in flagged]
        off = [(p['conc'], p['intensity'], tip(p, ' (not part of the instrument\'s line)')) for p in c['points']
               if p['used'] and id(p) not in on_line and id(p) not in flagged]
        unused = [(p['conc'], p['intensity'], tip(p, ' (not used by the instrument)')) for p in c['points'] if not p['used']]
        if check['no_line']:
            used, off = [(p['conc'], p['intensity'], tip(p, ' (the instrument stored no line)')) for p in c['points'] if p['used']], []
        series = [{'label': 'standards' if check['no_line'] else 'standards on the line', 'points': used,
                   'colour': PLOT_RED if check['no_line'] else PLOT_BLUE, 'marker': 'o'},
                  {'label': 'standards to look at (table)', 'points': marked, 'colour': PLOT_ORANGE, 'marker': 'o'},
                  {'label': 'calibration blank, not part of the line', 'points': off, 'colour': PLOT_GREY, 'marker': 'o', 'filled': False},
                  {'label': 'standards not used', 'points': unused, 'colour': PLOT_RED, 'marker': 'x'}]
        xs = [p['conc'] for p in c['points']]
        # without a line the instrument gives every sample 0 mg/L, so the samples are not drawn
        samples = (c.get('samples') or []) if self.cal_samples.isChecked() and not check['no_line'] else []
        chosen_seq = None
        if getattr(self, 'rep_rows', None) and 0 <= self.rep_list.currentRow() < len(self.rep_rows):
            chosen_seq = self.rep_rows[self.rep_list.currentRow()].sequence
        if c['linear'] and xs and c['slope']:
            top = max(xs)
            series.append({'label': 'instrument line', 'colour': PLOT_GREY, 'line': 'dash',
                           'points': [(x, c['intercept'] + c['slope'] * x, '') for x in (min(xs + [0]), top)]})
            far = max([s_['conc'] for s_ in samples] + [top])
            if far > top:
                series.append({'label': 'line beyond the highest standard', 'colour': PLOT_GREY, 'line': 'dot',
                               'points': [(top, c['intercept'] + c['slope'] * top, ''), (far, c['intercept'] + c['slope'] * far, '')]})
        top_std = max(xs) if xs else None
        def stip(s_):
            return (f'Measurement {s_["measurement"]}, {s_["name"]}: {s_["conc"]:.6g} mg/L, intensity {s_["intensity"]:.6g}' +
                    (' (above the highest standard)' if top_std is not None and s_['conc'] > top_std else ''))
        series.append({'label': 'samples of this day', 'colour': PLOT_GREEN, 'marker': 'd', 'filled': False,
                       'points': [(s_['conc'], s_['intensity'], stip(s_)) for s_ in samples if s_['measurement'] != chosen_seq]})
        series.append({'label': 'the selected sample', 'colour': PLOT_GREEN, 'marker': 'd',
                       'points': [(s_['conc'], s_['intensity'], stip(s_)) for s_ in samples if s_['measurement'] == chosen_seq]})
        self.cal_plot.set_plot(c['channel'] + ('   (made-up demo data)' if self.project.demo else ''),
                               'Concentration (mg/L)', 'Corrected intensity', series)
        # the check of every standard, then the standards the instrument left out
        left = c.get('left_out') or []
        self.cal_table.setRowCount(len(check['rows']) + len(left))
        for i, x in enumerate(left, len(check['rows'])):
            cells = [x['name'], '', '', '', '', '', f'left out by the instrument: {x["message"]} (measurement {x["measurement"]})']
            for k, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                item.setBackground(QColor('#FFF1E0'))
                self.cal_table.setItem(i, k, item)
        for i, r in enumerate(check['rows']):
            cells = [f'{r["conc"]:g}', f'{r["intensity"]:.6g}', '' if r['back'] is None else f'{r["back"]:.4g}',
                     '' if r['recovery'] is None else f'{r["recovery"]:.1f}',
                     '' if r['residual'] is None else f'{r["residual"]:.4g}',
                     '' if r['influence'] is None else f'{r["influence"]:.1f}',
                     '; '.join(r['flags']) or ('' if check['no_line'] else
                                               'not part of the instrument\'s line' if not r.get('on_line', True) else '')]
            for k, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if r['flags']:
                    item.setBackground(QColor('#FFF1E0'))
                self.cal_table.setItem(i, k, item)
        self.cal_table.resizeColumnsToContents()
        text = (f'Calibrated at {c["time"]:%d.%m.%Y %H:%M}. ' if c['time'] else '')
        if check['no_line']:
            text += ('No usable calibration on this wavelength: ' + check['flags'][0] + '. Plasmatti gives no result '
                     'from it: it uses another wavelength of the element, or marks the results BLOCKED when no '
                     'wavelength works. Look at the spectra of the calibration standards (tab Spectra) for the reason, '
                     'for example a peak window beside the element\'s peak.')
        elif c['linear'] and c['slope']:
            text += (f'Line stored by the instrument: intensity = {c["intercept"]:.6g} + {c["slope"]:.6g} x concentration'
                     + (f', correlation coefficient r = {c["r"]:.6f}.' if c['r'] is not None else '.'))
        else:
            text += 'The instrument stored another kind of curve; only its standards are drawn.'
        if check['no_line']:
            rest = check['flags'][1:]
            if rest:
                text += ' Also: ' + '; '.join(rest) + '.'
        elif check['flags']:
            text += ' Check: ' + '; '.join(check['flags']) + '.'
        elif check['rows']:
            text += ' Check: every standard reads back within 10 % and none moves the line by more than 10 % of the range.'
        if left and xs:
            text += (f' Because of this the instrument\'s line only reaches {max(xs):g} mg/L, the highest standard it '
                     'could use.')
        if c.get('messages'):
            text += ' The instrument noted: ' + ' '.join(m if m.endswith('.') else m + '.' for m in c['messages'])
        above = [s_ for s_ in (c.get('samples') or []) if top_std is not None and s_['conc'] > top_std]
        if above:
            text += f' {len(above)} sample measurement(s) of this day are above the highest standard ({top_std:g} mg/L).'
        text += (' The instrument\'s concentrations come from this line; Plasmatti then corrects them with the '
                 'standards measured before and after the samples (tab "Standards and correction").')
        if identification.made_up_spectra(self.project):
            text = 'Demo: this calibration is made up from the demo\'s numbers. ' + text
        self.cal_text.setText(text)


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
        widgets.help_row(v, self, 'Answer the decisions (if any), check the results, then click Next.', 'Results help', RESULTS_HELP)
        self.ident = widgets.banner('', 'warn')          # only shown when something is still open
        v.addWidget(self.ident)
        links = QHBoxLayout()
        self.questions_btn = QPushButton('Open questions')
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
            bg, fg = core.CATEGORY_COLOURS.get(key, ('#FFFFFF', '#0F172A'))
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
        self.grid_btn = QPushButton('Grid')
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
        self.regime_btn = QPushButton('Change low/high standard')
        rl.addWidget(self.regime_btn)
        self.replicate_btn = QPushButton('Exclude replicates by hand')
        self.replicate_btn.setToolTip("Exclude replicates of this result, with a reason. This replaces the outlier test "
                                      'for this result and is saved with the project.')
        rl.addWidget(self.replicate_btn)
        split.addWidget(right)
        split.setSizes([1000, 460])
        v.addWidget(split, 1)
        tools = QHBoxLayout()
        self.save_btn = QPushButton('Save project')
        self.adv_btn = QToolButton()
        self.adv_btn.setText('More')
        self.adv_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.adv_btn)
        self.act_ident = menu.addAction('Identification of samples, blanks and standards')
        self.act_method = menu.addAction('Method and wavelengths')
        menu.addSeparator()
        self.act_compare = menu.addAction('Compare with a workbook')
        self.act_notes = menu.addAction('All processing notes')
        self.adv_btn.setMenu(menu)
        self.plots_btn = QPushButton('Advanced tools (plots)')
        self.plots_btn.setToolTip('Replicates, standards, drift and the instrument calibration as plots. Nothing there changes a result.')
        tools.addWidget(self.save_btn)
        self.channels_btn = QPushButton('Choice of wavelengths')
        self.channels_btn.setToolTip('Every wavelength of every element with the numbers that decided the choice.')
        tools.addStretch(1)
        tools.addWidget(self.channels_btn)
        tools.addWidget(self.plots_btn)
        tools.addWidget(self.adv_btn)
        v.addLayout(tools)
        self.act_ident.triggered.connect(self.edit_identification)
        self.act_method.triggered.connect(self.edit_method)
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
        self.act_compare.triggered.connect(self.compare)
        self.act_notes.triggered.connect(self.show_notes)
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
            problems.append(f'{n} question{"" if n == 1 else "s"} about the measurements still need an answer. '
                            'Click "Open questions".')
        if not prep['ready']:
            problems.append('The samples step is not complete. Click "3. Samples" on the left.')
        if report.get('review_only'):
            problems.append('The files did not agree; these results are for review only.')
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
            f = widgets.numeric_text
            lo, hi, th = r.low_candidate_mg_l, r.high_candidate_mg_l, r.regime_threshold_mg_l
            text = (f'<p style="font-size:16px; font-weight:650; margin:0 0 4px 0;">{number}. {_html.escape(r.element)} in '
                    f'{_html.escape(r.report_name)}: use the low or the high standard?</p>'
                    f'<p style="margin:2px 0;">The instrument measured <b>{r.original_mean:.4g} mg/L</b> (mean of the replicates, '
                    f'as in the instrument file). After subtracting the blank and correcting with the standard, this becomes '
                    f'<b>{lo:.4g} mg/L</b> with the low standard and <b>{hi:.4g} mg/L</b> with the high standard. '
                    f'These two values are calculated; they are not in the instrument file. Plasmatti uses the low standard for '
                    f'results up to {f(th)} mg/L and the high standard above it, but here both results agree with their '
                    'own standard, so Plasmatti cannot choose safely.</p>'
                    '')
            self._card(text, [(f'Low standard ({lo:.4g} mg/L)', lambda _=False, r=r: self.choose_regime(r, 'low')),
                              (f'High standard ({hi:.4g} mg/L)', lambda _=False, r=r: self.choose_regime(r, 'high'))])
        pass
        for note in (self.project.source_warnings or []):
            if note.startswith(importers.BASIS_NOTE_START):
                self._card('<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">Dilution check not possible</p>'
                           f'<p style="margin:2px 0;">{_html.escape(note[len(importers.BASIS_NOTE_START):])}</p>', info=True)
                summary.append('dilution check not possible')
        checks = getattr(a, 'standard_checks', None) or []
        if checks:
            lines = grouped_standard_checks(checks)
            items = ''.join(f'<li>{x}</li>' for x in lines[:12])
            more = (f'<p style="margin:2px 0;">and {len(lines) - 12} more (see the Notes sheet of the export).</p>'
                    if len(lines) > 12 else '')
            text = (f'<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">Check the standards: '
                    f'{len(checks)} standard{"" if len(checks) == 1 else "s"} more than '
                    f'{core.STANDARD_CHECK_TOLERANCE:.0%} from the nominal value</p>'
                    f'<ul style="margin:2px 0 2px -20px;">{items}</ul>{more}'
                    '<p style="margin:2px 0;">' + ('The results' if self.project.settings.correction_model == 'instrument'
                                                    else 'Results corrected with these standards')
                    + ' may be biased. Nothing was changed; this is listed in the export.</p>')
            self._card(text, info=True)
            summary.append(f'{len(checks)} standard{"" if len(checks) == 1 else "s"} more than '
                           f'{core.STANDARD_CHECK_TOLERANCE:.0%} off')
        above = defaultdict(list)
        for r in a.results:
            if any(n.startswith('Above the highest standard') for n in r.notes):
                above[(r.element, r.channel)].append(r)
        if above:
            lines = []
            for (element, channel), rs in sorted(above.items()):
                top = max(core.CorrectionContext(self.project).standards(element, channel) or [0])
                peak = max(x.corrected_mean_mg_l for x in rs)
                lines.append(f'<li>{_html.escape(element)} ({_html.escape(channel)}): {len(rs)} result{"" if len(rs) == 1 else "s"}, '
                             f'up to {peak:.4g} mg/L in the measured solution; highest standard {top:g} mg/L.</li>')
            text = ('<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">Above the highest standard</p>'
                    f'<ul style="margin:2px 0 2px -20px;">{"".join(lines[:12])}</ul>'
                    '<p style="margin:2px 0;">These results are extrapolated beyond the standards and may be wrong. '
                    'Dilute the samples and measure them again. Nothing was changed; this is listed in the export.</p>')
            self._card(text, info=True)
            n_above = sum(len(rs) for rs in above.values())
            summary.append(f'{n_above} result{"" if n_above == 1 else "s"} above the highest standard')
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
            who = 'all samples' if n == len({x.sequence for x in a.results}) else ', '.join(names[:4]) + (f' and {n - 4} more' if n > 4 else '')
            text = (f'<p style="font-size:15px; font-weight:650; margin:0 0 4px 0;">Not calculated: {_html.escape(element)} '
                    f'({n} result{"" if n == 1 else "s"}, {_html.escape(who)})</p>'
                    f'<p style="margin:2px 0;">Reason: {_html.escape(reason)}.</p>'
                    '<p style="margin:2px 0;">These results are reported as "not calculated". Nothing is estimated.</p>')
            self._card(text, info=True)
            not_calc += n
        if not_calc:
            summary.append(f'{not_calc} result{"" if not_calc == 1 else "s"} not calculated')
        self.check_summary = summary
        self._show_cards()

    def _show_cards(self):
        """Decisions are always shown; the information cards only when the Checks bar is open."""
        summary = getattr(self, 'check_summary', [])
        open_ = self.checks_btn.isChecked()
        self.checks_btn.setVisible(bool(summary))
        self.checks_btn.setText(('\u25BE  ' if open_ else '\u25B8  ') + 'Checks: ' + '  \u00B7  '.join(summary)
                                + ('   (click to hide)' if open_ else '   (click to show)'))
        for c in self.decision_cards:
            c.setVisible(not c.info or open_)
        self.cards_scroll.setVisible(any(not c.isHidden() for c in self.decision_cards))
        QTimer.singleShot(0, self, self._fit_cards)   # cancelled if the page is deleted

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
        self.chips['all'].setText(f'All {len(a.results)}')
        for key in ('ok', 'below_limit', 'attention', 'blocked'):
            self.chips[key].setText(f'{core.SCREEN_LABELS[key]}: {counts.get(key, 0)}')
            self.chips[key].setVisible(counts.get(key, 0) > 0 or key == self.filter_key)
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
        bg, fg = core.CATEGORY_COLOURS[cat]
        if not self._matches(r):
            bg, fg = '#FFFFFF', '#CBD5E1'
        elif getattr(r, 'dilution_used', None) is False:
            bg, fg = '#F8FAFC', '#475569'          # another dilution of this sample is recommended
        item.setBackground(QColor(bg))
        item.setForeground(QColor(fg))
        item.setToolTip(f'{r.report_name}, {r.element}: {r.reported} {r.units} - '
                        f'{flag_words(r, self.project.settings.rsd_limit)}')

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
            item = widgets.readonly('not calc.' if r.category == 'blocked' else r.reported + core.mark_symbols(r))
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
        self.grid.setToolTip(f'Results in {unit}. Click a result to see how it was calculated.')
        target = next(((row_of[r.sequence], col_of[r.element]) for r in a.results if self._matches(r)), None)
        if target:
            self.grid.setCurrentCell(*target)

    def _fill_list(self, a):
        for idx, r in enumerate(a.results):
            if not self._matches(r):
                continue
            i = self.table.rowCount()
            self.table.insertRow(i)
            words = flag_words(r, self.project.settings.rsd_limit)
            for c, value in enumerate((r.report_name, r.element, 'not calc.' if r.category == 'blocked'
                                       else r.reported + core.mark_symbols(r),
                                       r.sd_display, r.units, words[:1].upper() + words[1:])):
                item = widgets.readonly(value)
                item.setData(Qt.UserRole, idx)
                if c in (2, 3):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                bg, fg = core.CATEGORY_COLOURS[core.screen_category(r)]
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
                                                  title=f'{r.report_name}, {r.element}', parent=self)
        if dialog.exec() == QDialog.Accepted:
            self._adopt(dialog.project)

    def open_plots(self):
        h = self.host
        if h.analysis is None:
            widgets.ui.info(self, 'Advanced tools', 'The plots need calculated results. Answer the open questions first.')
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
            widgets.ui.warn(self, 'Advanced tools', exc)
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

    def edit_identification(self):
        dlg = widgets.IdentificationDetailsDialog(self.project, self)
        dlg.exec()
        if dlg.changed:
            self._adopt(dlg.project)

    def edit_method(self):
        dlg = widgets.MethodDialog(self.project, self)
        if dlg.exec() == QDialog.Accepted:
            self._adopt(dlg.project)

    def edit_rules(self):
        dlg = widgets.RulesDialog(self.project, self)
        try:
            if dlg.exec() == QDialog.Accepted and dlg.project is not None:
                self._adopt(dlg.project)
        finally:
            dlg.deleteLater()

    def edit_preparation(self):
        dlg = widgets.PreparationDialog(self.project, self)
        if dlg.exec() == QDialog.Accepted and dlg.project is not None:
            self._adopt(dlg.project)

    def open_questions(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('Questions about this run')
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
        path, _ = QFileDialog.getSaveFileName(self, 'Save project', 'Plasmatti.plasmati.json', 'Plasmatti project (*.plasmati.json)')
        if not path:
            return
        try:
            widgets.run_task(self, 'Saving project', lambda p=self.project: history.save_project(p, path))
            widgets.ui.info(self, 'Project saved', 'Measurements, identification, method, preparation and decisions were saved.')
        except Exception as exc:
            widgets.ui.warn(self, 'Project not saved', exc)

    def compare(self):
        if self.host.analysis is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Select an edited AVG or report workbook", '', 'Excel workbooks (*.xls *.xlsx)')
        if not path:
            return
        try:
            try:
                rows = widgets.run_task(self, 'Comparing historical calculation cells', lambda: history.compare_manual(self.project, self.host.analysis, path))
                exact = sum(abs(r['arithmetic_delta']) < 1e-10 for r in rows)
                matched = sum(r.get('software_delta') is not None for r in rows)
                message = f'{len(rows)} historical formula cells; {exact} reproduce from their stored inputs; {matched} matched automatic results.'
            except ValueError:
                rows = widgets.run_task(self, 'Comparing final report cells', lambda: history.compare_final_report(self.host.analysis, path))
                unfilled = sum(r['report_state'] == 'unfilled' for r in rows)
                message = f'{len(rows)} labelled report cells; {unfilled} are empty template cells (not counted as matches).'
            out, _ = QFileDialog.getSaveFileName(self, 'Save detailed comparison', 'Plasmatti_comparison.csv', 'CSV (*.csv)')
            if out:
                history.save_comparison(rows, out)
            widgets.ui.info(self, 'Historical comparison', message + '\n\nArithmetic agreement is not end-to-end validation.')
        except Exception as exc:
            widgets.ui.warn(self, 'Comparison failed', exc)

    def _text_dialog(self, title, text):
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(900, 560)
        v = QVBoxLayout(dlg)
        box = QPlainTextEdit(text)
        box.setReadOnly(True)
        v.addWidget(box)
        b = QDialogButtonBox(QDialogButtonBox.Close)
        b.rejected.connect(dlg.reject)
        v.addWidget(b)
        dlg.exec()

    def show_notes(self):
        a = self.host.analysis
        notes = (a.notes if a else []) + [f'Decision: {d}' for d in self.project.decision_log] + self.project.migration_notes
        self._text_dialog('Processing notes', '\n\n'.join(str(n) for n in notes) or 'No notes.')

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
        self.setSubTitle('Writes the results and the explanations into a new folder.')
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Choose the folder, then click Export.', 'Export help', EXPORT_HELP)
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.browse = QPushButton('Browse')
        row.addWidget(QLabel('Save in folder:'))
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
        rows = ''.join(f'<tr><td style="padding:2px 18px 2px 0;">{core.SCREEN_LABELS[k]}</td>'
                       f'<td align="right"><b>{counts.get(k, 0)}</b></td></tr>' for k in ('ok', 'below_limit', 'attention', 'blocked'))
        self.summary.setText(
            f'<p style="font-size:15px;"><b>{_esc(core.run_name(st))}</b> &nbsp;|&nbsp; {st.sample_type} '
            f'&nbsp;|&nbsp; {len(a.results) if a else 0} results in {core.report_unit(st)}</p>'
            f'<table style="font-size:14px;">{rows}</table>'
            '<p style="color:#475569;">The same groups as on the Results page.</p>'
            f'<p><b>Rules:</b> {_esc(widgets.rules_summary(st))}</p>'
            '<p style="font-size:14px;"><b>A new folder will contain:</b></p><ul style="font-size:14px;">'
            '<li><b>ICP results - review.xlsx</b>: the results for checking, coloured, with remarks</li>'
            '<li><b>ICP results - report.xlsx</b>: the results for the researcher</li>'
            '<li><b>Detailed explanations.docx</b>: every calculation in words and formulas</li>'
            '<li><b>Detailed calculations.xlsx</b>: the same numbers as tables, to sort, filter and check</li>'
            '<li><b>Project.plasmati.json</b>: the saved project; reopen it with "Open saved project"</li></ul>')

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
            widgets.ui.warn(self, 'Export', 'The output location exists but is not a folder.')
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
        if not h.is_demo and not identification.is_vendor_demo(h.replicate_paths):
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
        self.instrument_day = None          # the day chosen in the instrument database: {'key', 'name', 'label'}
        self.name_edits = {}                # sample names edited for a database import: {measurement: name}
        self.export_profile = None          # how to read another instrument's export, when described by the user
        self.export_unit = None             # the unit of its concentrations, when the export gives none
        self.names_file = ''                # an autosampler file whose names were loaded into that table
        self.spectral_windows = {}          # wavelengths worked out again from the spectra: {wavelength: window}
        self.loaded_paths = []
        self.output_folder = ''
        self.output_folder_run = None       # the run (its files) the output folder was chosen for
        self.saved_project_path = ''        # the project file, when a saved project was opened
        self.is_demo = False
        self.archive_dir = None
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
        self.setButtonLayout([QWizard.Stretch, QWizard.BackButton, QWizard.NextButton, QWizard.CustomButton1,
                              QWizard.FinishButton, QWizard.CancelButton])
        self.button(QWizard.CustomButton1).clicked.connect(lambda *_: self.make_exe())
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
        show = self.currentId() == WELCOME and script is not None
        self.setOption(QWizard.HaveCustomButton1, show)
        self.button(QWizard.CustomButton1).setVisible(show)     # never an empty button on the other pages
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
    def reset_project(self):
        self.project = None
        self.report = None
        self.analysis = None
        self.analysis_key = None
        self.analysis_error = ''
        self.input_signature = None
        self.loaded_paths = []
        if self.archive_dir and os.path.basename(self.archive_dir).startswith('plasmati_history_'):
            shutil.rmtree(self.archive_dir, ignore_errors=True)
        self.archive_dir = None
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
            widgets.ui.warn(self, 'Nothing to export', 'No results are available.')
            return
        flagged = sum(core.screen_category(r) in ('attention', 'blocked') for r in self.analysis.results)
        if flagged and not widgets.ui.ask(self, 'Export',
                                  f'{flagged} result{"s need" if flagged != 1 else " needs"} attention, or '
                                  f'{"were" if flagged != 1 else "was"} not calculated. In the workbooks they are coloured '
                                  'orange or red, as on the Results page, and explained in the Remarks.\n\n'
                                  'Export all results now, or go back to the Results page to look at them first?',
                                  default_yes=True, yes='Export', no='Back to the results'):
            return
        if (self.report or {}).get('review_only') and not widgets.ui.ask(
                self, 'Export for review only', 'The AVG+STDEV workbook of this run did not agree with the measurements, and '
                'you chose to continue. '
                'The exported files are marked "for review only" until this is resolved.',
                default_yes=False, yes='Export for review', no='Cancel'):
            return
        try:
            paths = widgets.run_task(self, 'Writing workbooks and analysis records',
                               lambda: workbooks.export_analysis(self.project, self.analysis, self.output_folder))
        except Exception as exc:
            widgets.ui.warn(self, 'Export failed', exc)
            return
        self.last_export = paths
        if widgets.ui.ask(self, 'Export complete', f'The files were written to a new folder:\n\n{paths["Folder"]}\n\n'
                  'ICP results - report.xlsx is the workbook for the researcher.', default_yes=True, yes='Open the folder', no='Close'):
            QDesktopServices.openUrl(QUrl.fromLocalFile(paths['Folder']))


def gui_main():
    """Open the main window and run the desktop application; returns the exit code."""
    set_windows_app_user_model_id()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    window = PlasmattiWizard()
    window.show()
    return app.exec()
