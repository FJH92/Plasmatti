"""The example in the README section "Using Plasmatti from Python" runs as written and gives results."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from plasmatti_target import load, ROOT

P, COMMAND, COMMAND_ENV = load()


class ReadmeExample(unittest.TestCase):
    def test_example_runs(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        section = readme.split('## Using Plasmatti from Python', 1)[1].split('\n## ', 1)[0]
        code = re.search(r'```python\n(.*?)```', section, re.S).group(1)
        demo = ROOT / 'src' / 'plasmatti' / 'data' / 'demo'
        with tempfile.TemporaryDirectory() as folder:
            for name in ('Demo session replicates as csv.csv', 'Autosampler file.csv'):
                shutil.copy(demo / name, folder)
            script = os.path.join(folder, 'example.py')
            with open(script, 'w', encoding='utf-8') as fh:
                fh.write(code)
            done = subprocess.run([COMMAND[0], script], cwd=folder, capture_output=True, text=True, env=COMMAND_ENV)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            self.assertIn('Tap water Ca', done.stdout)
            self.assertTrue(os.path.isfile(os.path.join(folder, 'Run.plasmati.json')))
            outputs = [f for f in os.listdir(os.path.join(folder, 'results'))]
            self.assertEqual(len(outputs), 1)
            self.assertIn('Project.plasmati.json', os.listdir(os.path.join(folder, 'results', outputs[0])))


if __name__ == '__main__':
    unittest.main()
