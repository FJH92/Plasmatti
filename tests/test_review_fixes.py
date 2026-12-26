"""Fixes after the external code review of December 2026 (F6, F10, V2, V6, V9, V10). Invented data only."""
import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_blocks_and_dilutions import Context, result          # noqa: E402
from test_spectral_window import CH, grid, spectrum             # noqa: E402


class AllDilutionsBlocked(unittest.TestCase):              # F10
    def test_no_star_without_a_result(self):
        a = result(1, 'Soil 4', 'Ca', 0.0, 1, flags=['BLOCKED'])
        b = result(2, 'Soil 4 10x', 'Ca', 0.0, 10, flags=['BLOCKED'])
        a.report_value = b.report_value = None
        an = P.Analysis(results=[a, b])
        P._dilution_choice(an, Context())
        self.assertTrue(a.dilution_used)
        self.assertFalse(b.dilution_used)
        self.assertIn('no dilution gave a result', a.dilution_note)
        self.assertEqual(P.mark_symbols(a), '')
        order, by_sample = P.report_rows(an)
        self.assertEqual(len(order), 2)
        self.assertIs(by_sample[order[0]]['Ca'], a)


class ThreeDilutions(unittest.TestCase):                    # V6
    def run_choice(self, values):
        rs = [result(i, 'Soil 4' + ('' if d == 1 else f' {d}x'), 'Ca', v, d) for i, (v, d) in enumerate(values, 1)]
        P._dilution_choice(P.Analysis(results=rs), Context())
        return rs

    def test_the_third_dilution_is_compared_too(self):
        a, _, c = self.run_choice([(5.0, 1), (5.0, 10), (10.0, 20)])
        self.assertTrue(a.dilution_used)
        self.assertIn('DILUTIONS_DIFFER', a.flags)
        note = next(n for n in a.notes if n.startswith('The dilutions differ'))
        self.assertIn('Soil 4 20x (dilution 20) 10 mg/L (50 %)', note)
        self.assertNotIn('Soil 4 10x', note)

    def test_three_that_agree(self):
        a, _, _ = self.run_choice([(5.0, 1), (5.2, 10), (4.9, 20)])
        self.assertNotIn('DILUTIONS_DIFFER', a.flags)
        self.assertTrue(a.dilution_used)
        self.assertIn('It agrees within 10 % with Soil 4 10x (dilution 10) (4 %).', a.dilution_note)

    def test_two_that_differ(self):
        _, b = self.run_choice([(10.0, 1), (12.0, 10)])
        self.assertTrue(b.dilution_used)
        self.assertTrue(any(n.startswith('The dilutions differ by more than 10 %') and '(17 %)' in n for n in b.notes))


class OutlierTestWithoutLimit(unittest.TestCase):           # every result is tested when there is no limit
    def test_grubbs_is_the_default(self):
        self.assertEqual(P.load_demo(prepared=True).settings.replicate_rule, 'grubbs')

    def test_removal_without_a_limit(self):
        for rule, name in (('grubbs', "Grubbs' test"), ('dixon', "Dixon's Q test")):
            with self.subTest(rule=rule):
                self._removal_without_a_limit(rule, name)

    def _removal_without_a_limit(self, rule, name):
        project = P.load_demo(prepared=True)
        project.settings.replicate_rule = rule
        analysis = P.analyze(project)
        r = next(x for x in analysis.results if x.category == 'ok' and x.n_kept >= 4 and x.report_value > 10 * (x.dl or 0))
        reading = next(x for x in project.readings if x.sequence == r.sequence and x.channel == r.channel)
        reading.replicates = [reading.replicates[0]] * (len(reading.replicates) - 1) + [reading.replicates[0] * 3]
        reading.instrument_mean = reading.instrument_sd = reading.instrument_rsd = None
        with_limit = next(x for x in P.analyze(project).results if x.sequence == r.sequence and x.element == r.element)
        self.assertTrue(with_limit.rejected_indices)
        project.channels[r.channel].dl_mg_l = None
        project.channels[r.channel].dl_mg_kg = None
        without = next(x for x in P.analyze(project).results if x.sequence == r.sequence and x.element == r.element)
        self.assertEqual(without.rejected_indices, with_limit.rejected_indices)
        self.assertTrue(any(name in n and 'removed replicate' in n for n in without.notes))


class RefittedCalibration(unittest.TestCase):                # V2
    W = {'start': 6, 'end': 8, 'left': 3, 'right': 11}

    def project(self):
        readings = [P.Reading(10, 5, 'm10', CH, replicates=[1.9, 2.0, 2.1]),
                    P.Reading(11, 6, 'm11', CH, replicates=[3.9, 4.0, 4.1])]
        return P.make_project(readings, [])

    def test_a_falling_line_is_refused(self):
        g = grid()
        for sp in g['spectra']:                     # the window now sees less light with more of the element
            sp['values'] = [200 - v for v in sp['values']]
        project = self.project()
        with self.assertRaisesRegex(ValueError, 'does not rise with the concentration'):
            P.apply_spectral_window(project, g, CH, self.W)
        self.assertFalse((project.extra_fields or {}).get(P.SPECTRAL_KEY))

    def test_a_used_standard_without_spectrum_is_refused(self):
        g = grid()
        g['spectra'] = [sp for sp in g['spectra'] if sp['mean'] != 3]       # the 5 mg/L standard
        with self.assertRaisesRegex(ValueError, r'standard 5 mg/L used by the instrument has no spectrum'):
            P.apply_spectral_window(self.project(), g, CH, self.W)

    def test_a_calibration_without_line_is_refused(self):
        g = grid()
        for sp in g['spectra']:
            if sp['measurement'] == 11:
                sp['curve'] = 2                     # a later calibration with no standards and no known copy
        with self.assertRaisesRegex(ValueError, 'fewer than two standards'):
            P.apply_spectral_window(self.project(), g, CH, self.W)

    def test_a_copied_calibration_uses_the_line_it_copies(self):
        g = grid()
        for sp in g['spectra']:
            if sp['measurement'] == 11:
                sp['curve'] = 2
        g['copies'] = {2: 1}
        project = self.project()
        record = P.apply_spectral_window(project, g, CH, self.W)
        self.assertEqual(record['kept_instrument_values'], [])
        b = next(r for r in project.readings if r.sequence == 11)
        self.assertAlmostEqual(b.instrument_mean, 4.0, places=6)
        self.assertEqual(record['note'].count('intensity ='), 1)


class DissolutionCellNotANumber(unittest.TestCase):         # F6
    def test_the_cell_is_shown_and_the_sample_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'dissolution.csv'
            path.write_text('Sample;Weight (g);Dilution\nSoil 1;0,2512;1\nSoil 2;0,2498;10x\n', encoding='utf-8')
            info = P.read_dissolution_file(path)
        self.assertEqual([e['name'] for e in info['entries']], ['Soil 1'])
        self.assertTrue(any(p.startswith('"Soil 2" was not filled in, because cell C3 (dilution "10x") is not clear') for p in info['problems']),
                        info['problems'])
        project = P.make_project([P.Reading(i, i, n, 'Ca 317.933 axial', replicates=[1.0, 1.0, 1.0])
                                  for i, n in enumerate(['Blank 1', 'Soil 1', 'Soil 2', 'Blank 2'], 1)], [])
        match = P.match_dissolution(info, project)
        self.assertNotIn('Soil 2', match['unmatched_samples'])
        self.assertIn('cell C3', P.describe(info, match))


class QuestionNamesTheStandardAsWritten(unittest.TestCase):
    def test_capital_letters_are_kept(self):
        import copy
        from plasmatti import core, identification, importers
        paths = [identification.demo_path()]
        readings, notes = importers.load_files(paths)
        new = []
        for r in readings:
            r = copy.copy(r)
            r.sample_id = r.sample_id.replace('Ca+Cu+Fe+K+Mg+Na+Pb+Zn', 'SS028228')
            r.mapped_sample_id = ''
            new.append(r)
        project = core.make_project(new, paths, demo=True, warnings=notes)
        texts = [i['message'] for i in identification.inspect_run(project)['issues'] if i['kind'] == 'standard_group']
        self.assertEqual(len(texts), 1)
        self.assertTrue(texts[0].startswith('What does the standard "SS028228" contain?'), texts[0][:80])


class CommandLineKeepsSavedRules(unittest.TestCase):        # V9
    def test_saved_settings_are_kept(self):
        project = P.load_demo(prepared=True)
        project.settings.limit_policy = 'lab_stored'
        project.settings.statistics_basis = 'exported_replicates'
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp) / 'run.plasmati.json'
            P.save_project(project, saved)
            out = Path(tmp) / 'out'
            subprocess.run(COMMAND + ['analyze', str(saved), '--output', str(out),
                            '--extra-files'], check=False, capture_output=True, text=True, env=COMMAND_ENV)
            audits = list(out.rglob('Audit.json'))
            self.assertTrue(audits, 'no audit written')
            settings = json.loads(audits[0].read_text(encoding='utf-8'))['settings']
        self.assertEqual(settings['limit_policy'], 'lab_stored')
        self.assertEqual(settings['statistics_basis'], 'exported_replicates')


if __name__ == '__main__':
    unittest.main()


# ---- second round: F3, F4, F7, F8, F9, F11, G2, G3, G4, G5, V1, V3, V5, V11, V12, V14 ----

def demo():
    return P.load_demo(prepared=True)


class BlankConvertedByInstrument(unittest.TestCase):        # F9
    def test_samples_are_not_calculated_with_a_converted_blank(self):
        project = demo()
        analysis = P.analyze(project)
        r = next(x for x in analysis.results if x.category == 'ok')
        blank = next(a.sequence for a in project.assignments.values() if a.role in ('Sample blank', 'Both blanks')
                     and a.sequence < r.sequence)
        rec = next(x for x in project.readings if x.sequence == blank and x.channel == r.channel)
        rec.calibration_mean = (rec.instrument_mean or 0.0) / 10 + 1.0
        after = next(x for x in P.analyze(project).results if x.sequence == r.sequence and x.channel == r.channel)
        self.assertIn('BLOCKED', after.flags)
        self.assertTrue(any('for blank or standard measurement' in n and str(blank) in n for n in after.notes), after.notes)


class FallingStandards(unittest.TestCase):                   # V5
    def test_a_wavelength_whose_high_standard_reads_lower_gets_no_score(self):
        project = demo()
        analysis = P.analyze(project)
        element = next(e for e in sorted(analysis.selected_channels)
                       if sum(P.split_channel(c)[0] == e for c in project.channels) > 1
                       and analysis.channel_scores.get(analysis.selected_channels[e]) is not None)
        chosen = analysis.selected_channels[element]
        ctx = P.CorrectionContext(project)
        levels = sorted(ctx.standards(element, chosen))
        high = {q for q, _ in ctx.standards(element, chosen)[levels[-1]]}
        for rec in project.readings:
            if rec.channel == chosen and rec.sequence in high:
                rec.replicates = [v / 1000 for v in rec.replicates]
                rec.instrument_mean = rec.instrument_mean / 1000 if rec.instrument_mean is not None else None
        after = P.analyze(project)
        self.assertIsNone(after.channel_scores[chosen])
        self.assertNotEqual(after.selected_channels[element], chosen)
        self.assertTrue(any(n.startswith(f'{chosen}: the high standard does not read higher') for n in after.notes))
        text, _, _ = P.calculation_model(project, after)
        self.assertIn('the high standard does not read higher than the low standard, no score', text)


class AgreementOnReliableResults(unittest.TestCase):         # V14
    def test_above_range_and_high_scatter_are_not_compared(self):
        ok = result(1, 'A', 'Ca', 5.0, 1)
        self.assertTrue(P._comparable(ok))
        self.assertFalse(P._comparable(result(1, 'A', 'Ca', 5.0, 1, marks=['ABOVE_RANGE'])))
        self.assertFalse(P._comparable(result(1, 'A', 'Ca', 5.0, 1, flags=['HIGH_RSD'])))


class OneRoundingRule(unittest.TestCase):                    # G2
    def test_screen_and_workbook_round_alike(self):
        for value in (1.0625, 0.3125, 0.0125, 2.675, 10.25, 123.45, 9.99951):
            d = P.display_decimals(value)
            self.assertEqual(P.format_report(value), f'{P._round_half_up(value, d):.{d}f}', value)
        self.assertEqual(P.format_report(1.0625), '1.063')
        self.assertEqual(P._sd_text(0.00625, 1.0), '0.0063')


class SpectraChecks(unittest.TestCase):                      # V1, V3, F4, G3
    W = {'start': 6, 'end': 8, 'left': 3, 'right': 11}

    def project(self, extra=()):
        readings = [P.Reading(10, 5, 'm10', CH, replicates=[1.9, 2.0, 2.1]),
                    P.Reading(11, 6, 'm11', CH, replicates=[3.9, 4.0, 4.1])] + list(extra)
        return P.make_project(readings, [])

    def test_a_measurement_with_a_value_and_no_spectrum_stops_apply(self):
        project = self.project([P.Reading(12, 7, 'm12', CH, replicates=[1.0, 1.0, 1.0])])
        with self.assertRaisesRegex(ValueError, 'measurement 12 has a value but cannot be worked out again'):
            P.apply_spectral_window(project, grid(), CH, self.W)
        self.assertFalse((project.extra_fields or {}).get(P.SPECTRAL_KEY))

    def test_an_instrument_error_without_spectrum_does_not_stop_apply(self):
        project = self.project([P.Reading(12, 7, 'm12', CH, instrument_error='Instrument error: saturated')])
        record = P.apply_spectral_window(project, grid(), CH, self.W)
        self.assertEqual(record['kept_instrument_values'], [12])

    def test_grid(self):
        g = {'start': 317.865, 'step': 0.00974}
        self.assertTrue(P._same_grid(g, 317.865, 0.00974))
        self.assertFalse(P._same_grid(g, 317.865 + 0.00974, 0.00974))
        self.assertFalse(P._same_grid(g, 317.865, 0.0098))

    def test_spectra_of_another_file_are_refused(self):
        project = self.project()
        project.readings[0].sample_id = 'Another sample'
        with self.assertRaisesRegex(ValueError, 'do not belong to the measurements of this project'):
            P.apply_spectral_window(project, grid(), CH, self.W)
        project = self.project()
        project.readings[1].calibration_mean = 9.0
        g = grid()
        for sp in g['spectra']:
            if sp['measurement'] == 11:
                sp['instrument_conc'] = 4.0
        with self.assertRaisesRegex(ValueError, 'measurement 11 reads 4 mg/L in the database and 9 mg/L'):
            P.apply_spectral_window(project, g, CH, self.W)

    def test_a_small_spectrum_is_held_to_its_own_digits(self):
        import random
        own = {'start': 6, 'end': 8, 'left': 3.37, 'right': 10.62}
        g = grid()
        rnd = random.Random(7)
        for s in g['spectra']:
            s['values'] = [v + rnd.uniform(-0.5, 0.5) for v in s['values']]
            s['net'] = P.window_net(s['values'], own)
        self.assertTrue(P.instrument_window(g)['exact'])
        # one replicate of the blank off by half of what the old test (against the largest net intensity) allowed
        spectra = [dict(sp) for sp in g['spectra']]
        scale = max(abs(sp['net']) for sp in spectra)
        spectra[0]['net'] += 0.5e-7 * scale
        self.assertFalse(P.window_reproduces(spectra, own)[0])
        self.assertTrue(P.window_reproduces(g['spectra'], own)[0])


class ExplanationOfRecalculatedWavelength(unittest.TestCase):   # G4
    def test_the_detailed_explanation_names_the_window(self):
        project = demo()
        grids = P.demo_instrument_data(project)[1]
        channel = P.DEMO_INTERFERED_CHANNEL
        window, _ = P.starting_window(grids[channel])
        window = dict(window, right=window['right'] - 1)
        P.apply_spectral_window(project, grids[channel], channel, window)
        text, _, model = P.calculation_model(project, P.analyze(project))
        self.assertIn(f'{channel}: Worked out again from the spectra in Plasmatti', text)
        el = next(e for e in model['elements'] if e['element'] == P.split_channel(channel)[0])
        self.assertEqual(len(el['spectral']), 1)


class PercentCells(unittest.TestCase):                        # F8, V12
    def test_moisture_shown_as_percent(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as tmp:
            wb = Workbook()
            ws = wb.active
            ws.append(['Sample', 'Weight (g)', 'Moisture (%)'])
            ws.append(['Soil 1', 0.25, 0.2])
            ws.append(['Soil 2', 0.26, 7.5])
            ws['C2'].number_format = '0%'
            path = Path(tmp) / 'dissolution.xlsx'
            wb.save(path)
            info = P.read_dissolution_file(path)
        moist = {e['name']: e.get('moisture_pct') for e in info['entries']}
        self.assertEqual(moist, {'Soil 1': 20.0, 'Soil 2': 7.5})

    def test_percent_format_codes(self):
        self.assertTrue(P._percent_format('0.0%'))
        self.assertFalse(P._percent_format('0.00" %"'))
        self.assertFalse(P._percent_format('0.00\\%'))

    def test_cell_outside_a_sheet(self):
        sh = P.Sheet('x')
        with self.assertRaises(ValueError):
            sh.put(P.MAX_SHEET_ROWS, 0, 1.0)
        sh.put(5, 2, None)
        self.assertEqual((sh.nrows, sh.ncols), (0, 0))


class EditedAverageWorkbook(unittest.TestCase):               # F11
    def test_a_formula_among_the_concentrations(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as tmp:
            wb = Workbook()
            ws = wb.active
            ws.append(['Sample', 'Ca 317.933 axial'])
            ws.append(['', 'mg/L'])
            ws.append(['Soil 1', 1.5])
            ws.append(['Soil 2', '=10/5'])
            path = Path(tmp) / 'avg.xlsx'
            wb.save(path)
            imported = P.parse_average_workbook(path)
        self.assertEqual(imported.readings, [])
        self.assertTrue(imported[3] if isinstance(imported, tuple) else imported.processed)
        self.assertIn('cell B4 holds a formula', ' '.join(imported.warnings))


class PreparationTableOnTopOfDissolution(unittest.TestCase):  # F7
    def test_base_rows_are_kept(self):
        project = demo()
        rows = P.rows_from_project(project)
        sample = next(r for r in rows if project.assignments[r.sequence].role == 'Sample')
        sample.mass_g = 0.123
        name = project.assignments[sample.sequence].sample_id
        got, problems = P.parse_preparation_table(f'Sample\tDilution\n{name}\t2\n', project, base=rows)
        mine = next(r for r in got if r.sequence == sample.sequence)
        self.assertEqual(mine.mass_g, 0.123)
        self.assertEqual(mine.dilution, 2.0)


class DamagedDatabase(unittest.TestCase):                     # V11
    def test_a_long_value_that_points_back(self):
        db = object.__new__(P.AccessDatabase)
        db.m = b'\0' * 100000
        db._follow = lambda page, row: (1 << 8 | 0).to_bytes(4, 'little') + b'abcd'     # points to itself
        raw = (1000).to_bytes(4, 'little') + (1 << 8).to_bytes(4, 'little') + b'\0' * 4
        with self.assertRaisesRegex(ValueError, 'points back'):
            db._long_value(raw)
