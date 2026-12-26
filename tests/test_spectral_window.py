"""Integration window on spectra (synthetic, no laboratory data): net intensity, refitted line, apply and undo."""
import importlib.util
import math
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()

CH = 'Ca 317.933 axial'


def spectrum(conc, background=100.0):
    # a peak at point 7 of 14, 1000 counts per mg/L at the top, on a sloping background
    return [background + 2 * i + 1000 * conc * math.exp(-((i - 7) / 1.2) ** 2) for i in range(14)]


def grid():
    spectra, standards = [], []
    for mean, (measurement, kind, conc) in enumerate([(1, 101, 0.0), (2, 1, 1.0), (3, 2, 5.0), (10, 0, 2.0), (11, 0, 4.0)], 1):
        for rep in (1, 2, 3):
            spectra.append({'measurement': measurement, 'mean': mean, 'replicate': rep, 'type': kind, 'name': f'm{measurement}',
                            'curve': 1, 'instrument_conc': conc, 'net': None, 'factor': 1.0,
                            'values': spectrum(conc * (1 + 0.01 * (rep - 2)))})
        if kind != 0:
            standards.append({'mean': mean, 'curve': 1, 'conc': conc, 'used': True})
    return {'start': 317.865, 'step': 0.00974, 'points': 14, 'nominal': 317.933, 'spectra': spectra, 'standards': standards}


class Window(unittest.TestCase):
    def test_net_removes_sloping_background(self):
        w = {'start': 6, 'end': 8, 'left': 3, 'right': 11}
        self.assertAlmostEqual(P.window_net(spectrum(0.0), w), 0.0, places=6)
        self.assertGreater(P.window_net(spectrum(1.0), w), 0)

    def test_concentrations_from_refitted_line(self):
        w = {'start': 6, 'end': 8, 'left': 3, 'right': 11}
        lines, conc = P.window_concentrations(grid(), w)
        self.assertAlmostEqual(lines[1][2], 1.0, places=6)
        self.assertAlmostEqual(conc[10], 2.0, places=6)
        self.assertAlmostEqual(conc[11], 4.0, places=6)

    def test_starting_window_finds_the_peak(self):
        w, _ = P.starting_window(grid())
        self.assertLessEqual(w['start'], 7)
        self.assertGreaterEqual(w['end'], 7)
        self.assertLess(w['left'], w['start'])
        self.assertGreater(w['right'], w['end'])

    def test_apply_and_undo(self):
        readings = [P.Reading(10, 5, 'm10', CH, replicates=[1.9, 2.0, 2.1]),
                    P.Reading(11, 6, 'm11', CH, replicates=[3.9, 4.0, 4.1]),
                    P.Reading(11, 6, 'm11', 'K 766.490 radial', replicates=[1.0, 1.0, 1.0])]
        project = P.make_project(readings, [])
        signature = P.identity_signature(project)
        before = [list(r.replicates) for r in project.readings]
        rec = P.apply_spectral_window(project, grid(), CH, {'start': 6, 'end': 8, 'left': 3, 'right': 11})
        self.assertEqual(sorted(rec['original']), ['10', '11'])
        a = next(r for r in project.readings if r.sequence == 10 and r.channel == CH)
        self.assertAlmostEqual(sum(a.replicates) / 3, 2.0, places=6)
        self.assertIn('Worked out again from the spectra', a.import_notes[-1])
        self.assertEqual(next(r for r in project.readings if r.channel != CH).replicates, [1.0, 1.0, 1.0])
        self.assertEqual(signature, P.identity_signature(project))      # the same run: answers stay valid
        self.assertTrue(P.undo_spectral_window(project, CH))
        self.assertEqual(before, [list(r.replicates) for r in project.readings])
        self.assertFalse(any('Worked out again' in n for r in project.readings for n in r.import_notes))
        self.assertEqual([d['action'] for d in project.decision_log][-2:], ['spectral_window_applied', 'spectral_window_removed'])


if __name__ == '__main__':
    unittest.main()


class DemoData(unittest.TestCase):
    def test_demo_spectra_give_the_demo_values(self):
        project = P.load_demo(prepared=True)
        curves, grids = P.demo_instrument_data(project)
        self.assertEqual(len(curves), len({r.channel for r in project.readings}))
        for channel, grid in grids.items():
            window, _ = P.starting_window(grid)
            _, conc = P.window_concentrations(grid, window)
            for r in project.readings:
                if r.channel == channel and r.replicates and not r.instrument_error:
                    mean = sum(r.replicates) / len(r.replicates)
                    # the made-up spectra carry a little detector noise
                    self.assertAlmostEqual(conc[r.sequence], mean, delta=1e-5 + 1e-4 * abs(mean), msg=f'{channel} {r.sequence}')

    def test_neighbor_line_changes_the_result_when_included(self):
        grid = P.demo_instrument_data(P.load_demo(prepared=True))[1][P.DEMO_INTERFERED_CHANNEL]
        window, _ = P.starting_window(grid)
        wide = dict(window, end=15, right=18)
        self.assertNotAlmostEqual(P.window_concentrations(grid, window)[1][8], P.window_concentrations(grid, wide)[1][8], places=4)


class Smooth(unittest.TestCase):
    def test_in_between_positions(self):
        v = spectrum(1.0)
        whole = P.window_net(v, {'start': 6, 'end': 8, 'left': 3, 'right': 11})
        part = P.window_net(v, {'start': 6, 'end': 8.5, 'left': 3, 'right': 11})
        nine = P.window_net(v, {'start': 6, 'end': 9, 'left': 3, 'right': 11})
        self.assertAlmostEqual(part, (whole + nine) / 2, places=6)
        self.assertAlmostEqual(P.spectrum_value([0, 10], 0.25), 2.5)

    def test_found_window_stays_on_the_peak(self):
        w = P.found_window(grid())
        self.assertLessEqual(w['start'], 7)
        self.assertGreaterEqual(w['end'], 7)
        self.assertLess(w['left'], w['start'])
        self.assertGreater(w['right'], w['end'])

    def test_calibration_check(self):
        curve = {'intercept': 0.0, 'slope': 100.0, 'points': [
            {'conc': 0.0, 'intensity': 0.0, 'used': True, 'blank': True},
            {'conc': 1.0, 'intensity': 70.0, 'used': True, 'blank': False},
            {'conc': 5.0, 'intensity': 500.0, 'used': True, 'blank': False},
            {'conc': 20.0, 'intensity': 2000.0, 'used': True, 'blank': False}]}
        check = P.calibration_check(curve)
        one = next(r for r in check['rows'] if r['conc'] == 1.0)
        self.assertAlmostEqual(one['recovery'], 70.0)
        self.assertTrue(any('More than 10 % wrong' in f for f in one['flags']))
        twenty = next(r for r in check['rows'] if r['conc'] == 20.0)
        self.assertFalse(any('More than 10 % wrong' in f for f in twenty['flags']))


class InstrumentWindow(unittest.TestCase):
    def test_instrument_window_is_found_exactly(self):
        # a made-up instrument: 3 peak points, background between measured points, a little noise in each spectrum
        import random
        own = {'start': 6, 'end': 8, 'left': 3.37, 'right': 10.62}
        g = grid()
        rnd = random.Random(7)
        for s in g['spectra']:
            s['values'] = [v + rnd.uniform(-0.5, 0.5) for v in s['values']]
            s['net'] = P.window_net(s['values'], own)
        found = P.instrument_window(g)
        self.assertTrue(found['exact'])
        for k in ('start', 'end', 'left', 'right'):
            self.assertAlmostEqual(found['window'][k], own[k], places=6)
        self.assertEqual(P.starting_window(g)[1], 0.0)

    def test_demo_uses_the_instrument_window(self):
        grids = P.demo_instrument_data(P.load_demo(prepared=True))[1]
        for channel, g in grids.items():
            self.assertTrue(P.instrument_window(g)['exact'], channel)


class CalibrationFlags(unittest.TestCase):
    def test_downward_calibration_has_no_line(self):
        curve = {'linear': True, 'intercept': 0.0, 'slope': 0.0, 'r': -0.999, 'points': [
            {'conc': 0.0, 'intensity': 150.0, 'used': True, 'blank': True},
            {'conc': 1.0, 'intensity': -300.0, 'used': True, 'blank': False},
            {'conc': 20.0, 'intensity': -5000.0, 'used': True, 'blank': False}]}
        check = P.calibration_check(curve)
        self.assertTrue(check['no_line'])
        self.assertIn('does not increase with the concentration', check['flags'][0])

    def test_poor_r_is_marked(self):
        curve = {'linear': True, 'intercept': 0.0, 'slope': 100.0, 'r': 0.97, 'points': [
            {'conc': 0.0, 'intensity': 0.0, 'used': True, 'blank': True},
            {'conc': 5.0, 'intensity': 500.0, 'used': True, 'blank': False},
            {'conc': 20.0, 'intensity': 2000.0, 'used': True, 'blank': False}]}
        self.assertTrue(any('correlation coefficient (r) is below' in f for f in P.calibration_check(curve)['flags']))

    def test_left_out_standards_are_named(self):
        curve = {'linear': True, 'intercept': 0.0, 'slope': 100.0, 'r': 1.0,
                 'left_out': [{'measurement': 12, 'name': 'Std 20 ppm', 'message': 'Saturated in preshot (code 2)'}],
                 'points': [{'conc': 0.0, 'intensity': 0.0, 'used': True, 'blank': True},
                            {'conc': 1.0, 'intensity': 100.0, 'used': True, 'blank': False}]}
        flags = P.calibration_check(curve)['flags']
        self.assertTrue(any('Std 20 ppm (Saturated in preshot (code 2))' in f for f in flags))
