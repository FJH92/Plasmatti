"""The margin for keeping the preferred wavelength: shown and changeable in the rules window, used by the choice."""
import copy
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()


class MarginInTheChoice(unittest.TestCase):
    def test_demo_mg_follows_the_margin(self):
        # the demo's Mg: preference 1 scores 6.385 %, preference 2 scores 3.635 % (ratio 1.757)
        project = P.load_demo(prepared=True)
        chosen = {}
        for margin in (0.10, 0.80):
            draft = copy.deepcopy(project)
            draft.settings.relative_preference_tolerance = margin
            selected, scores, _ = P.choose_channels(draft)
            chosen[margin] = selected['Mg']
        self.assertEqual(chosen[0.10], 'Mg 279.077 axial')
        self.assertEqual(chosen[0.80], 'Mg 285.213 axial')


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class MarginInTheWindow(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_box_shows_and_sets_the_margin(self):
        project = P.load_demo(prepared=True)
        panel = P.RulesPanel()
        panel.load(project)
        self.assertEqual(panel.margin_box.value(), 10)
        self.assertEqual(panel.changed_from_defaults(), [])
        panel.margin_box.setValue(25)
        self.assertIn('margin for keeping the preferred wavelength', panel.changed_from_defaults())
        draft = panel.commit()
        self.assertAlmostEqual(draft.settings.relative_preference_tolerance, 0.25)
        self.assertIn('margin 25 %', P.rules_summary(draft.settings))
        panel.set_rules(P.DEFAULT_RULES)
        self.assertEqual(panel.margin_box.value(), 10)
        self.assertEqual(panel.commit().settings.relative_preference_tolerance, 0.10)

    def test_saved_margin_is_kept(self):
        project = P.load_demo(prepared=True)
        project.settings.relative_preference_tolerance = 0.125      # not a whole percent: kept as saved
        panel = P.RulesPanel()
        panel.load(project)
        self.assertEqual(panel.commit().settings.relative_preference_tolerance, 0.125)


if __name__ == '__main__':
    unittest.main()
