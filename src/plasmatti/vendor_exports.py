"""Exports of other instruments' software (Agilent, Thermo Qtegra, Teledyne Leeman, other tables)."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import mean
from statistics import stdev
import csv
import io
import json
import math
import os
import re
import unicodedata

from . import tables
from . import core
from . import icp_expert


# --------------------------------------------------------------------------
# Exports of other instruments (Thermo Qtegra, Agilent ICP Expert and others)
# --------------------------------------------------------------------------
# An export of another instrument's software is read as a table and turned into readings by a profile: which rows
# hold the headers, which column holds the solution name, the wavelength, the mean, the SD, the replicates and
# the standards' nominal concentrations. Known layouts are recognized from their content; any other is described
# once by the user in the column dialog and saved as a profile for the next file from the same instrument.

VENDOR_UNITS = {'mg/l': 1.0, 'ppm': 1.0, 'mg/dm3': 1.0, 'µg/l': 1e-3, 'ug/l': 1e-3, 'μg/l': 1e-3, 'ppb': 1e-3,
                'ng/l': 1e-6, 'ppt': 1e-6, 'g/l': 1e3}
# Element, wavelength (nm), then any of: "nm", an order or line index in braces, a view. The view may be written in
# parentheses or brackets, or after a space or a dash: "Ca 317.933 axial", "Be 234.861 {144} (Radial)",
# "Ca 317.933 nm", "Ca317.933", "Ca (317.933 nm)", "Fe 238.204 [Radial]", "Na 589.592 nm - Axial".
VENDOR_LINE_RE = re.compile(
    r'^\s*([A-Z][a-z]?)\s*\(?\s*(\d{2,3}(?:[.,]\d{1,4})?)\s*(?:nm)?\s*\)?\s*(?:\{[^}]*\})?\s*[-–,]?\s*'
    r'(?:[\(\[]\s*)?(axial|radial|ax|rad|(?:aqueous|organic)[- ]?(?:axial|radial)(?:-[A-Za-z]{1,8})?|dual|unknown)?'
    r'(?:\s*[\)\]])?\s*'
    r'(?:\{[^}]*\})?\s*$', re.I)
VENDOR_PROFILE_VERSION = 1


def vendor_channel(text):
    """Plasmatti's name of a wavelength ("Ca 317.933 axial") from the way another software writes it, or None.
    Only a known element with a wavelength between 160 and 900 nm is taken; a view that is not written is "unknown"."""
    m = VENDOR_LINE_RE.match(str(text or ''))
    if not m:
        return None
    element = m.group(1)
    if element not in identification.ELEMENTS:
        return None
    try:
        wavelength = float(m.group(2).replace(',', '.'))
    except ValueError:
        return None
    if not 160 <= wavelength <= 900:
        return None
    view = (m.group(3) or 'unknown').lower()
    view = 'axial' if 'ax' in view else 'radial' if 'rad' in view else 'unknown'
    return f'{element} {wavelength:.3f} {view}'


# Abridged standard atomic weights (g/mol), CIAAW (IUPAC Commission on Isotopic Abundances and Atomic Weights),
# ciaaw.org, as published after the 2024 revision of Gd, Lu and Zr; report: T. Prohaska et al., Standard atomic weights
# of the elements 2021 (IUPAC Technical Report), Pure Appl. Chem. 94 (2022) 573-600, doi:10.1515/pac-2019-0603.
# Used only to convert concentrations given as an amount of substance (µmol/L, mmol/L) to mg/L.
ATOMIC_WEIGHTS = {
    'H': 1.0080, 'He': 4.0026, 'Li': 6.94, 'Be': 9.0122, 'B': 10.81, 'C': 12.011, 'N': 14.007, 'O': 15.999,
    'F': 18.998, 'Ne': 20.180, 'Na': 22.990, 'Mg': 24.305, 'Al': 26.982, 'Si': 28.085, 'P': 30.974, 'S': 32.06,
    'Cl': 35.45, 'Ar': 39.95, 'K': 39.098, 'Ca': 40.078, 'Sc': 44.956, 'Ti': 47.867, 'V': 50.942, 'Cr': 51.996,
    'Mn': 54.938, 'Fe': 55.845, 'Co': 58.933, 'Ni': 58.693, 'Cu': 63.546, 'Zn': 65.38, 'Ga': 69.723, 'Ge': 72.630,
    'As': 74.922, 'Se': 78.971, 'Br': 79.904, 'Kr': 83.798, 'Rb': 85.468, 'Sr': 87.62, 'Y': 88.906, 'Zr': 91.222,
    'Nb': 92.906, 'Mo': 95.95, 'Ru': 101.07, 'Rh': 102.91, 'Pd': 106.42, 'Ag': 107.87, 'Cd': 112.41, 'In': 114.82,
    'Sn': 118.71, 'Sb': 121.76, 'Te': 127.60, 'I': 126.90, 'Xe': 131.29, 'Cs': 132.91, 'Ba': 137.33, 'La': 138.91,
    'Ce': 140.12, 'Pr': 140.91, 'Nd': 144.24, 'Sm': 150.36, 'Eu': 151.96, 'Gd': 157.25, 'Tb': 158.93, 'Dy': 162.50,
    'Ho': 164.93, 'Er': 167.26, 'Tm': 168.93, 'Yb': 173.05, 'Lu': 174.97, 'Hf': 178.49, 'Ta': 180.95, 'W': 183.84,
    'Re': 186.21, 'Os': 190.23, 'Ir': 192.22, 'Pt': 195.08, 'Au': 196.97, 'Hg': 200.59, 'Tl': 204.38, 'Pb': 207.2,
    'Bi': 208.98, 'Th': 232.04, 'Pa': 231.04, 'U': 238.03,
}
# An amount of substance per liter, as mmol/L per unit (mg/L = mmol/L x g/mol). "Um" is how some software writes µM.
VENDOR_MOLAR_UNITS = {'nmol/l': 1e-6, 'nm': 1e-6, 'µmol/l': 1e-3, 'umol/l': 1e-3, 'µm': 1e-3, 'um': 1e-3,
                      'mmol/l': 1.0, 'mm': 1.0, 'mol/l': 1e3, 'm': 1e3}


def _unit_tokens(text):
    t = unicodedata.normalize('NFKC', str(text or '')).casefold().replace(' ', '')
    return t.replace('μ', 'µ')


# The short forms are known by their capital M: "nm" and "mm" are lengths (a wavelength is given in nm), not nM and mM.
MOLAR_SHORT_RE = re.compile(r'(?<![A-Za-zµ/])(nM|mM|[uUµ]M|Um|M)(?![A-Za-z0-9/])')


def vendor_molar_unit(text):
    """The unit, when the text gives an amount of substance per liter (µM, mmol/L), or None."""
    t = _unit_tokens(text)
    written = unicodedata.normalize('NFKC', str(text or '')).replace(' ', '').replace('μ', 'µ')
    short = MOLAR_SHORT_RE.search(written)
    if short:
        return short.group(1).casefold().replace('μ', 'µ')
    for unit in sorted((u for u in VENDOR_MOLAR_UNITS if '/' in u), key=len, reverse=True):
        if re.search(r'(?<![a-zµ/])' + re.escape(unit) + r'(?![a-z0-9/])', t):
            return unit
    return None


# Concentrations in the solid sample (an instrument calibrated with solid reference materials), to mg/kg.
VENDOR_SOLID_UNITS = {'wt%': 1e4, '%': 1e4, 'g/kg': 1e3, 'mg/kg': 1.0, 'µg/g': 1.0, 'ug/g': 1.0, 'ppm': 1.0,
                      'µg/kg': 1e-3, 'ug/kg': 1e-3, 'ppb': 1e-3}
SOLID_ONLY_UNITS = ('wt%', '%', 'g/kg', 'mg/kg', 'µg/g', 'ug/g', 'µg/kg', 'ug/kg')


def vendor_solid_unit(text):
    """The unit, when the text names a concentration that exists only in a solid (%, mg/kg, µg/g), or None."""
    t = _unit_tokens(text)
    for unit in sorted(SOLID_ONLY_UNITS, key=len, reverse=True):
        if re.search(r'(?<![a-zµ/])' + re.escape(unit) + r'(?![a-z0-9/])', t) or t == unit:
            return unit
    return None


def vendor_unit_factor(text, element=None, solid=False):
    """With solid=True (the export's concentrations are in the solid sample), the factor to mg/kg instead."""
    if solid:
        t = _unit_tokens(text)
        for unit in sorted(VENDOR_SOLID_UNITS, key=len, reverse=True):
            if re.search(r'(?<![a-zµ/])' + re.escape(unit) + r'(?![a-z0-9/])', t) or t == unit:
                return VENDOR_SOLID_UNITS[unit]
        return None
    return _vendor_unit_factor_solution(text, element)


def _vendor_unit_factor_solution(text, element=None):
    """The factor to mg/L of a unit written in a header or a unit cell ("Y (ppb)", "Conc (µg/L)"), or None. An
    amount of substance (µM, mmol/L) is converted with the element's standard atomic weight, so it needs the element."""
    # as one word ("mg / L") and with its spaces ("Gehalt mg/L")
    for t in (_unit_tokens(text), ' '.join(unicodedata.normalize('NFKC', str(text or '')).casefold().split()).replace('μ', 'µ')):
        for unit in sorted(VENDOR_UNITS, key=len, reverse=True):
            if re.search(r'(?<![a-zµ])' + re.escape(unit.replace('μ', 'µ')) + r'(?![a-z0-9])', t):
                return VENDOR_UNITS[unit]
    molar = vendor_molar_unit(text)
    if molar and element in ATOMIC_WEIGHTS:
        return VENDOR_MOLAR_UNITS[molar] * ATOMIC_WEIGHTS[element]
    return None


def vendor_unit_known(text):
    """True when the text names a unit Plasmatti can convert (a mass or an amount of substance per liter)."""
    return vendor_unit_factor(text) is not None or vendor_molar_unit(text) is not None


SPREADSHEET_ML = 'urn:schemas-microsoft-com:office:spreadsheet'


def is_spreadsheet_ml(path):
    """True for an Excel 2003 XML workbook (SpreadsheetML), the XML export of Qtegra and other programs."""
    p = Path(path)
    if p.suffix.lower() != '.xml' or not p.is_file():
        return False
    with open(p, 'rb') as fh:
        head = fh.read(4000)
    return SPREADSHEET_ML.encode() in head


def read_spreadsheet_ml(path):
    """The first worksheet of an Excel 2003 XML workbook as rows of cells (numbers as numbers). Empty cells and
    rows skipped with ss:Index are filled in, so columns keep their place. Files with a DOCTYPE or entity
    declarations are refused (no expansion of entities)."""
    import xml.etree.ElementTree as ET
    p = Path(path)
    if p.stat().st_size > 300_000_000:
        raise ValueError(f'{p.name}: the file is too large.')
    raw = p.read_bytes()
    if b'<!DOCTYPE' in raw[:20000] or b'<!ENTITY' in raw:
        raise ValueError(f'{p.name}: the XML file declares a document type or entities, which Plasmatti does not read.')
    ss = '{%s}' % SPREADSHEET_ML
    rows, in_sheet, done, percent, cells = [], False, False, set(), 0
    for event, el in ET.iterparse(io.BytesIO(raw), events=('start', 'end')):
        if done:
            break
        if event == 'end' and el.tag == ss + 'Style':
            shown = el.find(ss + 'NumberFormat')
            code = '' if shown is None else shown.get(ss + 'Format') or ''
            if code == 'Percent' or tables._percent_format(code):
                percent.add(el.get(ss + 'ID'))
        elif event == 'start' and el.tag == ss + 'Worksheet':
            in_sheet = True
        elif event == 'end' and el.tag == ss + 'Worksheet':
            done = True
        elif event == 'end' and in_sheet and el.tag == ss + 'Row':
            at = el.get(ss + 'Index')
            if at is not None:
                if int(at) > tables.MAX_SHEET_ROWS:
                    raise ValueError(f'{p.name}: a row is outside the limits of an Excel sheet, so the file is damaged.')
                while len(rows) < int(at) - 1:
                    rows.append([])
            row = []
            for cell in el.findall(ss + 'Cell'):
                at = cell.get(ss + 'Index')
                if at is not None:
                    if int(at) > tables.MAX_SHEET_COLUMNS:
                        raise ValueError(f'{p.name}: a cell is outside the limits of an Excel sheet, so the file is damaged.')
                    while len(row) < int(at) - 1:
                        row.append('')
                data = cell.find(ss + 'Data')
                text = '' if data is None else ''.join(data.itertext())
                if data is not None and data.get(ss + 'Type') == 'Number':
                    try:
                        in_percent = cell.get(ss + 'StyleID') in percent
                        value = excel_number(float(Decimal(text) * 100) if in_percent else float(text), in_percent,
                                             cell.get(ss + 'Formula') is not None)
                    except (ValueError, ArithmeticError):
                        value = text
                elif cell.get(ss + 'Formula') is not None and not text:
                    value = FORMULA_WITHOUT_VALUE
                else:
                    value = text
                row.append(value)
                merge = cell.get(ss + 'MergeAcross')
                if merge:
                    row.extend([''] * min(int(merge), tables.MAX_SHEET_COLUMNS))
            cells += len(row)
            if cells > tables.MAX_SHEET_CELLS:
                raise ValueError(f'{p.name}: the sheet is too large to be read.')
            rows.append(row)
            el.clear()
    if not in_sheet:
        raise ValueError(f'{p.name}: no worksheet was found in the XML workbook.')
    return rows


def numbered_channel(channel, number):
    """The name of the second, third and later measurement of the same wavelength: "Fe 239.563 axial (line 2)"."""
    return channel if number == 1 else f'{channel} (line {number})'


def repeated_lines_note(twins):
    """The import note on lines measured more than once; twins: {channel: [internal standard of each, or '']}."""
    several = {c: v for c, v in twins.items() if len(v) > 1}
    parts = [f'{c} ({len(v)} times' + (', with the internal standards ' + ' and '.join(v) if len(set(v)) > 1 and all(v) else '')
             + ')' for c, v in sorted(several.items())]
    return ('These wavelengths are measured more than once in every solution (for example in two views or with two internal '
            'standards). Plasmatti keeps each of them as a line of its own and numbers them in the order of the file: '
            + ', '.join(parts) + '.')


def _solution_blocks(rows, profile):
    """Which row starts a solution, for a table without a time, a run number or a replicate number: a set of row numbers,
    or None when the rows do not show it. The export writes the same lines in the same order for every solution, so
    the rows with one name hold this block once, or more times when the solution was measured again directly after."""
    cols = profile['columns']
    groups = []
    for r in range(profile['first_data_row'], len(rows)):
        row = rows[r]
        label, line = (_cell_text(row[cols[f]]) if cols[f] < len(row) else '' for f in ('label', 'line'))
        if not label and not line:
            continue
        if cols.get('wavelength') is not None and cols['wavelength'] < len(row):
            line += ' ' + _cell_text(row[cols['wavelength']])
        if cols.get('view') is not None and cols['view'] < len(row):
            line += ' ' + _cell_text(row[cols['view']])
        if not groups or groups[-1][0] != label:
            groups.append((label, []))
        groups[-1][1].append((r, line))
    if not groups:
        return None
    block = min(([x for _, x in g] for _, g in groups), key=len)
    for size in range(1, len(block) + 1):                    # a solution measured twice in a row, everywhere
        if len(block) % size == 0 and block == block[:size] * (len(block) // size):
            block = block[:size]
            break
    starts = set()
    for _, group in groups:
        found = [x for _, x in group]
        if len(found) % len(block) or found != block * (len(found) // len(block)):
            return None
        starts.update(group[i][0] for i in range(0, len(group), len(block)))
    return starts


def _internal_standard_lines(rows, profile):
    """Lines of a Qtegra export that are internal standards: the other lines have a concentration in the solution, and
    these have a percentage (the recovery) and no standard concentration. They are not results."""
    q, u, names = profile.get('quantity_row'), profile.get('unit_row'), profile.get('quantities') or {}
    if q is None or u is None or names.get('mean') != QTEGRA_QUANTITIES['mean']:
        return set()
    percent, solution, with_standard = set(), set(), set()
    for c, cell in enumerate(rows[profile['line_row']]):
        channel = vendor_channel(cell)
        if channel is None or c >= len(rows[q]) or c >= len(rows[u]):
            continue
        what, unit = _cell_text(rows[q][c]), _cell_text(rows[u][c])
        if what == names['mean']:
            if vendor_solid_unit(unit) in ('%', 'wt%'):
                percent.add(channel)
            elif vendor_unit_known(unit):
                solution.add(channel)
        elif what == names.get('nominal') and any(_cell_text(r[c]) for r in rows[profile['first_data_row']:] if c < len(r)):
            with_standard.add(channel)
    elements = {c.split()[0] for c in solution} | {c.split()[0] for c in with_standard}
    return {c for c in percent if c.split()[0] in INTERNAL_STANDARD_ELEMENTS and c.split()[0] not in elements} if solution else set()


class ExcelNumber(float):
    """A number of an Excel cell, as Excel shows it (a cell that shows 2 % is 2), with what the cell is."""
    percent = formula = False


FORMULA_WITHOUT_VALUE = 'formula without a saved result'


def excel_number(value, percent, formula):
    """The number with its marks; a plain number stays as it is."""
    if not (percent or formula) or isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    shown = ExcelNumber(value)
    shown.percent, shown.formula = percent, formula
    return shown


def read_vendor_table(path):
    """The first sheet of a workbook (also an Excel 2003 XML workbook), or a CSV or text file (separator and
    encoding found from the file), as rows of cell texts. Numbers in a workbook are kept as numbers."""
    p = Path(path)
    if is_spreadsheet_ml(p):
        return read_spreadsheet_ml(p)
    if p.suffix.lower() in importers._SPREADSHEET:
        sheets = tables.read_workbook(str(p))
        if not sheets:
            raise ValueError(f'{p.name}: the workbook has no sheet.')
        sh = sheets[0]
        return [[FORMULA_WITHOUT_VALUE if (r, c) in sh.formulas and (r, c) not in sh.cells else
                 excel_number(sh.shown(r, c), (r, c) in sh.percent, (r, c) in sh.formulas) for c in range(sh.ncols)]
                for r in range(sh.nrows)]
    raw = p.read_bytes()
    for encoding in ('utf-8-sig', 'utf-16', 'cp1252'):
        try:
            text = raw.decode(encoding)
            if encoding == 'utf-16' and not raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
                continue
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f'{p.name}: the file is not readable as text.')
    sample = '\n'.join(text.splitlines()[:30])
    counts = {d: sample.count(d) for d in (';', '\t', ',')}
    delimiter = max(counts, key=lambda d: (counts[d], d == ';'))
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _vendor_number(value, decimal):
    """A number from an export cell, or None when the cell is empty. Text that is not a number (an instrument flag
    such as "OR", "uncal", "####") raises ValueError with the text."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if math.isfinite(float(value)) else None
    text = _cell_text(value)
    if not text or text in ('-', '--', 'n/a', 'N/A', 'NaN', 'nan'):
        return None
    return importers.number(text, decimal=decimal)


def _number_columns(rows, profile):
    """The columns that hold concentrations and their statistics. Names, wavelengths and run numbers are not among them."""
    if profile['layout'] == 'wide':
        return [c for c, cell in enumerate(rows[profile['line_row']]) if vendor_channel(cell) is not None]
    fields_ = ('mean', 'calibration', 'sd', 'rsd', 'nominal')
    return sorted({profile['columns'][f] for f in fields_ if profile['columns'].get(f) is not None}
                  | {c for c in profile.get('replicate_cols') or [] if c is not None})


_COMMA_SURE = re.compile(r'[+-]?(?:0?,\d+|\d+,(?:\d{1,2}|\d{4,})|\d+,\d+[eE][+-]?\d+|\d{1,3}(?:\.\d{3})+,\d+)(?:[eE][+-]?\d+)?')
_DOT_SURE = re.compile(r'[+-]?(?:\d*\.\d+|\d{1,3}(?:,\d{3})+\.\d+)(?:[eE][+-]?\d+)?')
_MARK_UNCLEAR = re.compile(r'[+-]?[1-9]\d{0,2},\d{3}')


def _vendor_decimal(rows, profile):
    """The decimal mark of an export, 'comma' or 'dot', from its concentrations only: the dot of a wavelength (317.933) or
    of a sample name says nothing about them. Raises VendorDecimalUnclear when every number can mean two things (1,234),
    and ValueError when the concentrations are written in two ways."""
    comma = dot = unclear = ''
    columns = _number_columns(rows, profile)
    for row in rows[profile.get('first_data_row', 0):]:
        for c in columns:
            if c >= len(row) or not isinstance(row[c], str):
                continue
            t = re.sub(r"[\s'\u2019]", '', row[c].replace('\u2212', '-'))
            if _COMMA_SURE.fullmatch(t):
                comma = comma or t
            elif _DOT_SURE.fullmatch(t):
                dot = dot or t
            elif _MARK_UNCLEAR.fullmatch(t):
                unclear = unclear or t
    if comma and dot:
        raise ValueError(f'The concentrations are written in two ways ("{comma}" and "{dot}"), so Plasmatti cannot read them '
                         'safely. Export the run again with one decimal mark.')
    if unclear and not comma and not dot:
        raise VendorDecimalUnclear(None, unclear)
    return 'comma' if comma else 'dot'


# Elements that are commonly added as internal standards.
INTERNAL_STANDARD_ELEMENTS = {'Sc', 'Y', 'In', 'Yb', 'Lu', 'Rh', 'Eu', 'Tb', 'Be', 'Ga', 'Ge', 'Cs', 'Sb'}
QTEGRA_QUANTITIES = {'mean': 'ExtCal.Average', 'sd': 'ExtCal.STD', 'rsd': 'ExtCal.RSD',
                     'nominal': 'ExtCal.StandardConcentration', 'rep': 'ExtCal.Concentration',
                     'calibration': 'MeasuredConcentration.Average'}
# ExtCal.Average and ExtCal.Concentration are corrected for the dilution or special blank set in Qtegra;
# MeasuredConcentration.Average is the concentration in the measured solution, without that correction
# (Qtegra ISDS 2.10 SR3 software manual, BRE0015330 C, Table 6-3). When both are exported and differ, the
# measured solution is used (_to_measured_solution), as for Agilent ICP Expert.
# 'rep': the concentration of each run (one column per run and line; the run number, from 0, is in the row
# between the quantity row and the line row), as in a Qtegra export with the individual runs.
# A column in which the instrument marks its results. A mark that names a saturated detector stops the result; other marks
# are named in the import notes.
STATUS_HEADERS = ('flag', 'flags', 'status', 'error', 'errors', 'error code', 'result flag', 'result flags')
SATURATED_RE = re.compile(r'satur|overflow|off[- ]?scale|detector over', re.I)
STATUS_FINE = {'', 'ok', 'none', 'no', '-', '0', 'valid', 'good', 'pass', 'passed', 'n/a'}
LONG_ALIASES = {
    'label': ('solution label', 'sample label', 'sample id', 'sample name', 'sample', 'solution', 'label', 'name'),
    'sequence': ('sequence', 'seq', 'seq.', 'run', 'run no', 'run number', 'measurement', '#', 'no', 'no.', 'index'),
    'position': ('rack:tube', 'rack tube', 'position', 'pos', 'tube', 'vial', 'autosampler position', 'as position'),
    'line': ('element', 'element label', 'analyte', 'analyte name', 'line', 'element line', 'wavelength', 'element/wavelength'),
    'mean': ('soln conc', 'solution concentration', 'concentration', 'conc', 'conc.', 'mean', 'average', 'result',
             'unadjusted data', 'value', 'conc (calib)', 'mean conc', 'soln conc.'),
    'sd': ('sd', 'std', 'stdev', 'std dev', 'standard deviation', 'conc sd', 'sd conc'),
    'rsd': ('%rsd', 'rsd', 'rsd %', '% rsd', 'rsd (%)'),
    'replicate': ('replicate', 'replicate number', 'rep', 'rep.', 'replicate no'),
    'nominal': ('standard concentration', 'std conc', 'stnd conc', 'nominal concentration', 'expected concentration',
                'cal conc'),
    'view': ('view', 'plasma view', 'viewing mode'),
    'unit': ('units', 'unit', 'conc units', 'concentration units', 'calib units'),
    'type': ('type', 'solution type', 'sample type'),
    'status': STATUS_HEADERS,
}


def _vendor_header_key(text):
    t = unicodedata.normalize('NFKC', _cell_text(text)).casefold()
    t = re.sub(r'\[[^\]]*\]|\((?:mg|µg|ug|μg|ng|g)/l\)|\((?:ppm|ppb|ppt)\)', '', t)
    return re.sub(r'\s+', ' ', t).strip()


def _check_same_headers(rows, header_row, columns):
    """Stops when a column that is read has the same header as another one with other values."""
    keys = [_vendor_header_key(c) for c in rows[header_row]]
    for c in {x for f, x in columns.items() if x is not None and f not in ('view', 'type', 'time')}:
        for other in range(len(keys)):
            if other == c or not keys[c] or keys[other] != keys[c]:
                continue
            for row in rows[header_row + 1:]:
                a, b = (_cell_text(row[x]) if x < len(row) else '' for x in (c, other))
                if a != b:
                    raise ValueError(f'Two columns have the header "{_cell_text(rows[header_row][c])}" and hold different values '
                                     f'("{a}" and "{b}"), so Plasmatti cannot tell which one is right. Remove one of them from '
                                     'the export.')


def detect_vendor_profile(rows):
    """A profile for a table whose layout Plasmatti recognizes, or None (the user then describes it once)."""
    for r, row in enumerate(rows[:12]):
        texts = [_cell_text(c) for c in row]
        if QTEGRA_QUANTITIES['mean'] in texts:
            line_row = next((k for k in range(r + 1, min(r + 6, len(rows)))
                             if sum(vendor_channel(c) is not None for c in rows[k]) >= 1), None)
            if line_row is None:
                return None
            unit_row = next((k for k in range(line_row + 1, min(line_row + 3, len(rows)))
                             if any(vendor_unit_known(c) for c in rows[k])), None)
            first = (unit_row if unit_row is not None else line_row) + 1
            return {'name': 'Thermo Qtegra LabBook export', 'version': VENDOR_PROFILE_VERSION, 'layout': 'wide',
                    'quantity_row': r, 'line_row': line_row, 'unit_row': unit_row, 'first_data_row': first,
                    'sequence_col': 0, 'label_col': 1, 'position_col': None,
                    'quantities': dict(QTEGRA_QUANTITIES), 'default_unit': ''}
    for r, row in enumerate(rows[:12]):
        squeezed = [re.sub(r'[\s_]+', '', _cell_text(c)).casefold() for c in row]
        if {'label', 'type', 'element', 'unadjusteddata', 'concentration', 'unit'} <= set(squeezed):
            at = {k: i for i, k in reversed(list(enumerate(squeezed)))}
            reps = sorted((int(m.group(1)), i) for i, k in enumerate(squeezed)
                          for m in [re.fullmatch(r'concentrationreplicate(\d+)', k)] if m)
            columns = {'label': at['label'], 'type': at['type'], 'line': at['element'], 'view': at.get('elementlabel'),
                       'mean': at['concentration'], 'calibration': at['unadjusteddata'], 'unit': at['unit'],
                       'sd': at.get('concentrationsd'), 'rsd': at.get('concentration%rsd', at.get('concentrationprsd')),
                       'time': at.get('datetime'), 'weight': at.get('weight'), 'volume': at.get('volume'),
                       'dilution': at.get('dilution'), 'internal_standard': at.get('internalstandard'),
                       'status': at.get('flags')}
            _check_same_headers(rows, r, columns)
            return {'name': 'Agilent ICP Expert export', 'version': VENDOR_PROFILE_VERSION, 'layout': 'long',
                    'header_row': r, 'first_data_row': r + 1,
                    'columns': {k: v for k, v in columns.items() if v is not None},
                    'replicate_cols': [i for _, i in reps], 'standard_types': ['STD'], 'skip_units': ['Ratio'],
                    'default_unit': ''}
    for r, row in enumerate(rows[:12]):
        keys = [_vendor_header_key(c) for c in row]
        found = {}
        for field_, aliases in LONG_ALIASES.items():
            for c, k in enumerate(keys):
                if k in aliases and c not in found.values():
                    found[field_] = c
                    break
        if {'label', 'line', 'mean'} <= set(found):
            _check_same_headers(rows, r, found)
            # only the header of the concentrations gives their unit: "Wavelength (nm)" and "SD (ppb)" do not
            mean_header = _cell_text(row[found['mean']])
            unit = mean_header if vendor_unit_known(mean_header) else ''
            data = next((d for d in rows[r + 1:r + 6] if any(_cell_text(x) for x in d)), [])
            line_cell = _cell_text(data[found['line']]) if found['line'] < len(data) else ''
            if data and vendor_channel(line_cell) is None:
                # the element and the wavelength in two columns ("Si" and "251.611")
                wl = next((c for c, k in enumerate(keys) if k in ('wavelength', 'wavelength (nm)', 'wl', 'line (nm)')), None)
                el = next((c for c, k in enumerate(keys) if k in ('element', 'analyte name', 'analyte', 'element name')
                           and c < len(data) and _cell_text(data[c]) in identification.ELEMENTS), None)
                if wl is not None and el is not None and vendor_channel(f'{_cell_text(data[el])} {_cell_text(data[wl])}'):
                    found['line'], found['wavelength'] = el, wl
            profile = {'name': 'Table with one row per solution and line', 'version': VENDOR_PROFILE_VERSION,
                       'layout': 'long', 'header_row': r, 'first_data_row': r + 1,
                       'columns': found, 'default_unit': unit or ''}
            if 'type' in found:
                # as in Agilent and Varian exports: a calibration standard's row holds its nominal concentration
                profile['standard_types'] = ['STD', 'Std', 'Standard', 'Cal']
            return profile
    return None


def _vendor_solutions_wide(rows, profile, decimal, problems):
    """{solution index: {'label', 'sequence', 'position', 'lines': {channel: {'mean', 'sd', 'rsd', 'nominal',
    'error', 'reps'}}}} from a table with one row per solution and the lines across."""
    q_row = profile.get('quantity_row')
    line_row = profile['line_row']
    unit_row = profile.get('unit_row')
    quantities = profile.get('quantities') or {'mean': None}
    columns = defaultdict(dict)               # quantity field -> {column: channel}
    factors, converted = {}, set()
    run_of = {}                               # per-run column -> run number
    partial = set()                           # measurements whose runs are not all in the export
    empty = []                                # measurements without any value
    for c, cell in enumerate(rows[line_row]):
        channel = vendor_channel(cell)
        if channel is None or channel in profile.get('_leave_out', ()):
            continue
        quantity = _cell_text(rows[q_row][c]) if q_row is not None and c < len(rows[q_row]) else None
        field_ = next((f for f, name in quantities.items() if name is None or name == quantity), None)
        if field_ is None:
            continue
        if field_ == 'rep':
            run = None
            for k in range(q_row + 1, line_row) if q_row is not None else ():
                try:
                    run = int(_vendor_number(rows[k][c], 'dot')) if c < len(rows[k]) else run
                except (TypeError, ValueError):
                    pass
            if run is None:
                continue                      # a per-run column without its run number is not used
            run_of[c] = run
        elif channel in columns[field_].values():
            raise ValueError(f'The line "{_cell_text(cell)}" appears twice for the same quantity; Plasmatti cannot tell the '
                             'two columns apart. Remove one of them from the export.')
        columns[field_][c] = channel
        unit = _cell_text(rows[unit_row][c]) if unit_row is not None and c < len(rows[unit_row]) else ''
        element = channel.split()[0]
        solid = bool(profile.get('_solid'))
        factors[c] = (vendor_unit_factor(unit, element, solid) or vendor_unit_factor(profile.get('default_unit'), element, solid)
                      or vendor_unit_factor(cell, element, solid))
        if factors[c] is not None and not solid and not vendor_unit_factor(unit or profile.get('default_unit') or cell):
            converted.add(element)
    if not columns.get('mean'):
        raise ValueError('No column with the average concentrations was found.')
    for field_ in ('mean', 'sd', 'nominal', 'rep'):
        for c, channel in columns.get(field_, {}).items():
            if factors.get(c) is None:
                unit = _cell_text(rows[unit_row][c]) if unit_row is not None and c < len(rows[unit_row]) else ''
                if not unit and not any(x is not None for x in factors.values()):
                    raise VendorUnitMissing(None, _unit_examples_wide(rows, profile, columns['mean']))
                raise ValueError(f'{channel}: ' + _vendor_unit_problem(unit, None))
    solutions = {}
    for r in range(profile['first_data_row'], len(rows)):
        row = rows[r]
        label = _cell_text(row[profile['label_col']]) if profile['label_col'] < len(row) else ''
        if not label:
            continue
        index = len(solutions) + 1
        seq = position = index
        for key in ('sequence_col', 'position_col'):
            col = profile.get(key)
            if col is not None and col < len(row):
                try:
                    value = int(_vendor_number(row[col], 'dot'))
                    seq, position = (value, position) if key == 'sequence_col' else (seq, value)
                except (TypeError, ValueError):
                    pass
        lines = defaultdict(dict)
        for field_, cols in columns.items():
            for c, channel in cols.items():
                cell = row[c] if c < len(row) else ''
                try:
                    value = _vendor_number(cell, decimal)
                except ValueError:
                    if field_ == 'mean':
                        lines[channel]['error'] = f'The export gives "{_cell_text(cell)}" instead of a concentration.'
                    continue
                if value is None:
                    continue
                if field_ != 'rsd':
                    _check_percent_cell(cell, next((u for u in (
                        _cell_text(rows[unit_row][c]) if unit_row is not None and c < len(rows[unit_row]) else '',
                        profile.get('default_unit'), _cell_text(rows[line_row][c])) if u), ''), r + 1)
                if field_ == 'rep':
                    lines[channel].setdefault('_runs', []).append((run_of[c], value * factors[c]))
                    continue
                lines[channel][field_] = value if field_ == 'rsd' else value * factors[c]
        for channel, line in lines.items():
            runs = sorted(line.pop('_runs', []))
            expected = sum(1 for ch in columns.get('rep', {}).values() if ch == channel)
            if runs and 'error' not in line and len(runs) == expected and expected >= 2:
                line['reps'] = [v for _, v in runs]
            elif runs and expected >= 2:
                partial.add((index, label))
        if not lines:
            empty.append(f'{label} (row {r + 1})')
        solutions[index] = {'label': label, 'sequence': seq, 'position': position, 'lines': dict(lines), 'row': r + 1}
    if empty:
        problems.append(f'{len(empty)} measurement(s) have no values in the export (empty or N/A), so they are not '
                        'imported: ' + ', '.join(empty[:6]) + (', and others.' if len(empty) > 6 else '.'))
    if converted:
        problems.append(_molar_note(converted))
    if partial:
        names = sorted({name for _, name in partial})
        problems.append(f'For {len(partial)} measurement(s) the export does not give the concentration of every run (for '
                        f'example {", ".join(names[:3])}); their means are used, without the replicate test.')
    return solutions


def _unit_examples_wide(rows, profile, mean_columns):
    """The first concentrations of a wide table, as (solution, line, exported text), shown when the unit is asked."""
    found = []
    for row in rows[profile['first_data_row']:]:
        label = _cell_text(row[profile['label_col']]) if profile['label_col'] < len(row) else ''
        for c, channel in mean_columns.items():
            if label and c < len(row) and re.search('[1-9]', _cell_text(row[c])):
                found.append((label, channel, _cell_text(row[c])))
                if len(found) == 6:
                    return found
    return found


def _vendor_unit_problem(unit, row_number, solid=False):
    """The message for a unit Plasmatti cannot turn into mg/L of the measured solution (or mg/kg of the solid)."""
    where = f'Row {row_number}: ' if row_number else ''
    if solid:
        return (where + f'the export gives concentrations in the solid sample, and "{unit}" is not a unit of a '
                'concentration in a solid that Plasmatti can convert to mg/kg (%, mg/kg, µg/g, ppm or ppb).')
    if not unit:
        return (where + 'the unit of the concentrations is not given. Plasmatti needs it (mg/L, ppm, µg/L or ppb) to '
                'report mg/L.')
    if vendor_molar_unit(unit):
        return (where + f'the concentrations are in "{unit}", an amount of substance, and the element has no standard '
                'atomic weight to convert it to mg/L; export the concentrations in mg/L, ppm, µg/L or ppb.')
    return (where + f'the unit "{unit}" is not one Plasmatti can convert to mg/L (mg/L, ppm, µg/L, ppb or ng/L).')


def _check_percent_cell(cell, unit, row_number):
    """Stops when an Excel cell shows a percentage and the unit of the concentration is another one."""
    if getattr(cell, 'percent', False) and vendor_solid_unit(unit) not in ('%', 'wt%'):
        raise ValueError(f'Row {row_number}: the Excel cell shows {float(cell):g} %, and the unit of this concentration is '
                         f'"{unit}". Correct the unit or the format of the cell in the file.')


def _vendor_step(cell, decimal):
    """The last decimal place of an exported number (0.01 for 0.17): its rounding is half of it."""
    text = _cell_text(cell).replace(decimal or '.', '.').lower().split('e')[0]
    places = len(text.split('.', 1)[1]) if '.' in text else 0
    return 10.0 ** -min(places, 12)


def _vendor_solutions_long(rows, profile, decimal, problems):
    """The same structure from a table with one row per solution and line. The replicates can be rows (a replicate
    number column) or columns (replicate_cols). Rows of a type in standard_types hold the standards' nominal
    concentrations (as in an Agilent ICP Expert export), not measurements. Rows in a unit of skip_units (for example
    the "Ratio" of an internal standard) are not concentrations and are left out."""
    cols = profile['columns']
    get = lambda row, f: row[cols[f]] if f in cols and cols[f] is not None and cols[f] < len(row) else ''
    unit_text = profile.get('default_unit') or ''
    standard_types = {t.casefold() for t in profile.get('standard_types') or []}
    skip_units = {u.casefold() for u in profile.get('skip_units') or []}
    rep_cols = [c for c in profile.get('replicate_cols') or [] if c is not None]
    header = rows[profile['header_row']]
    header_unit = {f: _cell_text(header[c]) for f, c in cols.items() if c is not None and c < len(header)}
    solutions, current, seen_lines, converted = {}, None, set(), set()
    twins, no_unit, examples, values_without_unit = {}, {}, [], set()
    timed = any(_cell_text(get(row, f)) for row in rows[profile['first_data_row']:] for f in ('sequence', 'time', 'replicate'))
    starts = None if timed else _solution_blocks(rows, profile)
    block_number, count_key, counted = 0, None, defaultdict(int)
    names_of_run, marks_found = defaultdict(list), []
    for r in range(profile['first_data_row'], len(rows)):
        row = rows[r]
        # (a header that ends with empty cells, as in Prodigy exports, says that more values follow)
        if len(row) > len(header) and _cell_text(header[-1]) and any(_cell_text(x) for x in row[len(header):]):
            raise ValueError(f'Row {r + 1} has more values than the table has columns, so the values can be in the wrong columns. '
                             'Export the run again (for example with a semicolon between the columns).')
        label = _cell_text(get(row, 'label'))
        line_text = _cell_text(get(row, 'line'))
        if not label and not line_text:
            continue
        if _cell_text(get(row, 'wavelength')):
            line_text = f'{line_text} {_cell_text(get(row, "wavelength"))}'
        view = re.search(r'axial|radial', _cell_text(get(row, 'view')), re.I)   # "Axial", or a label such as "Ca axial"
        channel = vendor_channel(line_text)
        if channel is not None and view and channel.endswith(' unknown'):
            channel = channel[:-len('unknown')] + view.group(0).lower()
        if channel is None:
            problems.append(f'Row {r + 1}: "{line_text}" is not a wavelength that Plasmatti knows, so the row is not used.')
            continue
        unit = _cell_text(get(row, 'unit')) or unit_text
        replicate = _cell_text(get(row, 'replicate'))
        seq_text = _cell_text(get(row, 'sequence'))
        if seq_text and not label and current is not None and solutions[current]['run'] == seq_text:
            label = solutions[current]['label']            # the name is written in the first row of the measurement only
        # one run number with two names: two measurements, never the values of one under the name of the other
        key = (seq_text, label) if seq_text else (label, _cell_text(get(row, 'time')))
        if seq_text and label not in names_of_run[seq_text]:
            names_of_run[seq_text].append(label)
        has_key = bool(seq_text or _cell_text(get(row, 'time')))
        if starts is not None:
            if r in starts:
                block_number += 1
            key = block_number
        if key != count_key:
            count_key, counted = key, defaultdict(int)
        if unit.casefold() in skip_units:
            continue
        if not replicate and (has_key or starts is not None):
            # the same line again in one solution (another view that the export does not name, or another internal
            # standard) is a line of its own; the order of the lines is the same in every solution
            counted[channel] += 1
            reference = _cell_text(get(row, 'internal_standard'))
            known = twins.setdefault(channel, [])
            if len(known) < counted[channel]:
                known.append('' if reference in ('', '-') else re.sub(r'\s*nm\b|[()]', '', reference))
            channel = numbered_channel(channel, counted[channel])
        if not unit and 'unit' in cols and not (header_unit.get('mean') and vendor_unit_known(header_unit.get('mean'))):
            # a line without a unit (Teledyne Leeman exports leave it empty on lines that were not reported):
            # its concentration cannot be read, so the line is left out
            no_unit.setdefault(channel, r + 1)
            text = _cell_text(get(row, 'mean'))
            if re.search('[1-9]', text):
                values_without_unit.add(channel)
            if len(examples) < 6 and re.search('[1-9]', text):
                examples.append((label, channel, text))
            continue
        new = (current is None or key != solutions[current]['key']
               or (starts is None and not has_key and channel in seen_lines and not replicate))
        if replicate and not new and replicate in solutions[current]['replicates'][channel]:
            # the replicate numbers start again: the solution was measured once more
            if has_key:
                raise ValueError(f'Row {r + 1}: replicate {replicate} of {channel} is given twice for "{label}" in one '
                                 'measurement, so Plasmatti cannot tell the measurements apart. Export the run again with a '
                                 'different run number for each measurement.')
            new = True
        if new:
            current = len(solutions) + 1
            seen_lines = set()
            seq = position = current
            position_given = False
            try:
                seq = int(_vendor_number(seq_text, 'dot')) if seq_text else current
            except (TypeError, ValueError):
                pass
            try:
                position = int(_vendor_number(get(row, 'position'), 'dot'))
                position_given = True
            except (TypeError, ValueError):
                position = seq
            solutions[current] = {'label': label, 'sequence': seq, 'position': position, 'lines': {}, 'key': key,
                                  'row': r + 1, 'run': seq_text, 'replicates': defaultdict(list),
                                  'position_text': _cell_text(get(row, 'position')) if position_given else ''}
            factor = _explicit_factor([get(row, f) for f in ('weight', 'volume', 'dilution')], decimal)
            if factor is not None:
                solutions[current]['factor'] = factor
        seen_lines.add(channel)
        if replicate:
            solutions[current]['replicates'][channel].append(replicate)
        line = solutions[current]['lines'].setdefault(channel, {})
        is_standard = bool(standard_types) and _cell_text(get(row, 'type')).casefold() in standard_types

        def factor_for(f, element=channel.split()[0], solid=bool(profile.get('_solid'))):
            by_header = vendor_unit_factor(header_unit.get(f), element, solid)
            by_row = vendor_unit_factor(_cell_text(get(row, 'unit')), element, solid)
            if by_header and by_row and not math.isclose(by_header, by_row, rel_tol=1e-9):
                raise ValueError(f'Row {r + 1}: the header "{header_unit.get(f)}" and the unit "{_cell_text(get(row, "unit"))}" of '
                                 'this row do not agree. Correct the unit in the instrument software and export the run again.')
            factor = by_header or vendor_unit_factor(unit, element, solid)
            if factor is None and not unit:
                raise VendorUnitMissing(None, [(label, channel, _cell_text(get(row, 'mean')))])
            if factor is None:
                raise ValueError(_vendor_unit_problem(unit, r + 1, solid))
            if not solid and vendor_unit_factor(header_unit.get(f)) is None and vendor_unit_factor(unit) is None:
                converted.add(element)
            return factor
        if is_standard:
            # the concentration given for a calibration standard is its nominal value, not a measurement
            for f in ('calibration', 'mean'):
                try:
                    value = _vendor_number(get(row, f), decimal)
                except ValueError:
                    value = None
                if value is not None:
                    line['nominal'] = value * factor_for(f)
                    break
            solutions[current]['instrument_calibration'] = True
            continue
        for f in ('mean', 'calibration', 'sd', 'rsd', 'nominal'):
            cell = get(row, f)
            try:
                value = _vendor_number(cell, decimal)
            except ValueError:
                if f in ('mean', 'calibration') and not line.get('error'):
                    line['error'] = f'The export gives "{_cell_text(cell)}" instead of a concentration.'
                continue
            if value is None:
                if replicate and f == 'mean':
                    line.setdefault('missing', []).append(replicate)
                continue
            if f == 'rsd':
                line[f] = value
                continue
            if f != 'rsd':
                _check_percent_cell(cell, _cell_text(get(row, 'unit')) or header_unit.get(f) or unit, r + 1)
            if replicate and f == 'mean':
                line.setdefault('reps', []).append(value * factor_for(f))
            else:
                line[f] = value * factor_for(f)
                if f in ('mean', 'calibration'):         # the rounding of the exported number, in mg/L
                    line[f + '_step'] = _vendor_step(cell, decimal) * factor_for(f)
        measured_reps = [n for n, c in enumerate(rep_cols, 1) if c < len(row) and _cell_text(row[c])]
        for n, c in enumerate(rep_cols, 1):
            try:
                value = _vendor_number(row[c] if c < len(row) else '', decimal)
            except ValueError:
                line['error'] = f'The export gives "{_cell_text(row[c])}" instead of a replicate concentration.'
                continue
            if value is not None:
                _check_percent_cell(row[c], _cell_text(get(row, 'unit')) or header_unit.get('mean') or unit, r + 1)
                line.setdefault('reps', []).append(value * factor_for('mean'))
            elif measured_reps and n < measured_reps[-1] or (c < len(row) and _cell_text(row[c])):
                line.setdefault('missing', []).append(n)     # "N/A", or empty between two replicates with a value
        status = _cell_text(get(row, 'status'))
        if SATURATED_RE.search(status):
            line['error'] = f'The instrument marks this measurement with "{status}".'
        elif status.casefold() not in STATUS_FINE and status not in marks_found:
            marks_found.append(status)
    if converted:
        problems.append(_molar_note(converted))
    shared = {k: v for k, v in names_of_run.items() if len(v) > 1}
    if shared:
        number, names = next(iter(shared.items()))
        problems.append(f'{len(shared)} run number(s) have more than one name (for example run {number}: '
                        + ', '.join(f'"{n}"' for n in names[:3]) + '). Plasmatti reads them as different measurements.')
    if marks_found:
        problems.append(f'The instrument marks some results in the column "{header_unit["status"]}" ('
                        + ', '.join(marks_found[:6]) + (' and others' if len(marks_found) > 6 else '')
                        + '). Plasmatti does not use these marks. Check them in the instrument software.')
    if any(len(v) > 1 for v in twins.values()):
        measured = {ch for s in solutions.values() for ch in s['lines']}
        problems.append(repeated_lines_note({c: v for c, v in twins.items() if numbered_channel(c, 2) in measured}))
        _check_repeated_lines(solutions, twins)
    if no_unit and not solutions:
        raise VendorUnitMissing(None, examples)
    if no_unit:
        empty = sorted(set(no_unit) - values_without_unit)
        if empty:
            problems.append('These lines have no unit and only zeros as concentrations in the export (they were not calibrated '
                            'in the instrument software), so they are not imported: ' + ', '.join(empty) + '.')
        if values_without_unit:
            problems.append('These lines have concentrations but no unit in the export, so Plasmatti cannot use them: '
                            + ', '.join(sorted(values_without_unit)) + '. If you need them, give them a unit in the instrument '
                            'software and export the run again.')
    return solutions


def _explicit_factor(cells, decimal):
    """The dilution the export gives for a solution, when its weight and volume are 1 or not given; otherwise None."""
    values = []
    for cell in cells:
        try:
            values.append(_vendor_number(cell, decimal))
        except ValueError:
            return None
    weight, volume, dilution = values
    if dilution is None or dilution <= 0 or weight not in (None, 1.0) or volume not in (None, 1.0):
        return None
    return dilution


def _check_repeated_lines(solutions, twins):
    """Lines measured more than once are told apart by their order, so every solution must have all of them."""
    for base, known in twins.items():
        names = [numbered_channel(base, k + 1) for k in range(len(known))]
        if len(names) < 2:
            continue
        for s in solutions.values():
            present = [n for n in names if n in s['lines']]
            if present and len(present) < len(names):
                raise ValueError(f'{s["label"]}: {base} is given {len(present)} time(s) for this solution and {len(names)} times '
                                 'for others, so Plasmatti cannot tell these lines apart. Export all lines of all solutions.')


def _molar_note(elements):
    return ('Converted from an amount of substance (mol/L) to mg/L with the standard atomic weights of CIAAW (IUPAC): '
            + ', '.join(f'{e} {ATOMIC_WEIGHTS[e]:g} g/mol' for e in sorted(elements)) + '.')


NAME_REPLICATE_RE = re.compile(r'^(.*\S)\s+-\s+(\d{1,2})$')


def names_are_numbered(rows):
    """Whether a column of a table holds names that all end with a number, "name - 1", below its header."""
    for c in range(max((len(r) for r in rows), default=0)):
        texts = [t for t in (_cell_text(r[c]) if c < len(r) else '' for r in rows) if t]
        found = [i for i, t in enumerate(texts) if NAME_REPLICATE_RE.match(t)]
        if len(found) > 1 and len(found) == len(texts) - found[0]:
            return True
    return False


def _numbered_as_replicates(solutions):
    """Whether "name - 1", "name - 2" are replicates: the software that writes them so does it for every solution of the
    run. When other solutions have no number, or the numbered ones stand in different places of the autosampler, they
    are different solutions."""
    measured = [s for s in solutions.values() if not s.get('instrument_calibration')]
    matches = [NAME_REPLICATE_RE.match(s['label']) for s in measured]
    if not all(matches):
        return False
    before = None
    for s, m in zip(measured, matches):
        now = (m.group(1), int(m.group(2)), s.get('position_text', ''))
        if before and now[0] == before[0] and now[1] == before[1] + 1 and now[2] != before[2]:
            return False
        before = now
    return True


def _join_name_replicates(solutions, problems):
    """Some software (Teledyne Leeman Prodigy) writes each replicate as its own solution: "DRIFT-1 - 1",
    "DRIFT-1 - 2", "DRIFT-1 - 3". Rows that follow each other with the same name, numbered 1, 2, 3 and so on and with
    the same wavelengths, are joined into one measurement whose replicates are these values. Anything else
    stays as it is."""
    items = list(solutions.values())
    out, i, joined = [], 0, 0
    while i < len(items):
        m = NAME_REPLICATE_RE.match(items[i]['label'])
        group = [items[i]]
        if m and m.group(2) == '1':
            base = m.group(1)
            while i + len(group) < len(items):
                nxt = items[i + len(group)]
                n = NAME_REPLICATE_RE.match(nxt['label'])
                if not (n and n.group(1) == base and int(n.group(2)) == len(group) + 1
                        and set(nxt['lines']) == set(group[0]['lines'])):
                    break
                group.append(nxt)
        if len(group) >= 2 and all(not line.get('reps') for g in group for line in g['lines'].values()):
            merged = {'label': m.group(1), 'sequence': group[0]['sequence'], 'position': group[0]['position'],
                      'row': group[0]['row'], 'lines': {}}
            for channel in group[0]['lines']:
                lines = [g['lines'][channel] for g in group]
                error = next((x['error'] for x in lines if x.get('error')), '')
                line = {'reps': [x['mean'] for x in lines if 'mean' in x]} if not error else {'error': error}
                nominal = next((x['nominal'] for x in lines if x.get('nominal')), None)
                if nominal:
                    line['nominal'] = nominal
                merged['lines'][channel] = line
            out.append(merged)
            joined += 1
            i += len(group)
        else:
            out.append(items[i])
            i += 1
    if joined:
        problems.append(f'{joined} measurements were written as one row per replicate ("name - 1", "name - 2" and so on); '
                        'the rows of each were joined into one measurement with these replicates.')
    return {k: s for k, s in enumerate(out, 1)}


def parse_vendor_table(path, profile=None, unit=None, decimal=None):
    """Readings from another instrument's export. Returns (Imported, standards): standards is {sequence: {element:
    nominal mg/L}} when the export gives the standards' concentrations (the repeats of a standard with the same
    name get the same values). Raises VendorLayoutUnknown when the layout is not recognized and no profile is given.

    unit: the unit of the concentrations as given by the user. It is used only when the export gives no unit at all;
    without it, such an export raises VendorUnitMissing, and the user is asked.
    decimal: the decimal mark ('comma' or 'dot') as given by the user, for an export whose numbers do not show it
    (VendorDecimalUnclear)."""
    if unit and not (vendor_unit_known(unit) or vendor_solid_unit(unit)):
        raise ValueError(f'"{unit}" is not a unit Plasmatti can convert. Use one of these: '
                         + ', '.join(u for u, _ in UNITS_TO_CHOOSE) + '.')
    rows = read_vendor_table(path)
    if unit:
        chosen = profile or detect_vendor_profile(rows)
        if chosen is None:
            raise VendorLayoutUnknown(path, rows)
        try:
            got, standards = parse_vendor_table(path, chosen, decimal=decimal)
        except VendorUnitMissing:
            got, standards = parse_vendor_table(path, {**chosen, 'default_unit': unit}, decimal=decimal)
            got.warnings.insert(0, f'The export gives no unit for the concentrations. The user gave the unit {unit} at the '
                                   'import, and all concentrations of the export are read in this unit.')
        else:
            got.warnings.insert(0, f'The unit given at the import ({unit}) is not used, because the export gives its own '
                                   'units.')
        return got, standards
    if not rows:
        raise ValueError(f'{Path(path).name}: the file is empty.')
    profile = profile or detect_vendor_profile(rows)
    if profile is None:
        raise VendorLayoutUnknown(path, rows)
    try:
        decimal = decimal or profile.get('decimal') or _vendor_decimal(rows, profile)
    except VendorDecimalUnclear as exc:
        raise VendorDecimalUnclear(path, exc.example) from None
    problems = []
    formulas = sum(1 for row in rows[profile['first_data_row']:] for c in _number_columns(rows, profile)
                   if c < len(row) and getattr(row[c], 'formula', False))
    if formulas:
        problems.append(f'{formulas} number(s) of this file are results of Excel formulas. Plasmatti uses the results that are '
                        'saved in the file. If the file was changed by another program, open it in Excel, save it and import '
                        'it again.')
    profile = dict(profile)
    profile['_leave_out'] = _internal_standard_lines(rows, profile) if profile['layout'] == 'wide' else set()
    solid = profile.get('solid')
    if solid is None:
        # Concentrations in the solid (%, mg/kg): the instrument was calibrated with solid reference materials, and
        # then every concentration of the export is in the solid, also one written as ppm.
        if profile['layout'] == 'long':
            c = profile['columns'].get('unit')
            cells = [r[c] for r in rows[profile['first_data_row']:] if c is not None and c < len(r)]
        else:
            # only the units of the concentration columns (not of RSD or intensity columns)
            u, q = profile.get('unit_row'), profile.get('quantity_row')
            mean_name = (profile.get('quantities') or {}).get('mean')
            cells = [rows[u][c] for c in range(len(rows[u]))
                     if (mean_name is None or (q is not None and c < len(rows[q]) and _cell_text(rows[q][c]) == mean_name))
                     and not (c < len(rows[profile['line_row']])
                              and vendor_channel(rows[profile['line_row']][c]) in profile['_leave_out'])
                     ] if u is not None else []
        solid = any(vendor_solid_unit(_cell_text(x)) for x in cells) or bool(vendor_solid_unit(profile.get('default_unit')))
    profile['_solid'] = bool(solid)
    if solid:
        problems.append('The export gives concentrations in the solid sample (the instrument was calibrated with solid '
                        'reference materials). They are used in mg/kg as they are: no mass or volume is applied.')
    try:
        solutions = (_vendor_solutions_wide if profile['layout'] == 'wide' else _vendor_solutions_long)(
            rows, profile, decimal, problems)
    except VendorUnitMissing as exc:
        if _only_zero_concentrations(path, {**profile, 'decimal': decimal}):
            raise ValueError(f'{Path(path).name}: every concentration in this export is zero and has no unit, so the '
                             'instrument software has not calculated concentrations for this run (it was not calibrated '
                             'there). Calibrate the run in the instrument software and export it again.') from None
        raise VendorUnitMissing(path, exc.examples) from None
    if profile['_leave_out']:
        problems.append('These lines are given in percent and without a standard concentration, while the others are '
                        'concentrations in the solution. They are taken as internal standards and are not imported: '
                        + ', '.join(sorted(profile['_leave_out'])) + '.')
    if not solutions:
        raise ValueError(f'{Path(path).name}: no measurement rows were found below the headers.')
    join = profile.get('join_name_replicates')             # the user's own choice, when the layout was described by hand
    if join or (join is None and _numbered_as_replicates(solutions)):
        solutions = _join_name_replicates(solutions, problems)
    sequences = [s['sequence'] for s in solutions.values()]
    if len(set(sequences)) != len(sequences):
        for i, s in enumerate(solutions.values(), 1):          # repeated run numbers: the order in the file is used
            s['sequence'] = s['position'] = i
        problems.append('The run numbers in the export repeat, so the order of the rows is used as the run order.')
    return _imported(path, solutions, problems, profile.get('name') or 'Export of another instrument', bool(profile.get('_solid')))


def parse_worksheet(path):
    """Readings from an Agilent ICP Expert worksheet (.esws): (Imported, standards), as parse_vendor_table."""
    solutions, problems, solid = icp_expert.read_solutions(path)
    if solid:
        problems.insert(0, 'The worksheet gives concentrations in the solid sample (the instrument was calibrated with solid '
                           'reference materials). They are used in mg/kg as they are: no mass or volume is applied.')
    problems.insert(0, 'The results are read from the worksheet as ICP Expert saved them.')
    return _imported(path, solutions, problems, icp_expert.FORMAT_NAME, solid)


def _imported(path, solutions, problems, source, solid):
    """The readings and the standards' concentrations from the solutions of a table or a worksheet."""
    readings, standards, by_name = [], {}, {}
    calibration = [s for s in solutions.values() if s.get('instrument_calibration')]
    for s in calibration:
        # The instrument's own calibration solutions (as with PerkinElmer, they are not imported): the export gives
        # their nominal concentrations, which serve a solution measured again under the same name.
        by_name.setdefault(importers.normalized_name(s['label']), {ch.split()[0]: line['nominal'] for ch, line in s['lines'].items()
                                                         if line.get('nominal') and line['nominal'] > 0})
    if calibration:
        problems.append(f'{len(calibration)} calibration solutions of the instrument are not imported (their concentrations '
                        'in the export are the nominal values, not measurements). A solution measured again under the '
                        'same name as a sample is used as a standard with these concentrations.')
    _to_measured_solution(solutions, problems)
    gaps, not_measured = [], []
    for s in solutions.values():
        if s.get('instrument_calibration'):
            continue
        measured = False
        nominal, wavelength_of = {}, {}

        def give_nominal(channel, value):
            element = channel.split()[0]
            if element in nominal and not math.isclose(nominal[element], value, rel_tol=0.01):
                raise ValueError(f'"{s["label"]}": the export gives two concentrations of {element} for this standard, '
                                 f'{nominal[element]:g} at {wavelength_of[element]} and {value:g} at {channel}. Correct the standard '
                                 'in the instrument software and export the run again.')
            nominal[element], wavelength_of[element] = value, channel
        for channel, line in sorted(s['lines'].items()):
            reps = line.get('reps') or []
            mean_ = line.get('mean', line.get('calibration'))
            if mean_ is None and reps:
                mean_ = mean(reps)
            sd = line.get('sd')
            if sd is None and len(reps) > 1:
                sd = stdev(reps)
            rsd = line.get('rsd')
            if rsd is None and sd is not None and mean_:
                rsd = 100 * sd / abs(mean_)
            error = line.get('error', '')
            if mean_ is None and not reps and not error:
                if line.get('nominal'):
                    give_nominal(channel, line['nominal'])
                continue
            measured = True
            if not error:
                error = core.statistics_problem(reps, mean_, sd)
            if line.get('missing'):
                gaps.append(f'{s["label"]} {channel} (replicate ' + ', '.join(map(str, line['missing'])) + ')')
                line['note'] = ' '.join(x for x in (line.get('note'), 'The file has no value for replicate '
                                                    + ', '.join(map(str, line['missing'])) + ', so the others are used.') if x)
            if error:                                    # nothing measured is used from a line with an error
                reps, mean_, sd, rsd = [], None, None, None
            readings.append(core.Reading(sequence=s['sequence'], position=s['position'], sample_id=s['label'], channel=channel,
                                    replicates=list(reps), instrument_mean=mean_, instrument_sd=sd, instrument_rsd=rsd,
                                    instrument_error=error, exported_replicate_count=len(reps),
                                    calibration_mean=line.get('calibration'),
                                    source=os.path.basename(str(path)),
                                    import_notes=[line['note']] if line.get('note') else []))
            if line.get('nominal') and line['nominal'] > 0:
                give_nominal(channel, line['nominal'])
        if not measured and not nominal:
            not_measured.append(f'"{s["label"]}"' + (f' (row {s["row"]})' if s.get('row') else ''))
        if nominal:
            standards[s['sequence']] = nominal
            by_name.setdefault(importers.normalized_name(s['label']), nominal)
    for s in solutions.values():                        # repeats of a standard carry its concentrations by name
        if s.get('instrument_calibration'):
            continue
        if s['sequence'] not in standards and by_name.get(importers.normalized_name(s['label'])):
            standards[s['sequence']] = dict(by_name[importers.normalized_name(s['label'])])
    if not readings:
        raise ValueError(f'{Path(path).name}: no concentration was found in the export.')
    if not_measured and not any('they are not imported: ' in p and 'measurement(s) have no values' in p for p in problems):
        problems.append(f'{len(not_measured)} measurement(s) have no values in the export (empty or N/A), so they are not '
                        'imported: ' + ', '.join(not_measured[:6]) + (', and others.' if len(not_measured) > 6 else '.'))
    if gaps:
        problems.append(f'{len(gaps)} result(s) have a replicate without a value in the export, so only the other replicates are '
                        'used: ' + ', '.join(gaps[:4]) + (', and others.' if len(gaps) > 4 else '.'))
    means_only = not any(r.replicates for r in readings)
    warnings = list(problems)
    if means_only:
        warnings.append('The export gives means and standard deviations, not the single replicates, so the replicate '
                        'rules (such as Dixon\'s Q test) cannot be applied; the instrument\'s mean is used.')
    got = importers.Imported(sorted(readings, key=lambda r: (r.sequence, r.channel)), warnings, source)
    got.solid_calibrated = solid
    return got, standards


def factor_note(k, exported):
    """The note on a result whose measurement was multiplied by the instrument's own factor k."""
    return (f'The instrument multiplied this measurement by {k:.4g} (the weight, volume and dilution set in '
            'the instrument). Plasmatti uses the concentration in the measured solution '
            + (f'and the replicates divided by {k:.4g}; the exported replicates are rounded, so their spread is approximate. '
               if exported else 'of every replicate. ')
            + 'Enter the dilution of this sample in step 3.')


def factors_note(scaled, where=''):
    """The import note on the measurements the instrument multiplied by a factor; scaled: {name: factor}."""
    return ('The instrument applied a weight, volume or dilution factor to these measurements: '
            + ', '.join(f'{name} \u00d7 {k:.4g}' for name, k in scaled.items())
            + f'. Plasmatti uses their concentrations in the measured solution{where}, like those of the blanks and standards. '
            'Enter their dilutions in step 3.')


def _to_measured_solution(solutions, problems):
    """Exports with two concentrations (Agilent ICP Expert: Unadjusted Data in the measured solution, and Concentration
    with the weight, volume and dilution set in the instrument applied). Where the instrument applied a factor, the
    concentration in the measured solution is used and the replicates (exported after the factor) are divided by it,
    so that every value is on the basis of the blanks and the standards. The factor is the instrument's own,
    Concentration / Unadjusted Data, and it must be the same for every line of the solution within the rounding of
    the exported numbers; otherwise nothing is changed and the results of the solution are not calculated."""
    scaled, mixed = {}, []
    for s in solutions.values():
        if s.get('instrument_calibration'):
            continue
        lines = [l for l in s['lines'].values() if l.get('mean') is not None and l.get('calibration') is not None
                 and not l.get('error')]

        def rounding(l, k=1.0):
            return l.get('mean_step', 0) / 2 + abs(k) * l.get('calibration_step', 0) / 2 + 1e-9 * abs(l['mean'])
        given = s.get('factor')
        if given in (None, 1.0) and all(abs(l['mean'] - l['calibration']) <= rounding(l) for l in lines):
            continue
        name = f"{s['label']} (measurement {s['sequence']})"
        # each line allows the factors that fit its two rounded numbers; one factor must fit every line
        low, high = 0.0, math.inf
        for l in lines:
            m, dm = l['mean'], l.get('mean_step', 0) / 2 + 1e-9 * abs(l['mean'])
            c, dc = l['calibration'], l.get('calibration_step', 0) / 2 + 1e-9 * abs(l['calibration'])
            if c - dc <= 0 <= c + dc:
                continue                                  # a value near zero does not show the factor
            corners = [(m + a) / (c + b) for a in (-dm, dm) for b in (-dc, dc)]
            low, high = max(low, min(corners)), min(high, max(corners))
        if given not in (None, 1.0) and low * (1 - 1e-9) <= given <= high * (1 + 1e-9):
            k = given                                     # the dilution written in the file, which fits the numbers
        elif not (0 < low <= high < math.inf):
            mixed.append(name)
            continue
        else:
            k = float(f'{(low + high) / 2:.3g}')
            if not low <= k <= high:
                k = (low + high) / 2
        for l in lines:
            l['reps'] = [x / k for x in l.get('reps') or []]
            if l.get('sd') is not None:
                l['sd'] = l['sd'] / k
            l['mean'] = l['calibration']
            l['note'] = factor_note(k, exported=True)
        scaled[name] = k
        for l in s['lines'].values():                     # only the value after the factor: its basis is another one
            if l.get('mean') is not None and l.get('calibration') is None and not l.get('error'):
                l['error'] = (f'The instrument multiplied this measurement by {k:.4g}, and the export does not give the '
                              'concentration in the measured solution at this wavelength. Export the run again with this value.')
    if scaled:
        problems.append(factors_note(scaled, ' (Unadjusted Data)'))
    if mixed:
        problems.append('The instrument applied different factors to the lines of these measurements, so they are not '
                        'calculated: ' + ', '.join(mixed) + '.')


class VendorLayoutUnknown(ValueError):
    """The export's layout is not recognized: the user describes it once in the column dialog."""
    def __init__(self, path, rows):
        super().__init__(f'{Path(path).name}: the layout of this export is not recognized. Describe its columns once, and '
                         'Plasmatti will remember them for the next file from the same instrument.')
        self.path, self.rows = str(path), rows


class VendorDecimalUnclear(ValueError):
    """Every number of the export can mean two things ("1,234" is 1.234 or 1234): the user is asked for the decimal mark."""
    def __init__(self, path, example):
        name = f'{Path(path).name}: ' if path else ''
        super().__init__(f'{name}the number "{example}" can mean {example.replace(",", ".")} or {example.replace(",", "")}, and no '
                         'other number of the export shows the decimal mark. Export the run again without separators between '
                         'thousands.')
        self.path, self.example = str(path or ''), example


# The units the user can choose when an export gives none: (unit, explanation in the window).
UNITS_TO_CHOOSE = [('mg/L', 'same as ppm in water'), ('µg/L', 'same as ppb in water'), ('ng/L', 'same as ppt in water'),
                   ('µmol/L', 'same as µM'), ('mmol/L', 'same as mM'),
                   ('wt%', '% in the solid sample, only if the instrument was calibrated with solid standards'),
                   ('mg/kg', 'in the solid sample, only if the instrument was calibrated with solid standards')]


class VendorUnitMissing(ValueError):
    """The export gives no unit for any concentration: the user is asked for it. examples holds some exported
    concentrations, as (solution, line, text)."""
    def __init__(self, path, examples):
        name = f'{Path(path).name}: ' if path else ''
        super().__init__(name + _vendor_unit_problem('', None))
        self.path, self.examples = str(path or ''), list(examples)


def _only_zero_concentrations(path, profile):
    """True when an export without units holds only zeros as concentrations. Some software (Teledyne Leeman Prodigy)
    writes 0 for every solution of a run that was not calibrated; no unit makes a result of these."""
    got, _ = parse_vendor_table(path, {**profile, 'default_unit': 'mg/L'})
    return not any(r.instrument_mean or any(r.replicates) for r in got.readings)


def _vendor_import(path, profile, details, unit=None, decimal=None):
    """Reads another instrument's export with the given profile, or a recognized layout, or a saved profile that
    fits. The standards' nominal concentrations and the profile used go to details (then to the project)."""
    if profile is None and not icp_expert.is_worksheet(path):
        rows = read_vendor_table(path)
        if detect_vendor_profile(rows) is None:
            profile = next((p for p in load_vendor_profiles() if vendor_profile_fits(p, rows)), None)
    if icp_expert.is_worksheet(path):
        got, standards = parse_worksheet(path)
    else:
        got, standards = parse_vendor_table(path, profile, unit, decimal)
    got.vendor = True
    if details is not None:
        details['export_standards'] = {str(k): v for k, v in standards.items()}
        details['export_profile'] = got.source_format
        details['solid_calibrated'] = got.solid_calibrated
    return got


def vendor_profiles_file():
    """Where the profiles described by the user are kept (one file for all profiles)."""
    base = os.environ.get('APPDATA') or os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    return Path(base) / 'Plasmatti' / 'export_profiles.json'


def load_vendor_profiles():
    """The saved column layouts of other instruments' exports (empty when there are none or the file is damaged)."""
    try:
        data = json.loads(vendor_profiles_file().read_text(encoding='utf-8'))
        return [p for p in data.get('profiles', []) if isinstance(p, dict) and p.get('layout') in ('wide', 'long')]
    except (OSError, ValueError):
        return []


def save_vendor_profile(profile):
    """Adds or replaces (by name) one profile and returns the file it was written to."""
    profiles = [p for p in load_vendor_profiles() if p.get('name') != profile.get('name')] + [dict(profile)]
    path = vendor_profiles_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'version': VENDOR_PROFILE_VERSION, 'profiles': profiles}, indent=2), encoding='utf-8')
    return path


def vendor_profile_fits(profile, rows):
    """True when a saved profile describes this table: its header row holds the same column names."""
    try:
        if profile['layout'] == 'long':
            header = [_vendor_header_key(c) for c in rows[profile['header_row']]]
            reps, names = profile.get('replicate_cols') or [], profile.get('replicate_names') or []
            if len(reps) != len(names):
                return False
            return all(c < len(header) and _vendor_header_key(name) == header[c]
                       for name, c in [(profile.get('header_names', {}).get(f, ''), c) for f, c in profile['columns'].items()
                                       if c is not None] + list(zip(names, reps)))
        return sum(vendor_channel(c) is not None for c in rows[profile['line_row']]) >= 1 and (
            profile.get('quantity_row') is None or any(_cell_text(c) in (profile.get('quantities') or {}).values()
                                                       for c in rows[profile['quantity_row']]))
    except (IndexError, KeyError, TypeError):
        return False


# Modules that use this one too: imported at the end, so that importing either first works.
from . import importers
from . import identification  # noqa: E402
