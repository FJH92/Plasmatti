"""Exports of other instruments' software (general version). Invented data only."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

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

    def test_recognised_headers_with_replicates(self):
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


class AgilentLayout(unittest.TestCase):
    """Columns as in an Agilent ICP Expert detailed export (invented values)."""
    HEADER = ('Label,Type,Date Time,Element,Element Label,Flags,Unadjusted Data,Concentration,Unit,Intensity,'
              'Concentration SD,Concentration %RSD,Weight,Volume,Dilution,Internal Standard,Replicates,'
              'Concentration Replicate 1,Concentration Replicate 2,Concentration Replicate 3\n')

    def write(self, folder, body):
        path = Path(folder) / 'agilent.csv'
        path.write_text(self.HEADER + body, encoding='utf-8')
        return path

    def test_recognised(self):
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
        self.assertEqual([x.instrument_mean for x in imported.readings], [1.0])
        self.assertTrue(any('appear more than once' in w for w in imported.warnings))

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
