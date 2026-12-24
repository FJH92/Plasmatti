"""Agilent ICP Expert worksheets (.esws), read directly. The worksheet here is invented and written by this test."""
import datetime
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plasmatti_target import ROOT, load
sys.path.insert(0, str(ROOT / 'tools'))
from binary_format_writer import contents, stored

P, COMMAND, COMMAND_ENV = load()


def replicate(c, dilution, included=True, code=100):
    return {'IsIncluded': included, 'Concentration': None if c is None else c * dilution,
            'ConcentrationPreWeightVolumeDilution': None if dilution == 1 else c, 'OverrangeFlag': {'value__': code}}


def worksheet(folder, unit='ppm', change=None, listed=None):
    """Lines: Ca 317.933 axial and radial, Fe 239.563 axial with two internal standards, Zn (not calibrated)."""
    line = lambda i, el, wl, cond, ref=None, kind=0: {
        'Id': i, 'ElementSymbol': el, 'Wavelength': {'value': wl}, 'ConditionSetID': cond, 'LineType': {'value__': kind},
        'InternalStandardElementWavelengthId': ref, 'Label': el}
    lines = [line(0, 'Ca', 317.9330139, 1), line(1, 'Ca', 317.9330139, 2), line(2, 'Fe', 239.5630035, 1, 4),
             line(3, 'Fe', 239.5630035, 1, 5), line(4, 'Sc', 361.3829956, 1, kind=1), line(5, 'Be', 313.0419922, 1, kind=1),
             line(6, 'Zn', 213.8569946, 1)]
    solutions = [('Acid Blank', 2, 1.0, 0.0), ('Std 10', 3, 1.0, 10.0), ('River', 1, 1.0, 4.0), ('Lake', 1, 10.0, 2.0),
                 ('Std 10', 1, 1.0, 10.2)]
    keys = [f'key-{i}' for i in range(len(solutions))]
    parts = {
        'Method/MeasurementConditionSets': [{'ID': 1, 'ViewingMode': {'value__': 0}}, {'ID': 2, 'ViewingMode': {'value__': 1}}],
        'Method/Standards': [{'ElementName': e, 'UnitName': unit} for e in ('Ca', 'Fe', 'Sc', 'Be', 'Zn')],
        'Method/NewElementWavelengths': lines,
        'Method/SampleSolutionDefinitions': [
            {'Key': k, 'Name': n, 'Weight': 1.0, 'Volume': 1.0, 'Dilution': d} for k, (n, _, d, _) in zip(keys, solutions)]}
    for i, (name, kind, dilution, c) in enumerate(solutions):
        measured = []
        for w in lines:
            values = [c * f + w['Id'] / 100 for f in (1.01, 1.0, 0.99)]
            reps = [replicate(v, dilution) for v in values]
            if name == 'River' and w['Id'] == 0:
                reps[0] = replicate(values[0], dilution, code=300)
            if name == 'River' and w['Id'] == 1:
                reps[2] = replicate(values[2], dilution, included=False)
            if w['Id'] == 6:
                reps = [replicate(None, 1) for _ in values]
            measured.append({'ElementWavelengthId': w['Id'], 'HasBeenMeasured': True, 'Replicates': reps,
                             'ConcentrationCalculator': {'average': None if w['Id'] == 6 else c * dilution}})
        parts[f'ResultsNew/WithoutRecalc/Solutions/Solution{i}'] = {
            'SolutionDefinitionKey': keys[i], 'SolutionKey': f'measurement-{i}', 'Solutiontype': {'value__': kind}, 'Measurements': measured,
            'MeasurementDate': datetime.datetime(2026, 1, 1, 10, i)}
    if change:
        change(parts)
    path = Path(folder) / 'Run 1.esws'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, value in parts.items():
            z.writestr(name, stored(value))
        z.writestr('[Content_Types].xml', contents(parts if listed is None else listed))
    return path


class Worksheet(unittest.TestCase):
    def read(self, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            details = {}
            readings, notes = P.load_files([str(worksheet(tmp, **kw))], details=details)
        return {(r.sequence, r.channel): r for r in readings}, ' '.join(notes), details

    def test_values_names_and_views(self):
        got, notes, details = self.read()
        self.assertIn('Agilent ICP Expert worksheet', notes)
        self.assertEqual({c for _, c in got}, {'Ca 317.933 axial', 'Ca 317.933 radial', 'Fe 239.563 axial',
                                               'Fe 239.563 axial (line 2)'})
        self.assertIn('Sc 361.383 and Be 313.042', notes)
        self.assertEqual({s for s, _ in got}, {1, 3, 4, 5})                     # the calibration standard is not a measurement
        self.assertEqual(details['export_standards']['5']['Ca'], 10.0)          # measured again as a sample, it is a standard
        self.assertEqual(got[(3, 'Fe 239.563 axial')].sample_id, 'River')
        for a, b in zip(got[(3, 'Fe 239.563 axial')].replicates, (4.06, 4.02, 3.98)):
            self.assertAlmostEqual(a, b)                                       # in the stored order, as in an export
        self.assertIn('not calibrated in ICP Expert', notes)
        self.assertIn('Zn 213.857 axial', notes)

    def test_dilution_of_the_instrument(self):
        got, notes, _ = self.read()
        lake = got[(4, 'Ca 317.933 axial')]
        self.assertAlmostEqual(lake.instrument_mean, 2.0)                      # the measured solution, not 20
        self.assertIn('Lake (measurement 4) \u00d7 10', notes)
        self.assertTrue(any('multiplied this measurement by 10' in n for n in lake.import_notes))

    def test_over_the_range_and_excluded(self):
        got, notes, _ = self.read()
        river = got[(3, 'Ca 317.933 axial')]
        self.assertIsNone(river.instrument_mean)
        self.assertIn('over the range', river.instrument_error)
        self.assertEqual(len(got[(3, 'Ca 317.933 radial')].replicates), 2)
        self.assertIn('excluded in ICP Expert', notes)

    def test_units(self):
        self.assertAlmostEqual(self.read(unit='ppb')[0][(4, 'Ca 317.933 axial')].instrument_mean, 2e-3)
        self.assertAlmostEqual(self.read(unit='mM')[0][(4, 'Ca 317.933 axial')].instrument_mean, 2 * 40.078)
        got, _, details = self.read(unit='%')
        self.assertTrue(details['solid_calibrated'])
        self.assertAlmostEqual(got[(4, 'Ca 317.933 axial')].instrument_mean, 2e4)

    def test_an_unknown_worksheet_is_refused_with_a_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = worksheet(tmp, change=lambda parts: parts.pop('Method/Standards'))
            with self.assertRaisesRegex(ValueError, 'Export the results from ICP Expert'):
                P.load_files([str(path)])

    def test_a_damaged_or_changed_worksheet_is_refused(self):
        first, name = {}, 'ResultsNew/WithoutRecalc/Solutions/Solution'
        with tempfile.TemporaryDirectory() as tmp:
            worksheet(tmp, change=first.update)

        def exchange(parts):
            parts[name + '2'], parts[name + '3'] = parts[name + '3'], parts[name + '2']

        def repeat(parts):
            parts[name + '3'] = parts[name + '2']

        def same_time(parts):
            parts[name + '3']['MeasurementDate'] = parts[name + '2']['MeasurementDate']

        def renumber(parts):
            parts[name + '7'] = parts.pop(name + '4')

        def fewer_lines(parts):
            parts[name + '3']['Measurements'].pop()
        trials = [(exchange, None, 'earlier time'), (repeat, None, 'in it twice'), (same_time, None, 'earlier time'),
                  (renumber, None, 'missing or numbered twice'), (fewer_lines, None, 'same emission lines'),
                  (lambda parts: parts.pop(name + '4'), first, 'part.s. are missing'),              # the last measurement
                  (lambda parts: parts.pop(name + '2'), first, 'part.s. are missing'),
                  (lambda parts: parts.update({name + '5': parts[name + '4']}), first, 'not in its own list')]
        for change, listed, reason in trials:
            with self.subTest(reason), tempfile.TemporaryDirectory() as tmp:
                path = worksheet(tmp, change=change, listed=listed)
                with self.assertRaisesRegex(ValueError, f'damaged or was changed.*{reason}'):
                    P.load_files([str(path)])

    def test_a_cut_file_is_refused_with_the_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = worksheet(tmp)
            whole = path.read_bytes()
            for size in (0, 10, len(whole) // 2, len(whole) - 32):
                path.write_bytes(whole[:size])
                with self.assertRaisesRegex(ValueError, 'damaged or was changed'):
                    P.load_files([str(path)])
            path.write_text('Label,Element,Concentration,Unit\nX,Ca 317.933,1,ppm\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'damaged or was changed'):
                P.load_files([str(path)])

    def test_excluding_a_replicate_by_its_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            details = {}
            readings, notes = P.load_files([str(worksheet(tmp))], details=details)
        line = {(r.sequence, r.channel): r for r in readings}[(3, 'Fe 239.563 axial')]
        self.assertEqual([round(x, 6) for x in line.replicates], [4.06, 4.02, 3.98])

    def test_the_second_line_has_the_limit_of_the_first(self):
        record = {'channels': {'Fe 239.563 axial': {'dl_mg_l': 0.01, 'preference_order': 1}}}
        measured = ['Fe 239.563 axial', 'Fe 239.563 axial (line 2)', 'Fe 239.563 unknown (line 2)']
        from plasmatti import core, methods
        table = {'Fe 239.563 axial': core.ChannelSetting(channel='Fe 239.563 axial', dl_mg_l=0.01)}
        saved, methods.library_channels = methods.library_channels, lambda _: table
        try:
            got = methods.master_channels(measured, record)
        finally:
            methods.library_channels = saved
        self.assertEqual({c: x.dl_mg_l for c, x in got.items()}, {measured[0]: 0.01, measured[1]: 0.01})

    def test_the_worksheet_replaces_its_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = worksheet(tmp)
            export = Path(tmp) / 'Run 1.csv'
            export.write_text('Label,Element,Concentration,Unit\nX,Ca 317.933,1,ppm\n', encoding='utf-8')
            _, notes = P.load_files([str(export), str(path)])
        self.assertIn('Run 1.esws', notes[0])


class BinaryFormat(unittest.TestCase):
    def test_round_trip(self):
        value = {'A': 1.5, 'B': [1, None, 'text \u00e5', {'C': True}], 'D': datetime.datetime(2026, 1, 2, 3, 4, 5)}
        from plasmatti import nrbf
        self.assertEqual(nrbf.read(stored(value)), value)

    def test_damaged_data(self):
        from plasmatti import nrbf
        whole = stored({'A': [1.0, 2.0], 'B': 'text'})
        self.assertEqual(nrbf.read(whole), {'A': [1.0, 2.0], 'B': 'text'})
        for end in range(len(whole)):
            with self.assertRaises(nrbf.NrbfError):
                nrbf.read(whole[:end])


if __name__ == '__main__':
    unittest.main()
