"""The choice of the wavelength with the calibration standards, and the instrument results without correction.
Invented data only (the liquid demo, with invented calibration standards)."""
import copy
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plasmatti_target import HAVE_QT, load

P, COMMAND, COMMAND_ENV = load()


def with_calibration(project, errors):
    """The project with invented calibration standards 1, 5 and 20 mg/L read back `errors` % too high."""
    project = copy.deepcopy(project)
    project.extra_fields[P.READBACK_KEY] = {ch: [[c, c * (1 + e / 100)] for c in (1.0, 5.0, 20.0)[:n]]
                                            for ch, (e, n) in errors.items()}
    return project


class CalibrationChoice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo = P.load_demo(prepared=True)
        cls.before = P.analyze(cls.demo)
        cls.element = 'Mg'
        cls.channels = sorted(c for c in cls.demo.channels if c.startswith('Mg ') and cls.before.channel_scores[c] is not None)

    def test_it_is_the_default(self):
        self.assertEqual(P.RunSettings().channel_score, 'calibration')
        self.assertEqual(P.RunSettings().correction_model, 'two_point')

    def test_a_file_without_calibration_standards_uses_the_check_standards_and_says_so(self):
        old = copy.deepcopy(self.demo)
        old.settings.channel_score = 'percent'
        self.assertEqual(self.before.selected_channels, P.analyze(old).selected_channels)
        self.assertIn(P.NO_READBACK_NOTE, self.before.notes)
        self.assertIn('the file has no calibration standards', P.channel_score_words(self.demo, self.before))
        self.assertEqual(set(self.before.channel_basis.values()), {'check'})

    def test_the_smallest_average_error_wins_whatever_the_preference(self):
        for best in self.channels:
            project = with_calibration(self.demo, {c: (0.5 if c == best else 2.0, 3) for c in self.channels})
            a = P.analyze(project)
            self.assertEqual(a.selected_channels['Mg'], best)
            self.assertEqual(a.channel_basis['Mg'], 'calibration')
            self.assertAlmostEqual(a.calibration_scores[best]['score'], 0.5)
            self.assertTrue(any(n.startswith('Ca: no usable wavelength has calibration standards') for n in a.notes))

    def test_a_wavelength_without_its_highest_standard_does_not_win(self):
        one, two = self.channels[:2]
        a = P.analyze(with_calibration(self.demo, {one: (0.1, 2), two: (3.0, 3)}))
        self.assertEqual(a.selected_channels['Mg'], two)

    def test_a_wavelength_saturated_in_the_samples_is_not_used(self):
        one, two = self.channels[:2]
        project = with_calibration(self.demo, {one: (0.1, 3), two: (3.0, 3)})
        for r in project.readings:
            if r.channel == one and project.assignments[r.sequence].role == 'Sample':
                r.replicates, r.instrument_mean, r.instrument_sd, r.instrument_error = [], None, None, 'saturated'
        a = P.analyze(project)
        self.assertEqual(a.selected_channels['Mg'], two)
        self.assertFalse(any('BLOCKED' in r.flags for r in a.results if r.element == 'Mg'))
        self.assertEqual(P.calculation_text(project, a)[1], [])

    def test_a_wavelength_without_a_limit_comes_last(self):
        one, two = self.channels[:2]
        project = with_calibration(self.demo, {one: (0.1, 3), two: (3.0, 3)})
        project.channels[one].dl_mg_l = None
        self.assertEqual(P.analyze(project).selected_channels['Mg'], two)

    def test_the_analyst_choice_stays(self):
        one, two = self.channels[:2]
        project = with_calibration(self.demo, {one: (0.1, 3), two: (3.0, 3)})
        project.channels[two].manual_select = True
        a = P.analyze(project)
        self.assertEqual((a.selected_channels['Mg'], a.channel_basis['Mg']), (two, 'analyst'))

    def test_second_calculation_reports_and_saved_project(self):
        project = with_calibration(self.demo, {c: (0.5 + i, 3) for i, c in enumerate(self.channels)})
        a = P.analyze(project)
        text, checks = P.calculation_text(project, a)
        self.assertEqual(checks, [])
        self.assertIn('is used. It has the smallest error.', text)
        self.assertNotIn('CHECK:', text)
        with tempfile.TemporaryDirectory() as tmp:
            out = P.export_analysis(project, a, tmp)
            import openpyxl
            wb = openpyxl.load_workbook(out['Detailed calculations'])
            sheet = list(wb['Wavelengths'].iter_rows(values_only=True))
            self.assertIn('The calibration standards of the instrument were used.', sheet[0][0])
            rows = [dict(zip(sheet[1], r)) for r in sheet[2:] if r[0] == 'Mg']
            self.assertEqual((rows[0]['Wavelength'], rows[0]['Used']), (self.channels[0], '\u2713'))
            self.assertAlmostEqual(rows[0]['Average error (%)'], 0.5)
            again = P.load_project(out['Project'])
            self.assertEqual(P.analyze(again).selected_channels, a.selected_channels)

    def test_a_project_of_the_first_version_keeps_its_rule(self):
        old = copy.deepcopy(self.demo)
        old.settings.channel_score = 'percent'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Project.plasmati.json'
            P.save_project(old, path)
            self.assertEqual(P.load_project(path).settings.channel_score, 'percent')


class InstrumentResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = P.load_demo(prepared=True)
        cls.project.settings.correction_model = 'instrument'
        cls.analysis = P.analyze(cls.project)

    def test_the_reading_is_the_result(self):
        book = {(r.sequence, r.channel): r for r in self.project.readings}
        n = 0
        for r in self.analysis.results:
            if 'BLOCKED' in r.flags or r.rejected_indices:
                continue
            reading = book[(r.sequence, r.channel)]
            self.assertAlmostEqual(r.corrected_mean_mg_l, reading.raw_mean, places=12)
            self.assertAlmostEqual(r.report_value, reading.raw_mean * r.applied_dilution, places=9)
            self.assertIsNone(r.blank)
            self.assertIn(P.NO_CORRECTION_NOTE, r.notes)
            n += 1
        self.assertGreater(n, 20)

    def test_the_standards_are_checked_as_they_read(self):
        project = copy.deepcopy(self.project)
        channel = self.analysis.selected_channels['Ca']
        for r in project.readings:
            if r.channel == channel and project.assignments[r.sequence].role == 'Standard':
                r.replicates = [1.2 * x for x in r.replicates]
                r.instrument_mean = 1.2 * r.instrument_mean if r.instrument_mean is not None else None
        project.channels[channel].manual_select = True
        marked = [r for r in P.analyze(project).results if r.element == 'Ca']
        self.assertTrue(all('STANDARD_OFF' in r.marks for r in marked if 'BLOCKED' not in r.flags))
        self.assertTrue(all(not any('used for this result' in n for n in r.notes) for r in marked))

    def test_a_blank_far_from_zero_is_marked(self):
        project = copy.deepcopy(self.project)
        channel = self.analysis.selected_channels['Ca']
        project.channels[channel].manual_select = True
        for r in project.readings:
            if r.channel == channel and project.assignments[r.sequence].role in ('Sample blank', 'Both blanks'):
                r.replicates, r.instrument_mean, r.instrument_sd = [5.0] * len(r.replicates), 5.0, 0.0
        results = {r.report_name: r for r in P.analyze(project).results if r.element == 'Ca'}
        for r in results.values():
            if 'BLOCKED' in r.flags:
                continue
            self.assertEqual('BLANK_OFF' in r.marks, abs(r.corrected_mean_mg_l) < 50 , r.report_name)
        self.assertTrue(any('\u2021' in P.mark_symbols(r) for r in results.values()))

    def test_second_calculation_and_reports(self):
        text, checks = P.calculation_text(self.project, self.analysis)
        self.assertEqual(checks, [])
        self.assertIn('Correction: none.', text)
        with tempfile.TemporaryDirectory() as tmp:
            out = P.export_analysis(self.project, self.analysis, tmp)
            import openpyxl
            ws = openpyxl.load_workbook(out['ICP results - report']).active
            words = ' '.join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
            self.assertIn('These are the results of the instrument.', words)
            self.assertIn('It is not the total uncertainty of the result.', words)
            self.assertIn(P.APP_CITATION_TEXT, words)

    @unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
    def test_the_option_and_the_table_in_the_window(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        panel = P.RulesPanel()
        panel.load(P.load_demo(prepared=True))
        self.assertFalse(panel.wavelength_note.isHidden())           # this file has no calibration standards
        self.assertIn('no calibration standards', panel.wavelength_note.text())
        panel.option_buttons[('correction_model', 'instrument')].setChecked(True)
        self.assertEqual(panel.rules()['correction_model'], 'instrument')
        dialog = P.WavelengthChoiceDialog(self.project, self.analysis)
        stars = [dialog.table.item(i, 1).text() for i in range(dialog.table.rowCount()) if dialog.table.item(i, 2).text()]
        self.assertEqual(sorted(stars), sorted(self.analysis.selected_channels.values()))
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
