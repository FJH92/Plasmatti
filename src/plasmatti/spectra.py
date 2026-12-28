"""Spectra of the instrument database: integration windows and recalculated wavelengths."""
from __future__ import annotations

from collections import defaultdict
import datetime as _dt
import hashlib
import math
import struct

from . import calibration
from . import core
from . import winlab_db


def _nominal_wavelength(channel):
    try:
        return float(core.split_channel(channel)[1])
    except (ValueError, TypeError):
        return None


def _same_grid(grid, start, step):
    """True when a spectrum starts at the same wavelength with the same step as the grid (to far below one point)."""
    try:
        return abs(float(start) - float(grid['start'])) <= 1e-6 * abs(float(grid['step'])) \
            and abs(float(step) - float(grid['step'])) <= 1e-9 * abs(float(grid['step']))
    except (TypeError, ValueError):
        return False


def _unit_factor(m):
    """Calibration units to sample units, as the instrument converted this measurement (None when it is not in mg/L)."""
    cc, cs = m.get('ConcInCalibUnits'), m.get('ConcInSampUnits')
    if not m.get('CalibUnits') == m.get('SampleUnits') == 'mg/L':
        return None
    return cs / cc if cc and cs is not None and math.isfinite(cc) and math.isfinite(cs) else 1.0


def instrument_spectra(path, key):
    """The emission spectra of one day of the instrument database: {wavelength: {'start', 'step', 'points',
    'spectra': list of spectra}}, one grid per wavelength. Each spectrum: measurement, mean (the instrument's MeanIndex),
    replicate, sample type (0 sample, 101 calibration blank, 1..n calibration standard), name, the values,
    and the instrument's net intensity. Measurements that saturated before the reading have no spectrum."""
    out = {}
    replicates = defaultdict(int)                # the replicates that the instrument measured, also without a spectrum
    with winlab_db.AccessDatabase(path) as db:
        means = {m['MeanIndex']: m for m in db.rows('Mean', key, columns=['ResultIndex', 'SampleIndex', 'MeanIndex', 'AnalyteName',
                                                                          'CalibCurveIndex', 'ConcInCalibUnits', 'ConcInSampUnits',
                                                                          'CalibUnits', 'SampleUnits'])}
        samples = {s['SampleIndex']: s for s in db.rows('Sampinfo', key, columns=['ResultIndex', 'SampleIndex', 'SampleType', 'SampleID'])}
        for r in db.rows('Repl', key, binary=True,
                         columns=['ResultIndex', 'SampleIndex', 'MeanIndex', 'ReplicateNumber', 'NetIntensityOrAbsorbance',
                                  'StartingWavelength', 'WavelengthIncrement', 'PointsInSpectralData', 'SpectralData']):
            n, data, m = r.get('PointsInSpectralData') or 0, r.get('SpectralData'), means.get(r['MeanIndex'])
            replicates[r['MeanIndex']] += 1
            if not n or not data or len(data) < 8 * n or m is None:
                continue
            channel = ' '.join(str(m['AnalyteName'] or '').split())
            grid = out.setdefault(channel, {'start': r['StartingWavelength'], 'step': r['WavelengthIncrement'], 'points': n,
                                            'nominal': _nominal_wavelength(channel), 'spectra': []})
            if n != grid['points'] or not _same_grid(grid, r['StartingWavelength'], r['WavelengthIncrement']):
                # another wavelength grid: the same point would be another wavelength, so the spectrum is left out
                # (Apply then refuses, because that measurement has no spectrum) (V3)
                grid['other_grid'] = grid.get('other_grid', 0) + 1
                continue
            s = samples.get(r['SampleIndex'], {})
            grid['spectra'].append({'factor': _unit_factor(m), 'measurement': r['SampleIndex'], 'mean': r['MeanIndex'], 'replicate': r['ReplicateNumber'],
                                    'type': s.get('SampleType'), 'name': s.get('SampleID') or '',
                                    'curve': m.get('CalibCurveIndex'), 'instrument_conc': m.get('ConcInCalibUnits'),
                                    'net': r.get('NetIntensityOrAbsorbance'),
                                    'values': list(struct.unpack(f'<{n}d', data[:8 * n]))})
        for c in db.rows('Ccstds', key, columns=['ResultIndex', 'CalibCurveIndex', 'MeanIndex', 'Concentration', 'UseThisStandard']):
            m = means.get(c['MeanIndex'])
            if m is not None:
                grid = out.get(' '.join(str(m['AnalyteName'] or '').split()))
                if grid is not None:
                    grid.setdefault('standards', []).append({'mean': c['MeanIndex'], 'curve': c['CalibCurveIndex'],
                                                             'conc': c['Concentration'], 'used': bool(c['UseThisStandard']),
                                                             'replicates': replicates[c['MeanIndex']]})
        # A calibration stored again later in the day with no standards of its own and exactly the same line is a
        # copy of the earlier one (seen on one day of 2026: the same coefficients stored three times). Its samples
        # are worked out with the copied calibration's refitted line: {copy: calibration with standards}.
        coefficients = defaultdict(dict)
        for c in db.rows('Ccurves', key, columns=['ResultIndex', 'CalibCurveIndex', 'AnalyteName', 'K1', 'K2']):
            coefficients[' '.join(str(c['AnalyteName'] or '').split())][c['CalibCurveIndex']] = (c['K1'], c['K2'])
        for channel, grid in out.items():
            own = {s['curve'] for s in grid.get('standards', [])}
            known = coefficients.get(channel, {})
            for curve in {sp['curve'] for sp in grid['spectra']} - own:
                line = known.get(curve)
                same = sorted(c for c in own if line is not None and known.get(c) == line)
                if same:
                    grid.setdefault('copies', {})[curve] = same[0]
    for grid in out.values():
        grid['spectra'].sort(key=lambda s: (s['measurement'], s['replicate'] or 0))
    return out


def spectrum_value(values, x):
    """The spectrum at position x (in points, may lie between two points): straight line between the points."""
    n = len(values)
    x = min(max(float(x), 0.0), n - 1.0)
    i = min(int(math.floor(x)), n - 2) if n > 1 else 0
    f = x - i
    return values[i] if n == 1 else values[i] * (1 - f) + values[i + 1] * f


def window_net(values, window):
    """Net intensity of one spectrum in a window: the points from 'start' to 'end' above the straight background
    line through the spectrum at 'left' and 'right'. Positions are in points and may lie between two points
    (the user can drag them): each point counts for the part of its width (one point) inside the window, so a
    window on whole points is the plain sum of those points and moving an end by 0.1 point changes the area
    by a tenth of that point."""
    a, b, left, right = (float(window[k]) for k in ('start', 'end', 'left', 'right'))
    y0, y1 = spectrum_value(values, left), spectrum_value(values, right)
    def base(i):
        return y0 if right == left else y0 + (y1 - y0) * (i - left) / (right - left)
    lo, hi = a - 0.5, b + 0.5
    total = 0.0
    for i in range(max(0, int(math.floor(lo))), min(len(values) - 1, int(math.ceil(hi))) + 1):
        share = min(hi, i + 0.5) - max(lo, i - 0.5)
        if share > 0:
            total += share * (values[i] - base(i))
    return total


def found_window(grid):
    """Start and end found from the spectra: on the mean spectrum of the
    calibration standards, the peak nearest the nominal wavelength is followed down both sides until it reaches
    the background (within 3 noise levels) or a valley before a neighboring peak; the background points are the
    next point beyond each end that lies on the background. Returns a window or None. A proposal only."""
    n = grid['points']
    stds = [x for x in grid.get('standards', []) if x['used'] and x['conc']]
    means = {x['mean'] for x in stds}
    reference = [s for s in grid['spectra'] if s['mean'] in means] or grid['spectra']
    if not reference or n < 5:
        return None
    v = [sum(s['values'][i] for s in reference) / len(reference) for i in range(n)]
    nominal = grid.get('nominal')
    center = round((nominal - grid['start']) / grid['step']) if nominal and grid['step'] else n // 2
    near = [i for i in range(max(1, center - 3), min(n - 1, center + 4))] or list(range(1, n - 1))
    apex = max(near, key=lambda i: v[i])
    # background and noise from the lowest half of the points: a straight line and the scatter around it
    low = sorted(range(n), key=lambda i: v[i])[:max(3, n // 2)]
    mx = sum(low) / len(low)
    my = sum(v[i] for i in low) / len(low)
    sxx = sum((i - mx) ** 2 for i in low)
    slope = sum((i - mx) * (v[i] - my) for i in low) / sxx if sxx else 0.0
    base = lambda i: my + slope * (i - mx)
    resid = sorted(abs(v[i] - base(i)) for i in low)
    noise = max(1.4826 * resid[len(resid) // 2], 1e-9 * max(abs(x) for x in v), 1e-12)
    if v[apex] - base(apex) <= 3 * noise:
        return None
    def edge(direction):
        i = apex
        while 0 < i + direction < n - 1:
            nxt = i + direction
            if v[nxt] - base(nxt) <= 3 * noise or v[nxt] > v[i]:   # background reached, or a valley
                break
            i = nxt
        return i
    a, b = edge(-1), edge(1)
    left, right = max(0, a - 1), min(n - 1, b + 1)
    if left >= a:
        a = left + 1
    if right <= b:
        b = right - 1
    if a > b:
        return None
    return {'start': a, 'end': b, 'left': left, 'right': right}


POOR_CALIBRATION_R = 0.995     # the Instrument calibration tab marks a line below this r


def calibration_check(curve, tolerance_pct=10.0):
    """A check of the instrument's calibration line at one wavelength. Every standard that was used is calculated from the
    line (concentration and recovery). 'flags' are sentences about real problems: standards that the instrument did not
    use, a correlation coefficient below POOR_CALIBRATION_R, and standards that are more than tolerance_pct wrong.
    'few' is the number of standards above zero when it is less than three. Information only.
    'no_line': the instrument stored no line, because the intensity does not increase with the concentration; it then
    reports 0 for every measurement at this wavelength, which Plasmatti never turns into a result."""
    pts = [p for p in curve.get('points', []) if p['used'] and p['conc'] is not None and p['intensity'] is not None]
    out = {'rows': [], 'flags': [], 'no_line': False, 'few': None}
    a, b = curve.get('intercept'), curve.get('slope')
    r = curve.get('r')
    left = curve.get('left_out') or []
    if left:
        out['flags'].append('The instrument did not use ' + ' and '.join(f'{x["name"]} ({x["message"]})' for x in left) + '.')
    if curve.get('linear') and pts and not b:
        out['no_line'] = True
        out['flags'].insert(0, 'The intensity does not increase with the concentration'
                            + (f' (r = {r:.4f})' if r is not None else '') + '.')
        out['rows'] = [{'conc': p['conc'], 'intensity': p['intensity'], 'back': None, 'recovery': None, 'flags': [], 'on_line': False} for p in pts]
        return out
    if not pts or a is None or not b:
        return out
    if r is not None and r < POOR_CALIBRATION_R:
        out['flags'].append(f'The correlation coefficient (r) is below {POOR_CALIBRATION_R}.')
    def fit(sub):
        mx = sum(p['conc'] for p in sub) / len(sub)
        my = sum(p['intensity'] for p in sub) / len(sub)
        sxx = sum((p['conc'] - mx) ** 2 for p in sub)
        if not sxx:
            return None
        s = sum((p['conc'] - mx) * (p['intensity'] - my) for p in sub) / sxx
        return my - s * mx, s
    # The points the instrument's line was fitted on: with or without the calibration blank, whichever refit
    # comes closer to the stored slope (the stored blank intensity is not always on the line).
    nonzero = [p for p in pts if p['conc']]
    choices = [x for x in (pts, nonzero) if len(x) >= 2 and fit(x)]
    if not choices:
        return out
    fitted = min(choices, key=lambda x: abs(fit(x)[1] - b))
    out['blank_on_line'] = any(not p['conc'] for p in fitted)
    for p in pts:
        back = (p['intensity'] - a) / b
        row = {'conc': p['conc'], 'intensity': p['intensity'], 'back': back,
               'recovery': 100 * back / p['conc'] if p['conc'] else None, 'flags': []}
        row['on_line'] = any(p is q for q in fitted)
        if row['recovery'] is not None and abs(row['recovery'] - 100) > tolerance_pct:
            row['flags'].append(f'More than {tolerance_pct:g} % wrong')
        out['rows'].append(row)
    if len(nonzero) < 3:
        out['few'] = len(nonzero)
    concs = [p['conc'] for p in pts]
    if max(concs) - min(concs) <= max(1e-15, max(concs) * 1e-6):
        out['flags'].append('All standards have the same concentration.')
    wrong = [r for r in out['rows'] if r['flags']]
    if wrong:
        out['flags'].append(f'{len(wrong)} standard{" is" if len(wrong) == 1 else "s are"} more than {tolerance_pct:g} % wrong.')
    return out


def _solve3(rows):
    """Least squares for three unknowns: rows of (a1, a2, a3, y). Returns the solution and the largest residual,
    or (None, None) when the equations do not fix the unknowns."""
    m = [[0.0] * 4 for _ in range(3)]
    for r in rows:
        for i in range(3):
            for j in range(3):
                m[i][j] += r[i] * r[j]
            m[i][3] += r[i] * r[3]
    for c in range(3):
        piv = max(range(c, 3), key=lambda k: abs(m[k][c]))
        if abs(m[piv][c]) < 1e-30:
            return None, None
        m[c], m[piv] = m[piv], m[c]
        for k in range(3):
            if k != c:
                f = m[k][c] / m[c][c]
                for j in range(c, 4):
                    m[k][j] -= f * m[c][j]
    x = [m[i][3] / m[i][i] for i in range(3)]
    return x, max(abs(r[0] * x[0] + r[1] * x[1] + r[2] * x[2] - r[3]) for r in rows)


def instrument_window(grid):
    """The instrument's own window on this wavelength, worked out from what it stored: for every replicate the
    database holds the spectrum and the instrument's net intensity. The instrument adds 3 measured points at the
    peak and subtracts a straight background line through two background points, which may lie between two
    measured points (the spectrum is read there along a straight line between them). This finds the 3 points
    and the two positions that give the instrument's net intensity for every replicate; checked on 1,620 of
    1,638 wavelength-days of an instrument database, every replicate to the last digit. Returns {'window', 'exact'} or None:
    exact False when no such window gives the instrument's numbers (then the window is the closest one)."""
    n = grid['points']
    spectra = [s for s in grid['spectra'] if s['net'] is not None]
    if n < 6 or len(spectra) < 6:
        return None
    scale = max(abs(s['net']) for s in spectra) or 1.0
    # a varied set of replicates to solve with (all of them are checked afterwards)
    order = sorted(spectra, key=lambda s: s['net'])
    fit = order[::max(1, len(order) // 40)] + order[-3:]
    nominal = grid.get('nominal')
    center = round((nominal - grid['start']) / grid['step']) if nominal and grid['step'] else n // 2
    best = None
    for a in range(max(0, center - 4), min(n - 3, center + 2) + 1):
        c = a + 1
        for il in range(0, min(a + 2, n - 1)):
            for ir in range(max(a + 1, il + 1), n - 1):
                # S - net = alpha*v[il] + p*(v[il+1]-v[il]) + (3-alpha)*v[ir] + q*(v[ir+1]-v[ir])
                rows = []
                for s in fit:
                    v = s['values']
                    y = sum(v[a:a + 3]) - s['net'] - 3 * v[ir]
                    rows.append((v[il] - v[ir], v[il + 1] - v[il], v[ir + 1] - v[ir], y))
                x, res = _solve3(rows)
                if x is None:
                    continue
                alpha, p, q = x
                beta = 3 - alpha
                if alpha <= 1e-9 or beta <= 1e-9:
                    continue
                f, g = p / alpha, q / beta
                if not (-1e-6 <= f <= 1 + 1e-6 and -1e-6 <= g <= 1 + 1e-6):
                    continue
                xl, xr = il + min(max(f, 0.0), 1.0), ir + min(max(g, 0.0), 1.0)
                if xr <= xl:
                    continue
                # the two positions must also give the weights alpha and beta (a straight line through them)
                if abs(3 * (xr - c) / (xr - xl) - alpha) > 1e-6:
                    continue
                key = res / scale
                if best is None or key < best[0]:
                    best = (key, {'start': a, 'end': a + 2, 'left': xl, 'right': xr})
    if best is None:
        return None
    window = best[1]
    exact, worst = window_reproduces(spectra, window)
    return {'window': window, 'exact': exact, 'difference': worst}


def window_reproduces(spectra, window):
    """(exact, worst): whether the window gives the instrument's net intensity of every replicate. Each replicate on
    its own: the difference against the size of that spectrum's numbers, so a small net intensity is held to the
    same digits as a large one (G3). On an instrument database of 1,638 wavelength-days the largest difference is 3.6e-10."""
    worst = max(abs(window_net(s['values'], window) - s['net']) / (max(abs(v) for v in s['values']) or 1.0)
                for s in spectra)
    return worst < 1e-8, worst


def starting_window(grid):
    """The window Plasmatti starts from: the instrument's own window when it can be worked out exactly
    (instrument_window), otherwise the window on whole points that best matches the instrument's own net
    intensities: the peak around the highest point of the calibration standards (1 to 7 points) and one
    background point on each side. Returns the window and the median relative difference from the instrument
    (0 for the instrument's own window; None without its values)."""
    own = instrument_window(grid)
    if own and own['exact']:
        return dict(own['window']), 0.0
    return closest_window(grid)


def closest_window(grid):
    """The window on whole points that best matches the instrument's own net intensities (see starting_window)."""
    n = grid['points']
    spectra = [s for s in grid['spectra'] if s['net'] is not None]
    # reference: the highest calibration standard of this wavelength (else every spectrum); the peak is the
    # highest point within 3 points of the nominal wavelength (a neighboring line is not taken)
    stds = [x for x in grid.get('standards', []) if x['used'] and x['conc'] is not None]
    top = max(stds, key=lambda x: x['conc'])['mean'] if stds else None
    reference = [s for s in grid['spectra'] if s['mean'] == top] or grid['spectra']
    if not reference or n < 5:
        return None, None
    if len(spectra) > 150:      # an even sample of the day is enough to choose the window
        spectra = spectra[::math.ceil(len(spectra) / 150)]
    mean = [sum(s['values'][i] for s in reference) / len(reference) for i in range(n)]
    nominal = grid.get('nominal')
    center = round((nominal - grid['start']) / grid['step']) if nominal and grid['step'] else n // 2
    near = [i for i in range(max(1, center - 3), min(n - 1, center + 4))] or list(range(1, n - 1))
    apex = max(near, key=lambda i: mean[i])
    best = None
    for a in range(max(1, apex - 3), apex + 1):
        for b in range(apex, min(n - 2, apex + 3) + 1):
            if b - a > 6:
                continue
            for left in range(0, a):
                for right in range(b + 1, n):
                    w = {'start': a, 'end': b, 'left': left, 'right': right}
                    if not spectra:
                        return w, None
                    errs = sorted(abs(window_net(s['values'], w) - s['net']) / max(abs(s['net']), 1e3) for s in spectra)
                    e = errs[len(errs) // 2]
                    # equal matches (to 0.001 %): the background points nearest to the peak
                    key = (round(e, 5), right - left)
                    if best is None or key < best[2]:
                        best = (e, w, key)
    return (best[1], best[0]) if best else (None, None)


def window_concentrations(grid, window):
    """With a window: the calibration line of every instrument calibration of this wavelength refitted on the
    instrument's calibration standards (straight line with intercept, as the instrument's equation), and the
    concentration of every measurement (mean of its replicates), in the calibration units.
    Returns ({curve: (intercept, slope, r)}, {measurement: concentration})."""
    by_mean = defaultdict(list)
    for s in grid['spectra']:
        by_mean[s['mean']].append(window_net(s['values'], window))
    lines = {}
    for curve in {s['curve'] for s in grid.get('standards', [])}:
        pts = [(s['conc'], sum(by_mean[s['mean']]) / len(by_mean[s['mean']])) for s in grid.get('standards', [])
               if s['curve'] == curve and s['used'] and by_mean.get(s['mean']) and s['conc'] is not None]
        if len(pts) < 2:
            continue
        mx = sum(x for x, _ in pts) / len(pts)
        my = sum(y for _, y in pts) / len(pts)
        sxx = sum((x - mx) ** 2 for x, _ in pts)
        syy = sum((y - my) ** 2 for _, y in pts)
        if not sxx:
            continue
        sxy = sum((x - mx) * (y - my) for x, y in pts)
        slope = sxy / sxx
        lines[curve] = (my - slope * mx, slope, sxy / math.sqrt(sxx * syy) if syy else None)
    for copy, curve in (grid.get('copies') or {}).items():
        if copy not in lines and curve in lines:
            lines[copy] = lines[curve]
    conc = {}
    curve_of = {s['mean']: s['curve'] for s in grid['spectra']}
    measurement_of = {s['mean']: s['measurement'] for s in grid['spectra']}
    for mean, nets in by_mean.items():
        line = lines.get(curve_of.get(mean))
        if line and line[1]:
            conc[measurement_of[mean]] = (sum(nets) / len(nets) - line[0]) / line[1]
    return lines, conc


SPECTRAL_KEY = 'spectral_windows'


DEMO_INTERFERED_CHANNEL = 'Zn 213.857 axial'


def demo_instrument_data(project):
    """Made-up instrument calibration and spectra for the demo sessions, built from the demo's own numbers, so
    the Instrument calibration and Spectra tabs can be tried without the instrument database. For every
    wavelength: a calibration blank and the demo's standard levels with a straight line, and for every replicate
    a peak at the line on a sloping background whose net intensity gives exactly the demo's value. On
    DEMO_INTERFERED_CHANNEL a neighboring line (from the copper in the solutions) sits 0.048 nm from the line,
    to show what moving the window does. Returns (curves like instrument_calibration(), grids like
    instrument_spectra())."""
    project = calibration.instrument_project(project)
    levels = sorted({a.standard_level for a in project.assignments.values()
                     if a.role == 'Standard' and a.standard_level is not None})
    cal_concs = [0.0] + levels
    by_channel = defaultdict(list)
    for r in project.readings:
        by_channel[r.channel].append(r)
    copper = {r.sequence: (sum(r.replicates) / len(r.replicates) if r.replicates else 0.0)
              for r in project.readings if r.channel == 'Cu 324.752 axial'}
    points, center, neighbor, step = 19, 7, 15, 0.006
    shape = [math.exp(-((i - center) / 1.1) ** 2) for i in range(points)]
    side = [math.exp(-((i - neighbor) / 1.1) ** 2) for i in range(points)]
    window = {'start': center - 1, 'end': center + 1, 'left': center - 4.4, 'right': center + 3.6}
    unit = window_net(shape, window)
    curves, grids = [], {}
    for channel in sorted(by_channel):
        seed = int(hashlib.sha256(channel.encode('utf-8')).hexdigest()[:8], 16)
        sens = (2000 + seed % 40000) * (4 if channel.endswith('axial') else 1)
        offset = 0.02 * sens
        stored = [offset + sens * c * (1 + 0.015 * math.sin(seed + k)) for k, c in enumerate(cal_concs)]
        n = len(cal_concs)
        mx, my = sum(cal_concs) / n, sum(stored) / n
        sxx = sum((x - mx) ** 2 for x in cal_concs)
        syy = sum((y - my) ** 2 for y in stored)
        sxy = sum((x - mx) * (y - my) for x, y in zip(cal_concs, stored))
        slope = sxy / sxx if sxx else sens
        intercept = my - slope * mx
        rr = sxy / math.sqrt(sxx * syy) if sxx and syy else None
        curves.append({'channel': channel, 'time': None, 'r': rr, 'intercept': intercept, 'slope': slope, 'linear': True,
                       'points': [{'conc': c, 'intensity': y, 'used': True, 'blank': c == 0, 'measurement': -(k + 1),
                                   'name': 'Calib Blank 1' if c == 0 else f'Calibration standard {c:g} mg/L'}
                                  for k, (c, y) in enumerate(zip(cal_concs, stored))],
                       'samples': [{'measurement': r.sequence, 'name': r.sample_id, 'conc': r.instrument_mean,
                                    'intensity': intercept + slope * r.instrument_mean, 'factor': 1.0}
                                   for r in sorted(by_channel[channel], key=lambda r: r.sequence)
                                   if r.instrument_mean is not None and not r.instrument_error]})
        nominal = _nominal_wavelength(channel) or 0.0
        background = 40 + seed % 60
        interfered = channel == DEMO_INTERFERED_CHANNEL

        def values(intensity, cu=0.0, tag=0):
            # a little detector noise (fixed, from the measurement and replicate), as in a real spectrum
            noise = __import__('random').Random(seed * 1009 + tag)
            extra = 0.25 * sens * cu / max(unit, 1e-12) if interfered else 0.0
            return [background + 0.8 * i + intensity / unit * shape[i] + extra * side[i] + noise.uniform(-0.005, 0.005)
                    for i in range(points)]
        grid = {'start': nominal - center * step, 'step': step, 'points': points, 'nominal': nominal, 'spectra': [],
                'standards': [], 'demo': True}
        for k, (c, y) in enumerate(zip(cal_concs, stored)):
            mean = -(k + 1)
            name = 'Calib Blank 1' if c == 0 else f'Calibration standard {c:g} mg/L'
            cu = c if interfered else 0.0
            for rep in (1, 2, 3):
                grid['spectra'].append({'measurement': mean, 'shown': f'C{k + 1}', 'mean': mean, 'replicate': rep,
                                        'type': 101 if c == 0 else k, 'name': name, 'curve': 1, 'instrument_conc': c,
                                        'net': None, 'factor': 1.0, 'values': values(y, cu, 100 * k + rep)})
            grid['standards'].append({'mean': mean, 'curve': 1, 'conc': c, 'used': True})
        for r in sorted(by_channel[channel], key=lambda r: r.sequence):
            if r.instrument_error or not r.replicates:
                continue
            for rep, v in enumerate(r.replicates, 1):
                y = intercept + slope * v
                grid['spectra'].append({'measurement': r.sequence, 'mean': 1000 + r.sequence, 'replicate': rep, 'type': 0,
                                        'name': r.sample_id, 'curve': 1, 'instrument_conc': r.instrument_mean,
                                        'net': None, 'factor': 1.0,
                                        'values': values(y, copper.get(r.sequence, 0.0), 100000 + 100 * r.sequence + rep)})
        for sp in grid['spectra']:      # the made-up instrument's net intensity: its own window
            sp['net'] = window_net(sp['values'], window)
        grids[channel] = grid
    return curves, grids


def refuse_spectral_calibration(grid, channel, lines):
    """Raises when the refitted calibration cannot stand in for the instrument's (V2): a standard the instrument used
    has no spectrum (the line would rest on fewer standards than the instrument's), a calibration of a measured
    sample has no line, or a line does not rise with the concentration (a wavelength gives more light with more
    of the element; a flat or falling line means the window does not hold the peak)."""
    with_spectra = {s['mean'] for s in grid['spectra']}
    missing = sorted({s['conc'] for s in grid.get('standards', [])
                      if s['used'] and s['conc'] is not None and s['mean'] not in with_spectra})
    if missing:
        raise ValueError(f'{channel}: the calibration standard' + ('s ' if len(missing) > 1 else ' ')
                         + ', '.join(f'{c:g}' for c in missing) + ' mg/L used by the instrument '
                         + ('have' if len(missing) > 1 else 'has') + ' no spectrum, so the calibration cannot be '
                         'refitted on the same standards. Not applied.')
    count = defaultdict(int)
    for s in grid['spectra']:
        count[s['mean']] += 1
    fewer = sorted({s['conc'] for s in grid.get('standards', []) if s['used'] and s['conc'] is not None
                    and count[s['mean']] < s.get('replicates', 0)})
    if fewer:
        raise ValueError(f'{channel}: not every replicate of the calibration standard' + ('s ' if len(fewer) > 1 else ' ')
                         + ', '.join(f'{c:g}' for c in fewer) + ' mg/L has a spectrum, so the calibration cannot be refitted '
                         'on the same measurements. Not applied.')
    needed = {sp['curve'] for sp in grid['spectra'] if sp['type'] == 0 and sp['curve'] is not None}
    if needed - set(lines):
        raise ValueError(f'{channel}: a calibration used by the samples has fewer than two standards with a spectrum, '
                         'so it cannot be refitted. Not applied.')
    for intercept, slope, _ in lines.values():
        if not (math.isfinite(slope) and math.isfinite(intercept) and slope > 0):
            raise ValueError(f'{channel}: with this window the calibration line does not rise with the concentration '
                             f'(slope {slope:.4g}), so the window does not hold the emission peak. Not applied.')


def spectra_match_project(project, grid, channel):
    """Raises when the spectra are not from the measurements of this project (F4): the database file was replaced or
    moved, or another day was read. Every sample measurement of the spectra must be a measurement of the project on
    this wavelength, with the same instrument name and, where both have one, the same instrument concentration
    (the project holds the reported, rounded number, so a difference within the rounding is the same)."""
    record = ((project.extra_fields or {}).get(SPECTRAL_KEY) or {}).get(channel) or {}
    original = record.get('original') or {}
    book = {r.sequence: r for r in project.readings if r.channel == channel}
    wrong = []
    for sp in grid['spectra']:
        if sp['type'] != 0 or (sp['replicate'] or 1) != 1:
            continue
        rec = book.get(sp['measurement'])
        if rec is None:
            wrong.append(f'measurement {sp["measurement"]} is not in the project')
            continue
        name = rec.instrument_sample_id or rec.sample_id
        if ' '.join(str(name).split()) != ' '.join(str(sp['name']).split()):
            wrong.append(f'measurement {sp["measurement"]} is "{sp["name"]}" in the database and "{name}" in the project')
            continue
        mine = (original.get(str(rec.sequence)) or {}).get('calibration_mean', rec.calibration_mean)
        theirs = sp.get('instrument_conc')
        if mine is not None and theirs is not None and math.isfinite(theirs) \
                and abs(mine - theirs) > 0.0006 + 0.001 * abs(theirs):
            wrong.append(f'measurement {sp["measurement"]} reads {theirs:.6g} mg/L in the database and {mine:.6g} mg/L '
                         'in the project')
    if wrong:
        raise ValueError(f'{channel}: the spectra do not belong to the measurements of this project ('
                         + '; '.join(wrong[:3]) + ('; and more' if len(wrong) > 3 else '') + '). The instrument database '
                         'may have been replaced or moved. Import the day again. Not applied.')


def apply_spectral_window(project, grid, channel, window, applied_by='analyst'):
    """Works out one wavelength again from the spectra with the analyst's window: the net intensity of every
    replicate, the calibration line refitted on the instrument's calibration standards, and the concentration of
    every replicate of every sample measurement. These replace the instrument's values of that wavelength in
    the project (the instrument database is not changed). The instrument's values are kept in the project, so
    undo_spectral_window() restores them. Measurements with an instrument error or without a value stay as they are;
    a measurement with a value that cannot be worked out again stops it (V1). Returns the record that is stored."""
    if core.split_channel(channel)[0] in calibration.corrections(project):
        raise ValueError(f'The calibration of {core.split_channel(channel)[0]} was corrected in Step 4. Undo this first.')
    spectra_match_project(project, grid, channel)
    with core.unchanged_on_error(project):       # an earlier window stays when this one cannot be used
        return _apply_window(project, grid, channel, window, applied_by)


def _apply_window(project, grid, channel, window, applied_by):
    if (project.extra_fields or {}).get(SPECTRAL_KEY, {}).get(channel):
        undo_spectral_window(project, channel, log=False)
    lines, _ = window_concentrations(grid, window)
    if not lines:
        raise ValueError(f'{channel}: the calibration standards have no spectra, so the wavelength cannot be worked out again.')
    refuse_spectral_calibration(grid, channel, lines)
    by_measurement = defaultdict(list)
    for sp in grid['spectra']:
        if sp['type'] == 0:
            by_measurement[sp['measurement']].append(sp)
    nm = lambda i: grid['start'] + i * grid['step']
    described = (f'peak area {nm(window["start"]):.4f} to {nm(window["end"]):.4f} nm, background correction points (BGC) at '
                 f'{nm(window["left"]):.4f} and {nm(window["right"]):.4f} nm')
    copies = grid.get('copies') or {}
    line_text = '; '.join(f'intensity = {a:.6g} + {b:.6g} x concentration' + (f' (r = {r:.6f})' if r is not None else '')
                          for curve, (a, b, r) in lines.items() if curve not in copies)
    note = (f'Worked out again from the spectra in Plasmatti ({described}; calibration refitted on the instrument\'s '
            f'calibration standards: {line_text}).' + (' Demo: the spectra are made up.' if grid.get('demo') else ''))
    # The window belongs to the whole wavelength: every measurement with a value must be worked out again, or none (V1).
    cannot = []
    for rec in project.readings:
        if rec.channel != channel or rec.instrument_error or not core._has_value(rec):
            continue
        spectra = by_measurement.get(rec.sequence, [])
        line = lines.get(spectra[0]['curve']) if spectra else None
        if not spectra or not line or not line[1] or spectra[0].get('factor') is None or len(spectra) != len(rec.replicates):
            cannot.append(rec.sequence)
    if cannot:
        raise ValueError(f'{channel}: measurement' + ('s ' if len(cannot) > 1 else ' ') + ', '.join(map(str, cannot))
                         + (' have' if len(cannot) > 1 else ' has') + ' a value but cannot be worked out again from the '
                         'spectra (no spectrum, another number of replicates, or no calibration line). The results would '
                         'mix the instrument\'s window and this one. Not applied.')
    original, kept = {}, []
    for rec in project.readings:
        if rec.channel != channel:
            continue
        spectra = sorted(by_measurement.get(rec.sequence, []), key=lambda sp: sp['replicate'] or 0)
        line = lines.get(spectra[0]['curve']) if spectra else None
        factor = spectra[0].get('factor') if spectra else None
        if rec.instrument_error or not spectra or not line or not line[1] or factor is None \
                or len(spectra) != len(rec.replicates):
            kept.append(rec.sequence)                   # an instrument error or no value: nothing to work out
            continue
        original[str(rec.sequence)] = {'replicates': list(rec.replicates), 'instrument_mean': rec.instrument_mean,
                                       'instrument_sd': rec.instrument_sd, 'instrument_rsd': rec.instrument_rsd,
                                       'calibration_mean': rec.calibration_mean}
        values = [(window_net(sp['values'], window) - line[0]) / line[1] * factor for sp in spectra]
        mean = sum(values) / len(values)
        rec.replicates = values
        sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else None
        rec.instrument_mean, rec.instrument_sd = mean, sd
        rec.instrument_rsd = 100 * sd / abs(mean) if sd is not None and mean else None
        rec.calibration_mean = mean / factor if factor else None
        rec.import_notes.append(note)
    record = {'channel': channel, 'window': dict(window), 'window_nm': described,
              'lines': {str(k): list(v) for k, v in lines.items()}, 'time': core.utc_now(), 'by': applied_by,
              'note': note, 'original': original, 'kept_instrument_values': kept}
    project.extra_fields.setdefault(SPECTRAL_KEY, {})[channel] = record
    project.decision_log.append({'action': 'spectral_window_applied', 'time': record['time'], 'channel': channel,
                                 'window': described, 'calibration': line_text, 'measurements': len(original),
                                 'kept_instrument_values': kept})
    return record


def undo_spectral_window(project, channel, log=True):
    """Back to the instrument's values for one wavelength."""
    record = (project.extra_fields or {}).get(SPECTRAL_KEY, {}).pop(channel, None)
    if not record:
        return False
    for rec in project.readings:
        old = record['original'].get(str(rec.sequence)) if rec.channel == channel else None
        if old is None:
            continue
        rec.replicates = list(old['replicates'])
        rec.instrument_mean, rec.instrument_sd = old['instrument_mean'], old['instrument_sd']
        rec.instrument_rsd, rec.calibration_mean = old['instrument_rsd'], old['calibration_mean']
        rec.import_notes = [n for n in rec.import_notes if n != record['note']]
    if log:
        project.decision_log.append({'action': 'spectral_window_removed', 'time': core.utc_now(), 'channel': channel})
    return True


def reapply_spectral_windows(project, path, key, windows):
    """After a new import of the same day: the analyst's windows again ({wavelength: window})."""
    if not windows:
        return []
    grids = instrument_spectra(path, key)
    done = []
    for channel, window in windows.items():
        if channel in grids:
            apply_spectral_window(project, grids[channel], channel, window)
            done.append(channel)
    return done


def instrument_calibration(path, key):
    """The instrument's own calibration of one day, as stored in the instrument database: for every
    wavelength the standards (concentration and corrected intensity, and whether the instrument used them)
    and the stored straight line, intensity = K1 + K2 x concentration, with its correlation coefficient.
    Shown to the user (Plots) and used to choose the wavelengths (calibration_readback). A wavelength calibrated
    more than once that day has one entry per calibration, in time order. 'samples': the day's sample
    measurements on that calibration (measurement, name, concentration and corrected intensity). 'left_out':
    calibration solutions measured for that calibration that the instrument did not use because of an error
    (for example a saturated standard), with the instrument's own message; 'messages': the instrument's messages
    about the calibration itself (for example that the standards go downwards)."""
    out = []
    with winlab_db.AccessDatabase(path) as db:
        points = defaultdict(list)
        for s in db.rows('Ccstds', key):
            points[s['CalibCurveIndex']].append(s)
        info = {s['SampleIndex']: s for s in db.rows('Sampinfo', key, columns=['ResultIndex', 'SampleIndex', 'SampleType', 'SampleID'])}
        repl_messages, mean_messages = defaultdict(list), defaultdict(list)
        for table, store in (('LogRepl', repl_messages), ('LogMean', mean_messages)):
            for e in db.rows(table, key, columns=['ResultIndex', 'MeanIndex', 'Message']):
                text = ' '.join(str(e.get('Message') or '').split())
                if text and text not in store[e['MeanIndex']]:
                    store[e['MeanIndex']].append(text)
        on_curve = defaultdict(list)
        calibration = defaultdict(list)          # wavelength: the calibration solutions measured for it
        for m in db.rows('Mean', key, columns=['ResultIndex', 'SampleIndex', 'MeanIndex', 'AnalyteName', 'CalibCurveIndex',
                                               'ConcInCalibUnits', 'ConcInSampUnits', 'CalibUnits', 'SampleUnits',
                                               'CorrIntensityOrAbsorbance', 'ErrorCode', 'DateTimeComplete']):
            s = info.get(m['SampleIndex']) or {}
            if s.get('SampleType') == 0 and m.get('ConcInCalibUnits') is not None and m.get('CorrIntensityOrAbsorbance') is not None:
                on_curve[m['CalibCurveIndex']].append({'measurement': m['SampleIndex'], 'name': s.get('SampleID') or '',
                                                       'conc': m['ConcInCalibUnits'], 'intensity': m['CorrIntensityOrAbsorbance'],
                                                       'factor': _unit_factor(m)})
            elif s.get('SampleType') not in (0, None):
                calibration[' '.join(str(m.get('AnalyteName') or '').split())].append(m)
        # calibration solutions come in blocks of consecutive measurements; a calibration belongs to the block
        # that holds the standards it used (a saturated standard can be measured after the line was stored)
        block, current, last = {}, 0, None
        for idx in sorted(i for i, x in info.items() if x.get('SampleType') not in (0, None)):
            if last is None or idx != last + 1:
                current += 1
            block[idx], last = current, idx
        mean_sample = {m['MeanIndex']: m['SampleIndex'] for ms in calibration.values() for m in ms}
        curves = sorted(db.rows('Ccurves', key), key=lambda c: c.get('DateTime') or _dt.datetime.min)
        for c in curves:
            channel = ' '.join(str(c.get('AnalyteName') or '').split())
            used_means = {p.get('MeanIndex') for p in points.get(c['CalibCurveIndex'], [])}
            blocks = {block.get(mean_sample.get(m)) for m in used_means} - {None}
            mine = [m for m in calibration.get(channel, []) if block.get(m['SampleIndex']) in blocks]
            left_out = [{'measurement': m['SampleIndex'], 'name': (info.get(m['SampleIndex']) or {}).get('SampleID') or '',
                         'message': '; '.join(repl_messages.get(m['MeanIndex']) or [f'instrument error code {m["ErrorCode"]}'])}
                        for m in mine if m.get('ErrorCode') and m['MeanIndex'] not in used_means]
            messages = []
            for m in mine:
                for text in mean_messages.get(m['MeanIndex'], []):
                    if text not in messages:
                        messages.append(text)
            pts = sorted(({'conc': p.get('Concentration'), 'intensity': p.get('CorrIntensityOrAbsorbance'),
                           'used': bool(p.get('UseThisStandard')), 'blank': (p.get('StandardType') or 0) >= 100,
                           'measurement': mean_sample.get(p.get('MeanIndex')),
                           'name': (info.get(mean_sample.get(p.get('MeanIndex'))) or {}).get('SampleID') or ''}
                          for p in points.get(c['CalibCurveIndex'], [])
                          if p.get('Concentration') is not None and p.get('CorrIntensityOrAbsorbance') is not None),
                         key=lambda p: p['conc'])
            linear = c.get('CalibEquationType') == 0 and c.get('K0') == 1 and not c.get('K3')
            out.append({'channel': channel, 'time': c.get('DateTime'),
                        'r': c.get('CorrelationCoefficient'), 'intercept': c.get('K1') if linear else None,
                        'slope': c.get('K2') if linear else None, 'linear': linear, 'points': pts,
                        'samples': sorted(on_curve.get(c['CalibCurveIndex'], []), key=lambda x: x['measurement']),
                        'left_out': left_out, 'messages': messages})
    return sorted(out, key=lambda c: (c['channel'], c['time'] or _dt.datetime.min))


def calibration_readback(path, key):
    """The calibration standards of one day read back on the instrument's own lines (see calibration_of_day)."""
    return calibration_of_day(path, key)[0]


def calibration_of_day(path, key):
    """(points, failed) of one day, for choosing the wavelengths. points: the calibration standards read back on the
    instrument's own lines, {wavelength: [[concentration, read-back concentration], and so on]}, without the blank and without
    standards the instrument did not use. A wavelength without a straight line that rises has no entry. failed: the
    wavelengths whose line does not rise; the instrument then reports 0 for every measurement. When a wavelength was
    calibrated more than once that day, the calibration used for most of the measurements is taken."""
    best = {}
    for curve in instrument_calibration(path, key):
        check = calibration_check(curve)
        points = [[row['conc'], row['back']] for row in check['rows'] if row['conc'] and row['back'] is not None]
        no_line = check['no_line'] or (curve.get('linear') and curve.get('slope') is not None and curve['slope'] <= 0)
        if not no_line and (not points or not (curve.get('slope') or 0) > 0):
            continue
        measured = len(curve.get('samples') or [])
        if curve['channel'] not in best or measured > best[curve['channel']][0]:
            best[curve['channel']] = (measured, None if no_line else points)
    return ({channel: points for channel, (_, points) in best.items() if points is not None},
            sorted(channel for channel, (measured, points) in best.items() if points is None and measured))
