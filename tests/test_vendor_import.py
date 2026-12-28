"""Exports of other instruments' software (general version). Invented data only."""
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
from plasmatti_target import HAVE_QT, load

P, COMMAND, COMMAND_ENV = load()

LINES = ['Ca 317.933 {106} (Radial)', 'Zn 213.857 {157} (Radial)']


def qtegra_like(folder, decimal='.'):
    """A small table in the layout of a Qtegra LabBook export: quantity row, an empty row, line row, unit row."""
    q = ['', ''] + ['ExtCal.Average'] * 2 + ['ExtCal.STD'] * 2 + ['ExtCal.StandardConcentration'] * 2
    rows = [q, [''] * 8, ['', ''] + LINES * 3, ['', ''] + ['Y (ppb)'] * 6]
    data = [('1', 'BLANK', '0.5', '0.2', '0.1', '0.1', '', ''),
            ('2', '1000ppb', '1001', '998', '5', '4', '1000', '1000'),
            ('3', '20000ppb', '20010', '19950', '60', '50', '20000', '20000'),
            ('4', 'Water A', '12500', 'OR', '40', '', '', ''),
            ('5', 'Carrier 40000ppm', '30', '2', '1', '1', '', ''),
            ('6', 'BLANK', '0.4', '0.3', '0.1', '0.1', '', ''),
            ('7', '1000ppb', '1004', '1001', '5', '4', '', ''),
            ('8', '20000ppb', '20050', '19990', '60', '50', '', '')]
    rows += [[c.replace('.', decimal) for c in r] for r in data]
    text = '\n'.join(';'.join(r) for r in rows)
    path = Path(folder) / 'labbook.csv'
    path.write_text(text, encoding='utf-8')
    return path


class LineNames(unittest.TestCase):
    def test_ways_of_writing_a_line(self):
        cases = {'Ca 317.933 axial': 'Ca 317.933 axial', 'Be 234.861 {144} (Radial)': 'Be 234.861 radial',
                 'Ca 317.933 nm': 'Ca 317.933 unknown', 'Ca317.933': 'Ca 317.933 unknown',
                 'Ca (317.933 nm)': 'Ca 317.933 unknown', 'Fe 238.204 [Radial]': 'Fe 238.204 radial',
                 'Na 589.592 nm - Axial': 'Na 589.592 axial', 'K 766.49': 'K 766.490 unknown'}
        for text, channel in cases.items():
            self.assertEqual(P.vendor_channel(text), channel, text)
        for text in ('Xx 300.000', 'Ca', 'Y (cps)', 'Sample', 'Ca 50.000'):
            self.assertIsNone(P.vendor_channel(text), text)

    def test_units(self):
        self.assertEqual(P.vendor_unit_factor('Y (ppb)'), 1e-3)
        self.assertEqual(P.vendor_unit_factor('Conc (µg/L)'), 1e-3)
        self.assertEqual(P.vendor_unit_factor('mg/L'), 1.0)
        self.assertEqual(P.vendor_unit_factor('ppm'), 1.0)
        self.assertIsNone(P.vendor_unit_factor('Y (cps)'))


class QtegraLayout(unittest.TestCase):
    def test_internal_standard_in_percent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = qtegra_like(tmp)
            rows = [r.split(';') for r in path.read_text(encoding='utf-8').split('\n')]
            for k, extra in enumerate((['ExtCal.Average'], [''], ['Sc 424.683 {79} (Axial)'], ['Y (%)'])):
                rows[k] += extra
            for r in rows[4:]:
                r.append('101.2')
            path.write_text('\n'.join(';'.join(r) for r in rows), encoding='utf-8')
            imported, _ = P.parse_vendor_table(path)
        self.assertFalse(imported.solid_calibrated)
        self.assertNotIn('Sc 424.683 axial', {r.channel for r in imported.readings})
        self.assertTrue(any('internal standards' in w for w in imported.warnings))
        self.assertAlmostEqual({(r.sequence, r.channel): r.instrument_mean for r in imported.readings}[(4, 'Ca 317.933 radial')], 12.5)

    def test_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            imported, standards = P.parse_vendor_table(qtegra_like(tmp))
        self.assertEqual(imported.source_format, 'Thermo Qtegra LabBook export')
        r = {(x.sequence, x.channel): x for x in imported.readings}
        self.assertAlmostEqual(r[(2, 'Ca 317.933 radial')].instrument_mean, 1.001)
        self.assertAlmostEqual(r[(2, 'Ca 317.933 radial')].instrument_sd, 0.005)
        self.assertEqual(r[(4, 'Zn 213.857 radial')].instrument_error, 'The export gives "OR" instead of a concentration.')
        self.assertEqual(standards[2], {'Ca': 1.0, 'Zn': 1.0})
        self.assertEqual(standards[7], {'Ca': 1.0, 'Zn': 1.0})          # a repeat gets the values by its name
        self.assertNotIn(5, standards)
        self.assertTrue(any('Dixon' in x for x in imported.warnings))

    def test_decimal_comma(self):
        with tempfile.TemporaryDirectory() as tmp:
            imported, _ = P.parse_vendor_table(qtegra_like(tmp, decimal=','))
        r = {(x.sequence, x.channel): x for x in imported.readings}
        self.assertAlmostEqual(r[(1, 'Ca 317.933 radial')].instrument_mean, 0.0005)

    def test_standards_and_questions_in_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(qtegra_like(tmp))
            details = {}
            readings, notes = P.load_files([path], details=details)
            project = P.make_project(readings, [path], warnings=notes, source_comparison=details)
        a = project.assignments
        self.assertEqual(a[2].role, 'Standard')
        self.assertEqual(a[2].standard_multipliers, {'Ca': 1.0, 'Zn': 1.0})
        self.assertEqual(a[8].role, 'Standard')
        self.assertEqual(a[5].role, 'Ignore')        # named like a standard, but not one in the export: a question
        self.assertTrue(any(n.startswith('Dilution check not possible: the export of another instrument') for n in notes))


class LongLayout(unittest.TestCase):
    def write(self, folder, text, name='export.csv'):
        path = Path(folder) / name
        path.write_text(text, encoding='utf-8')
        return path

    def test_recognized_headers_with_replicates(self):
        text = ('Solution Label,Rack:Tube,Element,Replicate,Soln Conc,Unit\n'
                'Blank,1:1,Ca 317.933 nm,1,0.010,mg/L\nBlank,1:1,Ca 317.933 nm,2,0.012,mg/L\nBlank,1:1,Ca 317.933 nm,3,0.011,mg/L\n'
                'River,1:2,Ca 317.933 nm,1,12.0,mg/L\nRiver,1:2,Ca 317.933 nm,2,12.2,mg/L\nRiver,1:2,Ca 317.933 nm,3,12.1,mg/L\n'
                'River,1:2,Zn 213.857 nm,1,25,µg/L\nRiver,1:2,Zn 213.857 nm,2,27,µg/L\nRiver,1:2,Zn 213.857 nm,3,26,µg/L\n')
        with tempfile.TemporaryDirectory() as tmp:
            imported, standards = P.parse_vendor_table(self.write(tmp, text))
        r = {(x.sequence, x.channel): x for x in imported.readings}
        river_ca = r[(2, 'Ca 317.933 unknown')]
        self.assertEqual(river_ca.replicates, [12.0, 12.2, 12.1])
        self.assertAlmostEqual(river_ca.instrument_mean, 12.1)
        self.assertEqual([round(v, 6) for v in r[(2, 'Zn 213.857 unknown')].replicates], [0.025, 0.027, 0.026])
        self.assertEqual(standards, {})
        self.assertFalse(any('Dixon' in x for x in imported.warnings))

    def test_unknown_layout_and_a_described_profile(self):
        text = ('Probe;Linie;Wert;Einheit\nNullwert;Ca 317.933;0,01;mg/L\nProbe A;Ca 317.933;5,2;mg/L\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, text)
            with self.assertRaises(P.VendorLayoutUnknown) as caught:
                P.parse_vendor_table(path)
            self.assertEqual(caught.exception.rows[0], ['Probe', 'Linie', 'Wert', 'Einheit'])
            profile = {'name': 'Test layout', 'layout': 'long', 'header_row': 0, 'first_data_row': 1,
                       'columns': {'label': 0, 'line': 1, 'mean': 2, 'unit': 3},
                       'header_names': {'label': 'Probe', 'line': 'Linie', 'mean': 'Wert', 'unit': 'Einheit'}}
            imported, _ = P.parse_vendor_table(path, profile)
            self.assertAlmostEqual(imported.readings[1].instrument_mean, 5.2)
            os.environ['XDG_CONFIG_HOME'] = tmp
            os.environ.pop('APPDATA', None)
            saved = P.save_vendor_profile(profile)
            self.assertTrue(saved.is_file())
            self.assertEqual(json.loads(saved.read_text())['profiles'][0]['name'], 'Test layout')
            readings, notes = P.load_files([str(path)])          # the saved layout is found again
            self.assertEqual(len(readings), 2)
            other = self.write(tmp, 'Sample;Line;Value\nA;Ca 317.933;1\n', name='other.csv')
            self.assertFalse(P.vendor_profile_fits(profile, P.read_vendor_table(other)))

    def test_missing_unit_is_refused(self):
        text = 'Sample,Element,Concentration\nA,Ca 317.933,1.0\n'
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'unit of the concentrations is not given'):
                P.parse_vendor_table(self.write(tmp, text))

    def test_plasmatti_csv_is_still_read_as_before(self):
        text = 'sequence,position,sample_id,channel,rep1,rep2,rep3\n1,1,Blank,Ca 317.933 axial,0.01,0.02,0.01\n'
        with tempfile.TemporaryDirectory() as tmp:
            readings, notes = P.load_files([str(self.write(tmp, text))])
        self.assertIn('[Plasmatti normalized CSV]', notes[0])


class UnitGivenByTheUser(unittest.TestCase):
    """An export without any unit, as some Teledyne Leeman Prodigy exports (invented values)."""
    LONG = ('Sample ID,Line,Conc.,Intensity,Units\nA - 1,Ca 317.933,2.0,10, \nA - 2,Ca 317.933,4.0,20, \n'
            'A - 3,Ca 317.933,3.0,15, \n')

    def write(self, folder, text, name='export.csv'):
        path = Path(folder) / name
        path.write_text(text, encoding='utf-8')
        return path

    def test_the_unit_is_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(P.VendorUnitMissing) as caught:
                P.load_files([str(self.write(tmp, self.LONG))])
        self.assertIn('export.csv', str(caught.exception))
        self.assertEqual(caught.exception.examples[0], ('A - 1', 'Ca 317.933 unknown', '2.0'))

    def test_the_unit_given_is_used_and_noted(self):
        for unit, factor in (('mg/L', 1.0), ('µg/L', 1e-3), ('ng/L', 1e-6), ('µmol/L', 40.078e-3), ('mmol/L', 40.078)):
            with tempfile.TemporaryDirectory() as tmp:
                readings, notes = P.load_files([str(self.write(tmp, self.LONG))], unit=unit)
            self.assertEqual(len(readings), 1, unit)
            for got, value in zip(readings[0].replicates, (2.0, 4.0, 3.0)):
                self.assertAlmostEqual(got, value * factor, places=12, msg=unit)
            self.assertTrue(any(f'gave the unit {unit}' in n for n in notes), notes)

    def test_a_run_that_was_not_calibrated_is_refused(self):
        text = self.LONG.replace('2.0', '0.0000').replace('4.0', '0.0000').replace('3.0', '0.0000')
        with tempfile.TemporaryDirectory() as tmp:
            for unit in (None, 'mg/L'):
                with self.assertRaisesRegex(ValueError, 'every concentration in this export is zero') as caught:
                    P.load_files([str(self.write(tmp, text))], unit=unit)
                self.assertNotIsInstance(caught.exception, P.VendorUnitMissing)

    def test_a_unit_of_the_solid(self):
        with tempfile.TemporaryDirectory() as tmp:
            details = {}
            readings, _ = P.load_files([str(self.write(tmp, self.LONG))], unit='wt%', details=details)
        self.assertTrue(details['solid_calibrated'])
        self.assertAlmostEqual(readings[0].instrument_mean, 30000.0)

    def test_no_unit_column_and_a_wide_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, 'Sample,Element,Concentration\nA,Ca 317.933,1.0\n')
            with self.assertRaises(P.VendorUnitMissing):
                P.parse_vendor_table(path)
            self.assertAlmostEqual(P.parse_vendor_table(path, unit='µg/L')[0].readings[0].instrument_mean, 1e-3)
            wide = qtegra_like(tmp)
            wide.write_text(wide.read_text(encoding='utf-8').replace('Y (ppb)', ''), encoding='utf-8')
            with self.assertRaises(P.VendorUnitMissing) as caught:
                P.parse_vendor_table(wide)
            self.assertEqual(caught.exception.examples[0][0], 'BLANK')
            got, standards = P.parse_vendor_table(wide, unit='µg/L')
            self.assertAlmostEqual({(r.sequence, r.channel): r for r in got.readings}[(2, 'Ca 317.933 radial')].instrument_mean, 1.001)
            self.assertEqual(standards[2]['Ca'], 1.0)

    def test_the_units_of_the_export_come_first(self):
        text = self.LONG.replace('10, ', '10,ppb').replace('20, ', '20,ppb').replace('15, ', '15,ppb')
        with tempfile.TemporaryDirectory() as tmp:
            readings, notes = P.load_files([str(self.write(tmp, text))], unit='mg/L')
        self.assertAlmostEqual(readings[0].instrument_mean, 3e-3)
        self.assertTrue(any('is not used' in n for n in notes))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'not a unit Plasmatti can convert'):
                P.parse_vendor_table(self.write(tmp, self.LONG), unit='cps')

    def test_command_line(self):
        rows = ''.join(f'{name} - {i},Ca 317.933,{v},10, \n' for name, v in
                       (('Blank', 0.1), ('Std 1000 ppb', 1000), ('River', 500), ('Blank', 0.1), ('Std 1000 ppb', 1000))
                       for i in (1, 2, 3))
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, 'Sample ID,Line,Conc.,Intensity,Units\n' + rows)
            command = COMMAND + ['analyze', '--replicates', str(path), '--output', str(Path(tmp) / 'out')]
            without = subprocess.run(command, capture_output=True, text=True, env=COMMAND_ENV)
            self.assertNotEqual(without.returncode, 0)
            self.assertIn('--unit', without.stderr)
            given = subprocess.run(command + ['--unit', 'µg/L'], capture_output=True, text=True, env=COMMAND_ENV)
            self.assertNotIn('unit of the concentrations is not given', given.stderr)

    def test_the_decimal_mark_on_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'run.csv'
            path.write_text('Sample ID;Line;Conc.;Units\nBlank;Ca 317.933;0;mg/L\nLake;Ca 317.933;1,234;mg/L\n', encoding='utf-8')
            command = COMMAND + ['analyze', '--replicates', str(path), '--output', str(Path(tmp) / 'out')]
            without = subprocess.run(command, capture_output=True, text=True, env=COMMAND_ENV)
            self.assertIn('--decimal', without.stderr)
            given = subprocess.run(command + ['--decimal', 'comma'], capture_output=True, text=True, env=COMMAND_ENV)
            self.assertNotIn('can mean', given.stderr)

    @unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
    def test_the_unit_is_asked_again_for_a_new_content(self):
        from unittest import mock
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from plasmatti.gui import widgets, wizard
        window = wizard.PlasmattiWizard()
        self.addCleanup(window.close)
        page = window.page(window.pageIds()[0])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'run.csv'
            text = ('Sample ID,Line,Conc.,Units\nBlank,Ca 317.933,0.0,\nLake,Ca 317.933,{},\nBlank,Ca 317.933,0.0,\n')
            answers = []
            for number, value, unit in ((1, '2.5', 'mg/L'), (2, '2500.5', 'µg/L'), (2, '2500.5', None)):
                if unit:
                    path.write_text(text.format(value), encoding='utf-8')
                page.set_sources([str(path)], '')
                with mock.patch.object(widgets, 'ask_export_unit', side_effect=lambda *a: answers.append(unit) or unit):
                    page.validatePage()
                self.assertEqual(len(answers), number)
                self.assertAlmostEqual({r.sample_id: r.raw_mean for r in window.project.readings}['Lake'], 2.5, places=2)
            path.write_text(text.format('"1,234"').replace('0.0', '0').replace(',\n', ',mg/L\n'), encoding='utf-8')
            page.set_sources([str(path)], '')
            with mock.patch.object(widgets, 'ask_export_decimal', return_value='comma') as asked:
                page.validatePage()
            asked.assert_called_once()
            self.assertAlmostEqual({r.sample_id: r.raw_mean for r in window.project.readings}['Lake'], 1.234)

    @unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
    def test_the_window_asks_and_never_chooses_itself(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPushButton
        app = QApplication.instance() or QApplication([])
        from plasmatti.gui import widgets
        seen = {}

        def answer(choose):
            dialog = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
            use = next(b for b in dialog.findChildren(QPushButton) if b.text() == 'Use this unit')
            seen['enabled before'] = use.isEnabled()
            if not choose:
                dialog.reject()
                return
            box = dialog.findChild(QComboBox)
            box.setCurrentIndex(box.findData('µg/L'))
            seen['enabled after'] = use.isEnabled()
            use.click()
        QTimer.singleShot(50, lambda: answer(True))
        self.assertEqual(widgets.ask_export_unit(None, 'export.csv', [('A', 'Ca 317.933 unknown', '2.0')]), 'µg/L')
        self.assertEqual((seen['enabled before'], seen['enabled after']), (False, True))
        QTimer.singleShot(50, lambda: answer(False))
        self.assertIsNone(widgets.ask_export_unit(None, 'export.csv', []))


class LineWithoutStandards(unittest.TestCase):
    """A run that is corrected with a drift solution only (invented values)."""
    def test_a_line_that_cannot_give_results_is_not_chosen(self):
        order = [('Blank', 0.0), ('DRIFT', 10.0), ('River', 5.0), ('Lake', 4.0), ('DRIFT', 10.0), ('Blank', 0.0)]
        rows = ['Sample ID,Line,View,Conc.,Units,Run']
        for n, (name, c) in enumerate(order, 1):
            reps = {'Ba 230.424': 'OR' if c else '0', 'Ba 455.403': '0' if name == 'DRIFT' else c, 'Ba 493.409': c + 0.001}
            rows += [f'{name},{line},Axial,{v},ppm,{n}' for line, v in reps.items()]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'drift.csv'
            path.write_text('\n'.join(rows) + '\n', encoding='utf-8')
            details = {}
            readings, notes = P.load_files([str(path)], details=details)
        project = P.make_project(readings, ['drift.csv'], warnings=notes, source_comparison=details)
        P.inspect_run(project)
        chosen, _, warnings = P.choose_channels(project)
        self.assertEqual(chosen['Ba'], 'Ba 493.409 axial')      # by name alone it would be 230.424, which is over the range
        self.assertTrue(any('clear drift reading' in w for w in warnings))


class AgilentLayout(unittest.TestCase):
    """Columns as in an Agilent ICP Expert detailed export (invented values)."""
    HEADER = ('Label,Type,Date Time,Element,Element Label,Flags,Unadjusted Data,Concentration,Unit,Intensity,'
              'Concentration SD,Concentration %RSD,Weight,Volume,Dilution,Internal Standard,Replicates,'
              'Concentration Replicate 1,Concentration Replicate 2,Concentration Replicate 3\n')

    def write(self, folder, body):
        path = Path(folder) / 'agilent.csv'
        path.write_text(self.HEADER + body, encoding='utf-8')
        return path

    def test_recognized(self):
        body = ('Blank,BLK,1/1/2026 10:00,Ca 317.933,Ca axial,,0.01,0.01,ppm,100,0.001,10,-,-,-,-,3,0.01,0.011,0.009\n'
                'Blank,BLK,1/1/2026 10:00,Y 371.029,Y,,1,1,Ratio,500,0,0,-,-,-,-,3,1,1,1\n'
                'Std 1,STD,1/1/2026 10:02,Ca 317.933,Ca axial,,1,1,ppm,9000,-,-,-,-,-,-,3,1,1,1\n'
                'River,Sample,1/1/2026 10:04,Ca 317.933,Ca axial,,12.1,12.1,ppm,99000,0.1,0.8,1,1,1,-,3,12.0,12.2,12.1\n'
                'Blank,BLK,1/1/2026 10:06,Ca 317.933,Ca axial,,0.02,0.02,ppm,110,0.001,5,-,-,-,-,3,0.02,0.021,0.019\n'
                'Std 1,Sample,1/1/2026 10:08,Ca 317.933,Ca axial,,1.02,1.02,ppm,9100,0.01,1,1,1,1,-,3,1.01,1.03,1.02\n')
        with tempfile.TemporaryDirectory() as tmp:
            imported, standards = P.parse_vendor_table(self.write(tmp, body))
        self.assertEqual(imported.source_format, 'Agilent ICP Expert export')
        r = {(x.sequence, x.channel): x for x in imported.readings}
        self.assertEqual(sorted({x.channel for x in imported.readings}), ['Ca 317.933 axial'])      # Ratio left out
        self.assertEqual(r[(3, 'Ca 317.933 axial')].replicates, [12.0, 12.2, 12.1])
        self.assertEqual(r[(3, 'Ca 317.933 axial')].calibration_mean, 12.1)
        self.assertEqual(len({x.sequence for x in imported.readings}), 4)          # the second blank is a new solution
        # the instrument's calibration solution (type STD) is not imported; measured again as a sample, it is a standard
        self.assertEqual(sorted({x.sequence for x in imported.readings}), [1, 3, 4, 5])
        self.assertNotIn(2, standards)
        self.assertEqual(standards[5], {'Ca': 1.0})
        self.assertAlmostEqual(r[(5, 'Ca 317.933 axial')].instrument_mean, 1.02)
        self.assertTrue(any('calibration solutions of the instrument are not imported' in w for w in imported.warnings))

    def test_amount_of_substance_is_converted(self):
        body = ('River,Sample,1/1/2026 10:00,Ca 317.933,Ca,,0.5,0.5,mM,100,-,-,-,-,-,-,3,0.5,0.5,0.5\n'
                'River,Sample,1/1/2026 10:00,Fe 238.204,Fe,,10,10,uM,100,-,-,-,-,-,-,3,10,10,10\n')
        with tempfile.TemporaryDirectory() as tmp:
            imported, _ = P.parse_vendor_table(self.write(tmp, body))
        r = {x.channel: x for x in imported.readings}
        self.assertAlmostEqual(r['Ca 317.933 unknown'].instrument_mean, 0.5 * 40.078)          # mg/L
        self.assertAlmostEqual(r['Fe 238.204 unknown'].replicates[0], 10 * 55.845 / 1000)
        self.assertTrue(any('Ca 40.078 g/mol' in w and 'Fe 55.845 g/mol' in w for w in imported.warnings))

    def test_atomic_weights(self):
        self.assertEqual(P.ATOMIC_WEIGHTS['Ca'], 40.078)
        self.assertEqual(P.vendor_molar_unit('Um'), 'um')
        self.assertIsNone(P.vendor_molar_unit('Element'))
        self.assertIsNone(P.vendor_unit_factor('mM'))          # an amount of substance needs the element

    def test_a_line_twice_in_one_solution(self):
        body = ('River,Sample,1/1/2026 10:00,Ba 455.403,Ba,,1,1,ppm,100,-,-,-,-,-,Sc (424.682 nm),3,1,1,1\n'
                'River,Sample,1/1/2026 10:00,Ba 455.403,Ba,,2,2,ppm,100,-,-,-,-,-,Sc (361.383 nm),3,2,2,2\n')
        with tempfile.TemporaryDirectory() as tmp:
            imported, _ = P.parse_vendor_table(self.write(tmp, body))
        self.assertEqual({x.channel: x.instrument_mean for x in imported.readings},
                         {'Ba 455.403 unknown': 1.0, 'Ba 455.403 unknown (line 2)': 2.0})
        self.assertTrue(any('measured more than once' in w and 'Sc 424.682 and Sc 361.383' in w for w in imported.warnings))

    def test_one_solution_without_the_second_line_is_refused(self):
        body = ('A,Sample,1/1/2026 10:00,Ba 455.403,Ba,,1,1,ppm,100,-,-,-,-,-,-,3,1,1,1\n'
                'A,Sample,1/1/2026 10:00,Ba 455.403,Ba,,2,2,ppm,100,-,-,-,-,-,-,3,2,2,2\n'
                'B,Sample,1/1/2026 10:02,Ba 455.403,Ba,,2,2,ppm,100,-,-,-,-,-,-,3,2,2,2\n')
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'cannot tell these lines apart'):
                P.parse_vendor_table(self.write(tmp, body))

    def test_the_dilution_written_in_the_export(self):
        # a blank near zero: its rounded numbers fit many factors, and the export says 10
        body = ('Blank,Sample,1/1/2026 10:00,Ca 317.933,Ca,,0.02,0.16,ppm,100,-,-,1,1,10,-,3,0.02,0.20,0.26\n'
                'Zero,Sample,1/1/2026 10:02,Ca 317.933,Ca,,0.00,0.00,ppm,100,-,-,1,1,10,-,3,0.01,0.00,-0.01\n')
        with tempfile.TemporaryDirectory() as tmp:
            imported, _ = P.parse_vendor_table(self.write(tmp, body))
        first, second = imported.readings
        for got, want in zip(first.replicates + second.replicates, (0.002, 0.02, 0.026, 0.001, 0.0, -0.001)):
            self.assertAlmostEqual(got, want)
        self.assertEqual(first.instrument_mean, 0.02)

    def test_no_time_and_a_line_measured_twice(self):
        # eight columns, as in a short export: the block of lines repeats, also for a solution measured twice in a row
        head = 'Label,Type,Element,Element Label,Concentration,Unit,Intensity,Replicates\n'
        names = ['Blank', 'River', 'River', 'Lake']
        body = ''.join(f'{n},Sample,{line},X,{i + k / 10},ppm,1,3\n' for i, n in enumerate(names, 1)
                       for k, line in enumerate(('Ba 455.403', 'Ba 455.403', 'Ca 317.933')))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'short.csv'
            path.write_text(head + body, encoding='utf-8')
            imported, _ = P.parse_vendor_table(path)
        got = {(r.sequence, r.channel): (r.sample_id, r.instrument_mean) for r in imported.readings}
        self.assertEqual(len({r.sequence for r in imported.readings}), 4)
        self.assertEqual(got[(3, 'Ba 455.403 unknown (line 2)')], ('River', 3.1))
        self.assertEqual(got[(4, 'Ca 317.933 unknown')], ('Lake', 4.2))

    def test_concentrations_in_the_solid(self):
        body = ('Rock,Sample,1/1/2026 10:00,Al 308.215,Al,,13.1,13.1,%,100,-,-,1,1,1,-,3,13,13.2,13.1\n'
                'Rock,Sample,1/1/2026 10:00,Ba 230.424,Ba,,124,124,ppm,100,-,-,1,1,1,-,3,124,125,123\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = str(self.write(tmp, body))
            imported, _ = P.parse_vendor_table(path)
            details = {}
            readings, notes = P.load_files([path], details=details)
            project = P.make_project(readings, [path], warnings=notes, source_comparison=details)
        r = {x.channel: x for x in imported.readings}
        self.assertAlmostEqual(r['Al 308.215 unknown'].instrument_mean, 131000.0)           # 13.1 % = 131,000 mg/kg
        self.assertAlmostEqual(r['Ba 230.424 unknown'].instrument_mean, 124.0)              # ppm in the rock = mg/kg
        self.assertTrue(imported.solid_calibrated)
        self.assertEqual(project.settings.sample_type, P.SOLID_CALIBRATED)
        self.assertEqual(P.unit_choices(P.SOLID_CALIBRATED), P.SOLID_UNITS)


class ReplicatesInTheName(unittest.TestCase):
    def test_rows_per_replicate_are_joined(self):
        text = ('Sample ID,Line,Conc.,View,Units\n'
                'DRIFT-1 - 1,Ca 317.933,1.01,Axial,ppm\nDRIFT-1 - 1,Fe 238.204,2.0,Axial,ppm\n'
                'DRIFT-1 - 2,Ca 317.933,1.03,Axial,ppm\nDRIFT-1 - 2,Fe 238.204,2.1,Axial,ppm\n'
                'DRIFT-1 - 3,Ca 317.933,1.02,Axial,ppm\nDRIFT-1 - 3,Fe 238.204,2.2,Axial,ppm\n'
                'Site 4 - 2,Ca 317.933,5.0,Axial,ppm\nSite 4 - 2,Fe 238.204,6.0,Axial,ppm\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'prodigy.csv'
            path.write_text(text, encoding='utf-8')
            imported, _ = P.parse_vendor_table(path)
            profile = P.detect_vendor_profile(P.read_vendor_table(path))
            profile['join_name_replicates'] = False
            separate, _ = P.parse_vendor_table(path, profile)
        r = {(x.sample_id, x.channel): x for x in imported.readings}
        self.assertEqual(r[('DRIFT-1', 'Ca 317.933 axial')].replicates, [1.01, 1.03, 1.02])
        self.assertAlmostEqual(r[('DRIFT-1', 'Ca 317.933 axial')].instrument_mean, 1.02)
        self.assertIn(('Site 4 - 2', 'Ca 317.933 axial'), r)        # not numbered from 1: left as it is
        self.assertEqual(len({x.sequence for x in separate.readings}), 4)


if __name__ == '__main__':
    unittest.main()
