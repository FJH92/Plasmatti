"""The window "Plots": every tab opens on the demo session and no result changes."""
import importlib.util
import os
import sys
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
class AdvancedTools(unittest.TestCase):
    def test_tabs_and_results_unchanged(self):
        app = QApplication.instance() or QApplication([])
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        before = [(r.sequence, r.element, r.reported, r.sd_display, r.category) for r in analysis.results]
        signature = P.identity_signature(project)
        dialog = P.AdvancedToolsDialog(None, project, analysis, element='Ca', sequence=6)
        dialog.show()
        for i in range(dialog.tabs.count()):
            dialog.tabs.setCurrentIndex(i)
            for _ in range(20):
                app.processEvents()
            self.assertFalse(dialog.grab().isNull())
        self.assertEqual(dialog.rep_rows[dialog.rep_list.currentRow()].sequence, 6)
        self.assertTrue(dialog.rep_plot.series)
        self.assertTrue(dialog.cor_plot.series)
        self.assertTrue(dialog.drift_plot.series)
        self.assertIn('The calibration of the demo is invented', dialog.cal_text.text())
        self.assertEqual([dialog.tabs.tabText(i) for i in range(dialog.tabs.count())],
                         ['Replicates', 'Spectra', 'Standards', 'Changes during the run', 'Instrument calibration'])
        for k in range(dialog.element_box.count()):
            dialog.element_box.setCurrentIndex(k)
            app.processEvents()
        dialog.close()
        after = [(r.sequence, r.element, r.reported, r.sd_display, r.category) for r in P.analyze_identified(project).results]
        self.assertEqual(before, after)
        self.assertEqual(signature, P.identity_signature(project))

    def test_ticks(self):
        self.assertEqual(P.nice_ticks(0, 10, 5), [0, 2, 4, 6, 8, 10])
        self.assertEqual(P.tick_text(0.0), '0')
        self.assertEqual(P.tick_text(200000.0), '200,000')


class DatabaseHelpers(unittest.TestCase):
    def test_database_recognized_by_extension(self):
        self.assertTrue(P.is_instrument_database('C:/pe/results.MDB'))
        self.assertFalse(P.is_instrument_database('run.csv'))


if __name__ == '__main__':
    unittest.main()
