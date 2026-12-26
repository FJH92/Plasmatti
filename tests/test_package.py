"""The package: data files, version, icon, and the command line."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from plasmatti_target import load, ROOT

P, COMMAND, COMMAND_ENV = load()


class DataFiles(unittest.TestCase):
    def test_every_data_file_is_there(self):
        names = set(P.data_names())
        for name in ('method_library.json', 'plasmatti_logo.png', 'demo/Water samples.csv', 'demo/ABOUT_DEMO.txt',
                     'demo_solid/Digested samples.csv', 'demo_solid/Dissolution file.csv', 'demo_solid/ABOUT_DEMO.txt'):
            self.assertIn(name, names)
        self.assertNotIn('plasmatti.ico', names)        # made from the logo when the program is built
        self.assertTrue(P.data_file('plasmatti_logo.png').startswith(b'\x89PNG'))

    def test_demo_is_written_out(self):
        folder = P.extract_demo('solid')
        self.assertTrue((folder / 'ABOUT_DEMO.txt').is_file())

    def test_the_folder_sample_data_holds_the_same_demos(self):
        for kind, folder in (('demo', 'Demo session (liquid)'), ('demo_solid', 'Demo session (solid)')):
            inside = ROOT / 'src' / 'plasmatti' / 'data' / kind
            outside = ROOT / 'sample_data' / folder
            self.assertEqual({p.name: p.read_bytes() for p in inside.iterdir()}, {p.name: p.read_bytes() for p in outside.iterdir()})

    def test_the_tool_writes_the_solid_demo_again(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('make_solid_demo', ROOT / 'tools' / 'make_solid_demo.py')
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        with tempfile.TemporaryDirectory() as tmp:
            wanted, tool.OUT = tool.OUT, Path(tmp)
            tool.main()
            for name in ('Digested samples.csv', 'Dissolution file.csv'):
                self.assertEqual((Path(tmp) / name).read_bytes(), (wanted / name).read_bytes())


class Version(unittest.TestCase):
    def test_package_and_program_versions_agree(self):
        init = (ROOT / 'src' / 'plasmatti' / '__init__.py').read_text(encoding='utf-8')
        self.assertIn(f"__version__ = '{P.APP_VERSION}'", init)
        self.assertIn(f'version = "{P.APP_VERSION}"', (ROOT / 'pyproject.toml').read_text(encoding='utf-8'))


@unittest.skipUnless(P.HAVE_QT, 'needs PySide6')
class Icon(unittest.TestCase):
    def test_icon_made_from_the_logo(self):
        ico = P.icon_bytes()
        self.assertEqual(ico[:4], b'\x00\x00\x01\x00')
        count = int.from_bytes(ico[4:6], 'little')
        self.assertEqual(count, 7)                      # 16, 24, 32, 48, 64, 128 and 256 pixels


class CommandLine(unittest.TestCase):
    def test_demo_check_runs(self):
        done = subprocess.run(COMMAND + ['--check-demo'], capture_output=True, text=True, env=COMMAND_ENV)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertIn('"identification": "READY"', done.stdout)


if __name__ == '__main__':
    unittest.main()
