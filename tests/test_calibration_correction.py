"""A wrong calibration of the instrument (invented): the alarm for "No correction", the proposal, the correction, and undo."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
C = P.calibration
ELEMENT = 'Fe'
LEVELS = (1.0, 5.0, 20.0)


def values(project):
    return [(r.sequence, r.channel, tuple(r.replicates), r.instrument_mean, r.instrument_sd, r.instrument_rsd, r.calibration_mean)
            for r in project.readings]


def results(project):
    return {(r.sequence, r.element): r for r in P.analyze_identified(project).results}


def wrong_session(number=3):
    """The demo as an instrument with three more calibration standards that contain almost no iron would give it: (project,
    curves, the right values of the readings). number: how many good standards there are."""
    project = P.load_demo(prepared=True)
    right = {(r.sequence, r.channel): list(r.replicates) for r in project.readings}
    curves = []
    for channel in sorted({r.channel for r in project.readings if P.split_channel(r.channel)[0] == ELEMENT}):
        points = [{'conc': 0.0, 'intensity': 50.0, 'used': True, 'blank': True, 'measurement': -1, 'name': 'Calib Blank 1'}]
        for k, level in enumerate(LEVELS[-number:]):
            points.append({'conc': level, 'intensity': 50 + 1000 * level, 'used': True, 'blank': False, 'measurement': -10 - k,
                           'name': f'Good {level:g}'})
            points.append({'conc': level, 'intensity': 50 + 100 * level, 'used': True, 'blank': False, 'measurement': -20 - k,
                           'name': f'Bad {level:g}'})
        a, b, r = C._fit(points)
        curve = {'channel': channel, 'time': None, 'r': r, 'intercept': a, 'slope': b, 'linear': True, 'points': points, 'samples': [],
                 'left_out': [], 'messages': []}
        move = lambda c: (50 + 1000 * c - a) / b
        for rec in (x for x in project.readings if x.channel == channel and x.replicates):
            rec.replicates = [move(v) for v in rec.replicates]
            rec.instrument_mean = None if rec.instrument_mean is None else move(rec.instrument_mean)
            rec.instrument_sd = None if rec.instrument_sd is None else rec.instrument_sd * 1000 / b
            conc = rec.instrument_mean if rec.instrument_mean is not None else sum(rec.replicates) / len(rec.replicates)
            curve['samples'].append({'measurement': rec.sequence, 'name': rec.sample_id, 'conc': conc, 'intensity': a + b * conc,
                                     'factor': 1.0})
        curves.append(curve)
    project.automatic_run = {}
    P.identify(project)
    report = P.inspect_run(project)
    for issue in report['issues']:
        if issue['kind'] == 'design':
            P.acknowledge_design(project, issue['key'], issue['token'])
    return project, curves, right


class Correction(unittest.TestCase):
    def setUp(self):
        self.project, self.curves, self.right = wrong_session()
        self.project.settings.correction_model = 'instrument'
        self.wrong = {x['element']: x for x in C.wrong_standards(self.project)}

    def proposal(self):
        return C.propose(self.project, self.curves, ELEMENT, self.wrong[ELEMENT]['channel'])

    def test_alarm_names_the_element_and_only_when_it_is_wrong(self):
        self.assertGreater(self.wrong[ELEMENT]['pct'], 50)
        self.assertEqual(self.wrong[ELEMENT]['way'], 'high')
        text = P.alarm_html([self.wrong[ELEMENT]])
        self.assertIn('Fe: known ', text)
        self.assertIn(' % higher)', text)
        good = P.load_demo(prepared=True)
        self.assertNotIn(ELEMENT, [x['element'] for x in C.wrong_standards(good)])

    def test_the_wrong_standards_are_proposed(self):
        self.assertEqual(self.proposal(), [-22, -21, -20])

    def test_no_proposal_when_fewer_than_three_would_stay(self):
        project, curves, _ = wrong_session(number=2)
        channel = next(x['channel'] for x in C.wrong_standards(project) if x['element'] == ELEMENT)
        self.assertEqual(C.propose(project, curves, ELEMENT, channel), [])

    def test_no_proposal_when_the_known_standards_read_correctly(self):
        C.apply(self.project, self.curves, ELEMENT, self.proposal())
        self.assertNotIn(ELEMENT, [x['element'] for x in C.wrong_standards(self.project)])

    def test_corrected_values_are_right_and_undo_gives_the_old_ones(self):
        before, signature, others = values(self.project), P.identity_signature(self.project), results(self.project)
        record = C.apply(self.project, self.curves, ELEMENT, self.proposal(), proposed=True)
        self.assertEqual(sorted(s['name'] for s in record['standards']), ['Bad 1', 'Bad 20', 'Bad 5'])
        for r in self.project.readings:
            for new, right in zip(r.replicates, self.right[(r.sequence, r.channel)]):
                self.assertAlmostEqual(new, right, places=9)
        self.assertEqual(P.identity_signature(self.project), signature)         # the answers of Step 2 stay
        for key, r in results(self.project).items():
            if key[1] != ELEMENT:
                self.assertEqual((r.report_value, r.channel), (others[key].report_value, others[key].channel))
        self.assertTrue(C.undo(self.project, ELEMENT))
        self.assertEqual(values(self.project), before)
        self.assertFalse(C.undo(self.project, ELEMENT))

    def test_the_calibration_line_gives_the_same_result(self):
        """With the default correction, a wrong calibration has no effect on a result at the same wavelength."""
        self.project.settings.correction_model = 'two_point'
        before = results(self.project)
        C.apply(self.project, self.curves, ELEMENT, self.proposal())
        after = results(self.project)
        compared = 0
        for key, r in before.items():
            if key[1] == ELEMENT and r.channel == after[key].channel and r.report_value:
                self.assertAlmostEqual(after[key].report_value / r.report_value, 1.0, places=9)
                compared += 1
        self.assertGreater(compared, 0)

    def test_dilution_in_the_instrument_is_kept(self):
        for curve in self.curves:
            for s in curve['samples']:
                s['factor'] = 10.0
        for r in self.project.readings:
            if P.split_channel(r.channel)[0] == ELEMENT and r.replicates:
                mean = r.instrument_mean if r.instrument_mean is not None else sum(r.replicates) / len(r.replicates)
                r.calibration_mean = mean
                r.replicates, r.instrument_mean = [10 * v for v in r.replicates], 10 * mean
        C.apply(self.project, self.curves, ELEMENT, [-20, -21, -22])
        for r in self.project.readings:
            for new, right in zip(r.replicates, self.right[(r.sequence, r.channel)]):
                if P.split_channel(r.channel)[0] == ELEMENT:
                    self.assertAlmostEqual(new, 10 * right, places=8)

    def test_other_data_are_refused_and_nothing_changes(self):
        self.curves[0]['samples'][3]['conc'] += 5
        before = values(self.project)
        with self.assertRaises(ValueError):
            C.apply(self.project, self.curves, ELEMENT, [-20, -21, -22])
        self.assertEqual(values(self.project), before)
        self.assertEqual(C.corrections(self.project), {})

    def test_too_few_standards_are_refused(self):
        with self.assertRaises(ValueError):
            C.apply(self.project, self.curves, ELEMENT, [-1, -10, -11, -12, -20, -21, -22])
        self.assertEqual(C.corrections(self.project), {})

    def test_saved_project_and_reports(self):
        C.apply(self.project, self.curves, ELEMENT, self.proposal(), proposed=True)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.plasmatti.json'
            P.save_project(self.project, path)
            opened = P.load_project(path)
        self.assertEqual({k: r.report_value for k, r in results(opened).items()},
                         {k: r.report_value for k, r in results(self.project).items()})
        analysis = P.analyze_identified(opened)
        text = '\n'.join(P.changes_by_hand(opened, analysis))
        self.assertIn('The calibration of Fe was corrected. 3 calibration standards were left out', text)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.txt'
            P.write_calculation_text(opened, analysis, path)
            report = path.read_text(encoding='utf-8')
        self.assertIn('Plasmatti proposed this, and the user accepted it.', report)
        self.assertNotIn('DIFFERENT', report)
        C.undo(opened, ELEMENT)
        self.assertNotIn('corrected', '\n'.join(P.changes_by_hand(opened)))

    def test_reports_say_that_uncorrected_results_can_be_wrong(self):
        rows = dict(P.rule_rows(self.project, P.analyze_identified(self.project)))
        self.assertIn('Fe', rows['Correction'])
        self.assertIn('may be wrong', rows['Correction'])
        self.project.settings.correction_model = 'two_point'
        self.assertNotIn('may be wrong', dict(P.rule_rows(self.project, P.analyze_identified(self.project)))['Correction'])


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class Window(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.project, self.curves, _ = wrong_session()
        self.panel = P.RulesPanel()
        self.panel.load(self.project)
        self.reader = mock.patch.object(C, 'read_curves', lambda project: copy.deepcopy(self.curves))
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def dialog(self, project=None):
        from plasmatti.gui.calibration_dialog import CalibrationDialog
        project = project or self.project
        d = CalibrationDialog(project, copy.deepcopy(self.curves), [x for x in C.wrong_standards(project) if x['element'] == ELEMENT])
        self.addCleanup(d.close)                    # other tests look for the open window
        return d

    def test_the_alarm_is_shown_only_without_a_correction(self):
        self.assertTrue(self.panel.alarm.isHidden())
        self.panel.option_buttons[('correction_model', 'instrument')].setChecked(True)
        self.assertFalse(self.panel.alarm.isHidden())
        self.assertIn('Fe', self.panel.alarm_text.text())
        self.panel.use_line_btn.click()
        self.assertEqual(self.panel.rules()['correction_model'], 'two_point')
        self.assertTrue(self.panel.alarm.isHidden())

    def test_proposal_click_and_keep_all(self):
        d = self.dialog()
        self.assertEqual(d.out[ELEMENT], {-20, -21, -22})
        self.assertIn('Plasmatti proposes to leave out 3 standards (red cross)', d.message.text())
        d.resize(1000, 700)
        d.show()
        self.app.processEvents()
        x, y, measurement = next(t for t in d.plot.targets if t[2] == -22)
        q = d.plot.to_px(x, y, d.plot.limits(), d.plot.frame())
        QTest.mouseClick(d.plot, Qt.LeftButton, Qt.NoModifier, QPointF(q).toPoint())
        self.assertEqual(d.out[ELEMENT], {-20, -21})
        self.assertIn('You left out 2 standards (red cross)', d.message.text())
        d.keep_btn.click()
        self.assertEqual(d.out[ELEMENT], set())
        d.proposal_btn.click()
        d.accept()
        self.assertEqual(C.choices(d.project), {ELEMENT: [-22, -21, -20]})
        self.assertEqual(C.corrections(self.project), {})                       # the open project is changed only by the caller
        again = self.dialog(d.project)
        again.keep_all()
        again.accept()
        self.assertEqual(values(again.project), values(self.project))

    def test_an_element_with_a_proposal_is_shown_first(self):
        from plasmatti.gui.calibration_dialog import CalibrationDialog
        cu = [dict(copy.deepcopy(c), channel='Cu 324.752 axial') for c in self.curves[:1]]
        wrong = [{'element': 'Cu', 'channel': 'Cu 324.752 axial'}, next(x for x in C.wrong_standards(self.project) if x['element'] == ELEMENT)]
        for p in cu[0]['points']:
            p['used'] = not p['name'].startswith('Bad')                          # nothing to leave out here
        d = CalibrationDialog(self.project, cu + self.curves, wrong)
        self.assertEqual([d.element_box.itemText(i) for i in range(2)], ['Fe   (proposal)', 'Cu'])
        d.accept()
        self.assertEqual(list(C.choices(d.project)), [ELEMENT])                 # only what the user saw

    def test_every_click_counts(self):
        """Single, double, triple and more fast clicks: each click leaves the standard out or uses it again."""
        d = self.dialog()
        d.resize(1000, 700)
        d.show()
        self.app.processEvents()

        def click(widget, pos, times):
            for i in range(times):              # as a mouse sends them: every second press of fast clicks is a double-click event
                for kind, buttons in ((QEvent.MouseButtonDblClick if i % 2 else QEvent.MouseButtonPress, Qt.LeftButton),
                                      (QEvent.MouseButtonRelease, Qt.NoButton)):
                    QApplication.sendEvent(widget, QMouseEvent(kind, pos, QPointF(widget.mapToGlobal(pos.toPoint())), Qt.LeftButton,
                                                               buttons, Qt.NoModifier))
                self.app.processEvents()
        for place in ('plot', 'table'):
            for times in range(1, 8):
                d.show_proposal()
                if place == 'plot':
                    x, y, _ = next(t for t in d.plot.targets if t[2] == -22)
                    widget, pos = d.plot, QPointF(d.plot.to_px(x, y, d.plot.limits(), d.plot.frame()))
                else:
                    line = [r['measurement'] for r in d.rows].index(-22)
                    widget, pos = d.table.viewport(), QPointF(d.table.visualItemRect(d.table.item(line, 3)).center())
                click(widget, pos, times)
                self.assertEqual(-22 in d.out[ELEMENT], times % 2 == 0, (place, times))

    def test_no_line_cannot_be_used(self):
        d = self.dialog()
        d.out[ELEMENT] = {-10, -11, -12, -20, -21, -22}
        d.refresh()
        self.assertFalse(d.ok.isEnabled())

    def test_step_4_uses_the_corrected_calibration(self):
        from plasmatti.gui import calibration_dialog

        class Accepted(calibration_dialog.CalibrationDialog):
            def exec(self):
                self.accept()
                return QDialog.Accepted
        self.panel.option_buttons[('correction_model', 'instrument')].setChecked(True)
        with mock.patch.object(calibration_dialog, 'CalibrationDialog', Accepted), \
                mock.patch.object(P.ui, 'ask', lambda *a, **k: True):
            self.panel.correct_calibration()
        self.assertIn(ELEMENT, C.choices(self.panel.project))
        self.assertEqual(self.panel.rules()['correction_model'], 'instrument')
        self.assertFalse(self.panel.corrected.isHidden())
        self.assertIn('The calibration of Fe was corrected', self.panel.corrected_text.text())
        self.assertNotIn('Fe:', self.panel.alarm_text.text() if not self.panel.alarm.isHidden() else '')


if __name__ == '__main__':
    unittest.main()
