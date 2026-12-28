"""The question about a blank that failed or is very different from the other blanks (Step 2). Invented data only."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plasmatti_target import HAVE_QT, load
from test_run_design import HEADER, accept_design, row

P, COMMAND, COMMAND_ENV = load()
LINES = (('Ca 317.933', 'Ca axial', 1.0), ('Zn 213.857', 'Zn axial', 0.1))


def run_file(folder, blanks=((0.001, 0.001),) * 4, name='run.csv'):
    """Blank, standard and two samples, again and again, and a last blank and standard. `blanks` gives Ca and Zn of
    every blank. Without the blank, sample 1 has 2 mg/L Ca and 0.2 mg/L Zn, and sample 2 the double."""
    rows, minute = [], 0

    def measure(label, kind, values):
        nonlocal minute
        for (line, view, scale), value in zip(LINES, values):
            rows.append(row(label, kind, minute, value * (1 if label == 'Blank' else scale), 1.0, line, view))
        minute += 1
    measure('Std 1', 'STD', (1.0, 1.0))
    for i, blank in enumerate(blanks):
        measure('Blank', 'BLK', blank)
        measure('Std 1', 'Sample', (1.001, 1.01))
        if i < len(blanks) - 1:
            measure(f'River {i}A', 'Sample', (2.001, 2.01))
            measure(f'River {i}B', 'Sample', (4.001, 4.01))
    path = Path(folder) / name
    path.write_text(HEADER + ''.join(rows), encoding='utf-8')
    return str(path)


def opened(path):
    details = {}
    readings, notes = P.load_files([path], details=details)
    return P.make_project(readings, [path], warnings=notes, source_comparison=details)


def questions(project):
    return [i for i in P.inspect_run(project)['issues'] if i['kind'] == 'blank']


def results(project):
    if len(P.sample_blocks(project.assignments)) > 1:
        P.acknowledge_blocks(project, P.blocks_token(project))
    report = accept_design(project)
    project.settings.sample_type, project.settings.sample_type_source = 'Liquid', 'test'
    for a in project.assignments.values():
        if a.role == 'Sample':
            a.preparation_source = 'test'
    assert report['ready'], report['issues']
    return {(r.sample_id, r.element): r.report_value for r in P.analyze_identified(project).results}


GOOD = (0.001, 0.001)
CONTAMINATED = (0.001, 0.05)


class UnusualBlanks(unittest.TestCase):
    def one(self, blanks):
        with tempfile.TemporaryDirectory() as tmp:
            return opened(run_file(tmp, blanks))

    def test_equal_blanks_give_no_question(self):
        self.assertEqual(questions(self.one((GOOD,) * 4)), [])

    def test_two_blanks_cannot_be_judged(self):
        self.assertEqual(questions(self.one((GOOD, CONTAMINATED))), [])

    def test_a_small_difference_gives_no_question(self):
        # 0.005 mg/L Zn is far from the other blanks, but less than 10 % of the samples
        self.assertEqual(questions(self.one((GOOD, (0.001, 0.005), GOOD, GOOD))), [])

    def test_contaminated_blank(self):
        project = self.one((GOOD, CONTAMINATED, GOOD, GOOD))
        asked = questions(project)
        self.assertEqual(len(asked), 1)
        text = asked[0]['message']
        self.assertTrue(text.startswith('Is the blank "Blank" correct? (measurement '), text)
        self.assertIn('much more Zn than the other blanks. It has 0.05 mg/L Zn, and the others have about 0.001 mg/L.', text)
        self.assertNotIn('Ca', text)

    def test_leave_it_out(self):
        project = self.one((GOOD, CONTAMINATED, GOOD, GOOD))
        asked = questions(project)[0]
        P.answer_blank(project, asked['sequences'][0], asked['token'], use=False)
        self.assertEqual(project.assignments[asked['sequences'][0]].role, 'Ignore')
        self.assertEqual(questions(project), [])
        self.assertAlmostEqual(results(project)[('River 0B', 'Zn')], 0.4 * 0.1 / 0.1, delta=0.01)

    def test_use_it(self):
        project = self.one((GOOD, CONTAMINATED, GOOD, GOOD))
        asked = questions(project)[0]
        P.answer_blank(project, asked['sequences'][0], asked['token'], use=True)
        self.assertEqual(questions(project), [])
        self.assertIn(project.assignments[asked['sequences'][0]].role, ('Sample blank', 'Both blanks'))
        self.assertTrue(any(e['action'] == 'unusual_blank_used' for e in project.decision_log))
        self.assertGreater(abs(results(project)[('River 0B', 'Zn')] - 0.4), 0.02)     # the blank is subtracted as it is

    def test_two_unusual_blanks_do_not_hide_each_other(self):
        project = self.one((GOOD, CONTAMINATED, (0.001, 0.09), GOOD, GOOD, GOOD))
        self.assertEqual(len(questions(project)), 2)

    def test_failed_blank(self):
        project = self.one((GOOD,) * 4)
        last = max(q for q, a in project.assignments.items() if a.sample_id == 'Blank')
        for r in project.readings:               # the instrument reports an error for the last blank
            if r.sequence == last:
                r.instrument_error, r.instrument_mean, r.replicates = 'Error', None, []
        asked = questions(project)
        self.assertEqual(len(asked), 1)
        self.assertIn('no value for this blank at 2 of 2 wavelengths', asked[0]['message'])
        P.answer_blank(project, asked[0]['sequences'][0], asked[0]['token'], use=False)
        self.assertEqual(questions(project), [])
        self.assertIsNotNone(results(project)[('River 2B', 'Zn')])

    def test_the_answer_is_saved_in_the_project_file(self):
        for use in (True, False):
            project = self.one((GOOD, CONTAMINATED, GOOD, GOOD))
            asked = questions(project)[0]
            P.answer_blank(project, asked['sequences'][0], asked['token'], use=use)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'a.plasmatti.json'
                P.save_project(project, path)
                self.assertEqual(questions(P.load_project(path)), [])

    @unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
    def test_buttons_of_the_question(self):
        project = self.one((GOOD, CONTAMINATED, GOOD, GOOD))
        asked = questions(project)[0]
        self.assertEqual(P.issue_choices(asked), [('yes', 'Yes, use it'), ('no', 'No, leave it out')])
        after = P.answer_issue(None, project, asked, 'no')
        self.assertEqual(questions(after), [])
        self.assertEqual(len(questions(project)), 1)          # the project itself is not changed

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = run_file(tmp, (GOOD, CONTAMINATED, GOOD, GOOD))
            base = COMMAND + ['analyze', '--replicates', path, '--output', str(Path(tmp) / 'out'), '--confirm-blocks', '--confirm-design',
                              '--sample-type', 'Liquid', '--confirm-preparation']
            stopped = subprocess.run(base, capture_output=True, text=True, env=COMMAND_ENV)
            self.assertNotEqual(stopped.returncode, 0)
            self.assertIn('Is the blank "Blank" correct?', stopped.stdout + stopped.stderr)
            done = subprocess.run(base + ['--unusual-blanks', 'leave-out'], capture_output=True, text=True, env=COMMAND_ENV)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == '__main__':
    unittest.main()
