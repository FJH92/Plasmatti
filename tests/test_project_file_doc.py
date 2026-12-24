"""docs/project_file.md describes exactly the fields that the program writes to a project file, and a saved project
opens again with the same results."""
import json
import re
import tempfile
import unittest
from dataclasses import fields
from pathlib import Path

from plasmatti_target import load, ROOT

P, COMMAND, COMMAND_ENV = load()
DOC = (ROOT / 'docs' / 'project_file.md').read_text(encoding='utf-8')


def documented(heading_start):
    """Field names in the first column of the table under the heading that starts with `heading_start`."""
    parts = re.split(r'^## ', DOC, flags=re.M)
    section = [p for p in parts if p.startswith(heading_start)]
    if len(section) != 1:
        raise AssertionError(f'one section starting with {heading_start!r} expected, found {len(section)}')
    return [m.group(1) for m in re.finditer(r'^\| `([A-Za-z_0-9]+)` \|', section[0], flags=re.M)]


class ProjectFileDocumentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.project = P.load_demo(prepared=True)
        cls.path = Path(cls.folder.name) / 'Project.plasmati.json'
        P.save_project(cls.project, cls.path)
        cls.data = json.loads(cls.path.read_text(encoding='utf-8'))

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_top_level(self):
        self.assertEqual(documented('Top level'), list(self.data))
        self.assertIn(f"`{P.PROJECT_SCHEMA}`", DOC)
        self.assertEqual(self.data['schema'], P.PROJECT_SCHEMA)
        self.assertIn(f'Plasmatti {P.APP_VERSION}', DOC)

    def test_every_object(self):
        for heading, cls, saved in (('`Project`', P.Project, self.data['project']),
                                    ('`Reading`', P.Reading, self.data['project']['readings'][0]),
                                    ('`Assignment`', P.Assignment, next(iter(self.data['project']['assignments'].values()))),
                                    ('`ChannelSetting`', P.ChannelSetting, next(iter(self.data['project']['channels'].values()))),
                                    ('`RunSettings`', P.RunSettings, self.data['project']['settings'])):
            with self.subTest(heading):
                names = documented(heading)
                self.assertEqual(len(names), len(set(names)), 'a field is described twice')
                self.assertEqual(set(names), {f.name for f in fields(cls)})
                self.assertEqual(set(names), set(saved))

    def test_roles_and_extra_keys_are_described(self):
        for role in P.ROLES:
            self.assertIn(f'`{role}`', DOC)
        self.assertIn(f'`{P.DISSOLUTION_KEY}`', DOC)
        self.assertIn(f'`{P.SPECTRAL_KEY}`', DOC)
        self.assertIn(f'`{P.READBACK_KEY}`', DOC)

    def test_no_nan_and_same_results_after_opening(self):
        text = self.path.read_text(encoding='utf-8')
        self.assertNotIn('NaN', text)
        self.assertNotIn('Infinity', text)
        before = P.analyze(self.project)
        after = P.analyze(P.load_project(self.path))
        key = lambda a: sorted((r.sequence, r.element, r.channel, r.reported, r.sd_display, sorted(r.flags))
                               for r in a.results)
        self.assertEqual(key(before), key(after))


if __name__ == '__main__':
    unittest.main()
