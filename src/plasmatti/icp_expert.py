"""Reads the worksheets (.esws) of Agilent ICP Expert: the instrument's own file, without an export.

A worksheet is a ZIP archive that is not encrypted; its parts are stored in Microsoft's published binary format
(see nrbf.py). Plasmatti reads the names and types of the solutions, their dilutions, the wavelengths with their
view and unit, and the concentration of every replicate. Nothing in the worksheet is changed."""
from __future__ import annotations

import re
import xml.etree.ElementTree
import zipfile
import zlib
from collections import defaultdict
from pathlib import Path
from statistics import mean, stdev
from urllib.parse import unquote

from . import nrbf

FORMAT_NAME = 'Agilent ICP Expert worksheet (.esws)'
RESULTS = 'ResultsNew/WithoutRecalc/Solutions/'
CONTENTS = '[Content_Types].xml'
LARGEST_PART = 200 * 1024 * 1024
LARGEST_WORKSHEET = 1024 * 1024 * 1024       # all parts together, unpacked
# The codes of the worksheet. View: 0 and 1 follow from worksheets whose line labels say "axial" and "radial"; other
# codes (2 in instruments that measure both views at once) do not tell the view of a line, so it stays "unknown".
VIEWS = {0: 'axial', 1: 'radial'}
CALIBRATION_STANDARD = 3
# A replicate that is not over the range. In the worksheets compared with their exports, every measurement with another
# code is written as "####" or "NA" in the export.
IN_RANGE = 100
INTERNAL_STANDARD_LINE = 1


def is_worksheet(path):
    """True for an ICP Expert worksheet, by its content. A file named .esws is always taken as one, so that a damaged
    worksheet is refused with the reason."""
    if Path(path).suffix.lower() == '.esws':
        return True
    try:
        with zipfile.ZipFile(path) as z:
            return any(n.startswith((RESULTS, 'Method/NewElementWavelengths')) for n in z.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


class Damaged(ValueError):
    """The worksheet is incomplete, or its parts do not fit together."""


def _check_parts(archive):
    """A worksheet lists its own parts. A part that is missing, added or there twice means that the file is not as
    ICP Expert saved it, and a result could be given to the wrong sample."""
    if sum(i.file_size for i in archive.infolist()) > LARGEST_WORKSHEET or any(
            i.filename == CONTENTS and i.file_size > LARGEST_PART for i in archive.infolist()):
        raise ValueError('the worksheet is too large to be read.')
    names = [n for n in archive.namelist() if n != CONTENTS and not n.endswith('/')]
    if len(names) != len(set(names)):
        raise Damaged('a part is in it twice')
    try:
        text = archive.read(CONTENTS)
        if b'<!' in text.replace(b'<!--', b''):
            raise Damaged('its list of parts cannot be read')
        listed = xml.etree.ElementTree.fromstring(text)
    except KeyError:
        raise Damaged('its list of parts is missing') from None
    except xml.etree.ElementTree.ParseError:
        raise Damaged('its list of parts cannot be read') from None
    listed = {unquote(x.get('PartName')).lstrip('/') for x in listed if x.get('PartName')}
    missing, added = sorted(listed - set(names)), sorted(set(names) - listed)
    if missing:
        raise Damaged(f'{len(missing)} part(s) are missing, for example "{missing[0]}"')
    if added:
        raise Damaged(f'{len(added)} part(s) are not in its own list, for example "{added[0]}"')


def _check_run(numbers, solutions):
    """The measurements must be numbered without a gap, each once, and in the order of their times."""
    if numbers != list(range(len(numbers))):
        raise Damaged('a measurement is missing or numbered twice')
    keys = [s['SolutionKey'] for s in solutions]
    if None in keys or len(set(keys)) != len(keys):
        raise Damaged('a measurement is in it twice')
    times = [s['MeasurementDate'] for s in solutions]
    if any(t is None for t in times):
        raise Damaged('a measurement has no time')
    for number, (earlier, later) in enumerate(zip(times, times[1:]), 2):
        if later <= earlier:
            raise Damaged(f'measurement {number} has an earlier time than the measurement before it')
    lines = {tuple(sorted(m['ElementWavelengthId'] for m in s['Measurements'])) for s in solutions}
    if len(lines) != 1 or len(set(next(iter(lines)))) != len(next(iter(lines))):
        raise Damaged('the measurements do not have the same wavelengths')


def _part(archive, name):
    info = archive.getinfo(name)
    if info.file_size > LARGEST_PART:
        raise ValueError(f'the part {name} is too large to be read.')
    return nrbf.read(archive.read(info))


def _code(record):
    return record.get('value__') if isinstance(record, dict) else record


def read_solutions(path):
    """The measurements of a worksheet: ({measurement number: solution}, list of notes, True when the concentrations
    are in the solid). Each solution has its name, its dilution and its lines, in the form vendor_exports uses."""
    from . import vendor_exports as ve
    name = Path(path).name
    try:
        with zipfile.ZipFile(path) as z:
            _check_parts(z)
            return _read(z, ve)
    except (Damaged, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise ValueError(f'{name}: this worksheet is damaged or was changed after ICP Expert saved it ({exc}). It is not read, '
                         'because results could be given to the wrong samples. Copy the file again from the instrument '
                         'computer, or export the results from ICP Expert.') from exc
    except (KeyError, nrbf.NrbfError, AttributeError, TypeError, IndexError) as exc:
        raise ValueError(f'{name}: this worksheet is stored in a way Plasmatti does not know ({exc}). Export the results from '
                         'ICP Expert (detailed export, CSV or Excel) and import that file.') from exc


def _read(z, ve):
    names = z.namelist()
    parts = sorted((int(m.group(1)), n) for n in names for m in [re.fullmatch(re.escape(RESULTS) + r'Solution(\d+)', n)] if m)
    if not parts:
        raise ValueError('The worksheet holds no measured solutions.')
    views = {m['ID']: VIEWS.get(_code(m['ViewingMode']), 'unknown') for m in _part(z, 'Method/MeasurementConditionSets')}
    units = {s['ElementName']: s['UnitName'] or '' for s in _part(z, 'Method/Standards')}
    raw_lines = {w['Id']: w for w in _part(z, 'Method/NewElementWavelengths')}
    solutions_defined = {}
    for n in names:
        if re.fullmatch(r'Method/\w*SolutionDefinitions', n):
            for d in _part(z, n) or []:
                if isinstance(d, dict) and d.get('Key'):
                    solutions_defined[d['Key']] = d

    # the name of each wavelength in Plasmatti; the same line measured twice is numbered
    channels, seen, twins = {}, defaultdict(int), defaultdict(list)
    for key, w in sorted(raw_lines.items()):
        if _code(w['LineType']) == INTERNAL_STANDARD_LINE:
            continue
        view = views.get(w['ConditionSetID'], 'unknown')
        channel = ve.vendor_channel(f"{w['ElementSymbol']} {w['Wavelength']['value']:.3f} {view}")
        if channel is None:
            continue
        seen[channel] += 1
        channels[key] = ve.numbered_channel(channel, seen[channel])
        reference = raw_lines.get(w['InternalStandardElementWavelengthId'])
        if reference is not None and _code(reference['LineType']) == INTERNAL_STANDARD_LINE:
            twins[channel].append(f"{reference['ElementSymbol']} {reference['Wavelength']['value']:.3f}")
        else:
            twins[channel].append('')
    used = {c.split()[0] for c in channels.values()}
    solid = any(ve.vendor_solid_unit(units.get(e)) for e in used)
    factors, molar = {}, set()
    for element in used:
        factors[element] = ve.vendor_unit_factor(units.get(element), element, solid)
        if factors[element] is None:
            raise ValueError(f'{element}: ' + ve._vendor_unit_problem(units.get(element, ''), None, solid))
        if not solid and ve.vendor_unit_factor(units.get(element)) is None:
            molar.add(element)

    scaled = {}
    problems, out, left_out = [ve.repeated_lines_note(twins)] if any(len(v) > 1 for v in twins.values()) else [], {}, []
    if molar:
        problems.append(ve._molar_note(molar))
    stored = [_part(z, part) for _, part in parts]
    _check_run([n for n, _ in parts], stored)
    for number, s in enumerate(stored, 1):
        d = solutions_defined.get(s['SolutionDefinitionKey'])
        if d is None:
            raise ValueError(f'the measurement {number} has no name in the worksheet.')
        weight, volume, dilution = (float(d[k]) if d[k] is not None else 1.0 for k in ('Weight', 'Volume', 'Dilution'))
        solution = {'label': str(d['Name'] or '').strip(), 'sequence': number, 'position': number, 'lines': {}, 'row': number,
                    'time': s.get('MeasurementDate')}
        standard = _code(s['Solutiontype']) == CALIBRATION_STANDARD
        if standard:
            solution['instrument_calibration'] = True
        for m in s['Measurements']:
            channel = channels.get(m['ElementWavelengthId'])
            if channel is None or not m['HasBeenMeasured']:
                continue
            line = solution['lines'].setdefault(channel, {})
            factor = factors[channel.split()[0]]
            average = (m['ConcentrationCalculator'] or {}).get('average')
            if standard:
                if average is not None:
                    line['nominal'] = average * factor
                continue
            replicates = [r for r in m['Replicates'] or [] if r]        # numbered as in an export of ICP Expert
            kept = [r for r in replicates if r['IsIncluded']]
            if any(_code(r['OverrangeFlag']) not in (None, IN_RANGE) for r in kept):
                line['error'] = ('ICP Expert marks this reading as over the range of the detector (#### in its tables), so its '
                                 'number is not used.')
                continue
            if replicates and not kept:
                line['error'] = 'All replicates of this measurement were excluded in ICP Expert.'
                continue
            if len(kept) < len(replicates):
                left_out.append(f"{solution['label']} ({channel})")
            values, ratio = [], None
            for r in kept:
                before = r['ConcentrationPreWeightVolumeDilution']
                if before is None and r['Concentration'] is not None:
                    if (weight, volume, dilution) == (1.0, 1.0, 1.0):
                        before = r['Concentration']
                    elif (weight, volume) == (1.0, 1.0) and dilution:
                        before = r['Concentration'] / dilution
                values.append(before)
                if before and r['Concentration'] and ratio is None:
                    ratio = r['Concentration'] / before
            if not values or any(v is None for v in values):
                line['error'] = 'The worksheet holds no concentration for this measurement.'
                continue
            values = [v * factor for v in values]
            line['mean'] = line['calibration'] = mean(values)
            if (weight, volume, dilution) != (1.0, 1.0, 1.0):
                k = dilution if (weight, volume) == (1.0, 1.0) else ratio
                if k is not None and k != 1.0:
                    line['note'] = ve.factor_note(k, exported=False)
                    scaled[f"{solution['label']} (measurement {number})"] = k
            if len(values) > 1:
                line['reps'], line['sd'] = values, stdev(values)
        out[number] = solution
    calibrated = {ch for s in out.values() for ch, line in s['lines'].items() if 'mean' in line}
    without = {ch for s in out.values() for ch in s['lines']} - calibrated
    if without:
        # measured, but without a calibration in ICP Expert: the worksheet has intensities and no concentrations
        for s in out.values():
            s['lines'] = {ch: line for ch, line in s['lines'].items() if ch not in without}
        problems.append('These lines were measured but have no concentration in the worksheet for any solution (not calibrated in '
                        'ICP Expert, or without a reading in range), so they are not imported: ' + ', '.join(sorted(without)) + '.')
    if scaled:
        problems.append(ve.factors_note(scaled))
    if left_out:
        problems.append(f'{len(left_out)} measurement(s) have replicates that were excluded in ICP Expert; Plasmatti does not use '
                        'them either: ' + ', '.join(left_out[:6]) + (', and others.' if len(left_out) > 6 else '.'))
    return out, problems, solid
