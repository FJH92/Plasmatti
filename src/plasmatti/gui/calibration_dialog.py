"""The window "Correct the calibration": the user leaves out wrong calibration standards of the instrument."""
from __future__ import annotations

import copy

from PySide6.QtCore import QEvent
from PySide6.QtCore import Qt
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QComboBox
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QDialogButtonBox
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QTableWidget
from PySide6.QtWidgets import QTableWidgetItem
from PySide6.QtWidgets import QVBoxLayout

from . import widgets
from .wizard import PLOT_BLUE
from .wizard import PLOT_GRAY
from .wizard import PLOT_RED
from .wizard import XYPlot
from .. import calibration
from .. import core
from .. import wording

HELP = (
    '## What you see\n'
    'The plot and the left table show the standards that were used to calibrate the instrument. The dotted line is the calibration line '
    'of the instrument (before). The blue line is the line without the standards that are left out (after).\n'
    'The right table shows the standards that were measured with your samples. They are not used for the line, so they show if the '
    'calibration is right. A row is green if the concentration is correct within 10 %.\n'
    '## What to do here\n'
    '1. Look at the proposal of Plasmatti. The standards with a red cross are left out.\n'
    '2. Click a standard in the plot or in the left table to leave it out. Click it again to use it. You can do this as often as you want.\n'
    '3. Check the right table.\n'
    '4. Click "Use this calibration".\n'
    'Leave out a standard only if you have a reason, for example a wrong solution. A calibration needs at least three good standards.\n'
    '## What happens then\n'
    'Plasmatti calculates all results of this element again. The standard is left out for all wavelengths of the element. Your file is '
    'not changed. You can undo this at any time with "Keep all standards". The reports show which standards were left out.\n'
    '## How the proposal is made\n'
    'Plasmatti leaves out as few standards as possible, so that the standards measured with your samples are correct (within 10 %). At least three '
    'standards must stay. With fewer standards, a proposal is often wrong, so Plasmatti does not make one.'
)


class ClickPlot(XYPlot):
    """A plot in which a click on a calibration standard is reported with its measurement."""
    clicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.targets = []               # [(x, y, measurement)]
        self._pressed = None

    def mousePressEvent(self, event):
        self._pressed = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self._pressed is None or (event.position() - self._pressed).manhattanLength() > 4:
            return
        view, frame = self._view or self.limits(), self.frame()
        if view is None:
            return
        near = [((self.to_px(x, y, view, frame) - event.position()).manhattanLength(), m) for x, y, m in self.targets]
        if near and min(near)[0] <= 14:
            self.clicked.emit(min(near)[1])


class CalibrationDialog(QDialog):
    """Works on a copy. After "Use this calibration", `project` is the changed copy."""

    def __init__(self, project, curves, wrong, parent=None):
        """wrong: calibration.wrong_standards() of the project."""
        super().__init__(parent)
        self.setWindowTitle('Correct the calibration of the instrument')
        self.resize(1000, 700)
        self.project = copy.deepcopy(project)
        self.base = calibration.without_correction(calibration.instrument_project(project))
        self.out = {e: set(m) for e, m in calibration.choices(project).items()}     # the measurements that are left out
        self.start = {e: set(m) for e, m in self.out.items()}
        self.curves = curves
        self.used = {x['element']: x['channel'] for x in wrong}
        elements = [e for e in dict.fromkeys(list(self.out) + [x['element'] for x in wrong])
                    if calibration.element_curves(curves, e)]
        self.proposals = {e: set(calibration.propose(self.base, curves, e, self.used.get(e) or self.most_measured(e)))
                          for e in elements}
        elements.sort(key=lambda e: not self.proposals[e])              # the elements with a proposal first
        v = QVBoxLayout(self)
        widgets.help_row(v, self, 'Click a standard in the plot or in the left table to leave it out. Click it again to use it.', 'Correct the calibration of the instrument', HELP)
        row = QHBoxLayout()
        self.element_box = QComboBox()
        self.channel_box = QComboBox()
        for e in elements:
            self.element_box.addItem(e + ('   (proposal)' if self.proposals[e] else ''), e)
        for text, box in (('Element', self.element_box), ('Wavelength', self.channel_box)):
            row.addWidget(QLabel(text))
            row.addWidget(box)
            row.addSpacing(12)
        row.addStretch(1)
        self.proposal_btn = QPushButton('Use the proposal')
        self.keep_btn = QPushButton('Keep all standards')
        row.addWidget(self.proposal_btn)
        row.addWidget(self.keep_btn)
        v.addLayout(row)
        self.message = widgets.banner('', 'info')
        self.message.setMinimumHeight(56)               # two lines
        v.addWidget(self.message)
        self.plot = ClickPlot()
        v.addWidget(self.plot, 3)
        tables = QHBoxLayout()
        self.table = self._table(['Standard', 'Known (mg/L)', 'After (mg/L)', 'Used'])
        self.known_table = self._table(['Standard', 'Known (mg/L)', 'Before (mg/L)', 'After (mg/L)'])
        for title, table in (('Used to calibrate the instrument (click to change)', self.table),
                             ('Measured with your samples (to check the calibration)', self.known_table)):
            column = QVBoxLayout()
            column.addWidget(QLabel(f'<b>{title}</b>'))
            column.addWidget(table)
            tables.addLayout(column, 1)
        v.addLayout(tables, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText('Use this calibration')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self.element_box.currentIndexChanged.connect(self.show_element)
        self.channel_box.currentIndexChanged.connect(self.refresh)
        self.plot.clicked.connect(self.toggle)
        self.table.viewport().installEventFilter(self)  # every click counts, also the second one of a double-click
        self.proposal_btn.clicked.connect(self.show_proposal)
        self.keep_btn.clicked.connect(self.keep_all)
        self.show_element()

    @staticmethod
    def _table(titles):
        table = QTableWidget(0, len(titles))
        table.setHorizontalHeaderLabels(titles)
        widgets.table_setup(table, stretch_cols=(0,), minimum_height=218)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        return table

    def eventFilter(self, watched, event):
        if watched is self.table.viewport() and event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            line = self.table.rowAt(int(event.position().y()))
            if line >= 0:
                self.toggle(self.rows[line]['measurement'])
        return super().eventFilter(watched, event)

    # -- what is shown --
    def element(self):
        return self.element_box.currentData()

    def curve(self):
        return calibration.main_curve(calibration.element_curves(self.curves, self.element()), self.channel_box.currentData())

    def most_measured(self, element):
        """The wavelength of this element with the most measurements (for an element that is not wrong any more)."""
        return max(calibration.element_curves(self.curves, element), key=lambda c: len(c['samples']))['channel']

    def proposal(self):
        return self.proposals[self.element()]

    def show_element(self, *_):
        element = self.element()
        channels = sorted({c['channel'] for c in calibration.element_curves(self.curves, element)})
        used = self.used.get(element)
        self.channel_box.blockSignals(True)
        self.channel_box.clear()
        for c in sorted(channels, key=lambda c: (c != used, c)):
            self.channel_box.addItem(c + ('   (used)' if c == used else ''), c)
        self.channel_box.blockSignals(False)
        if element not in self.out:                     # the first time, the proposal is shown
            self.out[element] = set(self.proposal())
        self.refresh()

    def toggle(self, measurement):
        if measurement is not None:
            self.out[self.element()] ^= {measurement}
            self.refresh()

    def show_proposal(self):
        self.out[self.element()] = set(self.proposal())
        self.refresh()

    def keep_all(self):
        self.out[self.element()] = set()
        self.refresh()

    def _fill(self, table, rows):
        table.setRowCount(len(rows))
        for i, (cells, color) in enumerate(rows):
            for k, text in enumerate(cells):
                item = QTableWidgetItem('' if isinstance(text, bool) else text)
                if isinstance(text, bool):              # a check box; the click is handled for the whole row
                    item.setData(Qt.CheckStateRole, Qt.Checked if text else Qt.Unchecked)
                    item.setFlags(Qt.ItemIsEnabled)
                item.setTextAlignment(Qt.AlignVCenter | (Qt.AlignLeft if k == 0 else Qt.AlignHCenter))
                if color:
                    item.setBackground(QColor(color))
                table.setItem(i, k, item)

    def refresh(self, *_):
        curve, out = self.curve(), self.out[self.element()]
        line = calibration.new_line(curve, out)
        self.rows = [p for p in curve['points'] if p['used'] and p['conc'] and p['measurement'] is not None]
        out &= {p['measurement'] for c in calibration.element_curves(self.curves, self.element()) for p in c['points']}
        used = [p for p in self.rows if p['measurement'] not in out]
        left = [p for p in self.rows if p['measurement'] in out]
        points = lambda some: [(p['conc'], p['intensity'], f'{p["name"]}: {p["conc"]:g} mg/L, intensity {p["intensity"]:,.0f}') for p in some]
        top = max(p['conc'] for p in self.rows)
        ends = lambda a, b: [(0, a, ''), (top, a + b * top, '')]
        series = [{'label': 'used', 'color': PLOT_BLUE, 'marker': 'o', 'points': points(used)},
                  {'label': 'left out', 'color': PLOT_RED, 'marker': 'x', 'points': points(left)},
                  {'label': 'line before', 'color': PLOT_GRAY, 'line': 'dot', 'points': ends(curve['intercept'], curve['slope'])}]
        if line and out:
            series.append({'label': 'line after', 'color': PLOT_BLUE, 'line': True, 'points': ends(*line[:2])})
        self.plot.targets = [(p['conc'], p['intensity'], p['measurement']) for p in self.rows]
        self.plot.set_plot(curve['channel'], 'Concentration (mg/L)', 'Intensity', series)
        back = lambda p: f'{(p["intensity"] - line[0]) / line[1]:.4g}' if line else ''
        self._fill(self.table, [([p['name'] or f'Measurement {p["measurement"]}', f'{p["conc"]:g}', back(p),
                                  p['measurement'] not in out],
                                 '#FDECEC' if p['measurement'] in out else '') for p in self.rows])
        known, rows, errors = calibration.known_standards(self.base, curve), [], []
        for k in known:
            new = calibration.moved(curve, line, k['reading']) if line else None
            pct = [100 * abs(x / k['level'] - 1) for x in (k['reading'], new) if x is not None]
            errors.append(pct)
            rows.append(([k['name'], f'{k["level"]:g}', f'{k["reading"]:.4g}', '' if new is None else f'{new:.4g}'],
                         '#FFF1E0' if pct[-1] > 100 * core.STANDARD_CHECK_TOLERANCE else '#ECF8F0'))
        self._fill(self.known_table, rows)
        self.proposal_btn.setVisible(bool(self.proposal()))
        self.keep_btn.setEnabled(bool(out))
        self.ok.setEnabled(line is not None)
        self.message.setText(self._message(curve, line, out, used, left, errors))
        good = line is not None and errors and all(e[-1] <= 100 * core.STANDARD_CHECK_TOLERANCE for e in errors)
        widgets.set_tone(self.message, 'bad' if line is None else 'ok' if good else 'warn')

    def _message(self, curve, line, out, used, left, errors):
        if line is None:
            return 'No calibration line is possible with these standards. Use more standards.'
        number = len(left)
        if not out:
            text = 'All standards are used.'
            if not self.proposal():
                text += (' Plasmatti has no proposal, because the calibration has too few standards.'
                         if len(self.rows) <= calibration.KEEP_AT_LEAST else
                         ' Plasmatti has no proposal, because leaving out standards does not solve the problem.')
            return text
        what = f'{number} standard{"" if number == 1 else "s"}'
        text = f'Plasmatti proposes to leave out {what} (red cross).' if out == self.proposal() else f'You left out {what} (red cross).'
        if errors:
            now, new = (sum(e[i] for e in errors) / len(errors) for i in (0, -1))
            text += (f' The average error of the standards measured with your samples was {now:.1f} % before. It is {new:.1f} % after the '
                     'correction.')
            if new > now:
                text += ' This is worse.'
        if len(used) < calibration.KEEP_AT_LEAST:
            text += f' Only {len(used)} standard{" is" if len(used) == 1 else "s are"} left, so you cannot see if the line is right.'
        return text

    def accept(self):
        draft = copy.deepcopy(self.project)
        changed = {e: out for e, out in self.out.items() if out != self.start.get(e, set())}
        if len(changed) > 1 and not widgets.ui.ask(self, 'Correct the calibration', 'You change the calibration of '
                                                   f'{wording.names(sorted(changed))}. Do you want to use all these changes?'):
            return
        try:
            for element, out in changed.items():
                if out:
                    calibration.apply(draft, self.curves, element, out, proposed=out == self.proposals.get(element))
                else:
                    calibration.undo(draft, element)
        except ValueError as exc:
            widgets.ui.warn(self, 'The calibration cannot be corrected', exc)
            return
        self.project = draft
        super().accept()
