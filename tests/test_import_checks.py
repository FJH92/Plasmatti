"""Files that can be misread: units, decimal marks, Excel cells, names, replicates and marks. Invented data only."""
import tempfile
import unittest
from pathlib import Path

import openpyxl
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import vendor_exports as V  # noqa: E402

HEAD = 'Sample;Line;Conc. (mg/L)'
AGILENT = ('Label,Type,Date Time,Element,Element Label,Flags,Unadjusted Data,Concentration,Unit,Intensity,Concentration SD,'
           'Concentration %RSD,Weight,Volume,Dilution,Internal Standard,Replicates,Concentration Replicate 1,'
           'Concentration Replicate 2,Concentration Replicate 3,Concentration Replicate 4')


def read(text, profile=None, **more):
    """(readings by (sample, element), import notes, standards)"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'run.csv'
        path.write_text(text, encoding='utf-8')
        got, standards = P.parse_vendor_table(str(path), profile, **more)
    return {(r.sample_id, r.element): r for r in got.readings}, ' '.join(got.warnings), standards, got.readings


def excel(rows, formats=(), formulas=()):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'run.xlsx'
        wb = openpyxl.Workbook()
        for row in rows:
            wb.active.append(row)
        for cell, code in formats:
            wb.active[cell].number_format = code
        for cell in formulas:
            wb.active[cell] = '=1+1'                     # openpyxl saves no result for a formula
        wb.save(path)
        got, _ = P.parse_vendor_table(str(path))
    return {(r.sample_id, r.element): r for r in got.readings}, ' '.join(got.warnings)


class Units(unittest.TestCase):
    def test_nanometers_are_not_nanomoles(self):
        for text in ('Wavelength (nm)', 'nm', 'mm', '317.933 nm'):
            self.assertIsNone(V.vendor_molar_unit(text), text)
        for text, unit in (('nM', 'nm'), ('Conc (µM)', 'µm'), ('uM', 'um'), ('Um', 'um'), ('mM', 'mm'), ('M', 'm'), ('mmol/L', 'mmol/l')):
            self.assertEqual(V.vendor_molar_unit(text), unit, text)

    def test_the_unit_of_another_column_is_not_used(self):
        for head in ('Sample;Element;Wavelength (nm);Concentration', 'Sample;Element;Wavelength;Concentration;SD (ppb)'):
            with self.assertRaises(P.VendorUnitMissing):
                read(head + '\nLake;Ca;317.933;2;3\n' if 'SD' in head else head + '\nLake;Ca;317.933;2\n')

    def test_a_unit_after_a_word(self):
        for text, factor in (('Gehalt mg/L', 1), ('Conc ppb', 1e-3), ('Conc. (µg / L)', 1e-3), ('Wavelength', None)):
            self.assertEqual(V.vendor_unit_factor(text), factor, text)

    def test_two_units_that_do_not_agree(self):
        with self.assertRaisesRegex(ValueError, 'do not agree'):
            read('Sample;Line;Conc. (mg/L);Units\nLake;Ca 317.933;2000;ppb\n')
        self.assertEqual(read('Sample;Line;Conc. (mg/L);Units\nLake;Ca 317.933;2;ppm\n')[0]['Lake', 'Ca'].raw_mean, 2)

    def test_copper_from_an_amount_of_substance(self):
        found = read('Sample;Line;Conc.;Units\nLake;Cu 324.752;2;mM\nLake;Zn 213.857;1;mM\n')[0]
        self.assertAlmostEqual(found['Lake', 'Cu'].raw_mean, 127.092)
        self.assertAlmostEqual(found['Lake', 'Zn'].raw_mean, 65.38)

    def test_atomic_weights(self):
        # a second copy of the values of CIAAW: a typing error in one of them would be seen
        known = dict(Li=6.94, Be=9.0122, B=10.81, Na=22.990, Mg=24.305, Al=26.982, Si=28.085, P=30.974, S=32.06, K=39.098, Ca=40.078,
                     Ti=47.867, V=50.942, Cr=51.996, Mn=54.938, Fe=55.845, Co=58.933, Ni=58.693, Cu=63.546, Zn=65.38, As=74.922,
                     Se=78.971, Sr=87.62, Zr=91.222, Mo=95.95, Ag=107.87, Cd=112.41, Sn=118.71, Sb=121.76, Ba=137.33, Tl=204.38,
                     Pb=207.2, Bi=208.98, U=238.03)
        for element, weight in known.items():
            self.assertEqual(V.ATOMIC_WEIGHTS[element], weight, element)


class DecimalMarks(unittest.TestCase):
    def test_a_wavelength_says_nothing_about_the_concentrations(self):
        found = read('Sample;Element;Wavelength;Conc. (mg/L)\n1.1;Ca;317.933;0,012\nLake;Ca;317.933;1,234\n')[0]
        self.assertAlmostEqual(found['1.1', 'Ca'].raw_mean, 0.012)
        self.assertAlmostEqual(found['Lake', 'Ca'].raw_mean, 1.234)

    def test_other_ways_of_writing(self):
        for text, value in (('1,234E-3', 0.001234), ('1.234,5', 1234.5), ('1,234.5', 1234.5), ('0,5', 0.5), ('12.5', 12.5)):
            self.assertAlmostEqual(read(f'{HEAD}\nLake;Ca 317.933;{text}\n')[0]['Lake', 'Ca'].raw_mean, value, msg=text)

    def test_a_number_that_can_mean_two_things_is_asked(self):
        text = f'{HEAD}\nLake;Ca 317.933;1,234\n'
        with self.assertRaises(P.VendorDecimalUnclear) as caught:
            read(text)
        self.assertEqual(caught.exception.example, '1,234')
        self.assertAlmostEqual(read(text, decimal='comma')[0]['Lake', 'Ca'].raw_mean, 1.234)
        self.assertAlmostEqual(read(text, decimal='dot')[0]['Lake', 'Ca'].raw_mean, 1234)

    def test_two_ways_in_one_file(self):
        with self.assertRaisesRegex(ValueError, 'two ways'):
            read(f'{HEAD}\nLake;Ca 317.933;0,012\nPond;Ca 317.933;1.5\n')

    def test_a_space_inside_a_number(self):
        self.assertIn('1 2.3', read(f'{HEAD}\nLake;Ca 317.933;1 2.3\nPond;Ca 317.933;1.5\n')[0]['Lake', 'Ca'].instrument_error)
        self.assertEqual(P.number('1 234.5', decimal='dot'), 1234.5)


class ExcelCells(unittest.TestCase):
    def test_a_percentage_is_read_as_excel_shows_it(self):
        found, _ = excel([['Sample', 'Line', 'Conc.', 'Units'], ['Ore', 'Ca 317.933', 0.02, '%'], ['Rock', 'Ca 317.933', 3, '%']],
                         [('C2', '0.00%')])
        self.assertAlmostEqual(found['Ore', 'Ca'].raw_mean, 20000)            # 2 % is 20,000 mg/kg
        self.assertAlmostEqual(found['Rock', 'Ca'].raw_mean, 30000)
        with self.assertRaisesRegex(ValueError, 'the Excel cell shows 2 %'):
            excel([['Sample', 'Line', 'Conc.', 'Units'], ['Lake', 'Ca 317.933', 0.02, 'mg/L']], [('C2', '0%')])

    def test_a_formula_without_a_result(self):
        found, notes = excel([['Sample', 'Line', 'Conc.', 'Units'], ['Lake', 'Ca 317.933', 1, 'mg/L'], ['Pond', 'Ca 317.933', 2, 'mg/L']],
                             formulas=['C2'])
        self.assertIn('formula without a saved result', found['Lake', 'Ca'].instrument_error)
        self.assertEqual(found['Pond', 'Ca'].raw_mean, 2)
        self.assertTrue(V.excel_number(9.0, False, True).formula)


class NamesAndReplicates(unittest.TestCase):
    def test_one_run_number_with_two_names(self):
        found, notes, _, _ = read('Run;Sample;Line;Conc. (mg/L)\n5;Lake;Ca 317.933;5\n5;River;Zn 213.857;4\n')
        self.assertEqual(set(found), {('Lake', 'Ca'), ('River', 'Zn')})
        self.assertNotEqual(found['Lake', 'Ca'].sequence, found['River', 'Zn'].sequence)
        self.assertIn('more than one name', notes)

    def test_replicate_numbers_that_start_again(self):
        rows = ''.join(f'A;Ca 317.933;{v};{n}\n' for v in (1, 9) for n in (1, 2, 3))
        readings = read(f'{HEAD};Replicate\n{rows}')[3]
        self.assertEqual([r.replicates for r in readings], [[1, 1, 1], [9, 9, 9]])
        with self.assertRaisesRegex(ValueError, 'given twice'):
            read('Run;Sample;Line;Conc. (mg/L);Replicate\n' + ''.join(f'7;{r}\n' for r in rows.splitlines()))

    def test_numbered_names_are_joined_only_when_they_are_replicates(self):
        def names(text):
            return [r.sample_id for r in read(text)[3]]
        rows = ''.join(f'Lake - {n};Ca 317.933;{v}\n' for n, v in ((1, 1), (2, 4), (3, 10)))
        self.assertEqual(names(f'{HEAD}\n{rows}'), ['Lake'])                                    # every name is numbered
        self.assertEqual(names(f'{HEAD}\nBlank;Ca 317.933;0\n{rows}'), ['Blank', 'Lake - 1', 'Lake - 2', 'Lake - 3'])
        vials = ''.join(f'Lake - {n};Ca 317.933;{n};{n + 10}\n' for n in (1, 2, 3))
        self.assertEqual(names(f'{HEAD};Tube\n{vials}'), ['Lake - 1', 'Lake - 2', 'Lake - 3'])      # three vials

    def test_the_first_choice_in_the_window(self):
        rows = [['Probe', 'Linie'], ['Lake - 1', 'Ca 317.933'], ['Lake - 2', 'Ca 317.933']]
        self.assertTrue(V.names_are_numbered(rows))
        self.assertFalse(V.names_are_numbered(rows + [['Blank', 'Ca 317.933']]))

    def test_what_has_no_value_is_named(self):
        rows = ''.join(f'A;Ca 317.933;{v};{n}\n' for n, v in enumerate(('1', 'N/A', '1', '1'), 1))
        found, notes, _, _ = read(f'{HEAD};Replicate\n{rows}')
        self.assertIn('replicate 2', notes)
        self.assertIn('replicate 2', ' '.join(found['A', 'Ca'].import_notes))
        self.assertIn('"B" (row 3)', read(f'{HEAD}\nA;Ca 317.933;1\nB;Ca 317.933;N/A\n')[1])

    def test_two_columns_with_one_header(self):
        with self.assertRaisesRegex(ValueError, 'Two columns'):
            read('Sample;Line;Conc.;Conc.;Units\nLake;Ca 317.933;1;5;mg/L\n')
        self.assertEqual(read('Sample;Line;Conc.;Conc.;Units\nLake;Ca 317.933;5;5;mg/L\n')[0]['Lake', 'Ca'].raw_mean, 5)

    def test_more_values_than_columns(self):
        with self.assertRaisesRegex(ValueError, 'more values'):
            read('Sample,Line,Conc.,Units\nLake,Ca 317.933,1,234,mg/L\n')

    def test_two_concentrations_of_one_standard(self):
        head = 'Sample;Line;Conc. (mg/L);Std conc\n'
        with self.assertRaisesRegex(ValueError, 'two concentrations of Ca'):
            read(head + 'Mix;Ca 317.933;1;1\nMix;Ca 315.887;1;2\n')
        self.assertEqual(read(head + 'Mix;Ca 317.933;1;1\nMix;Ca 315.887;1;1\n')[2], {1: {'Ca': 1.0}})


class Marks(unittest.TestCase):
    def row(self, flag='', unadjusted='10', line='Ca 317.933', dilution='1', conc='10', reps='10,10,10,'):
        return f'Lake,Sample,1/1/2026 10:01,{line},{line[:2]} axial,{flag},{unadjusted},{conc},ppm,1,0,0,1,1,{dilution},-,3,{reps}\n'

    def test_a_saturated_detector(self):
        found = read(AGILENT + '\n' + self.row('SATURATED'))[0]
        self.assertIn('SATURATED', found['Lake', 'Ca'].instrument_error)
        found, notes, _, _ = read(AGILENT + '\n' + self.row('u'))
        self.assertEqual(found['Lake', 'Ca'].raw_mean, 10)
        self.assertIn('"Flags" (u)', notes)

    def test_one_value_without_the_measured_solution(self):
        found = read(AGILENT + '\n' + self.row(unadjusted='1', dilution='10') +
                     self.row(unadjusted='', line='Zn 213.857', dilution='10', conc='20', reps='20,20,20,'))[0]
        self.assertAlmostEqual(found['Lake', 'Ca'].raw_mean, 1)
        self.assertIn('multiplied this measurement by 10', found['Lake', 'Zn'].instrument_error)

    def test_impossible_statistics(self):
        self.assertIn('negative standard deviation', read(f'{HEAD};SD\nLake;Ca 317.933;1;-0.1\n')[0]['Lake', 'Ca'].instrument_error)
        self.assertIn('mean of 8', P.statistics_problem([1, 1, 1], 8, .01))
        self.assertEqual(P.statistics_problem([1.01, 1.02, 0.98], 1.0033, .02), '')


class NamesOfSamples(unittest.TestCase):
    def test_dilutions(self):
        from plasmatti import preparation
        for name, factor, unclear in (('Lake 1:10', 10, False), ('Lake 1:2,5', 2.5, False), ('Lake 1:100 (A)', None, True),
                                      ('Lake 1:1,000', None, True), ('Lake 100x b', None, True), ('Lake 12', None, False),
                                      ('Max 3', None, False)):
            self.assertEqual((preparation.dilution_mark(name)[1], preparation.unclear_dilution(name)), (factor, unclear), name)

    def test_control_solutions_are_asked(self):
        for name in ('QC01', 'CCV1', 'ICB', 'QC 2'):
            self.assertEqual(P.classify_label(name)[0], 'Unresolved', name)
        for name in ('Quarry 1', 'Lake'):
            self.assertEqual(P.classify_label(name)[0], 'Sample', name)


class TooLarge(unittest.TestCase):
    def test_an_impossible_row(self):
        text = ('<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
                'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet><Table><Row ss:Index="{}"><Cell ss:Index="{}">'
                '<Data ss:Type="String">x</Data></Cell></Row></Table></Worksheet></Workbook>')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.xml'
            for row, column in ((2_000_000_000, 1), (1, 2_000_000_000)):
                path.write_text(text.format(row, column), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'outside the limits'):
                    V.read_spreadsheet_ml(path)
            path.write_text(text.format(2, 3), encoding='utf-8')
            self.assertEqual(V.read_spreadsheet_ml(path), [[], ['', '', 'x']])


class SavedLayout(unittest.TestCase):
    def test_a_moved_replicate_column(self):
        rows = [['Probe', 'Linie', 'Wert', 'T1', 'T2', 'T3', 'Signal'], ['Lake', 'Ca 317.933', '1', '1', '1', '1', '91']]
        profile = {'layout': 'long', 'header_row': 0, 'first_data_row': 1, 'columns': {'label': 0, 'line': 1, 'mean': 2},
                   'header_names': {'label': 'Probe', 'line': 'Linie', 'mean': 'Wert'}, 'replicate_cols': [3, 4, 5],
                   'replicate_names': ['T1', 'T2', 'T3'], 'default_unit': 'mg/L'}
        self.assertTrue(P.vendor_profile_fits(profile, rows))
        rows[0][5], rows[0][6] = rows[0][6], rows[0][5]
        self.assertFalse(P.vendor_profile_fits(profile, rows))


class OwnCsvFormat(unittest.TestCase):
    HEAD = 'sequence,position,sample_id,channel,rep1,rep2,rep3'

    def refuse(self, head, row, words):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'run.csv'
            path.write_text(f'{head}\n{row}\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, words):
                P.parse_normalized_csv(str(path))

    def test_a_damaged_row_is_refused(self):
        start = '1,1,Lake,Ca 317.933 axial'
        self.refuse(self.HEAD + ',rep3', start + ',1,1,1,7', 'more than one column "rep3"')
        self.refuse(self.HEAD, start + ',1,1,1,7', 'without a header')
        self.refuse(self.HEAD + ',rep4', start + ',1,,1,1', 'between two others is missing')
        self.refuse(self.HEAD + ',mean_mg_l,sd_mg_l', start + ',1,1,1,8,0.01', 'mean of 8')
        self.refuse(self.HEAD + ',mean_mg_l,sd_mg_l', start + ',1,1,1,1,-0.01', 'negative')
        self.refuse(self.HEAD, '1.5,1,Lake,Ca 317.933 axial,1,1,1', 'whole number')


if __name__ == '__main__':
    unittest.main()
