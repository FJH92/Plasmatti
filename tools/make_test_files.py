"""Writes the invented test files in the layouts of other instruments' software (tests/files/other_instruments).
No value comes from a real sample or laboratory. Usage: python tools/make_test_files.py OUT_DIR"""
import csv
import datetime
import random
import sys
import zipfile
from pathlib import Path

from binary_format_writer import contents, stored

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
rng = random.Random(20261217)

# true concentrations in the measured solutions, mg/L
SAMPLES = {
    'Tap water':       {'Ca': 32.0, 'Mg': 6.10, 'Na': 11.5, 'Zn': 0.042},
    'Mineral water':   {'Ca': 78.0, 'Mg': 21.4, 'Na': 18.2, 'Zn': 0.004},
    'River water':     {'Ca': 14.6, 'Mg': 3.25, 'Na': 6.80, 'Zn': 0.019},
    'Lake water':      {'Ca': 9.40, 'Mg': 2.05, 'Na': 4.10, 'Zn': 0.011},
    'Well water':      {'Ca': 54.0, 'Mg': 12.8, 'Na': 27.5, 'Zn': 0.085},
    'Rainwater':       {'Ca': 0.62, 'Mg': 0.09, 'Na': 0.48, 'Zn': 0.006},
    'Spring water':    {'Ca': 41.0, 'Mg': 8.70, 'Na': 9.30, 'Zn': 0.027},
    'Process water':   {'Ca': 5.20, 'Mg': 1.10, 'Na': 96.0, 'Zn': 0.310},
}
BLANK = {'Ca': 0.012, 'Mg': 0.003, 'Na': 0.020, 'Zn': 0.0008}
LINES = {'Ca': ('317.933', 'radial'), 'Mg': ('285.213', 'radial'), 'Na': ('589.592', 'radial'), 'Zn': ('213.857', 'axial')}
STANDARDS = {'Std 1': {'Ca': 1.0, 'Mg': 1.0, 'Na': 1.0, 'Zn': 0.1}, 'Std 2': {'Ca': 100.0, 'Mg': 25.0, 'Na': 100.0, 'Zn': 1.0}}


def measured(true, element, drift, rsd=0.6):
    """Three replicates as the instrument reports them: blank added, sensitivity drift, scatter."""
    value = (true + BLANK[element]) * drift
    return [value * (1 + rng.gauss(0, rsd / 100)) for _ in range(3)]


def plan(n_groups):
    """blank, standards, samples in groups, standards between and after the groups."""
    names = list(SAMPLES)
    per = len(names) // n_groups
    order = [('Blank', None)] + [(s, STANDARDS[s]) for s in STANDARDS]
    for g in range(n_groups):
        order += [(n, SAMPLES[n]) for n in names[g * per:(g + 1) * per]]
        order += [(s, STANDARDS[s]) for s in STANDARDS]
    return order


def drift_at(i, n):
    return 1.0 + 0.05 * i / max(1, n - 1)          # +5 % over the run


def fmt(x, n=5):
    return f'{x:.{n}g}'


# ---------------------------------------------------------------- Agilent ICP Expert (one row per solution and line)
def agilent():
    header = ('Label,Type,Date Time,Element,Element Label,Flags,Unadjusted Data,Concentration,Unit,Intensity,'
              'Concentration SD,Concentration %RSD,Weight,Volume,Dilution,Internal Standard,Replicates,'
              'Concentration Replicate 1,Concentration Replicate 2,Concentration Replicate 3\n')
    rows = []
    order = plan(2)
    # the instrument's own calibration: blank and standards as type BLK / STD (their nominal values are given)
    minute = 0
    for name, comp in [(s, STANDARDS[s]) for s in STANDARDS]:
        kind = 'STD'
        for el, (wl, view) in LINES.items():
            unit = 'ppb' if el == 'Zn' else 'ppm'
            k = 1000 if el == 'Zn' else 1
            c = 0.0 if comp is None else comp[el] * k
            rows.append(f'{name},{kind},17/12/2026 09:{minute:02d}:00,{el} {wl},{el} {view},,{fmt(c)},{fmt(c)},{unit},'
                        f'{rng.randint(10000, 900000)},-,-,-,-,-,Y (371.029 nm),3,{fmt(c)},{fmt(c)},{fmt(c)}\n')
        rows.append(f'{name},{kind},17/12/2026 09:{minute:02d}:00,Y 371.029,Y,,1,1,Ratio,500000,0,0,-,-,-,-,3,1,1,1\n')
        minute += 2
    for i, (name, comp) in enumerate(order):
        d = drift_at(i, len(order))
        kind = 'Sample'
        for el, (wl, view) in LINES.items():
            unit = 'ppb' if el == 'Zn' else 'ppm'
            k = 1000 if el == 'Zn' else 1
            reps = [x * k for x in measured(0.0 if comp is None else comp[el], el, d)]
            mean = sum(reps) / 3
            sd = (sum((x - mean) ** 2 for x in reps) / 2) ** 0.5
            rows.append(f'{name},{kind},17/12/2026 {9 + minute // 60:02d}:{minute % 60:02d}:00,{el} {wl},{el} {view},,'
                        f'{fmt(mean)},{fmt(mean)},{unit},{rng.randint(10000, 900000)},{fmt(sd, 3)},{fmt(100 * sd / mean, 3)},'
                        f'1,1,1,Y (371.029 nm),3,' + ','.join(fmt(x) for x in reps) + '\n')
        rows.append(f'{name},{kind},17/12/2026 {9 + minute // 60:02d}:{minute % 60:02d}:00,Y 371.029,Y,,1,1,Ratio,'
                    f'500000,0,0,-,-,-,-,3,1,1,1\n')
        minute += 2
    (OUT / 'Agilent ICP Expert export (invented).csv').write_text(header + ''.join(rows), encoding='utf-8')


# ---------------------------------------------------------------- Agilent ICP Expert worksheet (the raw file)
def agilent_worksheet():
    """The run of the Agilent export above, stored as a worksheet (.esws). Only the parts that Plasmatti reads are written."""
    with open(OUT / 'Agilent ICP Expert export (invented).csv', encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    reference = len(LINES)
    lines = [{'Id': i, 'ElementSymbol': el, 'Wavelength': {'value': float(wl)}, 'Label': f'{el} {view}',
              'ConditionSetID': 1 if view == 'axial' else 2, 'LineType': {'value__': 0},
              'InternalStandardElementWavelengthId': reference} for i, (el, (wl, view)) in enumerate(LINES.items())]
    lines.append({'Id': reference, 'ElementSymbol': 'Y', 'Wavelength': {'value': 371.029}, 'Label': 'Y', 'ConditionSetID': 1,
                  'LineType': {'value__': 1}, 'InternalStandardElementWavelengthId': None})
    parts = {'Method/MeasurementConditionSets': [{'ID': 1, 'ViewingMode': {'value__': 0}}, {'ID': 2, 'ViewingMode': {'value__': 1}}],
             'Method/Standards': [{'ElementName': el, 'UnitName': 'ppb' if el == 'Zn' else 'ppm'} for el in (*LINES, 'Y')],
             'Method/NewElementWavelengths': lines}
    defined, number = [], 0
    for start in range(0, len(rows), len(lines)):
        block = rows[start:start + len(lines)]
        key, standard = f'solution-{number}', block[0]['Type'] == 'STD'
        defined.append({'Key': key, 'Name': block[0]['Label'], 'Weight': 1.0, 'Volume': 1.0, 'Dilution': 1.0})
        measured_lines = []
        for i, r in enumerate(block):
            values = [float(r[f'Concentration Replicate {k}']) for k in (1, 2, 3)]
            measured_lines.append({
                'ElementWavelengthId': i, 'HasBeenMeasured': True, 'ConcentrationCalculator': {'average': float(r['Concentration'])},
                'Replicates': [{'IsIncluded': True, 'Concentration': v, 'ConcentrationPreWeightVolumeDilution': None,
                                'OverrangeFlag': {'value__': 100}} for v in values]})
        parts[f'ResultsNew/WithoutRecalc/Solutions/Solution{number}'] = {
            'SolutionDefinitionKey': key, 'SolutionKey': f'measurement-{number}', 'Solutiontype': {'value__': 3 if standard else 1}, 'Measurements': measured_lines,
            'MeasurementDate': datetime.datetime.strptime(block[0]['Date Time'], '%d/%m/%Y %H:%M:%S')}
        number += 1
    parts['Method/SampleSolutionDefinitions'] = defined
    with zipfile.ZipFile(OUT / 'Agilent ICP Expert worksheet (invented).esws', 'w', zipfile.ZIP_DEFLATED) as z:
        for name, value in parts.items():
            z.writestr(zipfile.ZipInfo(name, (2026, 12, 17, 9, 0, 0)), stored(value), zipfile.ZIP_DEFLATED)
        z.writestr(zipfile.ZipInfo('[Content_Types].xml', (2026, 12, 17, 9, 0, 0)), contents(parts), zipfile.ZIP_DEFLATED)


# ---------------------------------------------------------------- Thermo Qtegra LabBook (one row per solution)
def qtegra():
    labels = {el: f'{el} {wl} {{{100 + i}}} ({view.capitalize()})' for i, (el, (wl, view)) in enumerate(LINES.items())}
    els = list(LINES)
    q = ['', ''] + ['ExtCal.Average'] * 4 + ['ExtCal.STD'] * 4 + ['ExtCal.StandardConcentration'] * 4
    rows = [';'.join(q), ';' * (len(q) - 1), ';'.join(['', ''] + [labels[e] for e in els] * 3),
            ';'.join(['', ''] + ['Y (ppb)'] * 12)]
    order = []
    for g, names in enumerate([list(SAMPLES)[:4], list(SAMPLES)[4:]]):
        order += [('BLANK', None), ('STD 1', STANDARDS['Std 1']), ('STD 2', STANDARDS['Std 2'])]
        order += [(n, SAMPLES[n]) for n in names]
    order += [('BLANK', None), ('STD 1', STANDARDS['Std 1']), ('STD 2', STANDARDS['Std 2'])]
    for i, (name, comp) in enumerate(order):
        d = drift_at(i, len(order))
        means, sds, noms = [], [], []
        for el in els:
            reps = measured(0.0 if comp is None else comp[el], el, d)
            reps = [x - BLANK[el] * d for x in reps]               # Qtegra reports blank-subtracted values
            mean = sum(reps) / 3
            sd = (sum((x - mean) ** 2 for x in reps) / 2) ** 0.5
            means.append(fmt(1000 * mean))
            sds.append(fmt(1000 * sd, 3))
            noms.append(fmt(1000 * comp[el]) if comp is not None and name.startswith('STD') and i < 3 else '')
        rows.append(';'.join([str(i + 1), name] + means + sds + noms))
    (OUT / 'Thermo Qtegra LabBook export (invented).csv').write_text('\n'.join(rows) + '\n', encoding='utf-8')


# ---------------------------------------------------------------- Teledyne Leeman Prodigy (one row per replicate)
def prodigy():
    rows = ['Sample ID,Line,Conc.,Intensity,View,Stnd Conc,Units,Element']
    full = {'Ca': 'Calcium', 'Mg': 'Magnesium', 'Na': 'Sodium', 'Zn': 'Zinc'}
    order = [('BLANK', None), ('STD-LOW', STANDARDS['Std 1']), ('STD-HIGH', STANDARDS['Std 2'])]
    order += [(n, SAMPLES[n]) for n in SAMPLES] + [('STD-LOW', STANDARDS['Std 1']), ('STD-HIGH', STANDARDS['Std 2'])]
    for i, (name, comp) in enumerate(order):
        d = drift_at(i, len(order))
        reps = {el: measured(0.0 if comp is None else comp[el], el, d) for el in LINES}
        for r in range(3):
            for el, (wl, view) in LINES.items():
                nominal = fmt(comp[el]) if comp is not None and name.startswith('STD') and i < 3 else '-'
                rows.append(f'{name} - {r + 1}, {el} {wl},{fmt(reps[el][r])},{rng.randint(10000, 900000)}, '
                            f'{view.capitalize()},{nominal}, ppm, {full[el]}')
    (OUT / 'Teledyne Leeman Prodigy export (invented).csv').write_text('\n'.join(rows) + '\n', encoding='utf-8')


# ---------------------------------------------------------------- a plain table (one row per replicate, µg/L)
def generic():
    rows = ['Solution Label,Rack:Tube,Element,Plasma View,Replicate,Soln Conc,Unit,Std Conc']
    order = plan(1)
    for i, (name, comp) in enumerate(order):
        d = drift_at(i, len(order))
        for el, (wl, view) in LINES.items():
            reps = measured(0.0 if comp is None else comp[el], el, d)
            nominal = fmt(1000 * comp[el]) if comp is not None and name.startswith('Std') and i < 3 else ''
            for r, x in enumerate(reps):
                rows.append(f'{name},1:{i + 1},{el} {wl} nm,{view.capitalize()},{r + 1},{fmt(1000 * x)},µg/L,{nominal}')
    (OUT / 'Table with one row per replicate (invented).csv').write_text('\n'.join(rows) + '\n', encoding='utf-8')


ABOUT = """TEST FILES - INVENTED, NOT REAL MEASUREMENTS

These files were made up for testing Plasmatti. No value comes from a real sample or laboratory.
Each file is written in the layout of another instrument's software, so it goes through the same import as a
real file of that software. The names of the software are used only to describe the layouts.

All five files hold the same invented run: Ca 317.933 and Mg 285.213 and Na 589.592 radial, Zn 213.857 axial;
eight water samples; standards of 1 and 100 mg/L for Ca and Na, 1 and 25 mg/L for Mg, 0.1 and 1 mg/L for Zn.
The instrument's sensitivity drifts by +5 % during the run, and each sample has three replicates.

- Agilent ICP Expert export: one row per solution and line, the replicates in columns, Zn in ppb (converted to
  mg/L). The instrument's calibration solutions (type STD) give the standard concentrations; measured again as
  samples, the same names are used as standards. One blank at the start of the run; standards after every four
  samples. The internal standard rows (unit "Ratio") are left out.
- Agilent ICP Expert worksheet: the same measurements as in the export above, in the layout of the instrument's own
  raw file (.esws), which Plasmatti reads without an export.
- Thermo Qtegra LabBook export: one row per solution, the lines in columns (average, SD and standard concentration),
  values in ppb, already blank-subtracted by the software. Blank and standards before, between and after the
  samples.
- Teledyne Leeman Prodigy export: one row per replicate ("name - 1", "name - 2", "name - 3"); the rows of each
  solution are joined into one measurement.
- Table with one row per replicate: a plain table in µg/L, with the view and the standard concentrations in their
  own columns.

What to look for: Plasmatti finds the blank, the standards and the samples by their names, reads the units, and
corrects each sample with the standards nearest before and after it. The results agree with the invented true
values below within about 1 %, although the instrument drifted by 5 %. Plasmatti shows the import notes of each file.

Invented true values in the measured solutions (mg/L):
{TABLE}"""


if __name__ == '__main__':
    agilent()
    agilent_worksheet()
    qtegra()
    prodigy()
    generic()
    table = '\n'.join(f'  {n:<15}' + '  '.join(f'{el} {v:g}' for el, v in c.items()) for n, c in SAMPLES.items())
    (OUT / 'ABOUT.txt').write_text(ABOUT.replace('{TABLE}', table + '\n'), encoding='utf-8')
    print('\n'.join(sorted(p.name for p in OUT.iterdir())))
