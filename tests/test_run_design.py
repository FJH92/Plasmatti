"""Run designs of other instruments' exports (general version): standards between the samples, one standard,
one blank, and standards on one side of the last samples. Invented data only."""
import copy
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()

HEADER = ('Label,Type,Date Time,Element,Element Label,Flags,Unadjusted Data,Concentration,Unit,Intensity,'
          'Concentration SD,Concentration %RSD,Weight,Volume,Dilution,Internal Standard,Replicates,'
          'Concentration Replicate 1,Concentration Replicate 2,Concentration Replicate 3\n')
BLANK = 0.001


def row(label, kind, minute, value, factor=1.0, line='Ca 317.933', view='Ca axial'):
    """factor: what the instrument applied (weight, volume, dilution); Unadjusted Data stays in the measured solution."""
    v, c = f'{value:.6f}', f'{value * factor:.6f}'
    return (f'{label},{kind},1/1/2026 10:{minute:02d},{line},{view},,{v},{c},ppm,100,-,-,1,1,{factor:g},-,3,'
            f'{c},{c},{c}\n')


def bracketed_run(folder, factor_c=1.0, mixed=False):
    """One blank, the instrument's calibration solution, then a 1 mg/L check standard every two samples that
    drifts from 1.0 to 1.1 to 1.2, and one sample after the last check standard. True results: 5, 10 and 5 mg/L."""
    rows = [row('Blank', 'BLK', 0, BLANK), row('Std 1', 'STD', 1, 1.0),
            row('Std 1', 'Sample', 2, 1.0 + BLANK),
            row('River A', 'Sample', 3, 5.0 * (1 + 0.1 / 3) + BLANK), row('River B', 'Sample', 4, 3.0),
            row('Std 1', 'Sample', 5, 1.1 + BLANK),
            row('River C', 'Sample', 6, 10.0 * (1.1 + 0.1 / 3) + BLANK, factor_c), row('River D', 'Sample', 7, 3.0),
            row('Std 1', 'Sample', 8, 1.2 + BLANK),
            row('River E', 'Sample', 9, 5.0 * 1.2 + BLANK)]
    if mixed:      # a second line of River C that the instrument did not scale: the factors differ
        rows.insert(7, row('River C', 'Sample', 6, 2.0, 1.0, 'Mg 285.213', 'Mg axial'))
    path = Path(folder) / 'run.csv'
    path.write_text(HEADER + ''.join(rows), encoding='utf-8')
    return str(path)


def calculated(path):
    details = {}
    readings, notes = P.load_files([path], details=details)
    project = P.make_project(readings, [path], warnings=notes, source_comparison=details)
    P.identify(project)
    if len(P.sample_blocks(project.assignments)) > 1:
        P.acknowledge_blocks(project, P.blocks_token(project))     # answered Yes: the samples were measured in blocks
    report = P.inspect_run(project)
    project.settings.sample_type = 'Liquid'
    project.settings.sample_type_source = 'test'
    for a in project.assignments.values():
        if a.role == 'Sample':
            a.preparation_source = 'test'
    return project, report


class BracketedRun(unittest.TestCase):
    def test_roles_and_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, report = calculated(bracketed_run(tmp))
        roles = {a.sample_id: a.role for a in project.assignments.values()}
        self.assertEqual(roles['Blank'], 'Both blanks')
        self.assertEqual(roles['Std 1'], 'Standard')
        self.assertEqual(roles['River C'], 'Sample')
        self.assertTrue(report['ready'], [i['message'] for i in report['issues']])

    def test_each_sample_uses_its_nearest_standards(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = calculated(bracketed_run(tmp))
            analysis = P.analyze_identified(project)
        r = {x.sample_id: x for x in analysis.results}
        self.assertAlmostEqual(r['River A'].corrected_mean_mg_l, 5.0, delta=0.01)   # standards 1.0 and 1.1
        self.assertAlmostEqual(r['River C'].corrected_mean_mg_l, 10.0, delta=0.01)  # standards 1.1 and 1.2
        self.assertAlmostEqual(r['River E'].corrected_mean_mg_l, 5.0, delta=0.01)   # after the last standard only
        self.assertTrue(any(n.startswith('Standards were measured on one side') for n in r['River E'].notes))
        self.assertFalse(any(n.startswith('Standards were measured on one side') for n in r['River C'].notes))
        self.assertTrue(any(n.startswith('The run has a sample blank on one side') for n in r['River C'].notes))
        self.assertTrue(any(n.startswith('The run has one standard for Ca') for n in r['River C'].notes))
        self.assertTrue(any('reads 1.2 (+20 %)' in n for n in r['River E'].notes))

    def test_explanation_recomputes_every_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = calculated(bracketed_run(tmp))
            analysis = P.analyze_identified(project)
            text = P.calculation_text(project, analysis)[0]
        self.assertIn('Recomputation differences (CHECK lines): 0.', text)
        self.assertIn('S_1(10) = 1.2 (standards on one side of this sample only: measurement 9; not interpolated)', text)
        self.assertIn('S_1(7) = 1.1 + (7 - 6)/(9 - 6)', text)
        self.assertNotIn('(9 - 9)', text)


class FactorsAppliedByTheInstrument(unittest.TestCase):
    """Agilent ICP Expert: Concentration includes the weight, volume and dilution set in the instrument, Unadjusted
    Data is the measured solution."""

    def test_scaled_sample_is_calculated_in_the_measured_solution(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = bracketed_run(tmp, factor_c=0.1)
            project, report = calculated(path)
            analysis = P.analyze_identified(project)
        self.assertTrue(any('River C (measurement 7) \u00d7 0.1' in n for n in project.source_warnings))
        r = {x.sample_id: x for x in analysis.results}
        self.assertAlmostEqual(r['River C'].corrected_mean_mg_l, 10.0, delta=0.01)
        self.assertTrue(any(n.startswith('The instrument multiplied this measurement by 0.1') for n in r['River C'].notes))
        self.assertAlmostEqual(r['River A'].corrected_mean_mg_l, 5.0, delta=0.01)

    def test_different_factors_in_one_solution_are_not_calculated(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = calculated(bracketed_run(tmp, factor_c=0.1, mixed=True))
            analysis = P.analyze_identified(project)
        self.assertTrue(any('different factors' in n and 'River C' in n for n in project.source_warnings))
        c = [x for x in analysis.results if x.sample_id == 'River C' and x.element == 'Ca'][0]
        self.assertEqual(c.category, 'blocked')
        self.assertIn('measured solution', ' '.join(c.notes))

    def test_dilution_check_note_only_when_the_export_cannot_show_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, _ = calculated(bracketed_run(tmp))
        self.assertFalse(any(n.startswith('Dilution check not possible') for n in project.source_warnings))


class DriftSolution(unittest.TestCase):
    """A run without standards (as Teledyne Leeman runs calibrated in the instrument): a drift solution of unknown
    concentration is measured again through the run (ODP Technical Note 29). Invented data in the Prodigy layout."""
    PLAN = [('DRIFT-1', 10.0), ('BLANK', None), ('Soil A', 4.0), ('Soil B', 8.0), ('DRIFT-2', 11.0),
            ('Soil C', 6.0), ('Soil D', 2.0), ('DRIFT-3', 12.5), ('BLANK', None)]
    TRUE_BLANK = 0.05

    def run_file(self, folder, weak=False):
        drift = {n + 1: d for n, (name, d) in enumerate(self.PLAN) if name.startswith('DRIFT')}
        seqs = sorted(drift)

        def g(q):                                         # sensitivity relative to the first drift reading
            a = max(x for x in seqs if x <= q) if q >= seqs[0] else seqs[0]
            b = min((x for x in seqs if x >= q), default=seqs[-1])
            d = drift[a] if a == b else drift[a] + (q - a) / (b - a) * (drift[b] - drift[a])
            return d / drift[seqs[0]]
        lines = ['Sample ID,Line,Conc.,Intensity,View,Stnd Conc,Units,Element']
        for n, (name, value) in enumerate(self.PLAN):
            q = n + 1
            if name.startswith('DRIFT'):
                reading = value * (0 if weak else 1)
            elif name == 'BLANK':
                reading = self.TRUE_BLANK * g(q)
            else:
                reading = (value + self.TRUE_BLANK) * g(q)
            for rep in (1, 2, 3):
                lines.append(f'{name} - {rep}, Ca 317.933,{reading:.8f},1000, Axial,-, ppm, Calcium')
        path = Path(folder) / 'run.csv'
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        project, _ = calculated(str(path))
        P.acknowledge_method(project, 'test')
        return project

    def test_samples_are_corrected_with_the_drift_solution(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self.run_file(tmp)
            report = P.inspect_run(project)
            self.assertTrue(report['ready'], [i['message'] for i in report['issues']])
            analysis = P.analyze_identified(project)
            text = P.calculation_text(project, analysis)[0]
        roles = {a.sample_id: a.role for a in project.assignments.values()}
        self.assertEqual(roles['DRIFT-2'], 'Drift solution')
        r = {x.sample_id: x for x in analysis.results}
        for name, true in (('Soil A', 4.0), ('Soil B', 8.0), ('Soil C', 6.0), ('Soil D', 2.0)):
            self.assertAlmostEqual(r[name].corrected_mean_mg_l, true, delta=1e-6, msg=name)
            self.assertTrue(any(n.startswith(P.DRIFT_NOTE_START) for n in r[name].notes))
        self.assertIn('Recomputation differences (CHECK lines): 0.', text)
        self.assertIn('corrected with the drift solution', text)

    def test_a_drift_solution_without_signal_is_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self.run_file(tmp, weak=True)
            analysis = P.analyze_identified(project)
        soil = [x for x in analysis.results if x.sample_id == 'Soil A'][0]
        self.assertEqual(soil.category, 'blocked')
        self.assertIn('no clear reading', ' '.join(soil.notes))


class DemosOfOtherInstruments(unittest.TestCase):
    TRUE = {('Mineral water', 'Ca'): 78.0, ('Process water', 'Na'): 96.0, ('Tap water', 'Zn'): 0.042,
            ('Lake water', 'Mg'): 2.05}

    def test_each_demo_calculates_the_invented_values(self):
        for name in P.VENDOR_DEMOS:
            with self.subTest(name):
                path = P.vendor_demo_path(name)
                self.assertTrue(P.is_vendor_demo([path]))
                project, report = calculated(path)
                self.assertTrue(report['ready'], [i['message'] for i in report['issues']])
                analysis = P.analyze_identified(project)
                self.assertEqual({x.category for x in analysis.results}, {'ok'})
                got = {(x.sample_id, x.element): x.corrected_mean_mg_l for x in analysis.results}
                for key, true in self.TRUE.items():
                    self.assertAlmostEqual(got[key], true, delta=0.02 * true, msg=key)


class BracketedRunWithoutExportProfile(unittest.TestCase):
    """Standards between the samples in a run that is not an export of another instrument (as a PerkinElmer run):
    each segment needs its own standards, with two levels, and a standard blank before every group."""

    DRIFT = (1.0, 1.3, 1.2)        # the standards of the three groups: not linear, so the segments matter

    def run_file(self, folder, blank_between=True):
        plan = []                      # (label, kind, group or None, true concentration or None)
        for g in range(3):
            if g == 0 or blank_between:
                plan.append(('Blank', 'Sample', None, None))
            plan += [('Std 1', 'Sample', g, 1.0), ('Std 10', 'Sample', g, 10.0)]
            if g < 2:
                plan += [(f'River {g}A', 'Sample', g, 5.0), (f'River {g}B', 'Sample', g, 5.0)]
        seq = {k: n + 3 for n, k in enumerate(range(len(plan)))}      # two STD rows of the instrument first
        where = {(p[0], p[2]): seq[n] for n, p in enumerate(plan) if p[0].startswith('Std')}

        def factor(s, level, g):       # the drift at measurement s, between the standards of groups g and g + 1
            a, b = where[(f'Std {level}', g)], where[(f'Std {level}', g + 1)]
            return self.DRIFT[g] + (s - a) / (b - a) * (self.DRIFT[g + 1] - self.DRIFT[g])
        rows = [row('Std 1', 'STD', 0, 1.0), row('Std 10', 'STD', 0, 10.0)]
        for n, (label, kind, g, true) in enumerate(plan):
            if label == 'Blank':
                value = 0.0
            elif label.startswith('Std'):
                value = true * self.DRIFT[g]
            else:                      # on the line through the two drifted standards at this position
                f1, f10 = factor(seq[n], 1, g), factor(seq[n], 10, g)
                value = f1 + (10 * f10 - f1) / 9 * (true - 1)
            rows.append(row(label, kind, n + 1, value + BLANK))
        path = Path(folder) / 'run.csv'
        path.write_text(HEADER + ''.join(rows), encoding='utf-8')
        details = {}
        readings, notes = P.load_files([str(path)], details=details)
        project = P.make_project(readings, [str(path)], warnings=notes, source_comparison=details)
        P.identify(project)
        project.source_comparison = dict(project.source_comparison)
        project.source_comparison.pop('export_profile', None)
        for q, a in list(project.assignments.items()):       # the analyst's answer: these blanks serve both
            if a.sample_id == 'Blank':
                b = copy.deepcopy(a)
                b.role = 'Both blanks'
                P.remember_override(project, b, 'test: blank before the standards')
                project.assignments[q] = b
        P.identify(project)
        if len(P.sample_blocks(project.assignments)) > 1:
            P.acknowledge_blocks(project, P.blocks_token(project))
        project.settings.sample_type, project.settings.sample_type_source = 'Liquid', 'test'
        for a in project.assignments.values():
            if a.role == 'Sample':
                a.preparation_source = 'test'
        return project

    def test_each_segment_is_corrected_with_its_own_standards(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self.run_file(tmp)
            report = P.inspect_run(project)
            self.assertTrue(report['ready'], [i['message'] for i in report['issues']])
            analysis = P.analyze_identified(project)
        r = {x.sample_id: x for x in analysis.results}
        for name in ('River 0A', 'River 0B', 'River 1A', 'River 1B'):
            self.assertAlmostEqual(r[name].corrected_mean_mg_l, 5.0, delta=0.01, msg=name)

    def test_a_group_without_its_standard_blank_is_a_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self.run_file(tmp, blank_between=False)
            report = P.inspect_run(project)
        self.assertFalse(report['ready'])
        self.assertTrue(any('need one standard blank' in i['message'] and '(measurements' in i['message']
                            for i in report['issues']), [i['message'] for i in report['issues']])


if __name__ == '__main__':
    unittest.main()
