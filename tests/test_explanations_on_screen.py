"""Step 5: a reader who takes a calculator gets the result that the screen shows."""
import os
import re
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plasmatti_target import HAVE_QT, ROOT, load

P, COMMAND, COMMAND_ENV = load()
if HAVE_QT:
    from plasmatti.gui import wizard
else:
    raise unittest.SkipTest('PySide6 not installed')

REAL = ROOT / 'examples' / 'real' / 'Plasmatti 1.0.0 output' / 'Project.plasmatti.json'


def value(expression):
    """The value of '(12.54 - 0.05) / 1.007' as it is written on the screen."""
    text = expression.replace('\u00f7', '/').replace('\u00d7', '*').replace('\u2212', '-').replace('(dilution factor)', '')
    text = re.sub(r'\b(mg/L|mL|g)\b', '', text)
    if not re.fullmatch(r'[\d.\s()+*/e-]+', text):
        raise AssertionError('not a calculation: ' + expression)
    return eval(text, {'__builtins__': {}})             # numbers and operators only (checked in the line above)


class ReadersCalculator(unittest.TestCase):
    def check(self, project, rule):
        project.settings.correction_model = rule
        tested = 0
        for r in P.analyze_identified(project).results:
            steps = wizard.explanation_steps(r)
            if 'BLOCKED' in r.flags or r.report_value is None:
                continue
            shown = None
            for step in steps:
                m = re.search(r'(?:^|\. )([\d(][^=]*[\u00f7\u00d7][^=]*) = (\S+)', step)
                if m:
                    shown = value(m[1])
                    if not step.startswith(('The sample was diluted', 'The sample was solid')):
                        factor = r.applied_dilution * (r.volume_ml / r.mass_used_g if r.mass_used_g else 1)
                        self.assertEqual(P.format_report(shown * factor), P.format_report(r.report_value), (r.sample_id, r.element, steps))
                        tested += 1
            if shown is not None and (r.applied_dilution != 1 or r.mass_used_g):
                self.assertEqual(P.format_report(shown), P.format_report(r.report_value), (r.sample_id, r.element, steps))
        return tested

    def test_demo(self):
        for rule in ('two_point', 'single_standard'):
            with self.subTest(rule=rule):
                self.assertGreater(self.check(P.load_demo(prepared=True), rule), 70)

    @unittest.skipUnless(REAL.is_file(), 'the real example is not in this copy')
    def test_real_example(self):
        with mock.patch.dict(os.environ, {'PLASMATTI_LIBRARY': str(REAL.parents[1] / 'method_library.json')}):
            P.forget_library()
            self.addCleanup(P.forget_library)
            for rule in ('two_point', 'single_standard'):
                with self.subTest(rule=rule):
                    self.assertGreater(self.check(P.load_project(str(REAL)), rule), 500)


if __name__ == '__main__':
    unittest.main()
