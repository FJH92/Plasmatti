"""Sample preparation: sample type, dilution, mass, volume and moisture, and where each came from."""
from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict
from typing import List
from typing import Optional
from typing import Sequence
import copy
import csv
import io
import json
import math
import re

from . import tables
from . import core
from . import importers


# Sample-preparation information: status, atomic edits, bulk tables.
#
# Preparation values (sample type, additional dilution, solid mass, final
# volume, optional moisture) are information Plasmatti cannot infer. The default
# ``sample_type='Liquid'`` and ``dilution=1.0`` are NOT evidence; this module
# tracks where each value came from and whether anyone confirmed it.
#
# All multi-row edits are validated completely as a draft and committed only
# when every row is valid. Opening or displaying anything never changes the
# project. Name-derived dilution suggestions (``Sample 1:10``) are computed on
# demand and only become values when explicitly accepted.

# A dilution written at the end of a name: "1:10", "100x", "100 x", "x100", also in brackets ("(100x)").
# The mark must stand apart from the rest of the name, so "K382" or "MgCl2 1:2 HNO3+H2O2" are not marks.
DILUTION_MARK_RE = re.compile(
    r'(?:^|(?<=[\s(\[]))[(\[]?\s*(?:(?<!\d)1\s*:\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*[x\u00d7]|[x\u00d7]\s*(\d+(?:[.,]\d+)?))'
    r'\s*[)\]]?\s*$', re.IGNORECASE)


def dilution_mark(name: str):
    """(name without the dilution mark, dilution) for a name ending in a dilution mark such as "LC 27 100x"
    or "Wash 1 1:10"; (name, None) otherwise. Only dilutions above 1 count."""
    text = str(name or '').strip()
    m = DILUTION_MARK_RE.search(text)
    if not m or not text[:m.start()].strip():
        return text, None
    number = next(g for g in m.groups() if g is not None)
    if re.search(r',\d{3}$', number):                       # "1:1,000" can mean 1 or 1000
        return text, None
    value = float(number.replace(',', '.'))
    if not (value > 1 and math.isfinite(value)):
        return text, None
    return text[:m.start()].strip(), value


DILUTION_HINT_RE = re.compile(r'(?<![\w.,])(?:1\s*:\s*\d|\d+(?:[.,]\d+)?\s*[x\u00d7](?!\w))', re.IGNORECASE)


def unclear_dilution(name: str) -> bool:
    """True when a name holds something like a dilution that is not read as one: "Lake 1:100 (A)", "Lake 1:1,000"."""
    return dilution_mark(name)[1] is None and bool(DILUTION_HINT_RE.search(str(name or '')))


def dilution_suggestion(name: str) -> Optional[float]:
    """A dilution suggested by a name suffix such as '1:10' or '100x'. Never applied by itself."""
    return dilution_mark(name)[1]


@dataclass
class PreparationRow:
    """Preparation of one sample as entered or imported: report name, whether it is reported, dilution, and for
    solids mass, volume and moisture."""
    sequence: int
    report_name: str
    report: bool
    dilution: float
    mass_g: Optional[float] = None
    volume_ml: Optional[float] = None
    moisture_pct: Optional[float] = None


def sample_assignments(project) -> List[core.Assignment]:
    """The sample measurements of the project, in order of measurement."""
    return sorted((a for a in project.assignments.values() if a.role == 'Sample'), key=lambda a: a.sequence)


def rows_from_project(project) -> List[PreparationRow]:
    """The current preparation of every sample, as PreparationRow objects."""
    return [PreparationRow(a.sequence, a.report_name or a.sample_id, a.report, a.dilution,
                           a.mass_g, a.volume_ml, a.moisture_pct) for a in sample_assignments(project)]


def pending_suggestions(project) -> Dict[int, float]:
    """Name suggestions for samples whose preparation has not been confirmed."""
    out = {}
    for a in sample_assignments(project):
        s = dilution_suggestion(a.sample_id)
        if s is not None and not a.preparation_source and a.dilution != s:
            out[a.sequence] = s
    return out


def preparation_status(project) -> dict:
    """What preparation information is still missing or unconfirmed.

    ready=True means: sample type known, every reported sample's preparation
    values confirmed, solids have mass and volume, dry basis has moisture.
    """
    st = project.settings
    items = []
    reported = [a for a in sample_assignments(project) if a.report]
    if not st.sample_type_source:
        items.append({'code': 'sample_type', 'message': 'Sample type (liquid or solid) has not been confirmed.',
                      'sequences': []})
    unconfirmed = [a.sequence for a in reported if not a.preparation_source]
    if unconfirmed:
        items.append({'code': 'unconfirmed', 'sequences': unconfirmed,
                      'message': f'{len(unconfirmed)} sample(s) have default preparation values (dilution 1, no mass/volume) '
                                 'that nobody has confirmed.'})
    sugg = pending_suggestions(project)
    sugg = {k: v for k, v in sugg.items() if project.assignments[k].report}
    if sugg:
        items.append({'code': 'suggestion', 'sequences': sorted(sugg),
                      'message': f'{len(sugg)} sample name(s) suggest a dilution (e.g. "1:10") that has not been accepted or rejected.'})
    if st.sample_type == 'Solid':
        missing = [a.sequence for a in reported if a.mass_g is None or a.volume_ml is None]
        if missing:
            items.append({'code': 'solid_missing', 'sequences': missing,
                          'message': f'{len(missing)} solid sample(s) lack the weighed mass and/or final solution volume.'})
        if st.reporting_basis == 'dry':
            moist = [a.sequence for a in reported if a.moisture_pct is None]
            if moist:
                items.append({'code': 'moisture_missing', 'sequences': moist,
                              'message': f'Dry-basis reporting is selected; {len(moist)} sample(s) lack measured moisture.'})
    return {'ready': not items, 'items': items, 'sample_type': st.sample_type,
            'sample_type_source': st.sample_type_source, 'reporting_basis': st.reporting_basis}


def validate_rows(project, sample_type: str, rows: Sequence[PreparationRow], reporting_basis: str) -> List[str]:
    """Check preparation rows against the run and the sample type; return the problems as messages (empty when
    all is right)."""
    problems = []
    if sample_type not in ('Liquid', 'Solid', core.SOLID_CALIBRATED):
        problems.append('Sample type must be Liquid or Solid.')
    if reporting_basis not in ('as_weighed', 'dry'):
        problems.append('Reporting basis must be as-weighed or dry.')
    seen = set()
    for row in rows:
        a = project.assignments.get(row.sequence)
        label = f'Sequence {row.sequence}'
        if a is None or a.role != 'Sample':
            problems.append(f'{label}: not a research-sample measurement in this run.')
            continue
        label = f'{a.sample_id} (sequence {row.sequence})'
        if row.sequence in seen:
            problems.append(f'{label}: listed more than once.')
        seen.add(row.sequence)
        if not str(row.report_name or '').strip():
            problems.append(f'{label}: report name is empty.')
        for name, value, positive in (('dilution', row.dilution, True), ('mass (g)', row.mass_g, True),
                                      ('final volume (mL)', row.volume_ml, True), ('moisture (%)', row.moisture_pct, False)):
            if value is None:
                continue
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                problems.append(f'{label}: {name} must be a finite number.')
            elif positive and value <= 0:
                problems.append(f'{label}: {name} must be positive.')
        if row.dilution is None:
            problems.append(f'{label}: dilution factor is required (1 = no additional dilution).')
        if row.moisture_pct is not None and isinstance(row.moisture_pct, (int, float)) and not 0 <= row.moisture_pct < 100:
            problems.append(f'{label}: moisture must be at least 0 % and below 100 %.')
        if row.report and sample_type == 'Solid':
            if row.mass_g is None:
                problems.append(f'{label}: solid sample needs the weighed mass (g).')
            if row.volume_ml is None:
                problems.append(f'{label}: solid sample needs the final solution volume (mL).')
            if reporting_basis == 'dry' and row.moisture_pct is None:
                problems.append(f'{label}: dry-basis reporting needs the measured moisture (%).')
    included = {a.sequence: a.report for a in sample_assignments(project)}
    included.update({r.sequence: bool(r.report) for r in rows if r.sequence in included})
    if not any(included.values()):
        problems.append('At least one sample must be included in the report.')
    return problems


def apply_preparation(project, sample_type: str, rows: Sequence[PreparationRow], *, source: str,
                      reporting_basis: Optional[str] = None, sample_type_source: Optional[str] = None,
                      reason: str = '') -> dict:
    """Validate the complete draft, then commit atomically. Raises ValueError listing ALL problems."""
    basis = reporting_basis or project.settings.reporting_basis
    rows = [copy.deepcopy(r) for r in rows]
    problems = validate_rows(project, sample_type, rows, basis)
    if problems:
        raise ValueError('Preparation not saved; please correct:\n' + '\n'.join(problems[:40])
                         + (f'\nAnd {len(problems) - 40} more.' if len(problems) > 40 else ''))
    # ---- commit ----
    st = project.settings
    changed_type = st.sample_type != sample_type
    st.sample_type = sample_type
    st.reporting_basis = basis
    if sample_type_source is not None:
        st.sample_type_source = sample_type_source
    elif changed_type or not st.sample_type_source:
        st.sample_type_source = source
    for row in rows:
        a = project.assignments[row.sequence]
        a.report_name = row.report_name.strip()
        a.report = bool(row.report)
        a.dilution = float(row.dilution)
        a.mass_g = row.mass_g
        a.volume_ml = row.volume_ml
        a.moisture_pct = row.moisture_pct
        a.preparation_source = source
    event = {'action': 'preparation_confirmed', 'time': core.utc_now(), 'source': source, 'reason': reason,
             'sample_type': sample_type, 'reporting_basis': basis, 'rows': [asdict(r) for r in rows]}
    project.decision_log.append(event)
    return {'rows': len(rows), 'sample_type': sample_type}


def confirm_current(project, *, source='Analyst confirmed the shown preparation values', sample_type=None,
                    accept_suggestions=False, reason=''):
    """One-step confirmation of the current values for all samples (optionally accepting name suggestions)."""
    rows = rows_from_project(project)
    if accept_suggestions:
        sugg = pending_suggestions(project)
        for r in rows:
            if r.sequence in sugg:
                r.dilution = sugg[r.sequence]
    return apply_preparation(project, sample_type or project.settings.sample_type, rows, source=source, reason=reason)


def with_common_value(rows: Sequence[PreparationRow], sequences, field_name: str, value) -> List[PreparationRow]:
    """Preview: a NEW row list with ``field_name`` set for the selected sequences."""
    if field_name not in ('dilution', 'mass_g', 'volume_ml', 'moisture_pct'):
        raise ValueError('Only dilution, mass, volume or moisture can be applied to a selection.')
    selected = set(sequences)
    out = []
    for r in rows:
        r = copy.deepcopy(r)
        if r.sequence in selected:
            setattr(r, field_name, value)
        out.append(r)
    return out


# --------------------------------------------------------------------------
# Tables with the preparation of the samples (CSV, TSV, text or Excel)
# --------------------------------------------------------------------------

_HEADERS = {
    'sequence': 'sequence', 'seq': 'sequence', 'seqno': 'sequence', 'sequenceno': 'sequence',
    'sample': 'sample', 'sampleid': 'sample', 'samplename': 'sample', 'name': 'sample',
    'reportname': 'report_name', 'reportas': 'report_name',
    'include': 'report', 'report': 'report', 'included': 'report',
    'dilution': 'dilution', 'dilutionfactor': 'dilution', 'additionaldilution': 'dilution', 'dilutionx': 'dilution',
    'massg': ('mass_g', 1.0), 'weightg': ('mass_g', 1.0), 'massmg': ('mass_g', 0.001), 'weightmg': ('mass_g', 0.001),
    'volumeml': ('volume_ml', 1.0), 'finalvolumeml': ('volume_ml', 1.0), 'volumel': ('volume_ml', 1000.0),
    'finalvolumel': ('volume_ml', 1000.0),
    'moisture': 'moisture_pct', 'moisturepct': 'moisture_pct', 'moisture%': 'moisture_pct',
}
_UNITLESS = {'mass', 'weight', 'volume', 'finalvolume'}


def _header_key(text):
    t = str(text).strip().casefold().replace('×', 'x')
    t = re.sub(r'[\s_()\[\]./\-]+', '', t)
    return t.replace('percent', '%').replace('pct', 'pct')


def _split_rows(text):
    lines = str(text).replace('\r\n', '\n').replace('\r', '\n').split('\n')
    first = '\n'.join([line for line in lines if line.strip()][:30])
    delim = '\t' if '\t' in first else (';' if first.count(';') > first.count(',') else ',')
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO('\n'.join(lines)), delimiter=delim)]


def _find_table(sheets):
    """(rows from the headings on, row number of the headings) of the first sheet with a column for the sample."""
    for rows in sheets:
        for i, row in enumerate(rows[:30]):
            known = [_HEADERS.get(_header_key(c)) or (_header_key(c) in _UNITLESS) for c in row if str(c).strip()]
            if any(k in ('sample', 'sequence') for k in known) and sum(bool(k) for k in known) > 1:
                return rows[i:], i + 1
    rows = [row for row in (sheets[0] if sheets else []) if any(str(c).strip() for c in row)]
    return rows, 1


def parse_preparation_table(source, project, *, decimal='dot', base=None, unused=None):
    """Parse a preparation table and match it to this run's samples.

    ``base``: the rows to start from (default: the project's own), for example with the values of a dissolution
    file already filled in; a value in the table wins.
    ``unused``: a list that receives the headings Plasmatti does not know; without it, such a column is a problem.
    ``source``: text (tab, comma or semicolon between the columns) or a
    path to .csv/.tsv/.txt/.xlsx/.xls. Columns are identified by explicit
    headers including units (Mass (g), Mass (mg), Volume (mL), Volume (L),
    Dilution, Moisture (%), Report name, Include). Rows are matched by
    ``Sequence`` or by an EXACT (case/space-insensitive) sample name that is
    unique in the run -- never by fuzzy matching. Blank cells leave values
    unchanged. ``decimal`` is 'dot' or 'comma' and is applied strictly; 'auto' finds it from the numbers in the table.
    Rows above the headings are skipped.

    Returns (rows, problems): rows are complete PreparationRow drafts for the
    whole run with the table applied; nothing in ``project`` changes.
    """
    if decimal not in ('dot', 'comma', 'auto'):
        raise ValueError('The decimal separator is "dot" or "comma".')
    if isinstance(source, (str, Path)) and Path(str(source)).suffix.lower() in ('.xlsx', '.xlsm', '.xls') and Path(str(source)).is_file():
        sheets = [[[v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v if v is not None else '').strip()
                    for v in sh.shown_row(r)] for r in range(sh.nrows)] for sh in tables.read_workbook(str(source))]
    else:
        text = Path(str(source)).read_text(encoding='utf-8-sig') if (isinstance(source, Path) or (
            isinstance(source, str) and '\n' not in source and Path(source).suffix.lower() in ('.csv', '.tsv', '.txt')
            and Path(source).is_file())) else str(source)
        sheets = [_split_rows(text)]
    table, first_row = _find_table(sheets)
    if decimal == 'auto':
        decimal = importers.decimal_mark([c for row in table[1:] for c in row if isinstance(c, str) and c])[0]
    problems = []
    if len(table) < 2:
        return [copy.deepcopy(r) for r in base] if base is not None else rows_from_project(project), ['The file needs a row with headings, for example "Sample" and "Dilution", and one row for each sample.']
    header = table[0]
    columns = {}
    for idx, h in enumerate(header):
        if not str(h).strip():
            continue
        key = _header_key(h)
        target = _HEADERS.get(key)
        if target is None and key in _UNITLESS:
            problems.append(f'Column "{h}" has no unit. Write ' + ('"Mass (g)" or "Mass (mg)".' if key in ('mass', 'weight') else
                                                                '"Volume (mL)" or "Volume (L)".'))
            continue
        if target is None:
            if unused is None:
                problems.append(f'Column "{h}" is unknown. The headings can be Sequence, Sample, Report name, Include, Dilution, '
                                'Mass (g), Volume (mL) and Moisture (%).')
            else:
                unused.append(str(h))
            continue
        name, factor = (target, 1.0) if isinstance(target, str) else target
        if name in [c[0] for c in columns.values()]:
            problems.append(f'Column "{h}" is in the table more than once.')
            continue
        columns[idx] = (name, factor)
    names = [c[0] for c in columns.values()]
    if 'sequence' not in names and 'sample' not in names:
        problems.append('The table has no column "Sample" with the names of the samples.')
    if problems:
        return [copy.deepcopy(r) for r in base] if base is not None else rows_from_project(project), problems
    samples = sample_assignments(project)
    by_name = {}
    for a in samples:
        for nm in {importers.normalized_name(a.sample_id), importers.normalized_name(a.report_name or a.sample_id)}:
            by_name.setdefault(nm, set()).add(a.sequence)
    drafts = {r.sequence: r for r in ([copy.deepcopy(x) for x in base] if base is not None else rows_from_project(project))}
    touched = set()

    def num(value, label):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)   # a numeric workbook cell: no text interpretation needed
        return importers.number(value, decimal=decimal)
    for line_no, row in enumerate(table[1:], start=first_row + 1):
        cells = {columns[i][0]: (row[i] if i < len(row) else '', columns[i][1]) for i in columns}
        cells = {k: (v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v).strip(), f)
                 for k, (v, f) in cells.items()}
        seq = None
        if 'sequence' in cells and cells['sequence'][0]:
            try:
                value = num(cells['sequence'][0], 'sequence')
                if value != int(value):
                    raise ValueError
                seq = int(value)
            except (ValueError, TypeError):
                problems.append(f'Row {line_no}: sequence "{cells["sequence"][0]}" is not a whole number.')
                continue
            if seq not in drafts:
                problems.append(f'Row {line_no}: sequence {seq} is not a sample in this session.')
                continue
            if 'sample' in cells and cells['sample'][0]:
                a = project.assignments[seq]
                if importers.normalized_name(cells['sample'][0]) not in {importers.normalized_name(a.sample_id), importers.normalized_name(a.report_name or '')}:
                    problems.append(f'Row {line_no}: sequence {seq} is "{a.sample_id}", not "{cells["sample"][0]}".')
                    continue
        elif 'sample' in cells and cells['sample'][0]:
            hits = by_name.get(importers.normalized_name(cells['sample'][0]), set())
            if not hits:
                problems.append(f'Row {line_no}: the sample "{cells["sample"][0]}" is not in this session. The names must be exactly the same.')
                continue
            if len(hits) > 1:
                problems.append(f'Row {line_no}: {len(hits)} measurements are named "{cells["sample"][0]}" '
                                f'(measurements {", ".join(map(str, sorted(hits)))}). Add a column "Sequence" with the number of the measurement.')
                continue
            seq = next(iter(hits))
        else:
            if any(v for v, _ in cells.values()):
                problems.append(f'Row {line_no}: the name of the sample is missing.')
            continue
        if seq in touched:
            problems.append(f'Row {line_no}: "{project.assignments[seq].sample_id}" is in the table more than once.')
            continue
        touched.add(seq)
        draft = drafts[seq]
        for name, (text, factor) in cells.items():
            if name in ('sequence', 'sample') or not str(text).strip():
                continue
            if name == 'report_name':
                draft.report_name = str(text).strip()
            elif name == 'report':
                t = str(text).strip().casefold()
                if t in ('yes', 'y', 'true', '1', 'x', 'include', 'kyllä'):
                    draft.report = True
                elif t in ('no', 'n', 'false', '0', 'exclude', 'ei'):
                    draft.report = False
                else:
                    problems.append(f'Row {line_no}: "Include" must be yes or no, not "{text}".')
            else:
                try:
                    setattr(draft, name, num(text, name) * factor)
                except (ValueError, TypeError):
                    problems.append(f'Row {line_no}: "{text}" is not a clear number.')
    if not touched and not problems:
        problems.append('None of the samples in the table is in this session.')
    return [drafts[k] for k in sorted(drafts)], problems
