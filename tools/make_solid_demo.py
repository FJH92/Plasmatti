"""Writes the measurement file and the dissolution file of the solid demo (invented data).

    python tools/make_solid_demo.py

The invented mass fractions below are close to typical values for such materials. Each sample is dissolved and filled up to
50 mL, and the digests with high concentrations are also diluted 1:20. The readings are calculated backwards from these
values, with blanks, a drift of the instrument and scatter between the replicates. The same numbers are written every time.
"""
import csv
import random
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
LIQUID = HERE / 'src' / 'plasmatti' / 'data' / 'demo' / 'Water samples.csv'      # gives the wavelengths and the scatter of the blanks
OUT = HERE / 'src' / 'plasmatti' / 'data' / 'demo_solid'
VOLUME_ML = 50.0
# name: (mass in g, moisture in %, mg/kg of each element in the sample as weighed)
MATERIALS = {
    'Spinach leaves': (0.5046, 4.1, dict(Ca=15100, Cu=12.0, Fe=268, K=28800, Mg=8850, Na=18100, Pb=0.21, Zn=81.5)),
    'Wheat flour': (0.5112, 10.8, dict(Ca=188, Cu=2.05, Fe=14.2, K=1320, Mg=402, Na=6.5, Pb=0.02, Zn=11.7)),
    'Rice': (0.5090, 11.5, dict(Ca=108, Cu=2.40, Fe=7.4, K=1270, Mg=555, Na=6.8, Pb=0.01, Zn=19.3)),
    'Garden soil': (0.2503, 2.3, dict(Ca=8100, Cu=24.6, Fe=21900, K=3050, Mg=5020, Na=246, Pb=31.0, Zn=91.0)),
    'Lake sediment': (0.2498, 3.0, dict(Ca=12200, Cu=39.5, Fe=34800, K=4480, Mg=8460, Na=405, Pb=54.0, Zn=178)),
    'Fish meal': (0.5021, 7.6, dict(Ca=37800, Cu=8.1, Fe=252, K=9450, Mg=2280, Na=10400, Pb=0.30, Zn=90.5)),
}
DILUTED = {'Spinach leaves': 20, 'Garden soil': 20, 'Lake sediment': 20, 'Fish meal': 20}
# at these sensitive wavelengths the calibration of the invented instrument is better than at the others
GOOD = {'Ca 317.933 axial', 'Cu 327.393 axial', 'Fe 238.204 axial', 'K 766.490 axial', 'Mg 285.213 axial', 'Na 589.592 axial',
        'Pb 220.353 axial', 'Zn 213.857 axial'}
STANDARD = 'Ca+Cu+Fe+K+Mg+Na+Pb+Zn {} ppm'
REPLICATES = 5


def run_order():
    """[(name, concentration of an element in mg/L)]: blanks and standards before and after the samples."""
    def digest(name, dilution):
        mass, _, content = MATERIALS[name]
        return lambda element: content[element] * mass / VOLUME_ML / dilution
    zero, low, high = (lambda element: 0.0), (lambda element: 1.0), (lambda element: 20.0)
    samples = []
    for name in MATERIALS:
        samples.append((name, digest(name, 1), 'digest'))
        if name in DILUTED:
            samples.append((f'{name} 1:{DILUTED[name]}', digest(name, DILUTED[name]), 'digest'))
    before = [('Standard blank 1', zero, 'acid'), (STANDARD.format(1), low, 'acid'), (STANDARD.format(20), high, 'acid'), ('Blank 1', zero, 'digest')]
    after = [('Blank 2', zero, 'digest'), ('Standard blank 2', zero, 'acid'), (STANDARD.format(1), low, 'acid'), (STANDARD.format(20), high, 'acid')]
    return before + samples + after


def main():
    with open(LIQUID, encoding='utf-8', newline='') as f:
        blanks = {r['channel']: r for r in csv.DictReader(f) if r['sequence'] == '1'}
    rng = random.Random(20260211)
    order = run_order()
    rows = []
    for channel, blank in sorted(blanks.items()):
        element = channel.split()[0]
        scatter = float(blank['sd_mg_l'] or 0)
        zero = abs(float(blank['mean_mg_l'] or 0))
        error = rng.uniform(0.002, 0.008) if channel in GOOD else rng.uniform(0.02, 0.04)
        slope = 1 + rng.choice((-1, 1)) * error                 # the calibration of the instrument is not perfect
        drift = rng.uniform(0.008, 0.020)                       # and the instrument changes during the run
        acid = {'acid': zero, 'digest': 1.6 * zero}             # the digestion acid is a little less clean
        for n, (name, concentration, kind) in enumerate(order, start=1):
            c = concentration(element)
            true = c * slope * (1 + drift * (n - 1) / (len(order) - 1)) + acid[kind]
            values = [rng.gauss(true, (scatter ** 2 + (rng.uniform(0.003, 0.008) * c) ** 2) ** 0.5) for _ in range(REPLICATES)]
            if (name, element) == ('Rice', 'Zn'):
                values[3] = true * 1.11                         # one wrong replicate, for example a bubble
            rows.append([n, n, name, channel] + [f'{x:.4g}' for x in values]
                        + [f'{statistics.mean(values):.4g}', f'{statistics.stdev(values):.4g}', ''])
    rows.sort(key=lambda r: (r[0], r[3]))
    with open(OUT / 'Digested samples.csv', 'w', encoding='utf-8', newline='') as f:
        out = csv.writer(f, lineterminator='\n')
        out.writerow(['sequence', 'position', 'sample_id', 'channel'] + [f'rep{i}' for i in range(1, REPLICATES + 1)]
                     + ['mean_mg_l', 'sd_mg_l', 'instrument_error'])
        out.writerows(rows)
    with open(OUT / 'Dissolution file.csv', 'w', encoding='utf-8', newline='') as f:
        out = csv.writer(f, lineterminator='\n')
        out.writerow(['Dissolution of the demo samples (invented)', '', '', ''])
        out.writerow(['Microwave digestion with 8 mL HNO3 and 2 mL H2O2', 'to 50 mL', '', ''])
        out.writerow(['', '', '', ''])
        out.writerow(['Sample', 'Mass (g)', 'Moisture (%)', 'Vessel'])
        for i, (name, (mass, moisture, _)) in enumerate(MATERIALS.items(), start=1):
            out.writerow([name, f'{mass:.4f}', moisture, i])
        out.writerow(['Blank', 'xxx', '', len(MATERIALS) + 1])


if __name__ == '__main__':
    main()
