"""Both demos, clicked through the window from import to export (the step a headless check cannot see)."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication, QPushButton
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load, FILES

P, COMMAND, COMMAND_ENV = load()


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class DemoWindow(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.errors = []
        self.hook, sys.excepthook = sys.excepthook, lambda t, v, tb: self.errors.append(f'{t.__name__}: {v}')
        self.saved = (P.ui.ask, P.ui.info, P.ui.warn)
        P.ui.ask = lambda *a, **k: False            # "Open the folder?" and similar: no
        P.ui.info = P.ui.warn = lambda *a, **k: self.errors.append(f'message: {a[1:3]}')

    def tearDown(self):
        sys.excepthook = self.hook
        P.ui.ask, P.ui.info, P.ui.warn = self.saved

    def pump(self, n=40):
        for _ in range(n):
            self.app.processEvents()

    def results(self, wz):
        """Next until the results; the names of the samples and the results are returned."""
        for _ in range(6):
            page = wz.currentPage()
            if type(page).__name__ == 'ResultsPage':
                break
            for _ in range(5):                                       # blocks, one blank, standards on one side
                button = next((b for b in page.findChildren(QPushButton) if b.text().startswith('Yes') and b.isVisible()), None)
                if type(page).__name__ != 'QuestionsPage' or button is None:
                    break
                button.click()
                self.pump()
            if type(page).__name__ == 'PreparationPage':
                if not (page.panel.liquid.isChecked() or page.panel.solid.isChecked()):
                    page.panel.liquid.setChecked(True)          # the user answers this, as for a real file
                if not page.isComplete():
                    page.panel.dil_none.setChecked(True)
                self.pump()
            before = wz.currentId()
            wz.next()
            self.pump(120)
            self.assertNotEqual(wz.currentId(), before, f'Next does not move on from {type(page).__name__}')
        return {(r.sample_id, r.element): r.corrected_mean_mg_l for r in wz.analysis.results}

    def open_file(self, wz, path):
        while type(wz.currentPage()).__name__ != 'ImportPage':
            wz.back()
            self.pump()
        wz.currentPage().add_files([str(path)])
        self.pump(80)

    def test_files_of_different_instruments_one_after_the_other(self):
        """Each file shows its own results, also when a demo or another file was open before."""
        wz = P.PlasmattiWizard()
        wz.show()
        self.pump()
        wz.next()
        self.pump()
        wz.currentPage().demo_btn.click()
        self.pump(80)
        self.assertIn(('Wastewater 1:10', 'Ca'), self.results(wz))
        for path in sorted((FILES / 'other_instruments').iterdir()):
            if 'invented' not in path.name:
                continue
            with self.subTest(path.name):
                self.open_file(wz, path)
                self.assertIn('Measurement file added. Click Next to check it.', wz.currentPage().status.text())
                got = self.results(wz)
                self.assertEqual([Path(p).name for p in wz.project.source_paths], [path.name])
                self.assertEqual(len(got), 32)                       # eight samples, four elements
                self.assertAlmostEqual(got[('Mineral water', 'Ca')], 78.0, delta=1.6)
        self.assertEqual(self.errors, [])
        wz.close()

    def walk(self, button):
        wz = P.PlasmattiWizard()
        wz.show()
        self.pump()
        wz.next()
        self.pump()
        getattr(wz.currentPage(), button).click()
        self.pump(80)
        for _ in range(8):
            page = wz.currentPage()
            if type(page).__name__ == 'PreparationPage' and not page.isComplete():
                page.panel.dil_none.setChecked(True)
                self.pump()
            if type(page).__name__ == 'ExportPage':
                break
            before = wz.currentId()
            wz.next()
            self.pump(120)
            self.assertNotEqual(wz.currentId(), before, f'Next does not move on from {type(page).__name__}')
        out = tempfile.mkdtemp()
        page.path.setText(out)
        P.ui.ask = lambda *a, **k: 'complete' not in str(a[1]).lower()     # export anyway; do not open the folder
        self.assertTrue(page.validatePage())
        wz.accept()
        self.pump(200)
        files = sorted(f for _, _, fs in os.walk(out) for f in fs)
        self.assertEqual(files, ['Detailed calculations.xlsx', 'Detailed explanations.docx', 'ICP results - report.xlsx',
                                 'ICP results - review.xlsx', 'Project.plasmatti.json'])
        self.assertEqual(self.errors, [])
        wz.close()

    def test_demo_buttons_stand_with_the_other_buttons(self):
        wz = P.PlasmattiWizard()
        wz.show()
        wz.next()
        page = wz.currentPage()
        row = (page.db_btn, page.rep_btn, page.demo_btn, page.solid_demo_btn, page.rem_btn)
        self.assertEqual([b.x() for b in row], sorted(b.x() for b in row))
        self.assertEqual(len({(b.y(), b.height(), b.parentWidget()) for b in row}), 1)
        wz.close()

    def test_liquid_demo(self):
        self.walk('demo_btn')

    def test_solid_demo(self):
        self.walk('solid_demo_btn')


if __name__ == '__main__':
    unittest.main()
