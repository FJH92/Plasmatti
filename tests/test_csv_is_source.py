"""The replicate CSV is the measurement source. A PDF of the same report given with it is not read, and nothing
(no check, no question, no mark) depends on it. Invented demo data only."""
import shutil
import tempfile
import unittest
from pathlib import Path

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import identification, importers  # noqa: E402


class CsvIsTheSource(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        csv_path, self.map_path = identification.demo_paths()
        folder = Path(self.tmp.name)
        self.csv = str(shutil.copy(csv_path, folder / 'demo replicates.csv'))
        self.pdf = folder / 'demo replicates.pdf'
        self.pdf.write_bytes(b'%PDF-1.4 not a readable report')     # would fail if it were read

    def tearDown(self):
        self.tmp.cleanup()

    def test_pdf_beside_the_csv_is_not_read(self):
        alone, both = {}, {}
        r1, n1 = importers.load_files([self.csv], autosampler_path=self.map_path, details=alone)
        r2, n2 = importers.load_files([self.csv, str(self.pdf)], autosampler_path=self.map_path, details=both)
        self.assertEqual([(r.sequence, r.channel, r.replicates) for r in r1],
                         [(r.sequence, r.channel, r.replicates) for r in r2])
        self.assertEqual(both.get('comparisons', []), [])
        self.assertTrue(any(n.startswith('Not read: demo replicates.pdf') for n in n2), n2)
        project = P.make_project(r2, [self.csv, str(self.pdf)], True, n2, source_comparison=both)
        report = identification.inspect_run(project)
        self.assertFalse(any(i['kind'] == 'source' for i in report['issues']))
        self.assertFalse(report['review_only'])

    def test_a_pdf_in_the_folder_is_not_added(self):
        found = importers.discover_run_files([self.csv])
        self.assertEqual(found['replicates'], [self.csv])
        self.assertFalse(any('pdf' in n.casefold() for n in found['notes']), found['notes'])


if __name__ == '__main__':
    unittest.main()
