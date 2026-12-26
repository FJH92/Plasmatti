"""The replicates of a sample can be chosen by hand, with a reason; this replaces the outlier test for that result."""
import os
import tempfile
import unittest
from pathlib import Path

import subprocess

from plasmatti_target import load, ROOT

P, COMMAND, COMMAND_ENV = load()
from plasmatti import core, explanations, history  # noqa: E402


def _first_sample_result(project, analysis, minimum=4):
    book = core._reading_lookup(project.readings)
    for r in analysis.results:
        reading = book.get((r.sequence, r.channel))
        if (r.category == 'ok' and reading is not None and len(reading.replicates) >= minimum
                and project.assignments[r.sequence].role == 'Sample'):
            return r, reading
    raise AssertionError('no sample result with enough replicates in the demonstration')


class ReplicateExclusionTest(unittest.TestCase):
    def setUp(self):
        self.project = P.load_demo(prepared=True)
        self.analysis = P.analyze_identified(self.project)
        self.r, self.reading = _first_sample_result(self.project, self.analysis)

    def test_exclusion_changes_the_mean_and_is_logged(self):
        n = len(self.reading.replicates)
        core.exclude_replicates(self.project, self.r.sequence, self.r.channel, [1], 'bubble in the nebulizer')
        again = P.analyze_identified(self.project)
        r2 = next(x for x in again.results if (x.sequence, x.channel) == (self.r.sequence, self.r.channel))
        self.assertEqual(list(r2.kept_indices), list(range(2, n + 1)))
        self.assertTrue(any(note.startswith('Excluded by the analyst: replicate 1 (bubble in the nebulizer)')
                            for note in r2.notes))
        self.assertFalse(any(note.startswith("Dixon's Q test (95 %) removed") for note in r2.notes))
        self.assertEqual((list(r2.rejected_indices), r2.n_kept, r2.n_initial), ([1], n - 1, n))
        self.assertNotAlmostEqual(r2.corrected_mean_mg_l, self.r.corrected_mean_mg_l, places=9)
        entry = self.project.decision_log[-1]
        self.assertEqual((entry['action'], entry['sequence'], entry['channel'], entry['replicates']),
                         ('replicate_exclusion', self.r.sequence, self.r.channel, [1]))

    def test_rules_reason_and_minimum(self):
        n = len(self.reading.replicates)
        with self.assertRaises(ValueError):
            core.exclude_replicates(self.project, self.r.sequence, self.r.channel, [1], '  ')
        with self.assertRaises(ValueError):
            core.exclude_replicates(self.project, self.r.sequence, self.r.channel, list(range(1, n - 1)), 'too many')
        with self.assertRaises(ValueError):
            core.exclude_replicates(self.project, self.r.sequence, self.r.channel, [n + 1], 'outside')
        blank = next(a.sequence for a in self.project.assignments.values() if a.role != 'Sample')
        with self.assertRaises(ValueError):
            core.exclude_replicates(self.project, blank, self.r.channel, [1], 'not a sample')
        core.exclude_replicates(self.project, self.r.sequence, self.r.channel, [2], 'drop')
        core.exclude_replicates(self.project, self.r.sequence, self.r.channel, [], '')
        self.assertEqual(core.excluded_replicates(self.project.assignments[self.r.sequence], self.r.channel), [])
        self.assertEqual(self.project.decision_log[-1]['reason'], 'Back to automatic')

    def test_saved_reopened_and_checked_by_the_second_calculation(self):
        core.exclude_replicates(self.project, self.r.sequence, self.r.channel, [2], 'spike seen in the signal')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'p.plasmati.json'
            history.save_project(self.project, path)
            back = history.load_project(path)
        self.assertEqual(back.assignments[self.r.sequence].replicate_exclusions[self.r.channel],
                         {'replicates': [2], 'reason': 'spike seen in the signal'})
        analysis = P.analyze_identified(back)
        text, checks = explanations.calculation_text(back, analysis)
        self.assertEqual(checks, [])
        self.assertIn('Removed by hand: replicate 2 (spike seen in the signal)', text)

    def test_command_line_option(self):
        demo = ROOT / 'src' / 'plasmatti' / 'data' / 'demo'
        spec = f'{self.r.sequence}:{self.r.channel}:1:seen on the plot'
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run(COMMAND + ['analyze', '--replicates', str(demo / 'Water samples.csv'), '--sample-type', 'Liquid',
                                             '--confirm-preparation', '--output', tmp, '--exclude-replicates', spec],
                                  capture_output=True, text=True, env=COMMAND_ENV)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            saved = next(Path(tmp).rglob('Project.plasmatti.json'))
            back = history.load_project(saved)
        self.assertEqual(core.excluded_replicates(back.assignments[self.r.sequence], self.r.channel), [1])
        self.assertEqual(back.decision_log[-1]['reason'], 'seen on the plot')

    def test_dialog_saves_the_choice(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        try:
            from PySide6.QtWidgets import QApplication, QDialog
        except ImportError:
            self.skipTest('PySide6 not installed')
        from plasmatti.gui import widgets
        app = QApplication.instance() or QApplication([])
        dialog = widgets.ReplicateExclusionDialog(self.project, self.r.sequence, self.r.channel, title='test')
        self.assertEqual(len(dialog.boxes), len(self.reading.replicates))
        self.assertFalse(dialog.automatic_btn.isEnabled())
        self.assertTrue(all(b.isChecked() for b in dialog.boxes))              # a check mark means used
        dialog.boxes[0].setChecked(False)
        dialog.reason.setText('checked by eye')
        dialog.save()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(core.excluded_replicates(dialog.project.assignments[self.r.sequence], self.r.channel), [1])
        self.assertEqual(core.excluded_replicates(self.project.assignments[self.r.sequence], self.r.channel), [])
        for box in dialog.boxes[1:]:
            box.setChecked(False)
        self.assertFalse(dialog.save_btn.isEnabled())                          # at least three must stay
        again = widgets.ReplicateExclusionDialog(dialog.project, self.r.sequence, self.r.channel, title='test')
        self.assertEqual([b.isChecked() for b in again.boxes], [False] + [True] * (len(again.boxes) - 1))
        again.back_to_automatic()
        self.assertIsNone(core.replicates_by_hand(again.project.assignments[self.r.sequence], self.r.channel))
        app.processEvents()

    def test_a_replicate_that_the_test_removed_can_be_used_again(self):
        r = next(x for x in self.analysis.results if x.rejected_indices)
        core.exclude_replicates(self.project, r.sequence, r.channel, [], 'the value is correct')
        analysis = P.analyze_identified(self.project)
        after = next(x for x in analysis.results if (x.sequence, x.channel) == (r.sequence, r.channel))
        self.assertEqual((list(after.rejected_indices), after.n_kept), ([], r.n_initial))
        self.assertIn('All replicates used by the analyst (the value is correct)', ' '.join(after.notes))
        text, checks = explanations.calculation_text(self.project, analysis)
        self.assertEqual(checks, [])                                           # the second calculation gives the same
        self.assertIn('All replicates used, chosen by hand (the value is correct)', text)
        from plasmatti import wording
        self.assertTrue(any('were used by hand. Reason: the value is correct' in x for x in wording.changes_by_hand(self.project, analysis)),
                        wording.changes_by_hand(self.project, analysis))
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            return
        from plasmatti.gui import widgets
        app = QApplication.instance() or QApplication([])
        dialog = widgets.ReplicateExclusionDialog(P.load_demo(prepared=True), r.sequence, r.channel)
        self.assertEqual(dialog.selected(), list(r.rejected_indices))
        self.assertIn("removed by Grubbs' test", dialog.boxes[r.rejected_indices[0] - 1].text())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
