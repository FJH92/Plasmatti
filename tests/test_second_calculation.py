"""The second calculation in the explanations does its own arithmetic and agrees with the engine."""
import inspect
import random
import unittest

from plasmatti_target import load

load()
from plasmatti import core, explanations  # noqa: E402


class SecondCalculationTest(unittest.TestCase):
    def test_does_not_call_the_engine_arithmetic(self):
        text = inspect.getsource(explanations)
        for name in ('core.dixon_test(', 'core.interpolate(', 'core.percent_rsd(', 'core.straddles_low_standard(',
                     'core.DIXON_Q95'):
            self.assertNotIn(name, text)

    def test_dixon_agrees_with_engine(self):
        rng = random.Random(7)
        cases = [[1.0, 1.0, 1.0, 1.0], [1.0, 2.0, 2.0, 3.0], [5.0, 5.1, 5.2, 9.0], [0.1, 3.0, 3.1, 3.2, 3.3]]
        for _ in range(3000):
            n = rng.randint(3, 11)
            cases.append([round(rng.gauss(10, 1), rng.choice((1, 2, 6))) for _ in range(n)])
        for values in cases:
            mine = explanations._q_test(values)
            engine = core.dixon_test(values)
            self.assertEqual(mine[0], engine[0], values)
            self.assertEqual(mine[3], engine[3], values)
            if engine[1] is not None:
                self.assertAlmostEqual(mine[1], engine[1], places=12)
                self.assertEqual(mine[2], engine[2])

    def test_rsd_interpolation_and_sides_agree(self):
        rng = random.Random(11)
        for _ in range(2000):
            values = [rng.uniform(-1, 10) for _ in range(rng.randint(1, 8))]
            a, b = explanations._rsd(values), core.percent_rsd(values)
            self.assertTrue(a == b or abs(a - b) <= 1e-9 * max(1.0, abs(b)))
            x0 = rng.randint(1, 50)
            x1 = x0 + rng.randint(1, 50)
            x = rng.randint(x0, x1)
            y0, y1 = rng.uniform(-5, 5), rng.uniform(-5, 5)
            self.assertAlmostEqual(explanations._between(x, x0, y0, x1, y1), core.interpolate(x, x0, y0, x1, y1),
                                   places=12)
            s_low = rng.uniform(0, 10)
            self.assertEqual(explanations._both_sides(values, s_low), core.straddles_low_standard(values, s_low))


if __name__ == '__main__':
    unittest.main()
