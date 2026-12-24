"""The built-in limit table holds example values and no records of any laboratory; a laboratory's own library
file, made from its limit table, replaces it for every run. Invented values only."""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import methods  # noqa: E402


class BuiltInTable(unittest.TestCase):
    def test_one_table_with_example_values_and_no_records(self):
        lib = methods.bundled_library()
        self.assertEqual(len(lib['methods']), 1)
        self.assertEqual(lib['methods'][0]['id'], lib['master_id'])
        self.assertEqual(lib['standard_groups'], [])
        self.assertIn('Example values', lib['notice'])
        text = json.dumps(lib).lower()
        for word in ('laborator', 'agreed', '.xls', 'answer', 'zz1'):
            self.assertNotIn(word, text)
        self.assertTrue(all(c['limit_source'] == 'Built-in limit table' for c in lib['methods'][0]['channels']))


class OwnLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = os.environ.get('PLASMATTI_LIBRARY')
        self.lib_file = Path(self.tmp.name) / 'own library.json'
        os.environ['PLASMATTI_LIBRARY'] = str(self.lib_file)

    def tearDown(self):
        if self.saved is None:
            os.environ.pop('PLASMATTI_LIBRARY', None)
        else:
            os.environ['PLASMATTI_LIBRARY'] = self.saved
        self.tmp.cleanup()

    def test_without_the_file_the_built_in_table_is_marked_as_an_example(self):
        self.assertFalse(self.lib_file.exists())
        self.assertEqual(methods.load_library(), dict(methods.bundled_library(), example_table=True))

    def test_own_table_gives_the_limits_of_every_run(self):
        built_in = P.load_demo(prepared=True)
        self.assertEqual(built_in.method_recognition.get('source'), P.MASTER_NAME)
        table = Path(self.tmp.name) / 'limits.csv'
        with open(table, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['channel', 'preference_order', 'dl_mg_l', 'dl_mg_kg', 'limit_kind'])
            for ch, cfg in sorted(built_in.channels.items()):
                if cfg.dl_mg_l is not None:
                    w.writerow([ch, cfg.preference_order or '', round(cfg.dl_mg_l * 10, 6), '', 'LOQ'])
        written = methods.make_library(table)
        self.assertEqual(written, self.lib_file)
        with self.assertRaises(FileExistsError):
            methods.make_library(table)
        own = P.load_demo(prepared=True)
        self.assertEqual(own.method_recognition.get('source'), methods.OWN_TABLE_NAME)
        compared = 0
        for ch, cfg in built_in.channels.items():
            if cfg.dl_mg_l is None:
                continue
            self.assertAlmostEqual(own.channels[ch].dl_mg_l, round(cfg.dl_mg_l * 10, 6))
            self.assertEqual(own.channels[ch].preference_order, cfg.preference_order)
            self.assertTrue(own.channels[ch].limit_source.startswith(methods.OWN_TABLE_NAME))
            compared += 1
        self.assertGreater(compared, 10)
        analysis = P.analyze_identified(own)
        self.assertTrue(analysis.results)

    def test_library_command(self):
        import subprocess
        env = dict(COMMAND_ENV, PLASMATTI_LIBRARY=str(self.lib_file))
        out = subprocess.run(COMMAND + ['library'], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('the results have no reporting limits', out.stdout)

    def test_a_damaged_file_is_reported(self):
        self.lib_file.write_text('{not json', encoding='utf-8')
        with self.assertRaises(ValueError) as caught:
            methods.load_library()
        self.assertIn(str(self.lib_file), str(caught.exception))


if __name__ == '__main__':
    unittest.main()
