"""Both demos, clicked through the window from import to export (the step a headless check cannot see)."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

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
                                 'ICP results - review.xlsx', 'Project.plasmati.json'])
        self.assertEqual(self.errors, [])
        wz.close()

    def test_liquid_demo(self):
        self.walk('demo_btn')

    def test_solid_demo(self):
        self.walk('solid_demo_btn')


if __name__ == '__main__':
    unittest.main()
