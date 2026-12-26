"""The texts and numbers of the exported files."""
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from plasmatti_target import ROOT, load

P, COMMAND, COMMAND_ENV = load()
import openpyxl  # noqa: E402
from plasmatti import wording  # noqa: E402

REAL = ROOT / 'examples' / 'real' / 'Plasmatti 1.0.0 output' / 'Project.plasmatti.json'


def steps(path):
    """(formula line, [row as a dictionary]) of the sheet "Calculation steps"."""
    rows = list(openpyxl.load_workbook(path)['Calculation steps'].iter_rows(values_only=True))
    return rows[0][0], [dict(zip(rows[1], r)) for r in rows[2:]]


def by_formula(d):
    """The result of one row, calculated as the line above the table says."""
    mean = d['Mean of the replicates used (mg/L)']
    if d.get('Slope') is not None:
        c = (mean - d['Sample blank (mg/L)'] - d['Intercept (mg/L)']) / d['Slope']
    elif 'Correction factor' in d:
        c = (mean - d['Sample blank (mg/L)']) / d['Correction factor']
    else:
        c = mean
    x = c * d['Dilution factor']
    return x * d['Final volume (mL)'] / d['Mass (g)'] if 'Mass (g)' in d else x


class CalculationSteps(unittest.TestCase):
    """A reader with a calculator gets every result from the numbers in the sheet."""

    def check(self, project, rule='two_point'):
        project.settings.correction_model = rule
        analysis = P.analyze_identified(project)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'd.xlsx'
            P.write_detailed_workbook(project, analysis, path)
            _, rows = steps(path)
        self.assertEqual(len(rows), len(analysis.results))
        n = 0
        for d, r in zip(rows, analysis.results):
            key = next(k for k in d if k.startswith('Result ('))
            if d[key] is None:
                continue
            both = any('both sides of the low standard' in t for t in r.notes)
            if both:                # each replicate was converted with its own line: no single slope
                continue
            self.assertAlmostEqual(by_formula(d) / d[key] if d[key] else 1, 1, delta=1e-9, msg=(r.sample_id, r.element, d))
            n += 1
        return n

    def test_demo(self):
        for rule in ('two_point', 'single_standard', 'instrument'):
            with self.subTest(rule=rule):
                self.assertGreater(self.check(P.load_demo(prepared=True), rule), 70)

    @unittest.skipUnless(REAL.is_file(), 'the real example is not in this copy')
    def test_real_example(self):
        with mock.patch.dict(os.environ, {'PLASMATTI_LIBRARY': str(REAL.parents[1] / 'method_library.json')}):
            P.forget_library()
            self.addCleanup(P.forget_library)
            for rule in ('two_point', 'single_standard', 'instrument'):
                with self.subTest(rule=rule):
                    self.assertGreater(self.check(P.load_project(str(REAL)), rule), 500)

    def test_the_mean_is_that_of_the_replicates_used(self):
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        r = next(x for x in analysis.results if x.rejected_indices)
        columns = dict(P.calculation_columns(project, analysis))
        kept = [v for i, v in enumerate(r.raw_replicates, 1) if i in r.kept_indices]
        self.assertAlmostEqual(columns['Mean of the replicates used (mg/L)'](r), sum(kept) / len(kept))


class Texts(unittest.TestCase):
    def files(self, project):
        analysis = P.analyze_identified(project)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return analysis, P.export_analysis(project, analysis, tmp.name)

    def cells(self, path):
        for ws in openpyxl.load_workbook(path):
            for row in ws.iter_rows(values_only=True):
                yield from (str(x) for x in row if isinstance(x, str))

    def test_no_program_words_and_the_citation_in_every_file(self):
        _, paths = self.files(P.load_demo(prepared=True))
        for name in ('ICP results - report', 'ICP results - review', 'Detailed calculations'):
            text = '\n'.join(self.cells(paths[name]))
            self.assertIn(P.APP_CITATION_TEXT, text, name)
            self.assertIsNone(re.search(r'BLOCKED|BELOW_|OTHER_WAVELENGTH|MASTER|_policy|\{"|colou[r]|Colou[r]|[Aa]nalyst', text),
                              (name, re.findall(r'.*(?:BLOCKED|BELOW_|OTHER_WAVELENGTH|MASTER|_policy|\{"|Colou[r]|[Aa]nalyst).*', text)[:3]))

    def test_the_diluted_limit_is_explained(self):
        _, paths = self.files(P.load_demo(prepared=True))
        self.assertIn('For a diluted sample, it is multiplied by the dilution factor.', '\n'.join(self.cells(paths['ICP results - report'])))

    def test_a_remark_only_when_something_is_special(self):
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        remarks = {(r.report_name, r.element): wording.remark(r) for r in analysis.results if wording.remark(r)}
        self.assertEqual(remarks, {('Seawater 1:500', 'Na'): 'Above the highest standard. Dilute and measure again.',
                                   ('Process water', 'Cu'): 'Calculated at another wavelength (Cu 324.752 axial).'})

    def test_every_recorded_action_has_a_sentence(self):
        source = '\n'.join(p.read_text(encoding='utf-8') for p in (ROOT / 'src' / 'plasmatti').rglob('*.py') if p.name != 'wording.py')
        actions = set(re.findall(r"'action': '([a-z_]+)'", source)) | set(re.findall(r"\['action'\] = '([a-z_]+)'", source))
        project = P.load_demo(prepared=True)
        silent = {'identify_measurement', 'signature_migrated_from_development_build'}      # shown another way, or internal
        for action in sorted(actions - silent):
            with self.subTest(action=action):
                self.assertTrue(wording.event_sentence(project, {'action': action})[0])

    def test_a_change_by_hand_is_reported_with_its_reason(self):
        project = P.load_demo(prepared=True)
        r = next(x for x in P.analyze_identified(project).results if x.category == 'ok' and x.n_kept == 5)
        P.exclude_replicates(project, r.sequence, r.channel, [2], 'a bubble')
        self.assertEqual(wording.changes_by_hand(project), [f'Replicate 2 of {r.channel} in {r.sample_id} was removed by hand. Reason: a bubble.'])
        P.exclude_replicates(project, r.sequence, r.channel, [], '')
        self.assertEqual(wording.changes_by_hand(project), ['None'])


if __name__ == '__main__':
    unittest.main()
