"""The built-in limit table holds example values of one instrument: only the demos use it. Another run without a limit
table of the user has no reporting limits, so none of its results is written as "<"."""
import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import core, history, identification, importers, methods, preparation

try:
    from PySide6.QtWidgets import QApplication, QFileDialog
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def real_run(folder):
    """The numbers of the liquid demo in a file that is not a demo file, as a real run of a user."""
    path = Path(folder) / 'my run.csv'
    path.write_bytes(Path(identification.demo_path()).read_bytes() + b'\n')
    readings, notes = importers.load_files([str(path)])
    return core.make_project(readings, [str(path)], warnings=notes)


def prepared(project):
    rows = preparation.rows_from_project(project)
    suggested = preparation.pending_suggestions(project)
    for row in rows:
        row.dilution = suggested.get(row.sequence, 1.0)
    preparation.apply_preparation(project, 'Liquid', rows, source='test', reason='test')
    return project


def limit_table(folder, project, factor=1.0):
    """A limit table with the values of the demo, times a factor."""
    demo = P.load_demo()
    path = Path(folder) / 'limits.csv'
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['channel', 'preference_order', 'dl_mg_l', 'dl_mg_kg', 'limit_kind'])
        for ch in project.channels:
            cfg = demo.channels[ch]
            if cfg.dl_mg_l is not None:
                w.writerow([ch, cfg.preference_order or '', cfg.dl_mg_l * factor, '', 'LOQ'])
    return str(path)


class ExampleLimits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        self.own = Path(self.folder) / 'settings' / 'own library.json'
        patch = mock.patch.dict(os.environ, {'PLASMATTI_LIBRARY': str(self.own)})
        patch.start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(identification.forget_library)
        self.addCleanup(patch.stop)
        identification.forget_library()

    def test_a_real_run_gets_no_limits(self):
        project = prepared(real_run(self.folder))
        self.assertFalse(methods.has_limits(project))
        self.assertTrue(all(c.preference_order is None for c in project.channels.values()))
        analysis = P.analyze_identified(project)
        self.assertTrue(analysis.results)
        demo = {(r.sequence, r.element): r for r in P.analyze_identified(P.load_demo(prepared=True)).results}
        self.assertTrue(any(r.reported.startswith('<') for r in demo.values()))
        for r in analysis.results:
            self.assertFalse(r.reported.startswith('<'), r.reported)
            self.assertIsNone(r.dl)
            if 'BLOCKED' not in r.flags:
                self.assertIsNotNone(r.report_value)
        self.assertIn('no reporting limit', core.limit_table_words(project))

    def test_only_imprecise_zero_or_negative_results_need_attention(self):
        analysis = P.analyze_identified(prepared(real_run(self.folder)))
        groups = set()
        for r in analysis.results:
            if r.category == 'blocked':
                continue
            self.assertIn('MISSING_DL', r.flags)
            c, sd = r.corrected_mean_mg_l, r.corrected_sd_mg_l
            doubtful = c <= 0 or (sd is not None and 100 * sd / abs(c) > core.CORRECTED_RSD_LIMIT)
            others = set(r.flags) - {'MISSING_DL', 'NEGATIVE', 'HIGH_CORRECTED_RSD'}
            self.assertEqual(r.category, 'attention' if doubtful or others else 'ok', (r.sample_id, r.element, r.flags))
            self.assertEqual('NEGATIVE' in r.flags, c <= 0)
            groups.add(r.category)
        self.assertEqual(groups, {'ok', 'attention'})

    def test_the_demo_files_are_known_wherever_they_lie(self):
        copies = [str(Path(self.folder) / 'copy of the demo.csv')]
        Path(copies[0]).write_bytes(Path(identification.demo_path()).read_bytes())
        readings, notes = importers.load_files(copies)
        project = core.make_project(readings, copies, warnings=notes)
        self.assertTrue(methods.of_demo(project))
        self.assertTrue(methods.has_limits(project))
        self.assertIn('for the demos only', core.limit_table_words(project))

    def test_a_table_for_this_run_or_for_every_run(self):
        project = real_run(self.folder)
        table = limit_table(self.folder, project, factor=2)
        importers.apply_method_source(project, methods.library_of_table(table))
        self.assertTrue(methods.has_limits(project))
        self.assertEqual(core.limit_table_words(project), methods.OWN_TABLE_NAME)
        self.assertEqual(project.settings.method, methods.OWN_TABLE_NAME)       # not the name of the built-in table
        self.assertEqual(core.method_name(project.settings), '')
        self.assertFalse(self.own.exists())
        self.assertFalse(methods.has_limits(real_run(self.folder)))
        methods.make_library(table)
        again = real_run(self.folder)
        self.assertEqual({c: x.dl_mg_l for c, x in again.channels.items()},
                         {c: x.dl_mg_l for c, x in project.channels.items()})

    def test_an_older_project_with_the_example_limits_loses_them(self):
        project = prepared(real_run(self.folder))
        demo = P.load_demo()
        for ch, cfg in project.channels.items():
            cfg.dl_mg_l, cfg.preference_order = demo.channels[ch].dl_mg_l, demo.channels[ch].preference_order
            cfg.limit_source = core.MASTER_NAME
        typed = next(iter(project.channels))
        project.channels[typed].limit_source, project.channels[typed].dl_mg_l = 'limits.csv | row 2', 0.5
        project.method_recognition['source'] = core.MASTER_NAME
        project.settings.method = core.MASTER_NAME
        saved = Path(self.folder) / 'old.plasmati.json'
        history.save_project(project, saved)
        back = history.load_project(saved)
        self.assertEqual({c: x.dl_mg_l for c, x in back.channels.items() if x.dl_mg_l is not None}, {typed: 0.5})
        self.assertTrue(any('example limits' in n for n in back.migration_notes))
        demo_file = Path(self.folder) / 'demo.plasmati.json'
        history.save_project(P.load_demo(prepared=True), demo_file)
        self.assertTrue(methods.has_limits(history.load_project(demo_file)))

    def test_the_built_in_table_cannot_be_named_for_a_real_run(self):
        import subprocess
        real_run(self.folder)
        done = subprocess.run(COMMAND + ['analyze', '--replicates', str(Path(self.folder) / 'my run.csv'), '--method',
                                         'Built-in limit table', '--output', str(Path(self.folder) / 'out')],
                              capture_output=True, text=True, env=dict(COMMAND_ENV, PLASMATTI_LIBRARY=str(self.own)))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('only for the demos', done.stdout + done.stderr)

    @unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
    def test_step_4_offers_the_table(self):
        from plasmatti.gui import widgets
        app = QApplication.instance() or QApplication([])
        project = real_run(self.folder)
        table = limit_table(self.folder, project)
        # 'yes' is "Only for this session", 'no' is "Always"
        for answer, always in (('cancel', None), ('yes', False), ('no', True)):
            panel = widgets.RulesPanel()
            panel.load(project)
            self.assertIn('You have not added any limits', panel.limits_text.text())
            panel.option_buttons[('replicates', 'dixon')].setChecked(True)
            told = []
            panel.limits_added.connect(lambda: told.append(1))
            with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=(table, '')), \
                    mock.patch.object(widgets.ui, 'ask3', return_value=answer):
                panel.add_limits()
            added = always is not None
            self.assertEqual(self.own.exists(), bool(always))
            self.assertEqual(Path(table).name in panel.limits_text.text(), added)
            self.assertEqual([b.isHidden() for b in (panel.empty_btn, panel.remove_btn)], [added, not added])
            self.assertEqual(bool(told), added)
            self.assertEqual(panel.rules()['replicate_rule'], 'dixon')         # the chosen rules stay
            self.assertEqual(methods.has_limits(panel.commit()), added)
            self.assertFalse(methods.has_limits(project))                      # the run itself is not changed by the panel
        # the table that is used always can be removed for one session, and then always
        for answer, stays in (('cancel', True), ('yes', True), ('no', False)):
            again = widgets.RulesPanel()
            again.load(panel.commit())
            with mock.patch.object(widgets.ui, 'ask3', return_value=answer):
                again.remove_limits()
            self.assertEqual(methods.has_limits(again.commit()), answer == 'cancel')
            self.assertEqual(self.own.exists(), stays)
        self.assertFalse(methods.has_limits(real_run(self.folder)))
        self.assertTrue([x for x in self.own.parent.iterdir() if 'not used' in x.name])        # renamed, not deleted
        empty = Path(self.folder) / 'empty.csv'
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(str(empty), '')):
            panel.save_empty_table()
        with open(empty, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r['channel'] for r in rows}, set(project.channels))
        self.assertTrue(all(r['dl_mg_l'] == '' and r['limit_kind'] == 'LOQ' for r in rows))
        demo = widgets.RulesPanel()
        demo.load(P.load_demo())
        self.assertTrue(demo.limits_box.isHidden())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
