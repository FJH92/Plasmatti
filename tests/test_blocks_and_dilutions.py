"""Blocks of samples with their own blanks, and the same sample measured at more than one dilution.
Invented data only."""
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
from plasmatti_target import load

P, COMMAND, COMMAND_ENV = load()


def result(seq, name, element, value, dilution, *, flags=(), marks=(), solution=None):
    return P.Result(
        sequence=seq, position=seq, sample_id=name, report_name=name, element=element, channel=f'{element} 300.000 axial',
        original_mean=0.0, corrected_mean_mg_l=solution if solution is not None else value / dilution,
        corrected_sd_mg_l=0.0, report_value=value, report_sd=0.0, units='mg/L', reported=f'{value:g}', sd_display='0',
        dl=0.01, rsd_initial=1.0, rsd_final=1.0, n_initial=3, n_kept=3, kept_indices=[1, 2, 3], rejected_indices=[],
        raw_replicates=[], corrected_replicates_mg_l=[], blank=0.0, standard_factor=1.0, standard_level=20.0,
        applied_dilution=dilution, status='OK', flags=list(flags), marks=list(marks),
        category=P.result_category(list(flags)))


class Context:
    """The standards of every element: 1 and 20 mg/L; every wavelength has a limit of 0.01 mg/L."""
    class project:
        settings = P.RunSettings()
        channels = {f'{el} 300.000 axial': P.ChannelSetting(f'{el} 300.000 axial', dl_mg_l=0.01) for el in ('Ca', 'K')}

    def standards(self, element, channel):
        return {1.0: None, 20.0: None}


class DilutionMark(unittest.TestCase):
    def test_marks(self):
        self.assertEqual(P.dilution_mark('Soil 4 100x'), ('Soil 4', 100.0))
        self.assertEqual(P.dilution_mark('Wash 1 1:10'), ('Wash 1', 10.0))
        self.assertEqual(P.dilution_mark('A (10x)'), ('A', 10.0))
        self.assertEqual(P.dilution_mark('Run 2 x5'), ('Run 2', 5.0))
        for name in ('K382', 'MgCl2 1:2 HNO3+H2O2', '100x', 'Sample 1x', 'Smelt 15 + H2O2', 'AB012345 (Ca) 20 ppm'):
            self.assertIsNone(P.dilution_mark(name)[1], name)

    def test_suggestion_and_blank_names(self):
        self.assertEqual(P.dilution_suggestion('Soil 4 20x'), 20.0)
        self.assertEqual(P.dilution_suggestion('Soil 4 1:20'), 20.0)
        self.assertEqual(P.classify_label('Blank 1 100x')[0], 'Sample blank')
        self.assertEqual(P.classify_label('Blank 2 100x')[0], 'Sample blank')
        self.assertEqual(P._diss_base_name('Soil 4 100x'), 'Soil 4')


class Blocks(unittest.TestCase):
    def assignments(self, roles):
        return {i: P.Assignment(sequence=i, position=i, sample_id=f'm{i}', role=r) for i, r in enumerate(roles, 1)}

    def test_two_blocks_each_with_its_own_blanks(self):
        a = self.assignments(['Standard blank', 'Standard', 'Sample blank', 'Sample', 'Sample', 'Sample blank', 'Ignore',
                              'Sample blank', 'Sample', 'Sample', 'Sample blank', 'Standard blank', 'Standard'])
        blocks = P.sample_blocks(a)
        self.assertEqual([(b['before'], b['after'], b['samples']) for b in blocks],
                         [(3, 6, [4, 5]), (8, 11, [9, 10])])
        self.assertEqual(P._bracket_samples(a, 9, ('Sample blank', 'Both blanks')), (8, 11))
        self.assertEqual(P._bracket_samples(a, 5, ('Sample blank', 'Both blanks')), (3, 6))

    def test_the_question_names_each_block_and_its_blanks(self):
        a = self.assignments(['Sample blank', 'Sample', 'Sample blank', 'Sample blank', 'Sample', 'Sample blank'])
        text = P._blocks_question(type('Project', (), {'assignments': a})(), P.sample_blocks(a))
        self.assertTrue(text.startswith('Were the samples measured in 2 blocks?'))
        self.assertIn('Block 1: m2 (sample blanks: "m1" (measurement 1, position 1) and "m3" (measurement 3, position 3))', text)
        self.assertIn('Block 2: m5 (sample blanks: "m4" (measurement 4, position 4) and "m6" (measurement 6, position 6))', text)

    def test_a_rinse_inside_a_block_does_not_split_it(self):
        a = self.assignments(['Sample blank', 'Sample', 'Ignore', 'Sample', 'Sample blank'])
        self.assertEqual(P.sample_blocks(a), [{'before': 1, 'after': 5, 'samples': [2, 4]}])


class DilutionChoice(unittest.TestCase):
    def run_choice(self, results):
        an = P.Analysis(results=results)
        P._dilution_choice(an, Context())
        return an

    def test_inside_the_range_least_diluted_and_agreeing(self):
        a = result(1, 'Soil 4', 'Ca', 10.0, 1)
        b = result(2, 'Soil 4 10x', 'Ca', 10.5, 10)
        self.run_choice([a, b])
        self.assertTrue(a.dilution_used)
        self.assertFalse(b.dilution_used)
        self.assertNotIn('DILUTIONS_DIFFER', a.flags)
        self.assertIn('RECOMMENDED', a.marks)
        self.assertNotIn('RECOMMENDED', b.marks)
        self.assertIn('It agrees within 10 % with Soil 4 10x (dilution 10)', a.dilution_note)

    def test_two_dilutions_that_disagree_need_attention(self):
        a = result(1, 'Soil 4', 'Ca', 10.0, 1)
        b = result(2, 'Soil 4 10x', 'Ca', 12.0, 10)
        self.run_choice([a, b])
        self.assertTrue(b.dilution_used)            # the more diluted one: a matrix is weaker in it
        self.assertIn('DILUTIONS_DIFFER', b.flags)
        self.assertEqual(b.category, 'attention')
        self.assertIn(P.NOT_CHECKED_START, b.dilution_note)

    def test_the_comparison_goes_on_until_two_agree(self):
        rs = [result(1, 'Soil 4', 'Ca', 10.0, 1), result(2, 'Soil 4 10x', 'Ca', 12.0, 10),
              result(3, 'Soil 4 20x', 'Ca', 12.2, 20), result(4, 'Soil 4 50x', 'Ca', 12.1, 50)]
        self.run_choice(rs)
        self.assertEqual([r.dilution_used for r in rs], [False, True, False, False])
        self.assertIn('It agrees within 10 % with Soil 4 20x', rs[1].dilution_note)
        self.assertIn('DILUTIONS_DIFFER', rs[1].flags)      # the undiluted one still differs

    def test_a_reading_near_the_limit_cannot_check(self):
        a = result(1, 'Soil 4', 'Ca', 10.0, 1)
        b = result(2, 'Soil 4 100x', 'Ca', 13.0, 100)      # 13 times the limit of 0.01 mg/L
        self.run_choice([a, b])
        self.assertTrue(a.dilution_used)
        self.assertNotIn('DILUTIONS_DIFFER', a.flags)
        self.assertIn('Not checked with another dilution: Soil 4 100x (dilution 100) reads less than 25 times the limit',
                      a.dilution_note)

    def test_above_the_range_undiluted_uses_the_diluted(self):
        a = result(1, 'Soil 4', 'K', 2500.0, 1, marks=['ABOVE_RANGE'])
        b = result(2, 'Soil 4 100x', 'K', 1560.0, 100)
        self.run_choice([a, b])
        self.assertTrue(b.dilution_used)
        self.assertFalse(a.dilution_used)

    def test_below_the_limit_diluted_uses_the_undiluted(self):
        a = result(1, 'Soil 4', 'Ca', 1.1, 1)
        b = result(2, 'Soil 4 100x', 'Ca', 0.5, 100, flags=['BELOW_LOQ'])
        self.run_choice([a, b])
        self.assertTrue(a.dilution_used)

    def test_both_above_the_range_nearest_to_the_highest_standard(self):
        a = result(1, 'Soil 4', 'K', 1900.0, 1, marks=['ABOVE_RANGE'])
        b = result(2, 'Soil 4 100x', 'K', 2470.0, 100, marks=['ABOVE_RANGE'])
        self.run_choice([a, b])
        self.assertTrue(b.dilution_used)            # 24.7 mg/L is nearer to 20 mg/L than 1900 mg/L

    def test_least_diluted_below_the_limit_gets_the_star(self):
        a = result(1, 'Soil 4', 'Ca', 0.005, 1, flags=['BELOW_LOQ'])
        b = result(2, 'Soil 4 10x', 'Ca', 0.15, 10)         # 1.5 times the limit in the solution
        self.run_choice([a, b])
        self.assertTrue(a.dilution_used)
        self.assertIn('RECOMMENDED', a.marks)
        self.assertNotIn('RECOMMENDED', b.marks)
        self.assertNotIn('DILUTIONS_DIFFER', a.flags)
        c = result(3, 'Soil 5', 'Ca', 0.005, 1, flags=['BELOW_LOQ'])
        d = result(4, 'Soil 5 10x', 'Ca', 50.0, 10)         # 500 times the limit: something is wrong
        self.run_choice([c, d])
        self.assertTrue(c.dilution_used)
        self.assertIn('DILUTIONS_DIFFER', c.flags)
        self.assertEqual(c.category, 'attention')

    def test_both_below_the_limit_least_diluted(self):
        a = result(1, 'Soil 4', 'Ca', 0.3, 1, flags=['BELOW_LOQ'])
        b = result(2, 'Soil 4 100x', 'Ca', 30.0, 100, flags=['BELOW_LOQ'])
        self.run_choice([a, b])
        self.assertTrue(a.dilution_used)

    def test_every_dilution_is_reported_with_a_star_on_one(self):
        rs = [result(1, 'Soil 4', 'Ca', 10.0, 1), result(1, 'Soil 4', 'K', 2500.0, 1, marks=['ABOVE_RANGE']),
              result(2, 'Soil 4 100x', 'Ca', 10.2, 100), result(2, 'Soil 4 100x', 'K', 1560.0, 100),
              result(3, 'Soil 5', 'Ca', 7.0, 1), result(3, 'Soil 5', 'K', 9.0, 1)]
        an = self.run_choice(rs)
        order, rows = P.report_rows(an)
        self.assertEqual(order, [(1, 'Soil 4'), (2, 'Soil 4 100x'), (3, 'Soil 5')])
        stars = {(name, el) for (_, name), row in rows.items() for el, r in row.items() if '\u2605' in P.mark_symbols(r)}
        self.assertEqual(stars, {('Soil 4', 'Ca'), ('Soil 4 100x', 'K')})
        self.assertIn('not checked with another dilution: Soil 4 (Ca, K)', ' '.join(P.dilution_lines(an)))

    def test_same_name_measured_twice_is_not_a_dilution_pair(self):
        rs = [result(1, 'Soil 4', 'Ca', 10.0, 1), result(2, 'Soil 4', 'Ca', 11.0, 1)]
        self.assertEqual(P.dilution_groups(rs), {})
        self.run_choice(rs)
        self.assertTrue(all(r.dilution_used is None for r in rs))

    def test_marked_names_with_the_same_dilution_are_left_alone(self):
        rs = [result(1, 'Soil 4 10x', 'Ca', 10.0, 1), result(2, 'Soil 4 20x', 'Ca', 11.0, 1)]
        self.assertEqual(P.dilution_groups(rs), {})       # dilutions not entered yet: nothing is chosen


if __name__ == '__main__':
    unittest.main()
