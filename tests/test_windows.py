"""Windows of Step 1 and Step 3: choosing a session, describing an unknown file, and importing a table."""
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton, QRadioButton, QTableWidget
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import dissolution_files, importers, preparation  # noqa: E402


def button(dialog, text):
    return next(b for b in dialog.findChildren(QPushButton) if b.text() == text)


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class Windows(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        from plasmatti.gui import widgets
        self.widgets = widgets
        self.errors = []

    def during(self, title, steps):
        """Runs `steps(dialog)` when the window with this title is open."""
        def go():
            dialog = next(w for w in self.app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and w.windowTitle() == title)
            try:
                steps(dialog)
            except Exception as exc:                                   # shown by the test instead of a window that stays open
                self.errors.append(repr(exc))
                dialog.reject()
        QTimer.singleShot(30, go)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def test_a_hidden_session_is_never_opened(self):
        days = [dict(date=date(2026, 12, d), name=name, methods=['M 1'], samples=5, first_samples=['Blank']) for d, name in
                ((3, 'Newest'), (2, 'River'), (1, 'Oldest'))]

        def search(text):
            def steps(dialog):
                dialog.findChild(QLineEdit).setText(text)
                self.app.processEvents()
                use = button(dialog, 'Open this session')
                use.click() if use.isEnabled() else dialog.reject()
            return steps
        for text, name in (('river', 'River'), ('dec oldest', 'Oldest'), ('', 'Newest'), ('not there', None)):
            with self.subTest(text):
                self.during('Choose a measurement session', search(text))
                got = self.widgets.pick_instrument_day(None, days)
                self.assertEqual(got['name'] if got else None, name)

    def describe(self, lines, steps, name='Unknown file.csv'):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text('\n'.join(lines), encoding='utf-8')
            with mock.patch.dict(os.environ, {'APPDATA': tmp, 'XDG_CONFIG_HOME': tmp}):
                with self.assertRaises(P.VendorLayoutUnknown) as caught:
                    importers.load_files([str(path)])
                self.during('What do the columns mean?', steps)
                profile = self.widgets.describe_export(None, str(path), caught.exception.rows)
                self.assertIsNotNone(profile)
                readings, _ = importers.load_files([str(path)])            # the layout was remembered
                return {(r.sample_id, r.channel): r.instrument_mean if r.instrument_mean is not None
                        else sum(r.replicates) / len(r.replicates) for r in readings}

    @staticmethod
    def choose(dialog, **wanted):
        """Chooses columns by the text in the list, for example "A, Probe"."""
        for text in wanted.values():
            box = next(b for b in dialog.findChildren(QComboBox) if b.isVisible() and b.findText(text) >= 0 and b.currentIndex() == 0
                       and b.itemText(0) == 'Choose the column')
            box.setCurrentIndex(box.findText(text))

    def test_unknown_file_with_a_row_for_each_wavelength(self):
        lines = ['Probe;Linie;Gehalt mg/L', 'Blank;Ca 317.933;0.01', 'Std 1 ppm Ca;Ca 317.933;1.02', 'Tap;Ca 317.933;12.5']

        def steps(dialog):
            self.assertFalse(button(dialog, 'Use and remember').isEnabled())
            self.choose(dialog, a='A, Probe', b='B, Linie', c='C, Gehalt mg/L')
            unit = 'Choose the unit'
            QTimer.singleShot(60, lambda: [self._unit(d) for d in self.app.topLevelWidgets()
                                           if isinstance(d, QDialog) and d.isVisible() and d.windowTitle() == unit])
            button(dialog, 'Check the whole file').click()
            button(dialog, 'Use and remember').click()
        got = self.describe(lines, steps)
        self.assertAlmostEqual(got[('Tap', 'Ca 317.933 unknown')], 12.5)

    @staticmethod
    def _unit(dialog):
        box = dialog.findChild(QComboBox)
        box.setCurrentIndex(box.findData('mg/L'))
        button(dialog, 'Use this unit').click()

    def test_the_first_page_has_the_about_button_and_the_others_do_not(self):
        wizard = P.PlasmattiWizard()
        wizard.show()
        about = wizard.button(wizard.WizardButton.CustomButton2)
        seen = []
        for go_on in (True, False):
            for _ in range(20):
                self.app.processEvents()
            seen.append(about.isVisible())
            if go_on:
                wizard.next()
        self.assertEqual(seen, [True, False])
        from plasmatti.gui import wizard as pages
        dialog = pages.AboutDialog(wizard)
        dialog.copy()
        self.assertEqual(self.app.clipboard().text(), P.APP_CITATION_TEXT)
        wizard.close()


class DecimalMark(unittest.TestCase):
    """0,5046 and 0.5046 are clear; 1,000 alone can be 1 or 1000."""
    def test_marks(self):
        for texts, wanted in ((['0,5046', '1,000'], ('comma', '')), (['0.5046', '1,000'], ('dot', '')), (['1,000', '2'], ('auto', '1,000')),
                              (['12,5'], ('comma', '')), (['1.000,5', '1,000'], ('comma', '')), (['2', '3'], ('auto', '')),
                              (['0,250'], ('comma', ''))):
            self.assertEqual(importers.decimal_mark(texts), wanted, texts)

    def test_a_dissolution_file_with_an_unclear_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Dissolution.csv'
            path.write_text('Sample;Mass (g);Volume (mL)\nSoil;1,000;50\n', encoding='utf-8')
            self.assertEqual(dissolution_files.unclear_number(path), '1,000')
            self.assertEqual(dissolution_files.read_dissolution_file(path)['entries'], [])            # never guessed
            self.assertEqual(dissolution_files.read_dissolution_file(path, decimal='comma')['entries'][0]['mass_g'], 1.0)
            self.assertEqual(dissolution_files.read_dissolution_file(path, decimal='dot')['entries'][0]['mass_g'], 1000.0)
            path.write_text('Sample;Mass (g);Volume (mL)\nSoil;1,000;50\nClay;0,512;50\n', encoding='utf-8')
            self.assertEqual([e['mass_g'] for e in dissolution_files.read_dissolution_file(path)['entries']], [1.0, 0.512])


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class ImportInStep3(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        from plasmatti.gui import widgets
        self.widgets = widgets
        self.panel = widgets.PreparationPanel()
        self.messages = []

    def run_import(self, name, text, **answers):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_text(text, encoding='utf-8')
            say = lambda parent, title, words: self.messages.append(f'{title}: {words}')
            with mock.patch.object(self.widgets.ui, 'info', say), mock.patch.object(self.widgets.ui, 'warn', say), \
                    mock.patch.object(self.widgets.ui, 'ask3', lambda *a, **k: answers['answer']):
                self.panel.import_file(str(path))

    def value(self, sample, column):
        p = self.panel
        row = next(i for i in range(p.table.rowCount()) if p.table.item(i, p.C_SAMPLE).text() == sample)
        return p.table.item(row, column).text()

    def test_a_table_with_only_dilutions(self):
        self.panel.load(P.load_demo())
        self.assertEqual(self.panel.reason.text(), '1 question left.')
        self.run_import('Dilutions.csv', 'My dilutions\n\nSample,Dilution,Comment\nTap water,5,x\nRainwater,2,y\n')
        self.assertEqual((self.value('Tap water', self.panel.C_DIL), self.value('Rainwater', self.panel.C_DIL)), ('5', '2'))
        self.assertIn('2 samples were filled in', self.messages[-1])
        self.assertIn('Not used: column "Comment"', self.messages[-1])
        self.assertIn('The dilution factor of 6 samples is missing.', self.panel.reason.text())
        self.run_import('Wrong.csv', 'Sample,Dilution\nTap watr,5\n')
        self.assertIn('Row 2: the sample "Tap watr" is not in this session', self.messages[-1])
        self.assertIn('Nothing was changed', self.messages[-1])

    def test_masses_and_the_question_about_the_decimal_mark(self):
        project = P.load_solid_demo()
        project.extra_fields.pop(dissolution_files.DISSOLUTION_KEY)
        self.panel.load(project)
        self.panel.dil_none.setChecked(True)
        self.assertIn('The mass and the volume of 10 samples are missing.', self.panel.reason.text())
        self.run_import('Masses.csv', 'Sample;Mass (g);Volume (mL)\nRice;1,000;50\n', answer='cancel')
        self.assertEqual((self.messages, self.value('Rice', self.panel.C_MASS)), ([], ''))
        self.run_import('Masses.csv', 'Sample;Mass (g);Volume (mL)\nRice;1,000;50\n', answer='yes')
        self.assertEqual(self.value('Rice', self.panel.C_MASS), '1')
        self.assertIn('1 sample was filled in from Masses.csv. Please check it.', self.messages[-1])
        self.run_import('No unit.csv', 'Sample;Mass\nRice;0,5\n')
        self.assertIn('Write "Mass (g)" or "Mass (mg)"', self.messages[-1])


if __name__ == '__main__':
    unittest.main()
