"""Grubbs' test as the second rule for outlying replicates: critical values, agreement with the second calculation,
and a full run of the demonstration session."""
import random
import unittest

from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()
from plasmatti import core, explanations  # noqa: E402


class GrubbsTest(unittest.TestCase):
    def test_critical_values_match_the_independent_table(self):
        # the engine computes G_crit from its own t distribution; the explanations hold a separately computed table
        for n, value in explanations._G95.items():
            self.assertAlmostEqual(core.grubbs_critical(n), value, delta=6e-4, msg=n)

    def test_known_values(self):
        # two-sided 5 % values of published tables
        self.assertAlmostEqual(core.grubbs_critical(5), 1.715, places=3)
        self.assertAlmostEqual(core.grubbs_critical(10), 2.290, places=3)

    def test_finds_an_obvious_outlier_and_keeps_normal_data(self):
        idx, g, crit, side = core.grubbs_test([5.0, 5.1, 5.2, 5.1, 9.0])
        self.assertEqual((idx, side), (4, 'largest'))
        self.assertGreater(g, crit)
        self.assertIsNone(core.grubbs_test([5.0, 5.1, 5.2, 5.1, 5.15])[0])
        self.assertEqual(core.grubbs_test([1.0, 1.0, 1.0, 1.0])[:2], (None, 0.0))
        self.assertIsNone(core.grubbs_test([1.0, 2.0])[1])

    def test_engine_and_second_calculation_agree(self):
        rng = random.Random(3)
        cases = [[5.0, 5.1, 5.2, 5.1, 9.0], [0.1, 3.0, 3.1, 3.2, 3.3]]
        for _ in range(3000):
            n = rng.randint(3, 12)
            cases.append([round(rng.gauss(10, 1), rng.choice((1, 2, 6))) for _ in range(n)])
        for values in cases:
            mine = explanations._g_test(values)
            engine = core.grubbs_test(values)
            self.assertEqual(mine[3], engine[3], values)
            if engine[1] is None:
                continue
            self.assertAlmostEqual(mine[1], engine[1], places=12)
            if abs(engine[1] - engine[2]) > 1e-3:      # away from the rounding of the table
                self.assertEqual(mine[0], engine[0], values)

    def test_demo_session_with_grubbs(self):
        project = P.load_demo(prepared=True)
        project.settings.replicate_rule = 'grubbs'
        analysis = P.analyze_identified(project)
        self.assertTrue(analysis.results)
        removed = [r for r in analysis.results if r.rejected_indices]
        for r in removed:
            self.assertTrue(any(n.startswith("Grubbs' test (95 %) removed replicate") for n in r.notes), r.notes)
            self.assertFalse(any('Dixon' in n for n in r.notes))
        text, checks = explanations.calculation_text(project, analysis)
        self.assertEqual([c for c in checks if c], [], 'the second calculation disagrees with the engine')
        self.assertIn("Grubbs' test at 95 %", text)

    def test_unknown_rule_is_refused(self):
        project = P.load_demo(prepared=True)
        project.settings.replicate_rule = 'chauvenet'
        with self.assertRaises(ValueError):
            P.analyze_identified(project)


if __name__ == '__main__':
    unittest.main()
