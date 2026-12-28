"""Correcting the instrument's own calibration: calibration standards are left out and the line is fitted again.

Used when the results are taken without a correction with the standards ("No correction"). The known standards that were
measured with the samples show whether the instrument's calibration was right (wrong_standards). When it was not, Plasmatti
proposes which calibration standards to leave out (propose), and the user decides. A calibration standard is a solution, so
it is left out for all wavelengths of the element. The instrument's values are kept in the project (undo restores them),
and the file of the instrument is never changed.
"""
from __future__ import annotations

import copy
import itertools
import math
from pathlib import Path

CORRECTION_KEY = 'calibration_corrections'
KEEP_AT_LEAST = 3               # a proposal leaves at least this many standards above zero in the calibration
MOST_STANDARDS = 12             # no proposal for a calibration with more standards (too many combinations)
SMALLEST_GAIN = 0.25            # the known standards must come at least this much closer (part of their error)


def corrections(project):
    """{element: record} of the calibrations that were corrected."""
    return (getattr(project, 'extra_fields', None) or {}).get(CORRECTION_KEY) or {}


def corrected_channels(project):
    """{wavelength: record of its element} of the wavelengths that were calculated again."""
    return {c: record for record in corrections(project).values() for c in record['lines']}


def instrument_project(project):
    """The project with the instrument's own calibration for every element (a copy when a calibration was corrected)."""
    if corrections(project):
        project = copy.deepcopy(project)
        for element in choices(project):
            undo(project, element, log=False)
    return project


def choices(project):
    """{element: the measurements of the calibration standards that were left out}, to apply them again after a new import."""
    return {e: list(r['left_out']) for e, r in corrections(project).items()}


# -- the known standards ------------------------------------------------------

def without_correction(project):
    """A copy of the project with "No correction", to see what the known standards read then."""
    draft = copy.deepcopy(project)
    draft.settings.correction_model = 'instrument'
    return draft


def wrong_standards(project, tolerance=None):
    """The known standards that read too wrong without a correction, on the wavelength that is used for the element: a list
    of {'element', 'channel', 'level', 'reading', 'pct'}, one for each element (its standard with the largest error), the
    largest error first. 'way' is 'high' or 'low' when all wrong standards of the element are wrong in the same way."""
    tolerance = core.STANDARD_CHECK_TOLERANCE if tolerance is None else tolerance
    draft = without_correction(project)
    if not any(a.role == 'Sample' for a in draft.assignments.values()):
        return []
    ctx = core.CorrectionContext(draft)
    selected = core.choose_channels(draft, ctx)[0]
    out = []
    for element, channel in sorted(selected.items()):
        # the standards around every block of samples, also those that read zero or less
        wrong = [(100 * (value / level - 1), level, value)
                 for level, *pair in core.standards_everywhere(ctx, element, channel)
                 for _, value in pair if abs(value / level - 1) > tolerance + 1e-9]
        if wrong:
            pct, level, value = max(wrong, key=lambda x: abs(x[0]))
            ways = {'high' if x[0] > 0 else 'low' for x in wrong}
            out.append({'element': element, 'channel': channel, 'level': level, 'reading': value, 'pct': pct,
                        'way': ways.pop() if len(ways) == 1 else ''})
    return sorted(out, key=lambda x: -abs(x['pct']))


# -- the calibration of the instrument ----------------------------------------

def available(project):
    """Whether the calibration of the instrument can be read for this project (an instrument database, or a demo)."""
    day = (project.source_comparison or {}).get('instrument_session') or {}
    return bool(day.get('path') and Path(day['path']).is_file()) or identification.made_up_spectra(project)


def read_curves(project):
    """The calibration curves of the session (spectra.instrument_calibration), also for a demo."""
    if identification.made_up_spectra(project):
        return spectra.demo_instrument_data(project)[0]
    day = (project.source_comparison or {}).get('instrument_session') or {}
    if not day.get('path'):
        raise ValueError('The file does not contain the calibration of the instrument.')
    if not Path(day['path']).is_file():
        raise ValueError(f'Plasmatti cannot find the file {Path(day["path"]).name} any more.')
    return spectra.instrument_calibration(day['path'], day['key'])


def element_curves(curves, element):
    """The curves of one element that samples were measured on and that have a rising straight line."""
    return [c for c in curves if core.split_channel(c['channel'])[0] == element and c.get('samples') and c.get('linear')
            and (c.get('slope') or 0) > 0 and c.get('intercept') is not None]


def main_curve(curves, channel):
    """The curve of this wavelength that was used for most measurements, or None."""
    mine = [c for c in curves if c['channel'] == channel]
    return max(mine, key=lambda c: len(c['samples'])) if mine else None


def _fit(points):
    mx = sum(p['conc'] for p in points) / len(points)
    my = sum(p['intensity'] for p in points) / len(points)
    sxx = sum((p['conc'] - mx) ** 2 for p in points)
    syy = sum((p['intensity'] - my) ** 2 for p in points)
    if not sxx:
        return None
    sxy = sum((p['conc'] - mx) * (p['intensity'] - my) for p in points)
    slope = sxy / sxx
    return my - slope * mx, slope, (sxy / math.sqrt(sxx * syy) if syy else None)


def line_points(curve):
    """The points that the instrument's line was fitted on (with or without the calibration blank, as the instrument did)."""
    check = spectra.calibration_check(curve)
    return [p for p in curve['points'] if p['used'] and (p['conc'] or check.get('blank_on_line', True))]


def new_line(curve, left_out):
    """The line (intercept, slope, r) without the standards in left_out (their measurements). The instrument's own line when
    none of its standards is left out. None when no rising line is possible any more."""
    points = line_points(curve)
    kept = [p for p in points if p['measurement'] not in left_out]
    if len(kept) == len(points):
        return curve['intercept'], curve['slope'], curve['r']
    if len({p['conc'] for p in kept if p['conc']}) < 1 or len({p['conc'] for p in kept}) < 2:
        return None
    line = _fit(kept)
    return line if line and line[1] > 0 else None


def moved(curve, line, value, factor=1.0):
    """A concentration of the instrument's line on another line."""
    return (curve['intercept'] + curve['slope'] * value / factor - line[0]) / line[1] * factor


def known_standards(project, curve):
    """What the known standards read on this curve, before a correction: [{'level', 'measurement', 'name', 'reading'}].
    `project` must not have a corrected calibration for this element."""
    draft = without_correction(project) if project.settings.correction_model != 'instrument' else project
    element = core.split_channel(curve['channel'])[0]
    measured = {s['measurement'] for s in curve['samples']}
    names = {r.sequence: r.sample_id for r in project.readings if r.channel == curve['channel']}
    out = {}
    for level, *pair in core.standards_everywhere(core.CorrectionContext(draft), element, curve['channel']):
        for sequence, value in pair:
            if sequence in measured:
                out[(level, sequence)] = {'level': level, 'measurement': sequence, 'name': names.get(sequence, ''), 'reading': value}
    return [out[k] for k in sorted(out)]


def _error(curve, line, known):
    """The average error of the known standards on this line, in %."""
    return sum(abs(100 * (moved(curve, line, k['reading']) / k['level'] - 1)) for k in known) / len(known)


def propose(project, curves, element, channel):
    """The calibration standards to leave out (their measurements), so that the known standards read correctly at this
    wavelength; an empty list when there is no good proposal.

    As few standards as possible are left out, and at least KEEP_AT_LEAST stay. Of the choices with the same number, the one
    with the smallest average error of the known standards over all wavelengths of the element is taken, because a wrong
    solution is wrong at every wavelength. Every measurement of the known standards must then be within 10 %."""
    tolerance = 100 * core.STANDARD_CHECK_TOLERANCE
    mine = element_curves(curves, element)
    curve = main_curve(mine, channel)
    if curve is None:
        return []
    known = {id(c): known_standards(project, c) for c in mine}
    if not known[id(curve)]:
        return []
    now = _error(curve, new_line(curve, ()), known[id(curve)])
    standards = [p for p in line_points(curve) if p['conc']]
    if not KEEP_AT_LEAST < len(standards) <= MOST_STANDARDS:
        return []

    def fits(line):
        return all(abs(100 * (moved(curve, line, k['reading']) / k['level'] - 1)) <= tolerance + 1e-9 for k in known[id(curve)])
    if fits(new_line(curve, ())):
        return []
    different = min(KEEP_AT_LEAST, len({p['conc'] for p in standards}))      # concentrations that must stay
    for number in range(1, len(standards) - KEEP_AT_LEAST + 1):
        good = []
        for drop in itertools.combinations(standards, number):
            left_out = {p['measurement'] for p in drop}
            if len({p['conc'] for p in standards if p['measurement'] not in left_out}) < different:
                continue
            line = new_line(curve, left_out)
            if line is None or not fits(line) or _error(curve, line, known[id(curve)]) > (1 - SMALLEST_GAIN) * now:
                continue
            errors = []
            for c in mine:
                other = new_line(c, left_out)
                if known[id(c)] and other is not None:
                    errors.append(_error(c, other, known[id(c)]))
            good.append((sum(errors) / len(errors), sorted(left_out)))
        if good:
            return min(good)[1]
    return []


# -- applying and undoing -----------------------------------------------------

def apply(project, curves, element, left_out, proposed=False):
    """Leaves out these calibration standards (their measurements) for all wavelengths of the element, fits the lines again
    and calculates every measurement of these wavelengths again. The instrument's values are kept, so undo() restores them.
    Returns the record that is stored in the project."""
    with core.unchanged_on_error(project):       # an earlier correction stays when this one cannot be used
        return _apply(project, curves, element, left_out, proposed)


def _apply(project, curves, element, left_out, proposed):
    undo(project, element, log=False)
    left_out = sorted(set(left_out))
    if not left_out:
        raise ValueError('No calibration standard was left out.')
    windows = (project.extra_fields or {}).get(spectra.SPECTRAL_KEY) or {}
    changed = sorted(c for c in windows if core.split_channel(c)[0] == element)
    if changed:
        raise ValueError(f'{changed[0]} was calculated again from the spectra. Undo this first.')
    record = {'element': element, 'left_out': left_out, 'standards': [], 'lines': {}, 'readback': {}, 'not_corrected': [],
              'original': {}, 'proposed': bool(proposed), 'time': core.utc_now()}
    solutions, values = {}, {}
    book = {(r.sequence, r.channel): r for r in project.readings}
    best = {}
    for curve in element_curves(curves, element):
        channel, line = curve['channel'], new_line(curve, left_out)
        if line is None:
            record['not_corrected'].append(channel)
            continue
        for p in curve['points']:
            if p['measurement'] in left_out:
                solutions[p['measurement']] = {'measurement': p['measurement'], 'name': p['name'], 'conc': p['conc']}
        if len(curve['samples']) > best.get(channel, (0,))[0]:
            best[channel] = (len(curve['samples']), line, [
                [p['conc'], (p['intensity'] - line[0]) / line[1]] for p in curve['points']
                if p['used'] and p['conc'] and p['measurement'] not in left_out])
        for s in curve['samples']:
            r = book.get((s['measurement'], channel))
            if r is None or r.instrument_error or not core._has_value(r):
                continue
            at = f'{channel}: measurement {r.sequence}'
            if s.get('factor') is None:
                raise ValueError(f'{at} is not in mg/L, so it cannot be calculated again.')
            read = r.calibration_mean if r.calibration_mean is not None else r.instrument_mean
            if read is not None and abs(read - s['conc']) > 0.0006 + 0.001 * abs(s['conc']):
                raise ValueError(f'{at} is not the same in the file and in this project. Import the session again.')
            values[(r.sequence, channel)] = (curve, line, s['factor'])
    if not solutions or not values:
        raise ValueError(f'The calibration of {element} cannot be corrected.')
    record['standards'] = [solutions[m] for m in sorted(solutions)]
    record['not_corrected'] = sorted(set(record['not_corrected']))
    missing = sorted({r.channel for r in project.readings if core.split_channel(r.channel)[0] == element and core._has_value(r)
                      and (r.sequence, r.channel) not in values} - set(record['not_corrected']))
    record['not_corrected'] = sorted(set(record['not_corrected']) | set(missing))
    for channel, (_, line, readback) in best.items():
        if channel not in record['not_corrected']:
            record['lines'][channel], record['readback'][channel] = list(line), readback
    if not record['lines']:
        raise ValueError(f'The calibration of {element} cannot be corrected.')
    for (sequence, channel), (curve, line, factor) in values.items():
        if channel not in record['lines']:
            continue
        r = book[(sequence, channel)]
        record['original'].setdefault(channel, {})[str(sequence)] = {
            'replicates': list(r.replicates), 'instrument_mean': r.instrument_mean, 'instrument_sd': r.instrument_sd,
            'instrument_rsd': r.instrument_rsd, 'calibration_mean': r.calibration_mean}
        scale = curve['slope'] / line[1]
        r.replicates = [moved(curve, line, v, factor) for v in r.replicates]
        if r.instrument_mean is not None:
            r.instrument_mean = moved(curve, line, r.instrument_mean, factor)
        if r.calibration_mean is not None:
            r.calibration_mean = moved(curve, line, r.calibration_mean)
        if r.instrument_sd is not None:
            r.instrument_sd *= scale
            r.instrument_rsd = 100 * r.instrument_sd / abs(r.instrument_mean) if r.instrument_mean else None
    project.extra_fields.setdefault(CORRECTION_KEY, {})[element] = record
    project.decision_log.append({'action': 'calibration_corrected', 'time': record['time'], 'element': element,
                                 'standards': record['standards'], 'proposed': record['proposed'],
                                 'channels': sorted(record['lines'])})
    return record


def undo(project, element, log=True):
    """Back to the instrument's own calibration for this element."""
    record = ((project.extra_fields or {}).get(CORRECTION_KEY) or {}).pop(element, None)
    if not record:
        return False
    for r in project.readings:
        old = (record['original'].get(r.channel) or {}).get(str(r.sequence))
        if old is None:
            continue
        r.replicates = list(old['replicates'])
        for name in ('instrument_mean', 'instrument_sd', 'instrument_rsd', 'calibration_mean'):
            setattr(r, name, old[name])
    if log:
        project.decision_log.append({'action': 'calibration_correction_removed', 'time': core.utc_now(), 'element': element})
    return True


def report_sentences(project, element):
    """What the reports say about the corrected calibration of this element (an empty list when it was not corrected)."""
    record = corrections(project).get(element)
    if not record:
        return []
    out = [wording.calibration_sentence(record) + (' Plasmatti proposed this, and the user accepted it.' if record['proposed'] else
                                                   ' The user chose this.')]
    for channel, (a, b, r) in sorted(record['lines'].items()):
        out.append(f'The new line at {channel} is intensity = {a:.6g} + {b:.6g} \u00d7 concentration'
                   + (f' (r = {r:.5f}).' if r is not None else '.'))
    if record['not_corrected']:
        out.append(f'The calibration at {wording.names(record["not_corrected"])} could not be corrected.')
    out.append('The values of the instrument are kept in the project file.')
    return out


def highest_kept(project, channel):
    """The highest calibration standard that is still used at this wavelength, when the user left out a higher one; else
    None."""
    record = corrections(project).get(core.split_channel(channel)[0])
    kept = [x for x, _ in ((record or {}).get('readback') or {}).get(channel) or []]
    if not kept or not any((s['conc'] or 0) > max(kept) for s in record['standards']):
        return None
    return max(kept)


def original_values(project, reading):
    """The instrument's own values of a measurement whose calibration was corrected, or None."""
    record = corrections(project).get(core.split_channel(reading.channel)[0])
    return (record['original'].get(reading.channel) or {}).get(str(reading.sequence)) if record else None


def reapply(project, left_out):
    """After a new import of the same session: the corrections of the user again ({element: measurements})."""
    if left_out:
        curves = read_curves(project)
        for element, measurements in left_out.items():
            apply(project, curves, element, measurements)


from . import core, identification, spectra, wording  # noqa: E402  (these modules use each other)
