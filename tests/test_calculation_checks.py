"""Small invented sessions whose results can be calculated by hand: units of solids, standards, blanks, drift, very small
numbers, and changes that must not remain after an error."""
import copy
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import openpyxl
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import calibration, core, explanations, identification, methods, spectra, word_report, wording, workbooks  # noqa: E402

CA = 'Ca 317.933 axial'


def session(samples, low=(1, 1), high=(20, 20), sample_blank=(0, 0), model='two_point', limit=None, solid=None, calibrated=False,
            channel=CA):
    """Blank, standards, samples, standards. samples: {name: value or replicates}; solid: {name: (mass, volume, moisture)},
    with a dilution of 2."""
    def standards(k):
        out = [(f'Standard blank {k + 1}', 0)]
        return out + ([('Ca 1 ppm', low[k])] if low else []) + ([('Ca 20 ppm', high[k])] if high else [])
    rows = standards(0) + [('Sample blank 1', sample_blank[0])] + list(samples.items()) + [('Sample blank 2', sample_blank[1])] + standards(1)
    return project_of(rows, model, limit, solid, calibrated, channel)


def project_of(rows, model='two_point', limit=None, solid=None, calibrated=False, channel=CA):
    readings = [core.Reading(n, n, name, channel, [float(x) for x in v] if isinstance(v, (list, tuple)) else [float(v)] * 3)
                for n, (name, v) in enumerate(rows, 1)]
    project = P.make_project(readings)
    project.settings.correction_model = model
    for issue in P.inspect_run(project)['issues']:
        if issue['kind'] == 'design':
            P.acknowledge_design(project, issue['key'], issue['token'])
        elif issue['kind'] == 'blocks':
            P.acknowledge_blocks(project, P.blocks_token(project))
    kind = core.SOLID_CALIBRATED if calibrated else 'Solid' if solid else 'Liquid'
    if solid:
        records = P.rows_from_project(project)
        for r in records:
            r.dilution = 2.0
            r.mass_g, r.volume_ml, r.moisture_pct = solid[r.report_name]
        P.apply_preparation(project, 'Solid', records, source='test')
    else:
        P.confirm_current(project, sample_type=kind, source='test', accept_suggestions=True)
    for setting in project.channels.values():
        setting.dl_mg_l, setting.dl_mg_kg = (None, limit) if calibrated else (limit, None)
    return project


def results(project):
    return {r.sample_id: r for r in P.analyze_identified(project).results}


def words(path):
    return re.sub('<[^>]+>', ' ', zipfile.ZipFile(path).read('word/document.xml').decode())


class SolidSamples(unittest.TestCase):
    def test_dry_mass_sd_and_limit(self):
        # C = 2 mg/L; 2 x 50 mL / (0.5 g x 0.8) x 2 = 500 mg/kg; the same factor (250) for the SD and the limit
        project = session({'Soil': [1.9, 2.0, 2.1]}, limit=0.01, solid={'Soil': (0.5, 50, 20)})
        project.settings.reporting_basis = 'dry'
        r = results(project)['Soil']
        self.assertEqual(r.applied_dilution, 2)
        self.assertAlmostEqual(r.report_value, 500)
        self.assertAlmostEqual(r.report_sd, 25)
        self.assertAlmostEqual(r.dl, 2.5)
        project.settings.reporting_basis = 'as_weighed'
        r = results(project)['Soil']
        self.assertAlmostEqual(r.report_value, 400)
        self.assertAlmostEqual(r.report_sd, 20)
        self.assertAlmostEqual(r.dl, 2)

    def test_mg_kg_everywhere_when_the_standards_are_solids(self):
        project = session({'Ore': 6}, sample_blank=(5, 5), model='instrument', limit=0.01, calibrated=True)
        analysis = P.analyze_identified(project)
        r = analysis.results[0]
        self.assertIn('BLANK_OFF', r.marks)                                # compared with the limit in the solid
        self.assertNotIn('mg/L', ' '.join(r.notes) + ' '.join(t for t, _ in workbooks.calculation_columns(project, analysis)))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'x.docx'
            self.assertEqual(word_report.write_calculation_docx(project, analysis, str(path)), [])
            self.assertNotIn('mg/L', words(path))


class StandardsAndBlanks(unittest.TestCase):
    def test_a_standard_that_reads_zero(self):
        project = session({'Lake': 0.5}, low=(0, 1), model='instrument')
        self.assertEqual([(x['level'], round(x['pct'])) for x in calibration.wrong_standards(project)], [(1.0, -100)])
        self.assertIn('STANDARD_OFF', results(project)['Lake'].marks)

    def test_a_wrong_standard_between_two_blocks(self):
        project = project_of([('Standard blank 1', 0), ('Ca 1 ppm', 1), ('Ca 20 ppm', 20), ('Sample blank 1', 0), ('Lake', 5),
                              ('Sample blank 2', 0), ('Standard blank 2', 0), ('Ca 1 ppm', 1.5), ('Ca 20 ppm', 20), ('Sample blank 3', 0),
                              ('River', 5), ('Sample blank 4', 0), ('Standard blank 3', 0), ('Ca 1 ppm', 1), ('Ca 20 ppm', 20)], 'instrument')
        self.assertEqual([round(x['pct']) for x in calibration.wrong_standards(project)], [50])
        checks = P.analyze_identified(project).standard_checks
        self.assertEqual([c['sequences'] for c in checks], [[2, 8], [8, 14]])

    def test_exactly_ten_percent_is_not_more_than_ten_percent(self):
        project = session({'Lake': 5}, low=(1.1, 1.1), model='instrument')
        self.assertEqual(calibration.wrong_standards(project), [])
        self.assertEqual(results(project)['Lake'].marks, [])
        self.assertTrue(calibration.wrong_standards(session({'Lake': 5}, low=(1.11, 1.1), model='instrument')))

    def test_a_blank_without_a_limit(self):
        self.assertIn('BLANK_OFF', results(session({'Lake': 6}, sample_blank=(5, 5), model='instrument'))['Lake'].marks)
        self.assertNotIn('BLANK_OFF', results(session({'Lake': 6}, sample_blank=(0.1, 0.1), model='instrument'))['Lake'].marks)

    def test_the_rsd_is_the_one_of_the_result(self):
        r = results(session({'Lake': [1.36, 1.50, 1.64]}, low=(1.08, 1.08), high=(18.4, 18.4)))['Lake']
        text = next(n for n in r.notes if 'RSD' in n)
        self.assertTrue(text.startswith('After the correction, the RSD of the replicates is 10.5 %'), text)
        self.assertNotIn('limit of quantification', text)


class DifferentBlanks(unittest.TestCase):
    def test_the_result_is_marked_and_not_changed(self):
        project = session({'Lake': 6}, sample_blank=(0, 10), limit=0.01)
        analysis = P.analyze_identified(project)
        r = analysis.results[0]
        self.assertAlmostEqual(r.report_value, 1)
        self.assertEqual((r.marks, r.category), (['BLANKS_DIFFER'], 'ok'))
        self.assertIn('0 and 10 mg/L', ' '.join(r.notes))
        self.assertIn('\u2021 The sample blanks before and after this sample were different, so this result may be less accurate.',
                      wording.mark_lines(analysis))
        for blanks in ((0, 0.4), (0.3, 0.3)):                          # less than 10 % of the result, and no difference
            self.assertEqual(results(session({'Lake': 6}, sample_blank=blanks, limit=0.01))['Lake'].marks, [])
        self.assertEqual(results(session({'Lake': 1.0}, sample_blank=(0, 0.4), limit=0.5))['Lake'].marks, [])   # less than the limit


class ContradictingDilutions(unittest.TestCase):
    def test_no_dilution_is_recommended(self):
        project = session({'Lake': 0.001, 'Lake 1:10': 0.2}, limit=0.01)
        project.assignments[6].dilution = 10.0
        analysis = P.analyze_identified(project)
        a, b = analysis.results
        self.assertEqual((a.reported, b.reported), ('<0.01', '2.000'))
        self.assertEqual([r for r in analysis.results if 'RECOMMENDED' in r.marks], [])
        self.assertIn('DILUTIONS_DIFFER', a.flags)
        self.assertIn('No dilution is recommended for these samples', ' '.join(wording.dilution_lines(analysis)))
        self.assertIn('Lake (Ca)', ' '.join(wording.dilution_lines(analysis)))
        project = session({'Lake': 0.001, 'Lake 1:10': 0.002}, limit=0.01)
        project.assignments[6].dilution = 10.0
        self.assertIn('RECOMMENDED', results(project)['Lake'].marks)


class ReplicatesAndCoverage(unittest.TestCase):
    def test_a_result_below_the_limit_because_of_the_test(self):
        project = session({'Lake': [0.009, 0.009, 0.009, 0.009, 0.020], 'Pond': [0.009] * 5}, limit=0.01)
        found = results(project)
        self.assertEqual((found['Lake'].reported, found['Lake'].category), ('<0.01', 'attention'))
        self.assertIn('would be 0.0112 mg/L', ' '.join(found['Lake'].notes))
        self.assertIn('only because a replicate was removed', wording.status_text(found['Lake']))
        self.assertEqual(found['Pond'].category, 'below_limit')

    def test_a_wavelength_without_most_samples_is_not_chosen(self):
        other = 'Ca 315.887 axial'
        project = session({f'Lake {n}': 5 for n in range(5)})
        more = copy.deepcopy(project.readings)
        for r in more:
            r.channel = other
            if r.sample_id.startswith('Ca '):
                r.replicates = [1.01 * x for x in r.replicates]
        for r in project.readings:
            if r.sample_id in ('Lake 1', 'Lake 2', 'Lake 3', 'Lake 4'):
                r.replicates, r.instrument_error = [], 'Saturated'
        project.readings += more
        project.channels[other] = core.ChannelSetting(other)
        self.assertEqual(core.choose_channels(project)[0]['Ca'], other)


class VerySmallNumbers(unittest.TestCase):
    def test_no_result_is_shown_as_zero(self):
        self.assertEqual([core.format_report(x) for x in (0.0002, 0.000049, 0.0005, 0.013, 0.0, 9.9996)],
                         ['0.00020', '0.000049', '0.001', '0.013', '0.000', '10.00'])
        self.assertEqual(core.format_sample_limit(0.0004), '0.00040')
        project = session({'Lake': 0.0002}, limit=0.0001)
        analysis = P.analyze_identified(project)
        with tempfile.TemporaryDirectory() as tmp:
            for color in (False, True):
                path = Path(tmp) / f'{color}.xlsx'
                workbooks.write_researcher_workbook(project, analysis, str(path), color=color)
                cells = [c for row in openpyxl.load_workbook(path).active.iter_rows() for c in row]
                shown = next(c for c in cells if c.column == 3 and c.row > 1 and isinstance(c.value, float) and c.value > 0.00015)
                self.assertAlmostEqual(shown.value, 0.0002)
                self.assertIn('0.00000', shown.number_format)


class DriftSolution(unittest.TestCase):
    def rows(self, names=('DRIFT-1', 'DRIFT-2')):
        return [(names[0], 10), ('Sample blank 1', 0), ('Lake', [5.9, 6.0, 6.1]), ('Sample blank 2', 0), (names[1], 20)]

    def test_result_and_sd(self):
        r = results(project_of(self.rows()))['Lake']                 # drift at the sample: 15, factor 10/15
        self.assertAlmostEqual(r.report_value, 4.0)
        self.assertAlmostEqual(r.report_sd, 0.1 * 10 / 15)

    def test_a_drift_reading_with_a_high_rsd(self):
        project = project_of(self.rows())
        last = project.readings[-1]
        last.replicates, last.instrument_mean, last.instrument_rsd = [], 20.0, 50.0
        project.automatic_run = {}
        P.inspect_run(project)
        for issue in P.inspect_run(project)['issues']:
            P.acknowledge_design(project, issue['key'], issue['token'])
        r = results(project)['Lake']
        self.assertAlmostEqual(r.report_value, 6.0)
        self.assertIn('not clearly measured', ' '.join(r.notes))

    def test_names(self):
        for name in ('DRIFT', 'Drift 1', 'DRIFT-2x', 'DRIFT 3 OLD', 'Drift solution 2'):
            self.assertTrue(core.DRIFT_NAME_RE.match(name), name)
        self.assertFalse(core.DRIFT_NAME_RE.match('Drift Creek'))
        project = P.make_project([core.Reading(n, n, name, CA, [5.0] * 3) for n, (name, _) in
                                  enumerate(self.rows() + [('Drift Creek', 3), ('Sample blank 3', 0)], 1)])
        self.assertTrue(any('"Drift Creek"' in i['message'] for i in P.inspect_run(project)['issues']))

    def test_the_word_document_describes_it(self):
        project = project_of(self.rows())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'x.docx'
            word_report.write_calculation_docx(project, P.analyze_identified(project), str(path))
            text = words(path)
        self.assertIn('Drift solution', text)
        self.assertNotIn('The blank, the low standard', text)


class SecondCalculation(unittest.TestCase):
    def test_grubbs_near_the_critical_value(self):
        project = session({'Lake': [1, 1, 1.1, 1.621]})               # G = 1.48106, critical value 1.48125
        analysis = P.analyze_identified(project)
        self.assertEqual(analysis.results[0].rejected_indices, [])
        text, checks = P.calculation_text(project, analysis)
        self.assertEqual(checks, [])
        self.assertIn('1.4811', text)
        for n, value in explanations._G95.items():
            self.assertAlmostEqual(value, core.grubbs_critical(n), places=6)

    def test_the_formula_says_when_the_replicates_are_on_two_lines(self):
        project = session({'Lake': [0.8, 1.0, 1.2]}, high=(18, 18))
        analysis = P.analyze_identified(project)
        self.assertAlmostEqual(analysis.results[0].report_value, 1.0078431)
        self.assertIn('each one is calculated separately', workbooks.calculation_formula(project, analysis))
        one = session({'Lake': [0.4, 0.5, 0.6]}, high=None)
        self.assertNotIn('separately', workbooks.calculation_formula(one, P.analyze_identified(one)))


class OtherWavelength(unittest.TestCase):
    def test_the_report_gives_its_limit(self):
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        lines = ' '.join(wording.table_lines(project, analysis))
        r = next(r for r in analysis.results if 'OTHER_WAVELENGTH' in r.flags)
        self.assertIn(f'{r.element} of {r.report_name} was calculated at another wavelength ({r.channel}), where the LOQ is {r.dl:g} mg/L.',
                      lines)


class OpenedProject(unittest.TestCase):
    LIBRARY = {'methods': [], 'standard_groups': [{'id': 'mix', 'elements': ['Ca'], 'aliases': ['Mix A'],
                                                   'nominal_multipliers': {'Ca': 1.0}}]}

    def opened(self, path, factor):
        """The project opened with a library in which the standard has another concentration (or is missing)."""
        library = copy.deepcopy(self.LIBRARY)
        if factor is None:
            library['standard_groups'] = []
        else:
            library['standard_groups'][0]['nominal_multipliers']['Ca'] = factor
        with mock.patch.object(identification, '_LIBRARY', library):
            project = P.load_project(path)
            report = P.inspect_run(project)
            self.assertTrue(report['ready'], report['issues'])
            return project, {r.sample_id: r.report_value for r in P.analyze_identified(project).results}

    def test_the_standards_keep_their_concentrations(self):
        rows = [('Standard blank 1', 0), ('Mix A 1 ppm', 1), ('Mix A 20 ppm', 20), ('Sample blank 1', 0), ('Lake', 5), ('Sample blank 2', 0),
                ('Standard blank 2', 0), ('Mix A 1 ppm', 1), ('Mix A 20 ppm', 20)]
        with mock.patch.object(identification, '_LIBRARY', copy.deepcopy(self.LIBRARY)), tempfile.TemporaryDirectory() as tmp:
            project = project_of(rows)
            self.assertAlmostEqual(results(project)['Lake'].report_value, 5)
            path = Path(tmp) / 'a.plasmatti.json'
            P.save_project(project, path)
            for factor in (1.0, 2.0, None):
                again, found = self.opened(path, factor)
                self.assertAlmostEqual(found['Lake'], 5, msg=str(factor))
                self.assertEqual(any('Mix A 1 ppm' in n for n in again.migration_notes), factor == 2.0, factor)

    def test_an_incomplete_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.plasmatti.json'
            path.write_text(json.dumps({'schema': 'plasmati-project-2', 'project': {}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'not complete'):
                P.load_project(path)


class CalibrationOfTheInstrument(unittest.TestCase):
    def test_a_wavelength_without_a_calibration_line(self):
        project = session({'Lake': 0}, model='instrument', limit=0.6)
        project.extra_fields[core.FAILED_KEY] = [CA]
        project.channels[CA].manual_select = True
        r = results(project)['Lake']
        self.assertEqual(r.category, 'blocked')
        self.assertIn('no calibration line', ' '.join(r.notes))
        curve = {'channel': CA, 'linear': True, 'slope': 0.0, 'intercept': 0.0, 'r': -0.99, 'samples': [{'measurement': 5}],
                 'points': [{'conc': c, 'intensity': 10 - c, 'used': True} for c in (0, 1, 5)]}
        with mock.patch.object(spectra, 'instrument_calibration', return_value=[curve]):
            self.assertEqual(spectra.calibration_of_day('x', 1), ({}, [CA]))

    def test_a_result_above_the_highest_standard_that_was_kept(self):
        project = session({'Lake': 15, 'Pond': 4}, model='instrument')
        project.extra_fields[calibration.CORRECTION_KEY] = {'Ca': {
            'element': 'Ca', 'left_out': [-4], 'standards': [{'measurement': -4, 'name': 'Std 20', 'conc': 20.0}], 'lines': {CA: [0, 1, 1]},
            'readback': {CA: [[1.0, 1.0], [2.0, 2.0], [5.0, 5.0]]}, 'not_corrected': [], 'original': {}, 'proposed': False, 'time': ''}}
        found = results(project)
        self.assertIn('ABOVE_RANGE', found['Lake'].marks)
        self.assertNotIn('ABOVE_RANGE', found['Pond'].marks)

    def curves(self, project, bad):
        points = [{'conc': 0.0, 'intensity': 0.0, 'used': True, 'measurement': -1, 'name': 'Blank'}]
        for k, level in enumerate((1.0, 5.0, 20.0)):
            points.append({'conc': level, 'intensity': level, 'used': True, 'measurement': -10 - k, 'name': f'Good {level:g}'})
            points.append({'conc': level, 'intensity': bad * level, 'used': True, 'measurement': -20 - k, 'name': f'Bad {level:g}'})
        a, b, r = calibration._fit(points)
        return [{'channel': CA, 'time': None, 'r': r, 'intercept': a, 'slope': b, 'linear': True, 'points': points, 'left_out': [], 'messages': [],
                 'samples': [{'measurement': x.sequence, 'name': x.sample_id, 'conc': x.raw_mean, 'intensity': a + b * x.raw_mean, 'factor': 1.0}
                             for x in project.readings]}]

    def test_every_known_standard_must_be_right(self):
        # with the bad standards the line has half of the slope, so every value of the instrument is two times too high
        right = session({'Lake': 6}, low=(2.0, 2.0), high=(40, 40), model='instrument')
        self.assertEqual(calibration.propose(right, self.curves(right, 0.0), 'Ca', CA), [-22, -21, -20])
        # the averages would be right, but each single value is 20 % wrong
        wrong = session({'Lake': 6}, low=(1.6, 2.4), high=(32, 48), model='instrument')
        self.assertEqual(calibration.propose(wrong, self.curves(wrong, 0.0), 'Ca', CA), [])

    def test_an_error_does_not_remove_the_accepted_correction(self):
        project = session({'Lake': 6}, low=(2.0, 2.0), high=(40, 40), model='instrument')
        curves = self.curves(project, 0.0)
        calibration.apply(project, curves, 'Ca', [-22, -21, -20])
        before = copy.deepcopy([r.__dict__ for r in project.readings]), copy.deepcopy(project.extra_fields), len(project.decision_log)
        with self.assertRaises(ValueError):
            calibration.apply(project, curves, 'Ca', [-999])
        self.assertEqual(before, ([r.__dict__ for r in project.readings], project.extra_fields, len(project.decision_log)))
        self.assertAlmostEqual(results(project)['Lake'].report_value, 3)

    def test_a_standard_that_lost_a_replicate(self):
        def grid(replicates):
            return {'spectra': [{'mean': m, 'curve': 1, 'type': 0} for m in (1, 1, 1, 2, 2)],
                    'standards': [{'mean': 1, 'curve': 1, 'conc': 1.0, 'used': True, 'replicates': 3},
                                  {'mean': 2, 'curve': 1, 'conc': 20.0, 'used': True, 'replicates': replicates}]}
        lines = {1: (0.0, 1.0, 1.0)}
        spectra.refuse_spectral_calibration(grid(2), CA, lines)
        with self.assertRaisesRegex(ValueError, 'not every replicate of the calibration standard 20 mg/L'):
            spectra.refuse_spectral_calibration(grid(3), CA, lines)


class LimitTable(unittest.TestCase):
    def test_a_table_without_the_measured_wavelengths_leaves_no_old_limit(self):
        project = session({'Lake': 0.005}, limit=0.01)
        master = {'table_name': 'My table', 'label': 'x', 'channels': {'Zn 213.857 axial': {'preference_order': 1, 'dl_mg_l': 0.001}}}
        with mock.patch.object(methods, 'master_channels', return_value={}):
            methods.apply_master(project, master, {}, None)
        self.assertIsNone(project.channels[CA].dl_mg_l)
        self.assertEqual(results(project)['Lake'].reported, '0.005')


if __name__ == '__main__':
    unittest.main()
