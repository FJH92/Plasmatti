"""Sample names edited for a database import: the edit is used, the instrument name is kept, and the
names table saves as an autosampler file that reads back the same."""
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


class NameEdits(unittest.TestCase):
    def test_edit_kept_beside_instrument_name(self):
        readings = [P.Reading(3, 7, 'Tap water', 'Ca 317.933 axial'), P.Reading(3, 7, 'Tap water', 'K 766.490 radial'),
                    P.Reading(4, 8, 'River water', 'Ca 317.933 axial')]
        notes = P.apply_name_edits(readings, {3: 'Tap water A', '4': 'River water', 9: 'Not measured'})
        self.assertEqual([r.sample_id for r in readings], ['Tap water A', 'Tap water A', 'River water'])
        self.assertEqual([r.instrument_sample_id for r in readings], ['Tap water', 'Tap water', ''])
        self.assertIn('"Tap water" -> "Tap water A"', notes[0])
        self.assertIn('instrument name is "Tap water"', readings[0].import_notes[-1])

    def test_no_edit_no_note(self):
        readings = [P.Reading(3, 7, 'Tap water', 'Ca 317.933 axial')]
        self.assertEqual(P.apply_name_edits(readings, {3: '  '}), [])
        self.assertEqual(readings[0].sample_id, 'Tap water')


@unittest.skipUnless(P.HAVE_QT, 'PySide6 not installed')
class AutosamplerFile(unittest.TestCase):
    def test_saved_file_reads_back(self):
        path = Path(tempfile.mkdtemp()) / 'Autosampler file.xlsx'
        left = P.write_autosampler_file(str(path), [(1, 5, 'Blank 1'), (2, 6, 'Tap water'), (3, None, 'By hand'),
                                                    (4, 5, 'Blank 1')], 'Made in a test')
        self.assertEqual(left, 1)
        mapping, _ = P.parse_autosampler(str(path))
        self.assertEqual(mapping, {5: 'Blank 1', 6: 'Tap water'})

    def test_two_names_one_position_refused(self):
        path = Path(tempfile.mkdtemp()) / 'Autosampler file.xlsx'
        with self.assertRaises(ValueError):
            P.write_autosampler_file(str(path), [(1, 5, 'Blank 1'), (2, 5, 'Blank 2')])


if __name__ == '__main__':
    unittest.main()
