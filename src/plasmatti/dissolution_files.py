"""Reading dissolution (weighing) files and matching them to the samples."""
from __future__ import annotations

from pathlib import Path
from typing import Dict
from typing import List
from typing import Optional
import csv
import io
import math
import re

from . import tables
from . import importers
from . import preparation


# Read a dissolution (digestion) file: the weighed mass, and when given the final volume, dilution and
# moisture, of each solid sample.
#
# The file is a spreadsheet written by hand, so the table can start anywhere: Plasmatti looks for a row with a
# sample column and a mass column (for example "Sample" and "Weight (g)"). Other columns (bomb, reagents) are
# ignored. The final volume can be a column, or written once above the table, for example "to 50 ml". Rows
# without a mass ("xxx", empty, for example a blank) are skipped. Nothing is guessed: a column without a unit,
# a name that appears twice or two different volumes are reported, not used.
#
# Samples are matched by their exact name (ignoring capitals and extra spaces), also when the instrument name
# has a dilution added, for example "Algae 1:10" for "Algae" in the file.

DISSOLUTION_KEY = 'dissolution_file'
HEADER_SEARCH_ROWS = 40

_DISS_SAMPLE_KEYS = {'sample', 'samples', 'samplename', 'sampleid', 'sampleidentification', 'sampledescription', 'name'}
_DISS_NO_VALUE = {'', 'xxx', 'xx', 'x', '-', '--', '—', 'n/a', 'na', 'nan', 'none'}
_DISS_VOLUME_NOTE_RE = re.compile(
    r'^\s*(?:(?:made\s+)?(?:up\s+)?to|ad|final\s+volume\s*:?|volume\s*:?|diluted\s+to)\s*'
    r'(\d+(?:[.,]\d+)?)\s*(ml|l)\s*\.?\s*$', re.IGNORECASE)


def _diss_key(text) -> str:
    t = str(text).strip().casefold().replace('×', 'x').replace('µ', 'u')
    return re.sub(r'[\s_()\[\]./\-:]+', '', t)


def _diss_column_kind(header):
    """(kind, factor to the standard unit) for a header cell, ('unitless', kind) or None."""
    k = _diss_key(header)
    if not k:
        return None
    if k in _DISS_SAMPLE_KEYS:
        return ('sample', 1.0)
    for word in ('weight', 'mass', 'samplemass', 'sampleweight', 'weighedmass', 'weighed', 'weighing'):
        if k.startswith(word) or k.endswith(word) or word in k:
            unit = k.replace('samplemass', '').replace('sampleweight', '').replace('weighedmass', '')
            unit = unit.replace('weight', '').replace('mass', '').replace('weighed', '').replace('weighing', '')
            unit = unit.replace('of', '').replace('sample', '')
            if unit == 'g':
                return ('mass_g', 1.0)
            if unit == 'mg':
                return ('mass_g', 0.001)
            if unit == 'kg':
                return ('mass_g', 1000.0)
            return ('unitless', 'mass') if unit == '' else None
    if 'volume' in k:
        unit = k.replace('finalvolume', '').replace('volume', '').replace('final', '').replace('total', '')
        if unit == 'ml':
            return ('volume_ml', 1.0)
        if unit == 'l':
            return ('volume_ml', 1000.0)
        return ('unitless', 'volume') if unit == '' else None
    if k in ('dilution', 'dilutionfactor', 'df', 'dil', 'additionaldilution', 'dilutionx', 'dilutionfold'):
        return ('dilution', 1.0)
    if k in ('moisture', 'moisture%', 'moisturepercent', 'moisturepct', 'watercontent%', 'watercontent'):
        return ('moisture_pct', 1.0)
    return None


def _texts_of(grids):
    return [c for _, rows in grids for row in rows for c in row if isinstance(c, str) and c]


def unclear_number(path):
    """A number in the file that can mean two things (1,000 is 1 or 1000), or '' when the file is clear."""
    return importers.decimal_mark(_texts_of(_diss_read_grids(path)))[1]


def _diss_number(value, decimal='auto') -> Optional[float]:
    """A number from a cell; None for an empty cell or a placeholder such as 'xxx'. Raises for other text."""
    if isinstance(value, bool):
        raise ValueError(str(value))
    if isinstance(value, (int, float)):
        v = float(value)
        if not math.isfinite(v):
            raise ValueError(str(value))
        return v
    text = str(value if value is not None else '').strip()
    if text.casefold() in _DISS_NO_VALUE:
        return None
    return importers.number(text, decimal=decimal)


def _diss_read_grids(path):
    """[(sheet name, rows)] with the cells as numbers or stripped text."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in ('.xls', '.xlsx', '.xlsm'):
        pass
        out = []
        for sh in tables.read_workbook(str(p)):
            rows = []
            for r in range(sh.nrows):
                rows.append([v if isinstance(v, (int, float)) and not isinstance(v, bool)
                             else str(v if v is not None else '').strip() for v in sh.shown_row(r)])
            out.append((getattr(sh, 'name', ''), rows))
        return out
    if suffix in ('.csv', '.tsv', '.txt'):
        for encoding in ('utf-8-sig', 'cp1252'):
            try:
                text = p.read_text(encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
        lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        sample = '\n'.join(lines[:50])
        delim = '\t' if '\t' in sample else (';' if sample.count(';') > sample.count(',') else ',')
        rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO('\n'.join(lines)), delimiter=delim)]
        return [('', rows)]
    raise ValueError('Use an Excel file (XLS or XLSX) or a CSV file.')


def _diss_find_header(rows):
    """(row index, {column: (kind, factor)}, problems) of the first row with a sample and a mass column."""
    for i, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        kinds = {c: _diss_column_kind(v) for c, v in enumerate(row) if isinstance(v, str) and v.strip()}
        kinds = {c: k for c, k in kinds.items() if k}
        has_sample = any(k[0] == 'sample' for k in kinds.values())
        has_mass = any(k[0] == 'mass_g' or k == ('unitless', 'mass') for k in kinds.values())
        if has_sample and has_mass:
            problems = []
            columns = {}
            for c, k in kinds.items():
                if k[0] == 'unitless':
                    problems.append(f'The column "{row[c]}" has no unit, so it was not used. Write "Mass (g)" or "Mass (mg)".' if k[1] == 'mass'
                                    else f'The column "{row[c]}" has no unit, so it was not used. Write "Volume (mL)" or "Volume (L)".')
                    continue
                if k[0] in [x[0] for x in columns.values()]:
                    problems.append(f'The file has more than one column with the {k[0].split("_")[0]}. Only the first one was used.')
                    continue
                columns[c] = k
            return i, columns, problems
    return None, {}, []


def _diss_volume_notes(rows, header_row):
    """Volumes written once outside the table, for example 'to 50 ml': [(value in mL, text, row number)]."""
    notes = []
    for i, row in enumerate(rows):
        if header_row is not None and i > header_row:
            break
        for v in row:
            if isinstance(v, str):
                m = _DISS_VOLUME_NOTE_RE.match(v)
                if m:
                    value = float(m.group(1).replace(',', '.')) * (1000.0 if m.group(2).lower() == 'l' else 1.0)
                    notes.append((value, v.strip(), i + 1))
    return notes


def read_dissolution_file(path, decimal='auto') -> dict:
    """Everything that could be read from the file, and why anything could not. Never raises for the content.

    ``decimal``: 'auto' (found from the numbers in the file), 'comma' or 'dot'. A number that stays unclear, such as
    1,000, is not used."""
    info = {'path': str(path), 'file_name': Path(str(path)).name, 'sheet': '', 'header_row': None,
            'entries': [], 'volume_ml': None, 'volume_text': '', 'skipped': [], 'problems': []}
    try:
        grids = _diss_read_grids(path)
    except Exception as exc:
        info['problems'].append(f'The file could not be opened. {exc}')
        return info
    if decimal == 'auto':
        decimal = importers.decimal_mark(_texts_of(grids))[0]
    for sheet, rows in grids:
        header_row, columns, problems = _diss_find_header(rows)
        if header_row is None:
            continue
        info['sheet'] = sheet
        info['header_row'] = header_row + 1
        info['problems'] += problems
        sample_col = next(c for c, k in columns.items() if k[0] == 'sample')
        notes = _diss_volume_notes(rows, header_row)
        values = sorted({round(n[0], 9) for n in notes})
        if len(values) == 1:
            info['volume_ml'] = values[0]
            info['volume_text'] = notes[0][1]
        elif len(values) > 1:
            info['problems'].append('There are different volumes above the table (' + ', '.join(f'"{n[1]}"' for n in notes) +
                                    '), so none of them was used.')
        seen = {}
        for r in range(header_row + 1, len(rows)):
            row = rows[r]
            name = str(row[sample_col]).strip() if sample_col < len(row) else ''
            if isinstance(row[sample_col] if sample_col < len(row) else '', float) and float(row[sample_col]).is_integer():
                name = str(int(row[sample_col]))
            if not name:
                continue
            entry = {'row': r + 1, 'name': name}
            bad, bad_cells = [], []
            for c, (kind, factor) in columns.items():
                if kind == 'sample':
                    continue
                cell = row[c] if c < len(row) else ''
                try:
                    v = _diss_number(cell, decimal)
                except ValueError:
                    bad.append(f'{kind.split("_")[0]} "{cell}"')
                    letters, n = '', c + 1
                    while n:
                        n, rest = divmod(n - 1, 26)
                        letters = chr(65 + rest) + letters
                    bad_cells.append(f'cell {letters}{r + 1} ({kind.split("_")[0]} "{cell}")')
                    continue
                if v is not None:
                    entry[kind] = v * factor
            if bad:
                # a value that is not a number stops this sample: no value of it is used, and the cell is shown (F6)
                entry['note'] = 'not a number: ' + ', '.join(bad)
                info['problems'].append(f'"{name}" was not filled in, because {" and ".join(bad_cells)} '
                                        f'{"is" if len(bad_cells) == 1 else "are"} not clear.')
                info['skipped'].append({'row': r + 1, 'name': name, 'reason': entry['note']})
                continue
            if entry.get('mass_g') is None:
                info['skipped'].append({'row': r + 1, 'name': name, 'reason': entry.get('note', 'no mass')})
                continue
            if entry['mass_g'] <= 0:
                info['skipped'].append({'row': r + 1, 'name': name, 'reason': 'the mass is not positive'})
                continue
            seen.setdefault(importers.normalized_name(name), []).append(entry)
            info['entries'].append(entry)
        for key, entries in seen.items():
            if len(entries) > 1:
                info['problems'].append(f'"{entries[0]["name"]}" is in the file {len(entries)} times (rows '
                                        + ', '.join(str(e['row']) for e in entries) + '), so it was not filled in.')
                for e in entries:
                    e['duplicate'] = True
        if not info['entries']:
            info['problems'].append('The table contains no masses.')
        return info
    info['problems'].append('The file has no table with the columns "Sample" and "Mass (g)".')
    return info


def _diss_base_name(name: str) -> str:
    """The sample name without a dilution added at the end, for example 'Algae 1:10' -> 'Algae',
    'LC 27 100x' -> 'LC 27'."""
    return preparation.dilution_mark(name)[0]


def match_dissolution(info: dict, project) -> dict:
    """{'by_sequence': {sequence: entry}, 'unmatched_samples': [names], 'unused_entries': [entries]}."""
    entries = [e for e in (info or {}).get('entries', []) if not e.get('duplicate')]
    by_name = {importers.normalized_name(e['name']): e for e in entries}
    # rows with a value that is not a number are in the file; their problem is already in info['problems']
    invalid = {importers.normalized_name(x['name']) for x in (info or {}).get('skipped', []) if x.get('reason', '').startswith('not a number')}
    by_sequence: Dict[int, dict] = {}
    unmatched: List[str] = []
    used = set()
    for a in preparation.sample_assignments(project):
        e = by_name.get(importers.normalized_name(a.sample_id)) or by_name.get(importers.normalized_name(_diss_base_name(a.sample_id)))
        if e is None:
            if not ({importers.normalized_name(a.sample_id), importers.normalized_name(_diss_base_name(a.sample_id))} & invalid):
                unmatched.append(a.sample_id)
            continue
        by_sequence[a.sequence] = e
        used.add(id(e))
    unused = [e for e in entries if id(e) not in used]
    return {'by_sequence': by_sequence, 'unmatched_samples': unmatched, 'unused_entries': unused}


def describe(info: dict, match: dict) -> str:
    """One paragraph for step 3: what was filled in from the file, and what was not."""
    name = info.get('file_name', 'the dissolution file')
    if not info.get('entries') and info.get('problems'):
        return f'Nothing was filled in from {name}. ' + ' '.join(info['problems'])
    parts = []
    n = len(match['by_sequence'])
    if n:
        parts.append(f'{n} sample{" was" if n == 1 else "s were"} filled in from {name}. Please check {"it" if n == 1 else "them"}.')
        if info.get('volume_ml') is not None:
            parts.append(f'The volume {info["volume_ml"]:g} mL comes from the text "{info["volume_text"]}".')
    else:
        parts.append(f'Nothing was filled in from {name}, because none of its samples is in this session. The names must be the same.')
    if n and match['unmatched_samples']:
        parts.append('Not in the file: ' + ', '.join(match['unmatched_samples']) + '.')
    if n and match['unused_entries']:
        parts.append('In the file, but not in this session: ' + ', '.join(e['name'] for e in match['unused_entries']) + '.')
    if info.get('problems'):
        parts.append(' '.join(info['problems']))
    return ' '.join(parts)


def find_dissolution_file(paths) -> Optional[str]:
    """The one spreadsheet among `paths` that reads as a dissolution file, or None (none or several)."""
    found = []
    for p in paths:
        if Path(p).suffix.lower() not in ('.xls', '.xlsx', '.csv'):
            continue
        stem = Path(p).stem.casefold()
        if 'autosampler' in stem or 'replicate' in stem or 'avg' in stem:
            continue
        try:
            info = read_dissolution_file(p)
        except Exception:
            continue
        if info['entries']:
            found.append(str(p))
    return found[0] if len(found) == 1 else None
