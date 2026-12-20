"""Qtegra exports with the concentration of each run, as an Excel 2003 XML workbook or as CSV (made-up values in
the layout of a genuine iCAP PRO export: quantity row, run row, line row, unit row)."""
import tempfile
import unittest
from pathlib import Path

from plasmatti_target import load

P, _COMMAND, _ENV = load()
from plasmatti import vendor_exports as V  # noqa: E402

LINES = ['Ca 317.933 (Aqueous-Axial-iFR)', 'Na 589.592 (Aqueous-Radial-iFR)']
HEAD = [['SampleList', 'SampleList', 'Kronos'] + ['ExtCal.Average'] * 2 + ['ExtCal.Concentration'] * 6
        + ['ExtCal.StandardConcentration'] * 2,
        ['SampleId', 'SampleLine', 'Label'] + ['0'] * 2 + ['0', '0', '1', '1', '2', '2'] + ['0'] * 2,
        ['', '', ''] + LINES * 5,
        ['', '', ''] + ['Y (ppm)'] * 10]
DATA = [[1, 'BLANK', 'BLANK', 0.001, 0.002, 0.001, 0.002, '', '', '', '', '', ''],
        [2, '10', '10', 10.05, 9.98, 10.0, 9.9, 10.1, 10.0, 10.05, 10.04, 10, 10],
        [3, 'River A', 'River A', 5.2, 3.1, 5.1, 3.0, 5.3, 3.2, 5.2, 3.1, '', ''],
        [4, 'BLANK', 'BLANK', 'N/A', 'N/A', '', '', '', '', '', '', '', '']]


def _xml(rows):
    out = ['<?xml version="1.0"?>',
           '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
           'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="Test"><Table>']
    for row in rows:
        out.append('<Row>')
        for i, v in enumerate(row, start=1):
            if v == '':
                continue                      # empty cells are left out; the next cell carries ss:Index
            kind = 'Number' if isinstance(v, (int, float)) else 'String'
            out.append(f'<Cell ss:Index="{i}"><Data ss:Type="{kind}">{v}</Data></Cell>')
        out.append('</Row>')
    out.append('</Table></Worksheet></Workbook>')
    return '\n'.join(out)


class QtegraRuns(unittest.TestCase):
    def check(self, imported):
        self.assertEqual(imported.source_format, 'Thermo Qtegra LabBook export')
        r = {(x.sample_id, x.channel): x for x in imported.readings}
        river = r[('River A', 'Ca 317.933 axial')]
        self.assertEqual(river.replicates, [5.1, 5.3, 5.2])
        self.assertAlmostEqual(river.instrument_mean, 5.2)
        self.assertEqual(r[('River A', 'Na 589.592 radial')].replicates, [3.0, 3.2, 3.1])
        self.assertEqual(r[('BLANK', 'Ca 317.933 axial')].replicates, [])       # one run only: the mean is used
        notes = ' '.join(imported.warnings)
        self.assertIn('does not give the concentration of every run', notes)
        self.assertIn('have no values in the export', notes)
        self.assertEqual(sum(1 for x in imported.readings if x.sample_id == 'BLANK'), 2)

    def test_xml_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'labbook.xml'
            path.write_text(_xml(HEAD + DATA), encoding='utf-8')
            self.assertTrue(V.is_spreadsheet_ml(path))
            imported, standards = V.parse_vendor_table(path)
        self.check(imported)
        self.assertEqual(standards[2], {'Ca': 10.0, 'Na': 10.0})

    def test_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'labbook.csv'
            path.write_text('\n'.join(';'.join(str(c) for c in row) for row in HEAD + DATA), encoding='utf-8')
            imported, _ = V.parse_vendor_table(path)
        self.check(imported)

    def test_dilution_set_in_qtegra(self):
        # River A diluted 10 times in Qtegra: ExtCal values are 10 times the measured solution
        head = [HEAD[0] + ['MeasuredConcentration.Average'] * 2, HEAD[1] + ['0'] * 2, HEAD[2] + LINES,
                HEAD[3] + ['Y (ppm)'] * 2]
        data = [DATA[0] + [0.001, 0.002], DATA[1] + [10.05, 9.98],
                [3, 'River A', 'River A', 52, 31, 51, 30, 53, 32, 52, 31, '', '', 5.2, 3.1]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'labbook.xml'
            path.write_text(_xml(head + data), encoding='utf-8')
            imported, _ = V.parse_vendor_table(path)
        r = {(x.sample_id, x.channel): x for x in imported.readings}
        river = r[('River A', 'Ca 317.933 axial')]
        self.assertAlmostEqual(river.instrument_mean, 5.2)
        for got, want in zip(river.replicates, [5.1, 5.3, 5.2]):
            self.assertAlmostEqual(got, want)
        self.assertIn('applied a weight, volume or dilution factor', ' '.join(imported.warnings))

    def test_xml_with_entities_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bad.xml'
            path.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
                            '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"></Workbook>', encoding='utf-8')
            with self.assertRaises(ValueError):
                V.read_vendor_table(path)


if __name__ == '__main__':
    unittest.main()
