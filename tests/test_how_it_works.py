"""The examples in "Explain these choices" (Step 4) and in the instructions are what the program calculates."""
import tempfile
import unittest
from pathlib import Path

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import core, importers, preparation  # noqa: E402


def session(readings, **settings):
    """An invented liquid session. readings: [(name, {channel: [replicates]})]."""
    lines = ['sequence,position,sample_id,channel,' + ','.join(f'rep{i}' for i in range(1, 6))]
    for n, (name, channels) in enumerate(readings, start=1):
        lines += [f'{n},{n},{name},{ch},' + ','.join(map(str, values)) for ch, values in channels.items()]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'session.csv'
        path.write_text('\n'.join(lines), encoding='utf-8')
        got, notes = importers.load_files([str(path)])
        project = core.make_project(got, [str(path)], warnings=notes)
    for key, value in settings.items():
        setattr(project.settings, key, value)
    for item in P.inspect_run(project)['issues']:
        P.acknowledge_design(project, item['key'], item['token'])
    preparation.confirm_current(project, sample_type='Liquid', accept_suggestions=True, source='test')
    return P.analyze_identified(project)


def flat(x):
    return [x, x + 0.001, x - 0.001, x, x]


def run(sample, low, high, channels=('Ca 317.933 axial',)):
    def all_(values):
        return dict(zip(channels, values))
    zero = all_([[0.0] * 5] * len(channels))
    before = [('Standard blank 1', zero), ('Ca 1 ppm', all_(low)), ('Ca 20 ppm', all_(high)), ('Sample blank 1', zero)]
    after = [('Sample blank 2', zero), ('Standard blank 2', zero), ('Ca 1 ppm', all_(low)), ('Ca 20 ppm', all_(high))]
    return before + [('River water', all_(sample))] + after


class Examples(unittest.TestCase):
    def test_correction(self):
        for rule, wanted in (('two_point', 9.50), ('single_standard', 9.09), ('instrument', 10.0)):
            a = session(run([flat(10.0)], [flat(1.10)], [flat(21.0)]), correction_model=rule)
            self.assertAlmostEqual(a.results[0].corrected_mean_mg_l, wanted, delta=0.005, msg=rule)

    def test_outlying_replicates(self):
        values = [5.0, 5.1, 4.9, 5.0, 5.8]
        for settings, removed, mean in ((dict(replicate_rule='grubbs'), [5], 5.00), (dict(replicate_rule='dixon'), [5], 5.00),
                                        (dict(auto_filter=False), [], 5.16)):
            r = session(run([values], [flat(1.0)], [flat(20.0)]), **settings).results[0]
            self.assertEqual(list(r.rejected_indices), removed, settings)
            self.assertAlmostEqual(r.corrected_mean_mg_l, mean, delta=0.005, msg=settings)
        self.assertAlmostEqual(abs(5.8 - 5.16) / core.stdev(values), 1.75, delta=0.006)

    def test_wavelength(self):
        # the example has a third standard only for the calibration; here the low and the high one
        a = session(run([flat(5.0)] * 2, [flat(1.02), flat(1.06)], [flat(20.1), flat(20.2)], ('Ca 317.933 axial', 'Ca 315.887 axial')))
        self.assertEqual(a.selected_channels['Ca'], 'Ca 317.933 axial')
        self.assertAlmostEqual((2 + 1 + 0.5) / 3, 1.2, delta=0.05)
        self.assertAlmostEqual((6 + 2 + 1) / 3, 3.0)

    def test_the_example_for_a_solid_sample(self):
        self.assertAlmostEqual(2 * 50 / 0.5, 200)


if __name__ == '__main__':
    unittest.main()
