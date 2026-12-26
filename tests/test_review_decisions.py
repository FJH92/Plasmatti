"""The six review decisions of December 2026 (general version): F1, V4, V7, V8, V13, G1. Invented data only."""
import copy
import csv
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()

HEADER = ('Label,Type,Date Time,Element,Element Label,Flags,Unadjusted Data,Concentration,Unit,Intensity,'
          'Concentration SD,Concentration %RSD,Weight,Volume,Dilution,Internal Standard,Replicates,'
          'Concentration Replicate 1,Concentration Replicate 2,Concentration Replicate 3\n')


def row(label, kind, minute, reps):
    m = sum(reps) / len(reps)
    r = ','.join(f'{x:.6f}' for x in reps)
    return f'{label},{kind},1/1/2026 10:{minute:02d},Ca 317.933,Ca axial,,{m:.6f},{m:.6f},ppm,100,-,-,1,1,1,-,3,{r}\n'


def calculated(path, limit=None):
    details = {}
    readings, notes = P.load_files([path], details=details)
    project = P.make_project(readings, [path], warnings=notes, source_comparison=details)
    P.identify(project)
    if len(P.sample_blocks(project.assignments)) > 1:
        P.acknowledge_blocks(project, P.blocks_token(project))
    for item in P.inspect_run(project)['issues']:
        if item['kind'] == 'design':
            P.acknowledge_design(project, item['key'], item['token'])
    project.settings.sample_type = 'Liquid'
    project.settings.sample_type_source = 'test'
    for cfg in project.channels.values():
        cfg.dl_mg_l, cfg.limit_kind = limit, 'LOQ'
    for a in project.assignments.values():
        if a.role == 'Sample':
            a.preparation_source = 'test'
    return project, P.analyze_identified(project)


def large_blank_run(folder):
    """A blank of 50 mg/L. Sample X: replicates 50.85, 51.00, 51.15 (raw RSD 0.3 %); after the blank, 1.0 mg/L with
    an RSD of 15 %. Sample Y: 3 mg/L after the blank, replicates equal."""
    rows = [row('Blank', 'BLK', 0, [50.0] * 3), row('Std 1', 'STD', 1, [1.0] * 3),
            row('Std 1', 'Sample', 2, [51.0] * 3), row('Sample X', 'Sample', 3, [50.85, 51.0, 51.15]),
            row('Sample Y', 'Sample', 4, [53.0] * 3), row('Std 1', 'Sample', 5, [51.0] * 3)]
    path = Path(folder) / 'run.csv'
    path.write_text(HEADER + ''.join(rows), encoding='utf-8')
    return str(path)


class PrecisionAfterBlankSubtraction(unittest.TestCase):                  # V7
    def test_imprecise_after_the_blank_needs_attention(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, analysis = calculated(large_blank_run(tmp), limit=0.05)
        r = {x.sample_id: x for x in analysis.results}
        x, y = r['Sample X'], r['Sample Y']
        self.assertAlmostEqual(x.corrected_mean_mg_l, 1.0, delta=0.01)
        self.assertNotIn('HIGH_RSD', x.flags)                # the replicate rule still uses the raw RSD
        self.assertIn('HIGH_CORRECTED_RSD', x.flags)
        self.assertEqual(x.category, 'attention')
        self.assertTrue(any('RSD of the replicates is 15' in n for n in x.notes))
        self.assertNotIn('HIGH_CORRECTED_RSD', y.flags)


class LimitAfterAWindowChange(unittest.TestCase):                        # V4
    def test_results_of_a_recalculated_wavelength_ask_to_confirm_the_limit(self):
        project = P.load_demo(prepared=True)
        channel = P.DEMO_INTERFERED_CHANNEL
        project.extra_fields.setdefault(P.SPECTRAL_KEY, {})[channel] = {'window': {'start': 1, 'end': 2}, 'original': {}}
        analysis = P.analyze_identified(project)
        on = [r for r in analysis.results if r.channel == channel and 'BLOCKED' not in r.flags]
        off = [r for r in analysis.results if r.channel != channel and 'BLOCKED' not in r.flags]
        self.assertTrue(on and all('LIMIT_WINDOW' in r.marks for r in on))
        self.assertFalse(any('LIMIT_WINDOW' in r.marks for r in off))
        self.assertTrue(any('Confirm that the limit still applies' in n for n in on[0].notes))
        self.assertIn('Check the limit', P._remarks(on[:1]))


class ReportCells(unittest.TestCase):
    def report(self, project, analysis, color=False):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'report.xlsx'
            P.write_researcher_workbook(project, analysis, path, color=color)
            ws = load_workbook(path).active
            return [[c.value for c in r] for r in ws.iter_rows()], ws

    def test_demo_is_marked(self):                                       # V13
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        cells, _ = self.report(project, analysis)
        self.assertIn('Demo. The data are invented, they are not real measurements.', [v for r in cells for v in r])

    def test_review_only_is_written_in_the_report(self):                 # V8
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        project.automatic_run = {'last_check': {'review_only': True}}
        cells, _ = self.report(project, analysis)
        self.assertTrue(any(isinstance(v, str) and v.startswith('For review only.') for r in cells for v in r))

    def test_marks_are_kept_in_the_plain_report(self):                   # V8
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        r = next(r for r in analysis.results if P.mark_symbols(r) and 'BLOCKED' not in r.flags)
        r.marks = list(r.marks or [])
        _, ws = self.report(project, analysis)
        formats = [c.number_format for row_ in ws.iter_rows() for c in row_ if isinstance(c.value, (int, float))]
        texts = [c.value for row_ in ws.iter_rows() for c in row_ if isinstance(c.value, str)]
        symbol = P.mark_symbols(r).strip()[0]
        self.assertTrue(any(symbol in f for f in formats) or any(symbol in t for t in texts))
        self.assertTrue(any(t.startswith((symbol + ' This result', symbol + ' A standard', symbol + ' Plasmatti')) for t in texts))

    def test_a_result_below_its_own_limit_stays_censored(self):          # F1
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        project.settings.sample_type = 'Solid'          # the report's solid layout, with a limit per sample
        project.settings.limit_policy = 'sample_specific'
        el = 'Ca'
        ch = analysis.selected_channels[el]
        rs = [r for r in analysis.results if r.element == el and r.channel == ch and 'BLOCKED' not in r.flags]
        self.assertGreater(len(rs), 2)
        for r in rs:                   # limits 1.0 and, for the last sample, 1.4: average 1.0x, within 1.5 x
            r.dl, r.dilution_used = 1.0, None
            r.flags = [f for f in r.flags if not f.startswith('BELOW_')]
            r.report_value, r.report_sd = 5.0, 0.1
        last = rs[-1]
        last.dl, last.report_value = 1.4, 1.3   # above the average limit, below its own
        last.flags.append('BELOW_LOQ')
        last.reported = '<1.4'
        common = P.common_solid_limits(project, analysis)
        self.assertIsNotNone(common.get(el))
        self.assertLess(common[el], 1.3)
        cells, _ = self.report(project, analysis)
        name_row = next(r for r in cells if last.report_name in r)
        self.assertTrue(any(isinstance(v, str) and v.startswith('< 1.4') for v in name_row), name_row)


class SolidCalibratedLimitRow(unittest.TestCase):
    def test_the_limit_row_is_in_the_solid(self):
        from openpyxl import load_workbook
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        project.settings.sample_type = P.SOLID_CALIBRATED
        project.settings.report_unit = 'mg/kg'
        el = 'Ca'
        ch = analysis.selected_channels[el]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'report.xlsx'
            P.write_researcher_workbook(project, analysis, path, color=False)
            ws = load_workbook(path).active
            rows = [[c.value for c in r] for r in ws.iter_rows()]
        col = rows[0].index(el)
        limit_row = next(r for r in rows if isinstance(r[1], str) and r[1] in ('LOQ', 'LOD', 'Limit'))
        self.assertEqual(limit_row[col], project.channels[ch].dl_mg_kg)


class NoRsdRule(unittest.TestCase):
    """A 3 % RSD rule for replicates and a 3 % high-scatter flag are not part of this version."""

    def test_scatter_without_an_outlier_keeps_every_replicate(self):
        reading = P.Reading(sequence=1, position=1, sample_id='x', channel='K 766.490 radial',
                            replicates=[1.336, 1.364, 1.399, 1.434, 1.462])
        kept, ids, removed, initial, final = P.filter_replicates(reading)
        self.assertEqual(removed, [])
        self.assertGreater(initial, 3.0)

    def test_a_project_saved_with_the_rsd_rule_opens_with_the_default_test(self):
        project = P.load_demo(prepared=True)
        project.settings.replicate_rule = 'lab_rsd'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'p.json'
            P.save_project(project, path)
            again = P.load_project(path)
        self.assertEqual(again.settings.replicate_rule, 'grubbs')
        self.assertTrue(any('another rule for outlying replicates' in n for n in again.migration_notes))
        analysis = P.analyze_identified(again)
        self.assertFalse(any('HIGH_RSD' in r.flags for r in analysis.results))
        self.assertNotIn('lab_rsd', P.REPLICATE_RULES)


class CitationInEveryFile(unittest.TestCase):                           # G1
    def test_project_json_and_results_csv(self):
        project = P.load_demo(prepared=True)
        analysis = P.analyze_identified(project)
        with tempfile.TemporaryDirectory() as tmp:
            pj, rc = Path(tmp) / 'p.json', Path(tmp) / 'r.csv'
            P.save_project(project, pj)
            P.write_results_csv(analysis, rc)
            data = json.loads(pj.read_text(encoding='utf-8'))
            with rc.open(encoding='utf-8-sig') as fh:
                rows = list(csv.reader(fh))
            again = P.load_project(pj)
        self.assertEqual(data['citation'], P.APP_CITATION_TEXT)
        self.assertEqual(rows[0][0], 'Sample')
        self.assertEqual(rows[-1], ['How to cite Plasmatti', P.APP_CITATION_TEXT])
        self.assertEqual(len(again.readings), len(project.readings))


if __name__ == '__main__':
    unittest.main()
